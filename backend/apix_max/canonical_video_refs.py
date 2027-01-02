"""Owner-scoped local preparation journal. One exact POST, unknown GET-only."""
import os
from datetime import timedelta
from uuid import uuid4
from sqlalchemy import select,update
from sqlalchemy.exc import IntegrityError
from .db import User,CanonicalVideoReferencePreparation as Prep,CanonicalGenerationIntent as Intent,CanonicalPhotoReferenceTransfer as Transfer
from .canonical_client import CanonicalError
from .canonical_photo_media_client import PhotoMediaError
from .canonical_pilot_client import PilotError,VIDEO_MODELS,valid_uuid
from .canonical_pilot import now,utc,ACTIVE
from .canonical_video_ref_client import VideoRefClient

PREP_ACTIVE=("unknown","pending","preparing","held","prepared")
TERMINAL=("failed","expired","cancelled","consumed")
MINIMUM=timedelta(minutes=125)

def enabled(env=os.environ):return env.get("APIX_MAX_CANONICAL_VIDEO_REF_PILOT_ENABLED")=="1"

class VideoRefs:
    def __init__(self,pilot,refs):
        self.pilot=pilot;self.refs=refs;self.store=pilot.store;self.remote=VideoRefClient(pilot.client)
    def _owned(self,s,user,account,ident):
        if not valid_uuid(ident):raise PilotError(404,"not_found")
        row=s.scalar(select(Prep).where(Prep.id==ident,Prep.user_id==user,Prep.account_id==account))
        if row is None:raise PilotError(404,"not_found")
        return row
    def _ready(self,row):
        return row.state=="prepared" and row.preparation_id is not None and not row.cancel_requested and row.expires_at is not None and utc(row.expires_at)>now()+MINIMUM
    def view(self,row):
        return {"id":row.id,"model":row.model_key,"transfer_id":row.transfer_id,"state":row.state,
            "ready":self._ready(row),"expires_at":utc(row.expires_at).isoformat() if row.expires_at else None,
            "recovery_required":bool(row.recovery_required or row.cancel_requested and row.state not in TERMINAL),
            "can_cancel":bool(row.preparation_id and row.state in PREP_ACTIVE and not row.cancel_requested),
            "error_code":row.error_code}
    def _source(self,user,actor,account,transfer):
        try:
            media=self.refs.resolve_edit(user,actor,[transfer])[0]
            with self.store.transaction() as s:
                row=s.get(Transfer,transfer)
                if row is None or row.user_id!=user or row.account_id!=account or not row.selected or row.state!="complete" or row.media_id!=media:raise PhotoMediaError(404,"not_found")
                return media,row.sha256
        except PhotoMediaError as e:raise PilotError(e.status,e.code) from None
    def _mark(self,user,account,ident,v):
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if row.state in TERMINAL:return self.view(row)
            if row.preparation_id and row.preparation_id!=v["preparation_id"] or row.expires_at and utc(row.expires_at)!=v["expires_at"]:raise PilotError()
            if row.media_id!=v["media_id"] or row.media_sha256!=v["media_sha256"] or row.model_key!=v["model"]:raise PilotError()
            # A late response cannot regress verified prepared to an incomplete state.
            if row.state=="prepared" and v["state"] in ("pending","preparing","held"):
                view=self.view(row);view["ready"]=False;view["recovery_required"]=True;return view
            row.preparation_id=v["preparation_id"];row.expires_at=v["expires_at"];row.state=v["state"]
            row.error_code=v["error_code"];row.recovery_required=v["recovery_required"];row.updated_at=now()
            s.flush();return self.view(row)
    def active(self,user,actor):
        account=self.pilot._who(user,actor)
        with self.store.transaction() as s:
            row=s.scalar(select(Prep).where(Prep.user_id==user,Prep.state.in_(PREP_ACTIVE)))
            if row is None:return None
            if row.account_id!=account:raise PilotError(409,"account_conflict")
            ident=row.id
        return self._status(user,actor,account,ident)
    def start(self,user,actor,model,transfer):
        if model not in VIDEO_MODELS or not valid_uuid(transfer):raise PilotError(422,"invalid_body")
        account=self.pilot._who(user,actor)
        if self.pilot.active(user,actor):raise PilotError(409,"active_intent")
        self.pilot.catalog_variant(actor,model)
        media,sha=self._source(user,actor,account,transfer)
        ident=str(uuid4());key=uuid4().hex;existing=None
        try:
            with self.store.transaction() as s:
                s.execute(update(User).where(User.id==user).values(is_blocked=User.is_blocked))
                if not self.refs.matches_edit_in(s,user,account,[transfer],[media]):raise PilotError(409,"source_changed")
                prev=s.scalar(select(Prep).where(Prep.user_id==user,Prep.state.in_(PREP_ACTIVE)))
                if prev:
                    if (prev.account_id,prev.model_key,prev.transfer_id,prev.media_id,prev.media_sha256)!=(account,model,transfer,media,sha):raise PilotError(409,"preparation_conflict")
                    existing=prev.id
                else:
                    if s.scalar(select(Intent.id).where(Intent.user_id==user,Intent.state.in_(ACTIVE))) is not None:raise PilotError(409,"active_intent")
                    stamp=now()
                    s.add(Prep(id=ident,user_id=user,account_id=account,model_key=model,transfer_id=transfer,media_id=media,media_sha256=sha,request_key=key,
                        state="unknown",recovery_required=True,cancel_requested=False,created_at=stamp,updated_at=stamp))
        except IntegrityError:raise PilotError(409,"preparation_conflict") from None
        if existing:return self._status(user,actor,account,existing)
        if self.pilot._who(user,actor)!=account:raise PilotError(409,"account_conflict")
        try:v=self.remote.start(actor,model,media,sha,key)
        except CanonicalError:
            with self.store.transaction() as s:return self.view(self._owned(s,user,account,ident))
        if self.pilot._who(user,actor)!=account:raise PilotError(409,"account_conflict")
        return self._mark(user,account,ident,v)
    def status(self,user,actor,ident):
        return self._status(user,actor,self.pilot._who(user,actor),ident)
    def _status(self,user,actor,account,ident):
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if row.state in TERMINAL:return self.view(row)
            values=(row.model_key,row.media_id,row.media_sha256,row.request_key,row.preparation_id)
        try:v=self.remote.status(actor,*values)
        except CanonicalError:
            with self.store.transaction() as s:
                row=self._owned(s,user,account,ident)
                # A stale previously prepared snapshot must not authorize quote/admit.
                view=self.view(row);view["ready"]=False;view["recovery_required"]=True
                return view
        if self.pilot._who(user,actor)!=account:raise PilotError(409,"account_conflict")
        return self._mark(user,account,ident,v)
    def cancel(self,user,actor,ident):
        account=self.pilot._who(user,actor)
        with self.store.transaction() as s:
            s.execute(update(User).where(User.id==user).values(is_blocked=User.is_blocked))
            row=self._owned(s,user,account,ident)
            if row.state in TERMINAL:return self.view(row)
            if s.scalar(select(Intent.id).where(Intent.video_ref_preparation_id==ident,Intent.state.in_(ACTIVE))) is not None:raise PilotError(409,"active_intent")
            if row.cancel_requested or not row.preparation_id:raise PilotError(409,"preparation_conflict")
            row.cancel_requested=True;row.recovery_required=True;row.updated_at=now()
            values=(row.model_key,row.media_id,row.media_sha256,row.preparation_id)
        try:v=self.remote.cancel(actor,*values)
        except CanonicalError:
            with self.store.transaction() as s:return self.view(self._owned(s,user,account,ident))
        if self.pilot._who(user,actor)!=account:raise PilotError(409,"account_conflict")
        return self._mark(user,account,ident,v)
    def verified(self,user,actor,ident,expected_model=None,*,account=None):
        account=account or self.pilot._who(user,actor)
        v=self._status(user,actor,account,ident)
        if not v["ready"] or expected_model and v["model"]!=expected_model:raise PilotError(409,"preparation_conflict")
        snapshot,variant=self.pilot.catalog_variant(actor,v["model"])
        media,sha=self._source(user,actor,account,v["transfer_id"])
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident)
            if not self._ready(row) or (row.media_id,row.media_sha256)!=(media,sha):raise PilotError(409,"preparation_conflict")
            return row.model_key,row.preparation_id,row.media_id,variant.id,variant.local.contract_revision
    def matches_in(self,s,user,account,ident,model):
        try:row=self._owned(s,user,account,ident)
        except PilotError:return False
        return row.model_key==model and self._ready(row) and self.refs.matches_edit_in(s,user,account,[row.transfer_id],[row.media_id])
