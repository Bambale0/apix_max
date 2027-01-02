"""Canonical private AV original staging: one explicit native arm, no legacy worker."""
from datetime import timedelta
from sqlalchemy import select,update,func
from sqlalchemy.orm import load_only
import httpx
import os
import subprocess
from .db import User,MediaObject,CanonicalAVIngress as Ingress,CanonicalAVIngressDraft as Draft
from .canonical_photo_media_client import PhotoMediaError
from .canonical_photo_refs import now
from .canonical_av_media_client import MAX_AV_BYTES,MAX_DURATION_MS,MAX_PIXELS
from .canonical_av_probe import BoundedAVProbe
from .media import StreamedOutput,MediaError,MediaTemporaryUnavailable,safe_filename
from .max_media import attachment_source

MAX_OWNER_BYTES=512*1024*1024
MAX_TOTAL_BYTES=1024*1024*1024
PROBE=BoundedAVProbe(MAX_DURATION_MS,MAX_PIXELS,10)

def require_probe_runtime():
    if not all(os.access(path,os.X_OK) for path in ("/usr/bin/prlimit","/usr/bin/ffprobe")):
        raise ValueError("AV probe runtime unavailable")
    try:
        result=subprocess.run(["/usr/bin/ffprobe","-hide_banner","-protocols"],capture_output=True,check=True,timeout=5,env={"PATH":"/usr/bin","LANG":"C","LC_ALL":"C"})
        if len(result.stdout)>65536 or b"fd" not in [line.strip() for line in result.stdout.splitlines()]:raise ValueError()
    except (OSError,ValueError,subprocess.SubprocessError):raise ValueError("AV fd protocol unavailable") from None

def inspect(path,kind,mime):
    with path.open("rb") as file:return PROBE.inspect(file,kind=kind,declared_mime=mime)

class AVIngress:
    def __init__(self,refs,transport):
        require_probe_runtime()
        self.refs=refs;self.store=refs.store;self.transport=transport
    def clear_arm(self,user):
        with self.store.transaction() as s:s.execute(update(Draft).where(Draft.user_id==user).values(active=False))
    def arm(self,user,actor,kind):
        if kind not in self.refs.kinds:raise PhotoMediaError(404,"not_found")
        account=self.refs._who(user,actor)
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if row is None:s.add(Draft(user_id=user,account_id=account,kind=kind,expires_at=now()+timedelta(minutes=10),active=True))
            else:row.account_id=account;row.kind=kind;row.expires_at=now()+timedelta(minutes=10);row.active=True
    def armed(self,user):
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            return bool(row and row.active and row.kind in self.refs.kinds)
    def stage(self,user,actor,account,kind,output):
        if kind not in self.refs.kinds:raise PhotoMediaError(404,"not_found")
        if not 0<output.size_bytes<=MAX_AV_BYTES:raise PhotoMediaError(413,"body_too_large")
        try:info=inspect(output.path,kind,output.content_type)
        except MediaError:raise PhotoMediaError(422,"invalid_media") from None
        self.refs._current(user,actor,account)
        try:
            with self.store.transaction() as s:
                locked=s.scalar(update(User).where(User.id==user,User.max_user_id==actor,User.is_blocked.is_(False)).values(is_blocked=User.is_blocked).returning(User.id))
                if locked is None:raise PhotoMediaError(404,"not_found")
                existing=s.scalar(select(Ingress).where(Ingress.user_id==user,Ingress.account_id==account,Ingress.kind==kind,Ingress.sha256==output.sha256))
                if existing:
                    row=s.scalar(select(MediaObject).options(load_only(MediaObject.id,MediaObject.user_id,MediaObject.purpose,MediaObject.kind,MediaObject.size_bytes,MediaObject.sha256,MediaObject.content_type)).where(MediaObject.id==existing.source_id))
                    if not row or row.user_id!=user or row.purpose!="reference" or row.kind!=kind or row.size_bytes!=output.size_bytes or row.sha256!=output.sha256 or row.content_type!=info.mime or (existing.duration_ms,existing.width,existing.height)!=(info.duration_ms,info.width,info.height):raise PhotoMediaError(409,"source_changed")
                    return {"source_id":row.id}
                used=s.scalar(select(func.coalesce(func.sum(Ingress.size_bytes),0))) or 0
                owned=s.scalar(select(func.coalesce(func.sum(Ingress.size_bytes),0)).where(Ingress.user_id==user)) or 0
                if used+output.size_bytes>MAX_TOTAL_BYTES or owned+output.size_bytes>MAX_OWNER_BYTES:raise PhotoMediaError(429,"storage_quota")
                result=self.refs.media.create_streamed_in(s,user,"reference",StreamedOutput(output.path,safe_filename(output.filename),info.mime,output.size_bytes,output.sha256,info.duration_ms*1000))
                s.add(Ingress(source_id=result.id,user_id=user,account_id=account,kind=kind,sha256=output.sha256,size_bytes=output.size_bytes,duration_ms=info.duration_ms,width=info.width,height=info.height,created_at=now()))
                s.flush()
                return {"source_id":result.id}
        except MediaTemporaryUnavailable:raise PhotoMediaError(503,"storage_unavailable") from None
        except MediaError:raise PhotoMediaError(422,"invalid_media") from None
    def native(self,user,actor,attachments):
        account=self.refs._who(user,actor)
        with self.store.transaction() as s:
            kind=s.scalar(update(Draft).where(Draft.user_id==user,Draft.account_id==account,Draft.kind.in_(self.refs.kinds),Draft.active.is_(True),Draft.expires_at>now()).values(active=False).returning(Draft.kind))
            if kind is None:raise PhotoMediaError(409,"upload_not_armed")
        if len(attachments)!=1:raise PhotoMediaError(422,"invalid_media")
        try:
            source=attachment_source(attachments[0],av_max_bytes=MAX_AV_BYTES)
            if source["kind"]!=kind:raise ValueError()
            with self.transport.fetch_streamed(source,strict_av=inspect) as output:
                self.refs._current(user,actor,account)
                result=self.stage(user,actor,account,kind,output)
            self.refs._current(user,actor,account)
            return result
        except PhotoMediaError:raise
        except (MediaTemporaryUnavailable,httpx.HTTPError):raise PhotoMediaError(503,"storage_unavailable") from None
        except (ValueError,OSError,KeyError,TypeError):raise PhotoMediaError(422,"invalid_media") from None
