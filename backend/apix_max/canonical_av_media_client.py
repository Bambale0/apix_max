"""Canonical private AV metadata v2 and existing HMAC resumable chunk transport."""
from .canonical_photo_media_client import CanonicalPhotoMediaClient,PhotoMediaError,ROOT,REQUEST,SHA,uuid,digest,upload_state
from .media import MAX_VIDEO_REFERENCE_BYTES

MAX_AV_BYTES=MAX_VIDEO_REFERENCE_BYTES
MAX_DURATION_MS=120*60*1000
MAX_PIXELS=40_000_000
MIMES={"video":{"video/mp4","video/quicktime","video/webm"},"audio":{"audio/mp4","audio/wav","audio/mpeg","audio/flac","audio/ogg","audio/webm"}}
ALIASES={"audio/x-wav":"audio/wav","audio/wave":"audio/wav","audio/x-flac":"audio/flac","audio/mp3":"audio/mpeg","audio/x-m4a":"audio/mp4","audio/opus":"audio/ogg","audio/x-ogg":"audio/ogg"}

def av_manifest(key,kind,mime,size,sha):
    if (kind not in MIMES or not isinstance(key,str) or not REQUEST.fullmatch(key) or not isinstance(mime,str)
        or ALIASES.get(mime,mime) not in MIMES[kind]|{"application/octet-stream"} or type(size) is not int or not 1<=size<=MAX_AV_BYTES or not isinstance(sha,str) or not SHA.fullmatch(sha)):raise PhotoMediaError(422,"invalid_body")
    return {"request_key":key,"kind":kind,"mime":mime,"size_bytes":size,"sha256":digest(sha)}

def av_meta(value,spec):
    if not isinstance(value,dict) or set(value)!={"media_id","kind","mime","size_bytes","sha256","width","height","duration_ms","metadata_version"}:raise PhotoMediaError()
    try:uuid(value["media_id"])
    except PhotoMediaError:raise PhotoMediaError() from None
    kind=spec["kind"];mime=value["mime"]
    if (value["kind"]!=kind or not isinstance(mime,str) or mime not in MIMES[kind]
        or spec["mime"]!="application/octet-stream" and ALIASES.get(spec["mime"],spec["mime"])!=mime
        or type(value["size_bytes"]) is not int or value["size_bytes"]!=spec["size_bytes"] or value["sha256"]!=spec["sha256"]
        or type(value["metadata_version"]) is not int or value["metadata_version"]!=2
        or type(value["duration_ms"]) is not int or not 1<=value["duration_ms"]<=MAX_DURATION_MS):raise PhotoMediaError()
    w,h=value["width"],value["height"]
    if kind=="audio" and (w is not None or h is not None) or kind=="video" and (type(w) is not int or type(h) is not int or min(w,h)<1 or w*h>MAX_PIXELS):raise PhotoMediaError()
    return dict(value)

class CanonicalAVMediaClient(CanonicalPhotoMediaClient):
    def start(self,actor,spec):
        spec=av_manifest(spec["request_key"],spec["kind"],spec["mime"],spec["size_bytes"],spec["sha256"])
        return upload_state(self._json(actor,"POST",ROOT+"/uploads",201,payload=spec),spec,parse_meta=av_meta)
    def status(self,actor,upload_id,spec):
        ident=uuid(upload_id)
        return upload_state(self._json(actor,"GET",ROOT+"/uploads/"+ident,200),spec,ident,parse_meta=av_meta)
    def commit(self,actor,upload_id,spec):
        ident=uuid(upload_id)
        state=upload_state(self._json(actor,"POST",ROOT+"/uploads/"+ident+"/commit",200,payload={}),spec,ident,parse_meta=av_meta)
        if state["state"]!="complete":raise PhotoMediaError()
        return state
    def metadata(self,actor,media_id,spec):
        ident=uuid(media_id);value=av_meta(self._json(actor,"GET",ROOT+"/"+ident,200),spec)
        if value["media_id"]!=ident:raise PhotoMediaError()
        return value
    def download_limit(self,meta):return MAX_AV_BYTES
