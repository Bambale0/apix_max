"""Durable MAX transport intent; canonical TG is sole writer."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from sqlalchemy import select,update,delete
from sqlalchemy.exc import IntegrityError
from .db import User,CanonicalGenerationIntent as Intent,CanonicalPhotoDraft as Draft,CanonicalVideoDraft,CanonicalPhotoEditDraft,CanonicalVideoReferencePreparation as Prep
from .canonical_client import CanonicalError
from .canonical_pilot_client import PilotError,MODEL,MODELS,VIDEO_MODELS,GPT_MODELS,valid_uuid,EDIT_REVISION
from . import canonical_repeat_client as repeat

ACTIVE=("quoted","admitting","unknown","processing")
def now():return datetime.now(timezone.utc)
def utc(v):return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v

class CanonicalPilot:
    def __init__(self,store,client,owner_max_id,catalog=None,repeat_enabled=False,refs=None,edit_enabled=False):
        self.store=store;self.client=client;self.owner=owner_max_id;self.catalog=catalog;self.repeat_enabled=repeat_enabled;self.refs=refs;self.edit_enabled=bool(edit_enabled and refs);self.video_refs=None
    def allowed(self,actor):return type(actor) is int and actor==self.owner
    def _who(self,user_id,actor):
        if not self.allowed(actor):raise PilotError(403,"unavailable")
        with self.store.transaction() as s:
            row=s.get(User,user_id)
            if row is None or row.max_user_id!=actor or row.is_blocked:raise PilotError(403,"unavailable")
        account=self.client.me(actor)
        if account.get("linked") is not True:raise PilotError(403,"unlinked")
        return account["account_id"]
    def view(self,row):
        return {"id":row.id,"status":row.state,"job_id":row.job_id,"model":row.model_key,"kind":"video" if row.model_key in VIDEO_MODELS else "image",**({"actual_credits":row.actual_credits} if row.model_key in VIDEO_MODELS else {}),
            "credits":row.credits,"expires_at":utc(row.expires_at).isoformat(),
            "recovery_required":bool(row.recovery_required or row.state in ("admitting","unknown")),
            "error_code":row.error_code,"delivery":row.delivery,"media_available":row.state=="done",
            "source_id":str(row.source_id) if row.source_id is not None else None,"source_revision":row.source_revision,
            "admission_enabled":bool(self.video_refs) if row.video_ref_preparation_id else self.edit_enabled if row.edit_transfer_ids is not None else row.source_id is None or self.repeat_enabled,
            **({"video_ref":True} if row.video_ref_preparation_id else {}),
            **({"edit":True,"edit_ref_count":len(row.edit_transfer_ids)} if row.edit_transfer_ids is not None else {})}
    def _owned(self,s,user_id,account,ident):
        if not valid_uuid(ident):raise PilotError(404,"not_found")
        row=s.scalar(select(Intent).where(Intent.id==ident,Intent.user_id==user_id,Intent.account_id==account))
        if row is None:raise PilotError(404,"not_found")
        return row
    def active(self,user_id,actor):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=s.scalar(select(Intent).where(Intent.user_id==user_id,Intent.state.in_(ACTIVE)))
            if row is None:return None
            if row.account_id!=account:raise PilotError(409,"account_conflict")
            if row.state=="quoted" and utc(row.expires_at)<=now():
                s.execute(update(Intent).where(Intent.id==row.id,Intent.state=="quoted").values(state="expired",updated_at=now()))
                return None
            return self.view(row)
    def history(self,user_id,actor):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            return [self.view(row) for row in s.scalars(select(Intent).where(Intent.user_id==user_id,Intent.account_id==account).order_by(Intent.created_at.desc()).limit(30))]
    def catalog_variant(self,actor,model=MODEL):
        if self.catalog is None or model not in MODELS:raise PilotError(404,'model_unavailable')
        snapshot=self.catalog.read(actor)
        variants=[v for v in snapshot.variants if v.local.canonical_model==model]
        if len(variants)!=1:raise PilotError(404,'model_unavailable')
        return snapshot,variants[0]
    def catalog_choices(self,actor):
        if self.catalog is None:raise PilotError(404,'model_unavailable')
        return self.catalog.read(actor)
    def repeat_availability(self,user_id,actor,source):
        if not self.repeat_enabled:raise PilotError(404,"not_found")
        self._who(user_id,actor)
        if self.catalog:self.catalog_variant(actor,MODEL)
        return repeat.availability(self.client,actor,source)
    def repeat_quote(self,user_id,actor,source,expected_revision):
        if not self.repeat_enabled:raise PilotError(404,"not_found")
        ident=repeat.source_id(source)
        if not repeat.revision(expected_revision):raise PilotError(422,"invalid_body")
        account=self._who(user_id,actor)
        variant_id=contract_revision=None
        if self.catalog:
            _,variant=self.catalog_variant(actor,MODEL)
            variant_id,contract_revision=variant.id,variant.local.contract_revision
        return self._quote(user_id,actor,account,lambda:repeat.quote(self.client,actor,source,expected_revision),
                           model_key=MODEL,variant_id=variant_id,contract_revision=contract_revision,source_id=ident,source_revision=expected_revision)
    def quote(self,user_id,actor,prompt,catalog_revision=None,variant_id=None,*,native=False,model_key=MODEL,expected_account=None):
        account=self._who(user_id,actor);prepared=None
        if expected_account is not None and account!=expected_account:raise PilotError(409,"account_conflict")
        if model_key not in MODELS:raise PilotError(422,'invalid_body')
        if self.catalog:
            snapshot,variant=self.catalog_variant(actor,model_key)
            if native and catalog_revision is None and variant_id is None and model_key==MODEL:catalog_revision,variant_id=snapshot.revision,variant.id
            if catalog_revision is None or variant_id is None:raise PilotError(422,'invalid_body')
            prepared=snapshot.prepare(model_key,variant_id,catalog_revision,prompt)
            prompt=prepared.prompt
        elif model_key!=MODEL or catalog_revision is not None or variant_id is not None:raise PilotError(422,'invalid_body')
        fetch=(lambda:self.client.video_quote(actor,prompt,prepared=prepared,model=model_key)) if model_key in VIDEO_MODELS else (lambda:self.client.photo_quote(actor,prompt,model=model_key,prepared=prepared))
        return self._quote(user_id,actor,account,fetch,
                           model_key=model_key,variant_id=prepared.variant_id if prepared else None,contract_revision=prepared.contract_revision if prepared else None)
    def edit_quote(self,user_id,actor,prompt,slots):
        if not self.edit_enabled:raise PilotError(404,"not_found")
        account=self._who(user_id,actor)
        from .canonical_photo_media_client import PhotoMediaError
        try:media_ids=self.refs.resolve_edit(user_id,actor,slots)
        except PhotoMediaError as e:raise PilotError(e.status,e.code) from None
        return self._quote(user_id,actor,account,lambda:self.client.photo_edit_quote(actor,prompt,media_ids),
                           model_key=MODEL,contract_revision=EDIT_REVISION,edit_transfer_ids=list(slots),edit_media_ids=media_ids)

    def video_ref_quote(self,user_id,actor,ident,prompt,expected_account=None):
        if not self.video_refs:raise PilotError(404,"not_found")
        account=self._who(user_id,actor)
        if expected_account is not None and account!=expected_account:raise PilotError(409,"account_conflict")
        model,remote,media,variant,contract=self.video_refs.verified(user_id,actor,ident,account=account)
        return self._quote(user_id,actor,account,lambda:self.video_refs.remote.quote(actor,model,media,remote,prompt),
            model_key=model,variant_id=variant,contract_revision=contract,video_ref_preparation_id=ident)

    def _quote(self,user_id,actor,account,fetch_quote,*,model_key=MODEL,variant_id=None,contract_revision=None,source_id=None,source_revision=None,edit_transfer_ids=None,edit_media_ids=None,video_ref_preparation_id=None):
        # A previous ambiguous admission must hold the slot indefinitely.
        with self.store.transaction() as s:
            prev=s.scalar(select(Intent).where(Intent.user_id==user_id,Intent.state.in_(ACTIVE)))
            if prev:
                if prev.account_id!=account:raise PilotError(409,"account_conflict")
                if prev.state=="quoted" and utc(prev.expires_at)<=now():
                    s.execute(update(Intent).where(Intent.id==prev.id,Intent.state=="quoted").values(state="expired",updated_at=now()))
                else:raise PilotError(409,"active_intent")
        # No DB transaction/lock across remote HTTP. Quotes never debit.
        q=fetch_quote()
        if self._who(user_id,actor)!=account:raise PilotError(409,"account_conflict")
        if q["expires_at"]<=now():raise PilotError(409,"quote_expired")
        stamp=now();ident=str(uuid4())
        try:
            with self.store.transaction() as s:
                if video_ref_preparation_id:
                    s.execute(update(User).where(User.id==user_id).values(is_blocked=User.is_blocked))
                    if not self.video_refs or not self.video_refs.matches_in(s,user_id,account,video_ref_preparation_id,model_key):raise PilotError(409,"preparation_conflict")
                row=Intent(id=ident,user_id=user_id,account_id=account,quote_id=q["quote_id"],request_key=uuid4().hex,
                    model_key=model_key,variant_id=variant_id,contract_revision=contract_revision,
                    source_id=source_id,source_revision=source_revision,edit_transfer_ids=edit_transfer_ids,edit_media_ids=edit_media_ids,video_ref_preparation_id=video_ref_preparation_id,credits=q["credits"],expires_at=q["expires_at"],state="quoted",delivery="none",created_at=stamp,updated_at=stamp)
                s.add(row);s.flush();return self.view(row)
        except IntegrityError:raise PilotError(409,"active_intent") from None
    def cancel(self,user_id,actor,ident):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if row.state=="quoted":
                s.execute(update(Intent).where(Intent.id==row.id,Intent.state=="quoted").values(state="cancelled",updated_at=now()))
                s.refresh(row)
            elif row.state!="cancelled":raise PilotError(409,"active_intent")
            return self.view(row)
    def _adopt(self,user_id,account,ident,receipt):
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if row.model_key!=receipt["model"] or row.credits!=receipt["credits"] or row.job_id and row.job_id!=receipt["job_id"]:raise PilotError()
            if row.state in ("done","failed"):
                if row.state!=receipt["status"] or row.model_key in VIDEO_MODELS and row.actual_credits!=receipt.get("actual_credits"):raise PilotError()
                return self.view(row)
            if row.state not in ("admitting","unknown","processing"):raise PilotError()
            values={"state":receipt["status"],"job_id":receipt["job_id"],"recovery_required":receipt["recovery_required"],"error_code":None,"updated_at":now()}
            if row.model_key in VIDEO_MODELS:values["actual_credits"]=receipt["actual_credits"]
            if receipt["status"]=="done" and row.delivery=="none":values["delivery"]="pending"
            s.execute(update(Intent).where(Intent.id==ident,Intent.state.in_(("admitting","unknown","processing"))).values(**values))
            if row.video_ref_preparation_id:
                s.execute(update(Prep).where(Prep.id==row.video_ref_preparation_id,Prep.user_id==user_id,Prep.account_id==account).values(state="consumed",recovery_required=False,updated_at=now()))
            s.refresh(row);return self.view(row)
    def admit(self,user_id,actor,ident):
        account=self._who(user_id,actor)
        # Recheck the protected source while no paid request has been attempted.
        # If visibility changed, close this still-unsubmitted quote rather than
        # making even a rejected central admission. Central still rechecks atomically.
        with self.store.transaction() as s:
            initial=self._owned(s,user_id,account,ident)
            source,revision=initial.source_id,initial.source_revision
            model,variant_id,contract=initial.model_key,initial.variant_id,initial.contract_revision
            edit_slots,edit_media=initial.edit_transfer_ids,initial.edit_media_ids
            video_ref=initial.video_ref_preparation_id
            quoted=initial.state=="quoted" and utc(initial.expires_at)>now()
        if quoted and video_ref:
            if not self.video_refs or model not in VIDEO_MODELS or source is not None or edit_slots is not None:raise PilotError(404,"not_found")
            try:
                current=self.video_refs.verified(user_id,actor,video_ref,model,account=account)
                if (current[3],current[4])!=(variant_id,contract):raise PilotError(409,"model_unavailable")
            except PilotError as error:
                if error.status not in (404,409,410):raise
                with self.store.transaction() as s:
                    row=self._owned(s,user_id,account,ident)
                    s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="rejected",error_code="video_ref_changed",updated_at=now()))
                    s.refresh(row);return self.view(row)
        elif quoted and edit_slots is not None:
            if not self.edit_enabled or model!=MODEL or source is not None or revision is not None or contract!=EDIT_REVISION or variant_id is not None:raise PilotError(404,"not_found")
            from .canonical_photo_media_client import PhotoMediaError
            try:
                if self.refs.resolve_edit(user_id,actor,edit_slots)!=edit_media:raise PhotoMediaError(409,"source_changed")
            except PhotoMediaError as error:
                if error.status not in (404,409):raise PilotError(error.status,error.code) from None
                with self.store.transaction() as s:
                    row=self._owned(s,user_id,account,ident)
                    s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="rejected",error_code="edit_reference_changed",updated_at=now()))
                    s.refresh(row);return self.view(row)
        elif quoted and self.catalog:
            _,variant=self.catalog_variant(actor,model)
            if variant_id is not None and (variant.id!=variant_id or variant.local.contract_revision!=contract):raise PilotError(409,"model_unavailable")
        elif quoted and (model!=MODEL or variant_id is not None):raise PilotError(409,"model_unavailable")
        if quoted and (source is not None or revision is not None):
            if source is None or model!=MODEL or not repeat.revision(revision):raise PilotError()
            if not self.repeat_enabled:raise PilotError(404,"not_found")
            try:current=repeat.availability(self.client,actor,str(source))
            except PilotError as error:
                if error.status!=404:raise
                current={"can_repeat":False,"source_revision":None}
            if not current["can_repeat"] or current["source_revision"]!=revision:
                with self.store.transaction() as s:
                    row=self._owned(s,user_id,account,ident)
                    s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="rejected",error_code="feed_revision_conflict",updated_at=now()))
                    s.refresh(row);return self.view(row)
        with self.store.transaction() as s:
            if (edit_slots is not None or video_ref) and quoted:
                # The same SQLite writer transaction serializes clear versus claim.
                s.execute(update(User).where(User.id==user_id).values(is_blocked=User.is_blocked))
            row=self._owned(s,user_id,account,ident)
            if row.state=="quoted" and row.video_ref_preparation_id and (not self.video_refs or not self.video_refs.matches_in(s,user_id,account,row.video_ref_preparation_id,row.model_key)):
                s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="rejected",error_code="video_ref_changed",updated_at=now()))
                s.refresh(row);return self.view(row)
            if row.state=="quoted" and row.edit_transfer_ids is not None and (not self.edit_enabled or not self.refs.matches_edit_in(s,user_id,account,row.edit_transfer_ids,row.edit_media_ids)):
                s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="rejected",error_code="edit_reference_changed",updated_at=now()))
                s.refresh(row);return self.view(row)
            if row.state=="quoted" and utc(row.expires_at)<=now():
                s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="expired",updated_at=now()));s.refresh(row);return self.view(row)
            claimed=s.scalar(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="admitting",recovery_required=True,updated_at=now()).returning(Intent.id))
            q,key,source,model,edit=row.quote_id,row.request_key,row.source_id,row.model_key,row.edit_transfer_ids is not None
        if not claimed:return self.status(user_id,actor,ident)
        try:
            # Only this once-claimed explicit confirmation can submit. If
            # identity changed or transmission fails, hold; never re-POST.
            if self._who(user_id,actor)!=account:raise PilotError(409,"account_conflict")
            receipt=self.video_refs.remote.admit(actor,model,q,key) if video_ref else self.client.photo_edit_admit(actor,q,key) if edit else repeat.admit(self.client,actor,str(source),q,key) if source is not None else self.client.photo_admit(actor,q,key,model=model)
            return self._adopt(user_id,account,ident,receipt)
        except CanonicalError as exc:
            with self.store.transaction() as s:
                row=self._owned(s,user_id,account,ident)
                if row.state=="admitting":
                    definite=isinstance(exc,PilotError) and (exc.definite or bool(video_ref and exc.status==410 and exc.code=="preparation_expired"))
                    s.execute(update(Intent).where(Intent.id==ident,Intent.state=="admitting").values(
                        state="rejected" if definite else "unknown",error_code=exc.code if definite else None,
                        recovery_required=not definite,updated_at=now()))
                    s.refresh(row)
                return self.view(row)
    def status(self,user_id,actor,ident):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if row.state not in ("admitting","unknown","processing"):return self.view(row)
            key,job,model=row.request_key,row.job_id,row.model_key
        try:
            # Never submit here; a missing lookup is not evidence that a
            # previously attempted request was not accepted.
            receipt=self.client.photo_status(actor,job_id=job,request_key=key,model=model)
            return self._adopt(user_id,account,ident,receipt)
        except CanonicalError:
            with self.store.transaction() as s:
                row=self._owned(s,user_id,account,ident)
                return self.view(row)
    def media(self,user_id,actor,ident):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if row.state!="done" or not row.job_id:raise PilotError(404,"not_found")
            job,model=row.job_id,row.model_key
        data,mime=self.client.video_media(actor,job) if model in VIDEO_MODELS else self.client.photo_media(actor,job,model=model) if model in GPT_MODELS else self.client.photo_media(actor,job)
        try:
            if self._who(user_id,actor)!=account:raise PilotError(403,"unavailable")
            return data,mime
        except Exception:
            if hasattr(data,"close"):data.close()
            raise
    def draft(self,user_id,awaiting=None,*,model_key=MODEL,variant_id=None,catalog_revision=None):
        with self.store.transaction() as s:
            row=s.get(Draft,user_id)
            if awaiting is not None:
                values={"awaiting_prompt":awaiting,"updated_at":now(),"model_key":model_key if awaiting else MODEL,
                    "variant_id":variant_id if awaiting else None,"catalog_revision":catalog_revision if awaiting else None}
                s.execute(self.store.insert(Draft).values(user_id=user_id,**values).on_conflict_do_update(index_elements=[Draft.user_id],set_=values))
                return awaiting
            return bool(row and row.awaiting_prompt and utc(row.updated_at)>now()-timedelta(minutes=30))
    def draft_selection(self,user_id):
        with self.store.transaction() as s:
            row=s.get(Draft,user_id)
            if not row or not row.awaiting_prompt or utc(row.updated_at)<=now()-timedelta(minutes=30):return None
            return row.model_key,row.variant_id,row.catalog_revision
    def poll_once(self):
        with self.store.transaction() as s:
            # Raw native video draft TTL; never touches legacy or money.
            s.execute(delete(CanonicalVideoDraft).where(CanonicalVideoDraft.updated_at<=now()-timedelta(minutes=30)))
            s.execute(delete(CanonicalPhotoEditDraft).where(CanonicalPhotoEditDraft.updated_at<=now()-timedelta(minutes=30)))
            row=s.execute(select(Intent.id,Intent.user_id,User.max_user_id).join(User,User.id==Intent.user_id).where(
                Intent.state.in_(("admitting","unknown","processing")),User.max_user_id==self.owner,
                User.is_blocked.is_(False)).order_by(Intent.updated_at).limit(1)).first()
        if row is None:return "idle"
        try:
            r=self.status(row.user_id,row.max_user_id,row.id)
            return r["status"]
        except CanonicalError:return "held"
    def deliver_once(self,transport):
        # Owner linkage checked before claim and again after upload. Any
        # uncertain upload or send is held forever; Mini App remains usable.
        with self.store.transaction() as s:
            row=s.execute(select(Intent.id,Intent.user_id,User.max_user_id).join(User,User.id==Intent.user_id).where(
                Intent.state=="done",Intent.delivery=="pending",User.max_user_id==self.owner,User.is_blocked.is_(False)).order_by(Intent.created_at).limit(1)).first()
        if row is None:return "idle"
        try:account=self._who(row.user_id,row.max_user_id)
        except CanonicalError:return "held"
        with self.store.transaction() as s:
            obj=self._owned(s,row.user_id,account,row.id);model=obj.model_key
            claimed=s.scalar(update(Intent).where(Intent.id==obj.id,Intent.state=="done",Intent.delivery=="pending").values(delivery="sending",updated_at=now()).returning(Intent.id))
        if claimed is None:return "busy"
        result="unknown";mid=None;stream=None
        try:
            from .media import Output,StreamedOutput,MAX_VIDEO_RESULT_BYTES
            from .max_results import MAX_NATIVE_IMAGE_BYTES,image_delivery_kind
            from .image_dimensions import dimensions
            data,mime=self.media(row.user_id,row.max_user_id,row.id)
            if isinstance(data,StreamedOutput):
                stream=data
                # Original result remains privately accessible even when
                # native MAX cannot carry its byte size, format or edge.
                if mime.startswith("video/"):
                    kind="video";label="Видео"
                    allowed=data.size_bytes<=getattr(transport,"video_result_max_bytes",MAX_VIDEO_RESULT_BYTES)
                else:
                    kind="image";label="Фото"
                    with data.path.open("rb") as file:probe=file.read(1024*1024)
                    allowed=(data.size_bytes<=getattr(transport,"image_result_max_bytes",MAX_NATIVE_IMAGE_BYTES)
                        and image_delivery_kind(mime,data.size_bytes,dimensions(probe,mime))=="image")
                if not allowed:result="app_only";attachment=None
                else:attachment=transport.upload(kind,data)
            else:
                label="Фото"
                if model in GPT_MODELS and image_delivery_kind(mime,len(data),dimensions(data,mime))!="image":
                    result="app_only";attachment=None
                else:attachment=transport.upload("image",Output(data,"canonical-result."+{"image/jpeg":"jpg","image/png":"png","image/webp":"webp","image/gif":"gif","image/bmp":"bmp"}[mime],mime))
            if result!="app_only":
                if self._who(row.user_id,row.max_user_id)!=account:raise PilotError(403,"unavailable")
                outcome,mid=transport.deliver(row.max_user_id,label+" готово. Результат также доступен в приложении.",attachment)
                result=outcome if outcome in ("sent","rejected") else "unknown"
        except (CanonicalError,ValueError,TypeError,KeyError,OSError):pass
        except Exception:pass  # delivery uncertainty, never automatic retry
        finally:
            if stream is not None:stream.close()
        with self.store.transaction() as s:
            s.execute(update(Intent).where(Intent.id==row.id,Intent.delivery=="sending").values(delivery=result,delivery_mid=mid if result=="sent" else None,updated_at=now()))
        return result
