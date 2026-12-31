"""Signed exact one-image video reference contract. Never a storage/provider client."""
import json,re
from .canonical_pilot_client import PilotError,VIDEO_MODELS,VIDEO_MODEL,REQUEST,valid_uuid,parse_time,video_price
PREFIX="/internal/v1/generations/video-ref"
REVISION="canonical-video-one-image-480p-4s-9to16-silent-v1"
STATES={"pending","preparing","held","prepared","failed","expired","cancelled"}
SETTINGS={"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
LABEL=re.compile(r"(?<![\w@])@Image 1(?!\w)")
ANY_REFERENCE=re.compile(r"(?i)(?:@(?:image|video|audio)\b|(?:image|video|audio)\s*\d)")

def prompt_body(model,media_id,preparation_id,prompt):
    if model not in VIDEO_MODELS or not valid_uuid(media_id) or not valid_uuid(preparation_id) or not isinstance(prompt,str):raise PilotError(422,"invalid_body")
    # Central accepts trim but no alternate slot; keep the unmodified user text in the signed request.
    meaningful=prompt.strip()
    if not LABEL.search(meaningful) or ANY_REFERENCE.search(LABEL.sub("",meaningful)):raise PilotError(422,"invalid_body")
    try:
        cap=60000 if model==VIDEO_MODEL else 40000
        if len(meaningful)>(20000 if model==VIDEO_MODEL else 40000) or len(meaningful.encode("utf-8"))>cap:raise PilotError(413,"body_too_large")
        body={"model":model,"media_id":media_id,"preparation_id":preparation_id,"prompt":prompt,**SETTINGS}
        if len(json.dumps(body,ensure_ascii=False,separators=(",",":")).encode())>65536:raise PilotError(413,"body_too_large")
        return body
    except UnicodeError:raise PilotError(422,"invalid_body") from None

class VideoRefClient:
    def __init__(self,client):self.client=client
    @staticmethod
    def _view(v,model,media_id,sha,ident=None):
        keys={"preparation_id","model","media_id","state","expires_at","media_sha256","error_code","recovery_required"}
        if set(v)!=keys or not valid_uuid(v["preparation_id"]) or ident and ident!=v["preparation_id"] or v["model"]!=model or v["media_id"]!=media_id or v["media_sha256"]!=sha or v["state"] not in STATES:raise PilotError()
        if v["error_code"]!=("preparation_failed" if v["state"]=="failed" else None) or v["recovery_required"] is not (v["state"] in ("preparing","held")):raise PilotError()
        return {**v,"expires_at":parse_time(v["expires_at"])}
    def start(self,actor,model,media_id,sha,key):
        if model not in VIDEO_MODELS or not valid_uuid(media_id) or not REQUEST.fullmatch(key):raise PilotError(422,"invalid_body")
        v=self.client._pilot_call(actor,"POST",PREFIX+"/preparations",{"model":model,"media_id":media_id,"request_key":key})
        return self._view(v,model,media_id,sha)
    def status(self,actor,model,media_id,sha,key,ident=None):
        if not REQUEST.fullmatch(key) or ident is not None and not valid_uuid(ident):raise PilotError(404,"not_found")
        path=ident or "by-request/"+key
        return self._view(self.client._pilot_call(actor,"GET",PREFIX+"/preparations/"+path),model,media_id,sha,ident)
    def cancel(self,actor,model,media_id,sha,ident):
        if not valid_uuid(ident):raise PilotError(404,"not_found")
        return self._view(self.client._pilot_call(actor,"POST",PREFIX+"/preparations/"+ident+"/cancel",{}),model,media_id,sha,ident)
    def quote(self,actor,model,media_id,ident,prompt):
        body=prompt_body(model,media_id,ident,prompt)
        v=self.client._pilot_call(actor,"POST",PREFIX+"/quote",body)
        if set(v)!={"quote_id","model","credits","expires_at","preparation_id","media_id"} or not valid_uuid(v["quote_id"]) or v["model"]!=model or v["media_id"]!=media_id or v["preparation_id"]!=ident:raise PilotError()
        return {"quote_id":v["quote_id"],"credits":video_price(v["credits"]),"expires_at":parse_time(v["expires_at"])}
    def admit(self,actor,model,quote_id,key):
        if model not in VIDEO_MODELS or not valid_uuid(quote_id) or not REQUEST.fullmatch(key):raise PilotError(422,"invalid_body")
        return self.client._receipt(self.client._pilot_call(actor,"POST",PREFIX+"/admit",{"quote_id":quote_id,"request_key":key}),model)
