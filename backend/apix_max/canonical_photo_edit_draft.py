"""Native explicit ordered completed transfer slots, no raw prompt persistence."""
import os
from datetime import timedelta
from sqlalchemy import delete,update
from .db import CanonicalPhotoEditDraft as Draft,User
from .canonical_pilot import now,utc
from .canonical_pilot_client import PilotError
from .canonical_photo_media_client import PhotoMediaError

def enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_NB2_EDIT_ENABLED")=="1"

class EditDrafts:
    def __init__(self,pilot):self.pilot=pilot;self.store=pilot.store
    def clear(self,user):
        with self.store.transaction() as s:s.execute(delete(Draft).where(Draft.user_id==user))
    def pause(self,user):
        with self.store.transaction() as s:s.execute(update(Draft).where(Draft.user_id==user).values(awaiting=False))
    @staticmethod
    def valid(row,account):
        return row and row.account_id==account and utc(row.updated_at)>now()-timedelta(minutes=30)
    def current(self,user,actor):
        account=self.pilot._who(user,actor)
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            return {"slots":list(row.slots),"awaiting":row.awaiting} if self.valid(row,account) else {"slots":[],"awaiting":False}
    def add(self,user,actor,ident):
        account=self.pilot._who(user,actor)
        try:self.pilot.refs.resolve_edit(user,actor,[ident])
        except PhotoMediaError as exc:raise PilotError(exc.status,exc.code) from None
        with self.store.transaction() as s:
            s.execute(update(User).where(User.id==user).values(is_blocked=User.is_blocked))
            row=s.get(Draft,user)
            slots=list(row.slots) if self.valid(row,account) else []
            if len(slots)>=3:raise PilotError(422,"invalid_body")
            slots.append(ident)
            values={"account_id":account,"slots":slots,"awaiting":False,"updated_at":now()}
            s.execute(self.store.insert(Draft).values(user_id=user,**values).on_conflict_do_update(index_elements=[Draft.user_id],set_=values))
            return {"slots":slots,"awaiting":False}
    def await_prompt(self,user,actor):
        account=self.pilot._who(user,actor)
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if not self.valid(row,account) or not row.slots:raise PilotError(422,"invalid_body")
            row.awaiting=True;row.updated_at=now()
    def consume(self,user,actor,prompt):
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if not row or not row.awaiting:return None
        account=self.pilot._who(user,actor)
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if not self.valid(row,account) or not row.awaiting:return None
            slots=list(row.slots)
            claimed=s.scalar(update(Draft).where(Draft.user_id==user,Draft.awaiting.is_(True),Draft.account_id==account).values(awaiting=False,updated_at=now()).returning(Draft.user_id))
            if claimed is None:raise PilotError(409,"draft_conflict")
        return self.pilot.edit_quote(user,actor,prompt,slots)
