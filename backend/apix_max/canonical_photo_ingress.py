"""Explicit signed owner photo intake; exact original bytes, no generation."""
import os
import hashlib
import tempfile
import warnings
import time
from pathlib import Path
from datetime import timedelta
from sqlalchemy import select,update,func
from sqlalchemy.orm import load_only
from PIL import Image,UnidentifiedImageError
from starlette.formparsers import MultiPartParser,MultiPartException
from starlette.datastructures import UploadFile
from python_multipart.exceptions import MultipartParseError
from .db import User,MediaObject,CanonicalPhotoIngress as Ingress,CanonicalPhotoIngressDraft as Draft
from .canonical_photo_media_client import PhotoMediaError
from .canonical_photo_refs import now,utc
from .media import StreamedOutput,MAX_MEDIA_BYTES,MediaTemporaryUnavailable,MediaError,ensure_media_space,safe_filename
from .max_media import attachment_source

MAX_PIXELS=40_000_000
MAX_OWNER_BYTES=200*1024*1024
MAX_TOTAL_BYTES=512*1024*1024
MAX_BODY=MAX_MEDIA_BYTES+65536

def enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_PHOTO_INGRESS_ENABLED")=="1"

def decoded(path,mime):
    """Mirror central private image decode, no reencoding or filename format filter."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error",Image.DecompressionBombWarning)
            with Image.open(path) as im:
                width,height=im.size
                actual=im.get_format_mimetype() or Image.MIME.get(im.format)
                if width<1 or height<1 or width*height>MAX_PIXELS or not actual or not actual.startswith("image/"):raise ValueError()
                im.verify()
            with Image.open(path) as im:im.load()
        alias=lambda m:{"image/x-ms-bmp":"image/bmp"}.get(m,m)
        actual=alias(actual)
        if alias(mime) not in (actual,"application/octet-stream"):raise ValueError()
        return actual
    except (UnidentifiedImageError,OSError,ValueError,SyntaxError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise PhotoMediaError(422,"invalid_media") from None

class PhotoIngress:
    def __init__(self,refs,transport):
        self.refs=refs;self.store=refs.store;self.transport=transport

    def clear_arm(self,user):
        with self.store.transaction() as s:s.execute(update(Draft).where(Draft.user_id==user).values(active=False))

    def arm(self,user,actor):
        account=self.refs._who(user,actor)
        with self.store.transaction() as s:
            row=s.get(Draft,user)
            if row is None:s.add(Draft(user_id=user,account_id=account,expires_at=now()+timedelta(minutes=10),active=True))
            else:row.account_id=account;row.expires_at=now()+timedelta(minutes=10);row.active=True

    def _armed(self,user,actor):
        account=self.refs._who(user,actor)
        with self.store.transaction() as s:
            claimed=s.scalar(update(Draft).where(Draft.user_id==user,Draft.account_id==account,Draft.active.is_(True),Draft.expires_at>now()).values(active=False).returning(Draft.user_id))
            if claimed is None:raise PhotoMediaError(409,"upload_not_armed")
        return account

    def stage(self,user,actor,account,output):
        if not 0<output.size_bytes<=MAX_MEDIA_BYTES:raise PhotoMediaError(413,"body_too_large")
        mime=decoded(output.path,output.content_type)
        self.refs._current(user,actor,account)
        try:
            with self.store.transaction() as s:
                # The local owner write serializes same-user ingress dedupe and quota.
                locked=s.scalar(update(User).where(User.id==user,User.max_user_id==actor,User.is_blocked.is_(False)).values(is_blocked=User.is_blocked).returning(User.id))
                if locked is None:raise PhotoMediaError(404,"not_found")
                existing=s.scalar(select(Ingress).where(Ingress.user_id==user,Ingress.account_id==account,Ingress.sha256==output.sha256))
                if existing:
                    row=s.scalar(select(MediaObject).options(load_only(MediaObject.id,MediaObject.user_id,MediaObject.purpose,MediaObject.size_bytes,MediaObject.sha256,MediaObject.content_type)).where(MediaObject.id==existing.source_id))
                    if not row or row.user_id!=user or row.purpose!="reference" or row.size_bytes!=output.size_bytes or row.sha256!=output.sha256 or row.content_type!=mime:raise PhotoMediaError(409,"source_changed")
                    return {"source_id":row.id}
                used=s.scalar(select(func.coalesce(func.sum(Ingress.size_bytes),0))) or 0
                owned=s.scalar(select(func.coalesce(func.sum(Ingress.size_bytes),0)).where(Ingress.user_id==user)) or 0
                if used+output.size_bytes>MAX_TOTAL_BYTES or owned+output.size_bytes>MAX_OWNER_BYTES:raise PhotoMediaError(429,"storage_quota")
                result=self.refs.media.create_streamed_in(s,user,"reference",StreamedOutput(output.path,safe_filename(output.filename),mime,output.size_bytes,output.sha256,None))
                s.add(Ingress(source_id=result.id,user_id=user,account_id=account,sha256=output.sha256,size_bytes=output.size_bytes,created_at=now()))
                s.flush()
                return {"source_id":result.id}
        except MediaTemporaryUnavailable:raise PhotoMediaError(503,"storage_unavailable") from None
        except MediaError:raise PhotoMediaError(422,"invalid_media") from None

    def native(self,user,actor,attachments):
        account=self._armed(user,actor)
        if len(attachments)!=1:raise PhotoMediaError(422,"invalid_media")
        try:
            src=attachment_source(attachments[0])
            if src["kind"]!="image" or not src.get("url"):raise ValueError()
            with self.transport.fetch_streamed(src) as output:
                self.refs._current(user,actor,account)
                result=self.stage(user,actor,account,output)
            self.refs._current(user,actor,account)
            return result
        except PhotoMediaError:raise
        except MediaTemporaryUnavailable:raise PhotoMediaError(503,"storage_unavailable") from None
        except (ValueError,OSError,KeyError,TypeError):raise PhotoMediaError(422,"invalid_media") from None
        except Exception as exc:
            import httpx
            if isinstance(exc,httpx.HTTPError):raise PhotoMediaError(503,"storage_unavailable") from None
            raise

async def multipart(request,stage,*,max_bytes=MAX_MEDIA_BYTES):
    # Signed auth has already happened; bound the entire multipart stream, including framing.
    length=request.headers.get("content-length","")
    ctype=request.headers.get("content-type","")
    if not length.isascii() or not length.isdecimal() or not 1<=int(length)<=max_bytes+65536:raise PhotoMediaError(413,"body_too_large")
    if not ctype.lower().startswith("multipart/form-data;") or request.headers.get("content-encoding","identity").lower()!="identity":raise PhotoMediaError(422,"invalid_body")
    try:ensure_media_space(Path(tempfile.gettempdir()),2*int(length))
    except MediaTemporaryUnavailable:raise PhotoMediaError(503,"storage_unavailable") from None
    size=0;deadline=time.monotonic()+60
    async def stream():
        nonlocal size
        async for part in request.stream():
            size+=len(part)
            if time.monotonic()>deadline or size>int(length):raise MultiPartException("Invalid body")
            yield part
        if size!=int(length):raise MultiPartException("Invalid body")
    parser=MultiPartParser(request.headers,stream(),max_files=1,max_fields=0)
    try:form=await parser.parse()
    except (MultiPartException,MultipartParseError,ValueError):
        for file in parser._files_to_close_on_error:file.close()
        raise PhotoMediaError(422,"invalid_body") from None
    except BaseException:
        for file in parser._files_to_close_on_error:file.close()
        raise
    try:
        values=form.multi_items()
        if len(values)!=1 or values[0][0]!="file" or not isinstance(values[0][1],UploadFile):raise PhotoMediaError(422,"invalid_body")
        file=values[0][1]
        try:name=safe_filename(file.filename)
        except MediaError:raise PhotoMediaError(422,"invalid_body") from None
        mime=(file.content_type or "application/octet-stream").lower()
        with tempfile.TemporaryDirectory(prefix="apix-max-canonical-ingress-") as directory:
            path=Path(directory)/"original";digest=hashlib.sha256();count=0
            with path.open("xb") as dest:
                while part:=await file.read(65536):
                    count+=len(part)
                    if count>max_bytes:raise PhotoMediaError(413,"body_too_large")
                    digest.update(part);dest.write(part)
            if not count:raise PhotoMediaError(422,"invalid_media")
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(stage,StreamedOutput(path,name,mime,count,digest.hexdigest(),None))
    finally:await form.close()
