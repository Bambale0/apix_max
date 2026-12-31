"""Signed original-photo transfer, fixed central routes and exact raw chunk body."""
import hashlib
from contextlib import closing
import json
import re
import tempfile
from datetime import datetime
import httpx
from .canonical_client import CanonicalError,UUID
from .media import MAX_MEDIA_BYTES,IO_CHUNK,ensure_media_space
from pathlib import Path

ROOT="/internal/v1/media"
SHA=re.compile(r"[a-f0-9]{64}")
REQUEST=re.compile(r"[A-Za-z0-9_-]{16,128}")
IMAGE_MIME=re.compile(r"image/[a-z0-9!#$&^_.+-]{1,63}")
MAX_CHUNK=2*1024*1024
ERRORS={401:{"unauthorized"},404:{"not_found"},408:{"upload_timeout"},409:{"upload_conflict","request_conflict"},
        410:{"upload_expired"},422:{"invalid_body","invalid_media","media_integrity_failed"},
        429:{"storage_quota","rate_limited"},503:{"storage_unavailable","canonical_media_unavailable"}}
MIME_ALIASES={"image/x-ms-bmp":"image/bmp"}

class PhotoMediaError(CanonicalError):
    def __init__(self,status=503,code="canonical_media_unavailable"):
        super().__init__(status);self.code=code

def uuid(value):
    if not isinstance(value,str) or not UUID.fullmatch(value):raise PhotoMediaError(404,"not_found")
    return value

def digest(value):
    if not isinstance(value,str) or not SHA.fullmatch(value):raise PhotoMediaError()
    return value

def manifest(request_key,mime,size,sha):
    if not isinstance(request_key,str) or not REQUEST.fullmatch(request_key) or not isinstance(mime,str) or not (IMAGE_MIME.fullmatch(mime) or mime=="application/octet-stream") or type(size) is not int or not 1<=size<=MAX_MEDIA_BYTES or not isinstance(sha,str) or not SHA.fullmatch(sha):
        raise PhotoMediaError(422,"invalid_body")
    return {"request_key":request_key,"kind":"image","mime":mime,"size_bytes":size,"sha256":digest(sha)}

def media_meta(value,spec):
    if not isinstance(value,dict) or set(value)!={"media_id","kind","mime","size_bytes","sha256","width","height"}:
        raise PhotoMediaError()
    try:uuid(value["media_id"])
    except PhotoMediaError:raise PhotoMediaError() from None
    mime=value["mime"]
    if (value["kind"]!="image" or not isinstance(mime,str) or not IMAGE_MIME.fullmatch(mime)
        or type(value["size_bytes"]) is not int or value["size_bytes"]!=spec["size_bytes"] or value["sha256"]!=spec["sha256"]
        or spec["mime"]!="application/octet-stream" and MIME_ALIASES.get(spec["mime"],spec["mime"])!=mime
        or any(type(value[k]) is not int or not 1<=value[k]<2**31 for k in ("width","height"))):
        raise PhotoMediaError()
    return dict(value)

def upload_state(value,spec,expected=None,*,parse_meta=media_meta):
    if not isinstance(value,dict):raise PhotoMediaError()
    try:ident=uuid(value.get("upload_id"))
    except PhotoMediaError:raise PhotoMediaError() from None
    if expected is not None and ident!=expected:raise PhotoMediaError()
    if value.get("state")=="complete":
        if set(value)!={"upload_id","state","media"}:raise PhotoMediaError()
        return {"upload_id":ident,"state":"complete","media":parse_meta(value["media"],spec)}
    if (value.get("state")!="active" or set(value)!={"upload_id","state","chunk_bytes","size_bytes","expires_at","received"}
        or type(value["size_bytes"]) is not int or value["size_bytes"]!=spec["size_bytes"]
        or type(value["chunk_bytes"]) is not int or not 1<=value["chunk_bytes"]<=MAX_CHUNK
        or not isinstance(value["received"],list) or not isinstance(value["expires_at"],str) or len(value["expires_at"])>80):
        raise PhotoMediaError()
    count=(spec["size_bytes"]+value["chunk_bytes"]-1)//value["chunk_bytes"]
    if count>256 or len(value["received"])>count:raise PhotoMediaError()
    try:
        if datetime.fromisoformat(value["expires_at"].replace("Z","+00:00")).tzinfo is None:raise ValueError()
    except ValueError:raise PhotoMediaError() from None
    seen=set()
    for part in value["received"]:
        if not isinstance(part,dict) or set(part)!={"index","sha256"} or type(part["index"]) is not int or not 0<=part["index"]<count or part["index"] in seen:raise PhotoMediaError()
        digest(part["sha256"]);seen.add(part["index"])
    return dict(value)

class CanonicalPhotoMediaClient:
    def __init__(self,client):self.central=client

    def _open(self,actor,method,target,body,*,raw=False,accept="application/json"):
        headers=self.central._headers(actor,method,target,body)
        headers["Accept"]=accept;headers["Accept-Encoding"]="identity"
        if raw:
            headers["Content-Type"]="application/octet-stream"
            headers["Content-Length"]=str(len(body))
            headers["X-APIX-Body-SHA256"]=hashlib.sha256(body).hexdigest()
        req=httpx.Request(method,self.central.config.origin+target,headers=headers,content=body,
                          extensions={"timeout":{"connect":3.0,"read":15.0,"write":15.0,"pool":3.0}})
        return self.central.client.send(req,stream=True,auth=None,follow_redirects=False)

    def _json(self,actor,method,target,success,*,payload=None,chunk=None):
        body=chunk if chunk is not None else json.dumps(payload,separators=(",",":"),ensure_ascii=False).encode() if payload is not None else b""
        if chunk is not None and (not isinstance(chunk,bytes) or not 0<len(chunk)<=MAX_CHUNK):raise PhotoMediaError(422,"invalid_body")
        if chunk is None and len(body)>1024:raise PhotoMediaError(422,"invalid_body")
        try:
            with closing(self._open(actor,method,target,body,raw=chunk is not None)) as response:
                if response.headers.get("Content-Encoding","identity").lower()!="identity":raise PhotoMediaError()
                status=response.status_code;data=bytearray()
                for value in response.iter_bytes():
                    data.extend(value)
                    if len(data)>65536:raise PhotoMediaError()
            value=json.loads(data)
            if status!=success:
                detail=value.get("detail") if isinstance(value,dict) else None
                code=detail.get("code") if isinstance(detail,dict) and set(detail)=={"code"} else None
                if isinstance(code,str) and code in ERRORS.get(status,set()):raise PhotoMediaError(status,code)
                raise PhotoMediaError()
            return value
        except (httpx.HTTPError,ValueError,TypeError,OSError):raise PhotoMediaError() from None

    def start(self,actor,spec):
        spec=manifest(spec["request_key"],spec["mime"],spec["size_bytes"],spec["sha256"])
        return upload_state(self._json(actor,"POST",ROOT+"/uploads",201,payload=spec),spec)

    def status(self,actor,upload_id,spec):
        ident=uuid(upload_id)
        return upload_state(self._json(actor,"GET",ROOT+"/uploads/"+ident,200),spec,ident)

    def put(self,actor,active,index,chunk):
        ident=uuid(active["upload_id"])
        size=active["size_bytes"];step=active["chunk_bytes"]
        if active["state"]!="active" or type(index) is not int or not 0<=index<=255 or not isinstance(chunk,bytes) or not 0<index*step+len(chunk)<=size or len(chunk)!=min(step,size-index*step):raise PhotoMediaError(422,"invalid_body")
        value=self._json(actor,"PUT",f"{ROOT}/uploads/{ident}/chunks/{index}",200,chunk=chunk)
        expected={"index":index,"sha256":hashlib.sha256(chunk).hexdigest()}
        if not isinstance(value,dict) or type(value.get("index")) is not int or value!=expected:raise PhotoMediaError()
        return value

    def commit(self,actor,upload_id,spec):
        ident=uuid(upload_id)
        state=upload_state(self._json(actor,"POST",ROOT+"/uploads/"+ident+"/commit",200,payload={}),spec,ident)
        if state["state"]!="complete":raise PhotoMediaError()
        return state

    def metadata(self,actor,media_id,spec):
        ident=uuid(media_id)
        value=media_meta(self._json(actor,"GET",ROOT+"/"+ident,200),spec)
        if value["media_id"]!=ident:raise PhotoMediaError()
        return value

    def download_limit(self,meta):return MAX_MEDIA_BYTES
    def download(self,actor,meta):
        ident=uuid(meta["media_id"]);limit=meta["size_bytes"]
        if type(limit) is not int or not 1<=limit<=self.download_limit(meta):raise PhotoMediaError()
        file=tempfile.TemporaryFile()
        try:
            ensure_media_space(Path(tempfile.gettempdir()),limit)
            with closing(self._open(actor,"GET",ROOT+"/"+ident+"/download",b"",accept=meta["kind"]+"/*")) as response:
                if response.status_code!=200:raise PhotoMediaError(404,"not_found") if response.status_code==404 else PhotoMediaError()
                if (response.headers.get("Content-Encoding","identity").lower()!="identity"
                    or response.headers.get("Content-Type","").split(";",1)[0].lower()!=meta["mime"]
                    or response.headers.get("Content-Length")!=str(limit)):raise PhotoMediaError()
                count=0;sha=hashlib.sha256()
                for part in response.iter_bytes(chunk_size=IO_CHUNK):
                    count+=len(part)
                    if count>limit:raise PhotoMediaError()
                    file.write(part);sha.update(part)
                if count!=limit or sha.hexdigest()!=meta["sha256"]:raise PhotoMediaError()
            file.seek(0)
            return file,meta["mime"],limit
        except PhotoMediaError:
            file.close();raise
        except (httpx.HTTPError,ValueError,TypeError,OSError):
            file.close();raise PhotoMediaError() from None
