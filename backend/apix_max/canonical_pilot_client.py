"""Only the explicit canonical Nano Banana 2 pilot contract."""
import json
import re
from datetime import datetime
import httpx
from .canonical_client import CanonicalClient,CanonicalError,DECIMAL,MAX_RESPONSE

MODEL="nano-banana-2"
MODELS=frozenset((MODEL,"nano-banana-2.1","nano-banana-3","nano-banana-pro"))
UUID4=re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
REQUEST=re.compile(r"[A-Za-z0-9_-]{16,128}")
DEFINITE={(402,"insufficient_funds"),(422,"invalid_body"),(422,"canonical_request_rejected"),(413,"body_too_large")}
class PilotError(CanonicalError):
    def __init__(self,status=503,code="unavailable"):
        super().__init__(status);self.code=code;self.definite=(status,code) in DEFINITE

def valid_uuid(value):return isinstance(value,str) and UUID4.fullmatch(value) is not None

def parse_time(value):
    if not isinstance(value,str) or len(value)>80:raise PilotError()
    try:
        stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
        if stamp.tzinfo is None:raise ValueError()
        return stamp
    except ValueError:raise PilotError() from None

def price(value):
    if not isinstance(value,str) or not DECIMAL.fullmatch(value) or value.startswith("-"):raise PilotError()
    return value

class CanonicalPilotClient(CanonicalClient):
    def _pilot_call(self,actor,method,target,data=None):
        body=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode() if method=="POST" else b""
        if len(body)>65536:raise PilotError(413,"body_too_large")
        headers=self._headers(actor,method,target,body)
        try:
            with self.client.stream(method,self.config.origin+target,headers=headers,content=body,follow_redirects=False) as response:
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>MAX_RESPONSE:raise PilotError()
                status=response.status_code
            v=json.loads(raw)
            if not isinstance(v,dict):raise PilotError()
            if status not in (200,201,202):
                detail=v.get("detail")
                code=detail.get("code") if isinstance(detail,dict) and set(detail)=={"code"} else None
                if status in (401,403,402,404,409,413,422,429) and isinstance(code,str) and re.fullmatch(r"[a-z0-9_]{1,64}",code):raise PilotError(status,code)
                raise PilotError()
            return v
        except (httpx.HTTPError,ValueError,TypeError):raise PilotError() from None
    def photo_quote(self,actor,prompt,*,model=MODEL,prepared=None):
        if model not in MODELS or not isinstance(prompt,str) or not prompt.strip() or len(prompt)>20000:raise PilotError(422,"invalid_body")
        body={"model":model,"prompt":prompt,"quality":"1K","aspect_ratio":"1:1","count":1}
        if prepared is not None and prepared.exact_quote_body()!=body or model!=MODEL and prepared is None:raise PilotError(422,"invalid_body")
        v=self._pilot_call(actor,"POST","/internal/v1/generations/quote",body)
        if not valid_uuid(v.get("quote_id")) or v.get("model")!=model:raise PilotError()
        return {"quote_id":v["quote_id"],"credits":price(v.get("credits")),"expires_at":parse_time(v.get("expires_at"))}
    def _receipt(self,v,model=MODEL):
        if (not valid_uuid(v.get("job_id")) or model not in MODELS or v.get("model")!=model or v.get("status") not in ("processing","done","failed") or
            type(v.get("recovery_required")) is not bool):raise PilotError()
        path=v.get("media_path")
        if (v["status"]=="done" and path!="/internal/v1/generations/"+v["job_id"]+"/media" or
            v["status"]!="done" and path is not None or v["status"]!="processing" and v["recovery_required"]):raise PilotError()
        return {"model":model,"job_id":v["job_id"],"status":v["status"],"credits":price(v.get("credits")),"recovery_required":v["recovery_required"]}
    def photo_admit(self,actor,quote_id,request_key,*,model=MODEL):
        if not valid_uuid(quote_id) or not isinstance(request_key,str) or not REQUEST.fullmatch(request_key):raise PilotError(422,"invalid_body")
        return self._receipt(self._pilot_call(actor,"POST","/internal/v1/generations/admit",{"quote_id":quote_id,"request_key":request_key}),model)
    def photo_status(self,actor,*,job_id=None,request_key=None,model=MODEL):
        if job_id is not None and valid_uuid(job_id):path=job_id
        elif job_id is None and isinstance(request_key,str) and REQUEST.fullmatch(request_key):path="by-request/"+request_key
        else:raise PilotError(404,"not_found")
        v=self._receipt(self._pilot_call(actor,"GET","/internal/v1/generations/"+path),model)
        if job_id is not None and v["job_id"]!=job_id:raise PilotError()
        return v
    def photo_media(self,actor,job_id):
        if not valid_uuid(job_id):raise PilotError(404,"not_found")
        path="/internal/v1/generations/"+job_id+"/media"
        headers=self._headers(actor,"GET",path,b"");headers["Accept"]="image/*"
        try:
            with self.client.stream("GET",self.config.origin+path,headers=headers,follow_redirects=False) as response:
                if response.status_code!=200:raise PilotError(404 if response.status_code==404 else 503,"not_found" if response.status_code==404 else "unavailable")
                mime=response.headers.get("Content-Type","").split(";",1)[0].lower()
                if mime not in ("image/jpeg","image/png","image/webp","image/gif","image/bmp"):raise PilotError()
                size=response.headers.get("Content-Length")
                if size is not None and (not size.isdecimal() or int(size)>20*1024*1024):raise PilotError(413,"body_too_large")
                raw=bytearray()
                for part in response.iter_bytes():
                    if len(raw)+len(part)>20*1024*1024:raise PilotError(413,"body_too_large")
                    raw.extend(part)
                if not raw:raise PilotError()
                return bytes(raw),mime
        except (httpx.HTTPError,ValueError,TypeError):raise PilotError() from None
