"""Short-lived canonical long-prompt draft; legacy video table reused.

Model-bound exact paste chunks for video and long Seedream photo text.
No migration or second prompt table is necessary.
"""
from datetime import timedelta
from uuid import uuid4
from sqlalchemy import select,update,delete
from .db import CanonicalVideoDraft as Draft
from .canonical_pilot import now,utc
from .canonical_pilot_client import PilotError,VIDEO_MODEL,VIDEO_MODELS,SEEDREAM_MODEL,valid_uuid
from .canonical_catalog import canonical_json
from .prompt_compose import compose,OVERFLOW

TTL=timedelta(minutes=30)
VIDEO_SETTINGS={"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
LONG_MODELS=VIDEO_MODELS|{SEEDREAM_MODEL}
def settings_for(model):
    if model==SEEDREAM_MODEL:return {"quality":"basic","aspect_ratio":"1:1","count":1}
    if model in VIDEO_MODELS:return VIDEO_SETTINGS
    raise PilotError(422,"invalid_body")

class VideoDrafts:
    def __init__(self,pilot):
        self.pilot=pilot;self.store=pilot.store
    def _live(self,row):
        return bool(row and utc(row.updated_at)>now()-TTL)
    def _view(self,row):
        return {"draft_id":row.draft_id,"revision":row.revision,"chars":len(row.prompt),"model_key":row.model_key,"max_prompt_chars":row.max_prompt_chars,"max_prompt_bytes":row.max_prompt_bytes,"overflow":row.overflow,"state":row.state,**({"video_ref_preparation_id":row.video_ref_preparation_id} if row.video_ref_preparation_id else {})}
    def clear(self,user,ident=None):
        with self.store.transaction() as s:
            query=delete(Draft).where(Draft.user_id==user)
            if ident is not None:query=query.where(Draft.draft_id==ident)
            return s.execute(query).rowcount>0
    def current(self,user,actor,*,with_account=False):
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if not self._live(row):
                if row:s.execute(delete(Draft).where(Draft.user_id==user,Draft.draft_id==row.draft_id))
                return (None,None) if with_account else None
            binding=row.account_id;view=self._view(row)
        if self.pilot._who(user,actor)!=binding:
            self.clear(user,view["draft_id"]);return (None,None) if with_account else None
        return (view,binding) if with_account else view
    def begin(self,user,actor,stamp,model=VIDEO_MODEL,video_ref_preparation_id=None):
        if model not in LONG_MODELS:raise PilotError(422,"invalid_body")
        account=self.pilot._who(user,actor)
        if self.pilot.active(user,actor):raise PilotError(409,"active_intent")
        snapshot,v=self.pilot.catalog_variant(actor,model)
        if video_ref_preparation_id:
            if not self.pilot.video_refs or model not in VIDEO_MODELS:raise PilotError(404,"not_found")
            with self.store.transaction() as s:
                if not self.pilot.video_refs.matches_in(s,user,account,video_ref_preparation_id,model):raise PilotError(409,"preparation_conflict")
        values={"draft_id":str(uuid4()),"account_id":account,"model_key":model,"max_prompt_chars":v.max_prompt_chars,"max_prompt_bytes":v.max_prompt_bytes,"variant_id":v.id,"catalog_revision":snapshot.revision,"video_ref_preparation_id":video_ref_preparation_id,"prompt":"",
            "revision":0,"last_stamp":stamp,"overflow":False,"state":"collecting","updated_at":now()}
        with self.store.transaction() as s:
            s.execute(self.store.insert(Draft).values(user_id=user,**values).on_conflict_do_update(index_elements=[Draft.user_id],set_=values))
            return self._view(s.get(Draft,user))
    def append(self,user,actor,event,*,verified_account=None):
        # The immediately preceding current(...,with_account=True) in the same native command verifies identity.
        # Direct callers still recheck; no cross-command caching or payment authority.
        account=verified_account or self.pilot._who(user,actor)
        if not self.pilot.allowed(actor):raise PilotError(403,"unavailable")
        if event.name!="text" or event.attachments:raise PilotError(422,"invalid_body")
        ident=None
        with self.store.transaction() as s:
            row=s.scalar(select(Draft).where(Draft.user_id==user).with_for_update())
            if not self._live(row) or row.account_id!=account or row.state!="collecting":raise PilotError(409,"draft_unavailable")
            ident=row.draft_id;revision=row.revision
            result,msg,ok=compose({"prompt":row.prompt,"max_prompt":row.max_prompt_chars,"long_prompt":True,"prompt_overflow":row.overflow},event)
            prompt=result.get("prompt",row.prompt)
            out_of_order=event.timestamp<row.last_stamp
            try:
                overflow=(not ok and result.get("prompt_overflow",False)) or out_of_order or len(prompt.encode("utf-8"))>row.max_prompt_bytes or len(canonical_json({"model":row.model_key,"prompt":prompt,**settings_for(row.model_key)}))>65536
            except UnicodeError:overflow=True
            if overflow:prompt=row.prompt
            if not ok and not overflow:raise PilotError(422,"invalid_body")
            claimed=s.scalar(update(Draft).where(Draft.user_id==user,Draft.draft_id==ident,Draft.revision==revision,Draft.state=="collecting").values(
                prompt=prompt,overflow=overflow,revision=revision+1,last_stamp=max(event.timestamp,row.last_stamp),updated_at=now()).returning(Draft.user_id))
            if claimed is not None:
                s.refresh(row);return self._view(row),("Части пришли не по порядку. Очистите промпт и отправьте заново." if out_of_order else OVERFLOW) if row.overflow else ""
        # Concurrent distinct chunks cannot silently overwrite one another.
        with self.store.transaction() as s:
            s.execute(update(Draft).where(Draft.user_id==user,Draft.draft_id==ident,Draft.state=="collecting").values(overflow=True,revision=Draft.revision+1,updated_at=now()))
        raise PilotError(409,"draft_conflict")
    def finish(self,user,actor,ident,revision):
        account=self.pilot._who(user,actor)
        if not valid_uuid(ident) or type(revision) is not int or not 0<=revision<=2**31-1:raise PilotError(422,"invalid_body")
        with self.store.transaction() as s:
            row=s.scalar(select(Draft).where(Draft.user_id==user).with_for_update())
            if not self._live(row) or row.account_id!=account or row.draft_id!=ident or row.revision!=revision or row.state!="collecting":raise PilotError(409,"draft_conflict")
            if row.overflow or not row.prompt.strip():raise PilotError(422,"invalid_body")
            prompt,variant_id,model,video_ref=row.prompt,row.variant_id,row.model_key,row.video_ref_preparation_id
            claimed=s.scalar(update(Draft).where(Draft.user_id==user,Draft.draft_id==ident,Draft.revision==revision,Draft.state=="collecting").values(state="quoting",updated_at=now()).returning(Draft.user_id))
            if claimed is None:raise PilotError(409,"draft_conflict")
        try:
            snapshot,variant=self.pilot.catalog_variant(actor,model)
            if variant.id!=variant_id:raise PilotError(409,"model_unavailable")
            if self.pilot._who(user,actor)!=account:raise PilotError(409,"account_conflict")
            result=self.pilot.video_ref_quote(user,actor,video_ref,prompt,expected_account=account) if video_ref else self.pilot.quote(user,actor,prompt,snapshot.revision,variant_id,model_key=model,expected_account=account)
        except Exception:
            with self.store.transaction() as s:
                s.execute(update(Draft).where(Draft.user_id==user,Draft.draft_id==ident,Draft.revision==revision,Draft.state=="quoting").values(state="collecting",updated_at=now()))
            raise
        with self.store.transaction() as s:s.execute(delete(Draft).where(Draft.user_id==user,Draft.draft_id==ident,Draft.revision==revision,Draft.state=="quoting"))
        return result
