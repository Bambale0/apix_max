"""Owner-selected original MAX reference transfer; no generation/provider or billing."""
import os
import hashlib
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from sqlalchemy import select,update,exists
from sqlalchemy.orm import load_only
from sqlalchemy.exc import IntegrityError
from .db import User,MediaObject,CanonicalPhotoReferenceTransfer as Transfer,CanonicalPhotoIngress as Ingress
from .canonical_client import CanonicalError
from .canonical_photo_media_client import CanonicalPhotoMediaClient,PhotoMediaError,manifest,uuid,IMAGE_MIME
from .media import MediaStore,MAX_MEDIA_BYTES,MediaError,MediaMissing,MediaTemporaryUnavailable

ACTIVE=("pending","active","held")
LEASE_SECONDS=180
MAX_SELECTED=20
MAX_CHUNKS_PER_STEP=4

def enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_PHOTO_REFS_ENABLED")=="1"

def now():return datetime.now(timezone.utc)
def utc(v):return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v

class CanonicalPhotoRefs:
    Row=Transfer
    def __init__(self,store,client,owner_max_id):
        # The existing streaming exporter is deliberately SQLite-only.
        # No fallback to a legacy production database/object-store runtime.
        self.store=store;self.central=client;self.owner=owner_max_id
        self.client=CanonicalPhotoMediaClient(client)
        self.media=MediaStore(store)

    def allowed(self,actor):
        return type(actor) is int and actor==self.owner and self.store.engine.dialect.name=="sqlite"

    def _who(self,user,actor):
        if not self.allowed(actor):raise PhotoMediaError(404,"not_found")
        with self.store.transaction() as s:
            row=s.get(User,user)
            if row is None or row.max_user_id!=actor or row.is_blocked:raise PhotoMediaError(403,"not_found")
        info=self.central.me(actor)
        if info.get("linked") is not True:raise PhotoMediaError(403,"not_found")
        return info["account_id"]

    def _current(self,user,actor,account):
        if self._who(user,actor)!=account:raise PhotoMediaError(409,"account_changed")

    @staticmethod
    def _source_query(user,account):
        return select(MediaObject).options(load_only(MediaObject.id,MediaObject.user_id,MediaObject.purpose,MediaObject.kind,MediaObject.filename,MediaObject.content_type,MediaObject.size_bytes,MediaObject.sha256,MediaObject.duration_us,MediaObject.created_at)).where(
            MediaObject.user_id==user,MediaObject.purpose=="reference",MediaObject.size_bytes>0,MediaObject.size_bytes<=MAX_MEDIA_BYTES,
            (MediaObject.kind=="image")|(MediaObject.content_type=="application/octet-stream"),
            ~exists(select(Ingress.source_id).where(Ingress.source_id==MediaObject.id,Ingress.account_id!=account)))

    @staticmethod
    def _source_ok(row):
        return row is not None and (IMAGE_MIME.fullmatch(row.content_type) or row.content_type=="application/octet-stream")

    def _source(self,s,user,account,source_id):
        uuid(source_id)
        row=s.scalar(self._source_query(user,account).where(MediaObject.id==source_id))
        if not self._source_ok(row):raise PhotoMediaError(404,"not_found")
        return row

    def _owned(self,s,user,account,ident):
        uuid(ident)
        row=s.scalar(select(self.Row).where(self.Row.id==ident,self.Row.user_id==user,self.Row.account_id==account))
        if row is None:raise PhotoMediaError(404,"not_found")
        return row

    def _source_limit(self,spec):return MAX_MEDIA_BYTES
    def _make_spec(self,source,key):return manifest(key,source.content_type,source.size_bytes,source.sha256)
    def _row_extra(self,source):return {}
    def _scope(self,source=None):return True
    @staticmethod
    def _spec(row):
        return manifest(row.request_key,row.mime,row.size_bytes,row.sha256)

    @staticmethod
    def _meta(row):
        if row.state!="complete" or not row.media_id:raise PhotoMediaError(404,"not_found")
        return {"media_id":row.media_id,"kind":"image","mime":row.media_mime,"size_bytes":row.size_bytes,"sha256":row.sha256,"width":row.width,"height":row.height}

    def view(self,row):
        count=(row.size_bytes+row.chunk_bytes-1)//row.chunk_bytes if row.chunk_bytes else None
        return {"id":row.id,"source_id":row.source_id,"state":row.state,"selected":row.selected,
                "size_bytes":row.size_bytes,"mime":row.mime,"received_count":row.received_count,"chunk_count":count,
                "error_code":row.error_code,"media":self._meta(row) if row.state=="complete" else None}

    def sources(self,user,actor,limit=30):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            rows=s.scalars(self._source_query(user,account).order_by(MediaObject.created_at.desc(),MediaObject.id).limit(limit)).all()
            return [{"id":row.id,"filename":row.filename,"mime":row.content_type,"size_bytes":row.size_bytes} for row in rows if self._source_ok(row)]

    def selected(self,user,actor):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            rows=s.scalars(select(self.Row).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.selected.is_(True),self._scope()).order_by(self.Row.created_at).limit(MAX_SELECTED)).all()
            return [self.view(row) for row in rows]

    def select(self,user,actor,source_id):
        account=self._who(user,actor);stamp=now()
        try:
            with self.store.transaction() as s:
                source=self._source(s,user,account,source_id)
                spec=self._make_spec(source,uuid4().hex)
                row=s.scalar(select(self.Row).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.source_id==source.id,self.Row.sha256==source.sha256))
                if row and row.selected and row.state!="expired":return self.view(row)
                active=s.scalar(select(self.Row.id).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.selected.is_(True),self.Row.state.in_(ACTIVE),self._scope(source)))
                if active and (not row or active!=row.id):raise PhotoMediaError(409,"active_transfer")
                from sqlalchemy import func
                selected=s.scalar(select(func.count()).select_from(self.Row).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.selected.is_(True),self._scope(source)))
                if selected>=MAX_SELECTED and not (row and row.selected):raise PhotoMediaError(429,"storage_quota")
                if row:
                    if row.mime!=spec["mime"] or row.size_bytes!=spec["size_bytes"]:raise PhotoMediaError(409,"upload_conflict")
                    if row.state=="expired":
                        # Only a definitive central 410 permits a fresh request key.
                        row.request_key=spec["request_key"];row.upload_id=None;row.chunk_bytes=None;row.received_count=0;row.expires_at=None
                        row.state="pending";row.error_code=None;row.claim_token=None;row.claimed_at=None
                    row.selected=True;row.updated_at=stamp
                else:
                    row=self.Row(id=str(uuid4()),user_id=user,account_id=account,source_id=source.id,sha256=spec["sha256"],
                        mime=spec["mime"],size_bytes=spec["size_bytes"],request_key=spec["request_key"],
                        received_count=0,state="pending",selected=True,created_at=stamp,updated_at=stamp,**self._row_extra(source))
                    s.add(row)
                s.flush()
                return self.view(row)
        except IntegrityError:raise PhotoMediaError(409,"active_transfer") from None

    def clear(self,user,actor):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            s.execute(update(self.Row).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.selected.is_(True),self._scope()).values(selected=False,updated_at=now()))
        # No source or canonical media deletion. A selected transfer can be restored.
        return {"selected":[]}

    def _claim(self,user,account,ident,claim):
        stamp=now();lease=stamp-timedelta(seconds=LEASE_SECONDS)
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if not row.selected:raise PhotoMediaError(404,"not_found")
            if row.state not in ACTIVE:return None,self.view(row)
            result=s.scalar(update(self.Row).where(self.Row.id==row.id,self.Row.selected.is_(True),self.Row.state.in_(ACTIVE),
                (self.Row.claim_token.is_(None))|(self.Row.claimed_at<=lease)).values(claim_token=claim,claimed_at=stamp,updated_at=stamp).returning(self.Row.id))
            if result is None:return None,self.view(row)
            return self._spec(row),None

    def _assert_selected(self,user,actor,account,ident,claim):
        self._current(user,actor,account)
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if not row.selected or row.claim_token!=claim:raise PhotoMediaError(409,"selection_changed")

    def _record(self,user,account,ident,claim,values,*,release=False):
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if row.claim_token!=claim:return self.view(row)
            updates={**values,"updated_at":now()}
            if release:updates.update(claim_token=None,claimed_at=None)
            s.execute(update(self.Row).where(self.Row.id==ident,self.Row.claim_token==claim).values(**updates))
            s.refresh(row);return self.view(row)

    @staticmethod
    def _active_values(state):
        return {"upload_id":state["upload_id"],"chunk_bytes":state["chunk_bytes"],
                "received_count":len(state["received"]),"expires_at":datetime.fromisoformat(state["expires_at"].replace("Z","+00:00")),
                "state":"active","error_code":None}

    def _complete_extra(self,user,account,ident,meta):return {}
    def _complete(self,user,actor,account,ident,claim,state,spec):
        self._current(user,actor,account)
        meta=state["media"]
        # The completed upload response is a durable receipt. Re-read the exact
        # current owner metadata before showing media as usable.
        verified=self.client.metadata(actor,meta["media_id"],spec)
        self._current(user,actor,account)
        if verified!=meta:raise PhotoMediaError()
        return self._record(user,account,ident,claim,{"upload_id":state["upload_id"],"media_id":meta["media_id"],
            "media_mime":meta["mime"],"width":meta["width"],"height":meta["height"],"state":"complete","error_code":None,**self._complete_extra(user,account,ident,meta)},release=True)

    def advance(self,user,actor,ident):
        account=self._who(user,actor);claim=str(uuid4())
        spec,view=self._claim(user,account,ident,claim)
        if spec is None:return view
        output=None
        try:
            with self.store.transaction() as s:
                row=self._owned(s,user,account,ident);source=self._source(s,user,account,row.source_id)
                if (source.sha256,source.size_bytes,source.content_type)!=(spec["sha256"],spec["size_bytes"],spec["mime"]):raise PhotoMediaError(409,"source_changed")
                upload_id=row.upload_id;previous_chunk=row.chunk_bytes
                output=self.media.export_streamed_in(s,source,user,"reference",max_bytes=self._source_limit(spec))
            self._assert_selected(user,actor,account,ident,claim)
            state=self.client.status(actor,upload_id,spec) if upload_id else self.client.start(actor,spec)
            self._current(user,actor,account)
            if state["state"]=="complete":return self._complete(user,actor,account,ident,claim,state,spec)
            if previous_chunk is not None and previous_chunk!=state["chunk_bytes"]:raise PhotoMediaError(409,"upload_conflict")
            values=self._active_values(state)
            # Save the exact server ticket before sending any bytes.
            self._record(user,account,ident,claim,values)
            step=state["chunk_bytes"];received={v["index"]:v["sha256"] for v in state["received"]}
            count=(spec["size_bytes"]+step-1)//step;sent=0
            with output.path.open("rb") as file:
                # Validate every server-acknowledged part before sending any new bytes.
                for index in sorted(received):
                    file.seek(index*step)
                    part=file.read(min(step,spec["size_bytes"]-index*step))
                    if len(part)!=min(step,spec["size_bytes"]-index*step) or received[index]!=hashlib.sha256(part).hexdigest():
                        raise PhotoMediaError(409,"upload_conflict")
                for index in range(count):
                    if index in received:continue
                    if sent>=MAX_CHUNKS_PER_STEP:break
                    file.seek(index*step)
                    size=min(step,spec["size_bytes"]-index*step);part=file.read(size)
                    if len(part)!=size:raise PhotoMediaError(409,"source_changed")
                    self._assert_selected(user,actor,account,ident,claim)
                    self.client.put(actor,state,index,part)
                    received[index]=hashlib.sha256(part).hexdigest();sent+=1
                    self._record(user,account,ident,claim,{"received_count":len(received)})
            if len(received)==count:
                self._assert_selected(user,actor,account,ident,claim)
                done=self.client.commit(actor,state["upload_id"],spec)
                return self._complete(user,actor,account,ident,claim,done,spec)
            return self._record(user,account,ident,claim,{"received_count":len(received),"state":"active"},release=True)
        except PhotoMediaError as error:
            terminal=("upload_conflict","source_changed","invalid_body","invalid_media","media_integrity_failed")
            state="expired" if error.code=="upload_expired" else "rejected" if error.code in terminal else "held"
            return self._record(user,account,ident,claim,{"state":state,"error_code":error.code},release=True)
        except MediaTemporaryUnavailable:
            return self._record(user,account,ident,claim,{"state":"held","error_code":"storage_unavailable"},release=True)
        except (MediaError,MediaMissing):
            return self._record(user,account,ident,claim,{"state":"rejected","error_code":"source_unavailable"},release=True)
        except (CanonicalError,OSError):
            return self._record(user,account,ident,claim,{"state":"held","error_code":"canonical_media_unavailable"},release=True)
        finally:
            if output is not None:output.close()

    def matches_edit_in(self,s,user,account,slots,media_ids):
        try:
            values=[]
            for ident in slots:
                row=self._owned(s,user,account,ident)
                if not row.selected:return False
                values.append(self._meta(row)["media_id"])
            return values==media_ids
        except PhotoMediaError:return False

    def resolve_edit(self,user,actor,slots):
        if not isinstance(slots,list) or not 1<=len(slots)<=3:raise PhotoMediaError(422,"invalid_body")
        account=self._who(user,actor)
        spec={}
        with self.store.transaction() as s:
            for ident in slots:
                row=self._owned(s,user,account,ident)
                if not row.selected:raise PhotoMediaError(404,"not_found")
                spec[ident]=(self._spec(row),self._meta(row))
        for manifest,metadata in spec.values():
            if self.client.metadata(actor,metadata["media_id"],manifest)!=metadata:raise PhotoMediaError()
        self._current(user,actor,account)
        with self.store.transaction() as s:
            for ident in slots:
                row=self._owned(s,user,account,ident)
                if not row.selected or self._meta(row)!=spec[ident][1]:raise PhotoMediaError(404,"not_found")
        return [spec[ident][1]["media_id"] for ident in slots]

    def download(self,user,actor,ident):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if not row.selected:raise PhotoMediaError(404,"not_found")
            spec=self._spec(row);meta=self._meta(row)
        if self.client.metadata(actor,meta["media_id"],spec)!=meta:raise PhotoMediaError()
        file,mime,size=self.client.download(actor,meta)
        try:
            self._current(user,actor,account)
            with self.store.transaction() as s:
                if not self._owned(s,user,account,ident).selected:raise PhotoMediaError(404,"not_found")
            return file,mime,size
        except BaseException:
            file.close();raise
