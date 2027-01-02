"""Public canonical feed cards: owner-scoped cursor, no durable media/token cache.

The worker makes a fresh, signed read before obtaining bytes and rechecks the
same visible card before delivery. Only the existing MAX native transport sends.
"""
import hashlib
import re
import shutil
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import httpx
from .canonical_client import CanonicalError
from .media import Output, StreamedOutput, MAX_MEDIA_BYTES, ensure_media_space
from .max_results import IMAGE_MIMES, VIDEO_MIMES
from .media_probe import duration_us_path
from .neironych import image_type
from .image_dimensions import dimensions

MARKER = "_shared_feed_card"
CURSOR = re.compile(r"[A-Za-z0-9_.=-]{1,2048}")
CARD_ID = re.compile(r"[1-9][0-9]{0,18}")
MAX_SCAN = 4
FILENAME = {"image/jpeg":"jpg","image/png":"png","image/gif":"gif","image/bmp":"bmp",
            "video/mp4":"mp4","video/quicktime":"mov","video/webm":"webm"}


def page(client, actor, cursor):
    """Bounded scan through sparse pages; keep the exact incoming cursor."""
    seen=set()
    for _ in range(MAX_SCAN):
        if cursor in seen: raise CanonicalError()
        seen.add(cursor)
        result=client.feed(actor,1,cursor)
        if result["items"] or result["next_cursor"] is None:
            return cursor,result
        cursor=result["next_cursor"]
    raise CanonicalError()


def marker_valid(marker):
    return (isinstance(marker,dict) and set(marker)=={"cursor","next_cursor","previous_id","card_id","slot","kind"}
            and all(marker[k] is None or isinstance(marker[k],str) and CURSOR.fullmatch(marker[k])
                    for k in ("cursor","next_cursor"))
            and (marker["previous_id"] is None or type(marker["previous_id"]) is int and marker["previous_id"]>0)
            and isinstance(marker["card_id"],str) and CARD_ID.fullmatch(marker["card_id"])
            and type(marker["slot"]) is int and 0<=marker["slot"]<=5 and marker["kind"] in ("image","video"))


def removed(fallback):
    return {**fallback,"text":"Работа больше недоступна. Листай дальше или открой ленту."}


def _live_marker(client,marker,expires):
    if (client is None or not marker_valid(marker) or datetime.now(timezone.utc)>expires):
        raise CanonicalError(404)


def revalidate(client, actor, marker, *, expires):
    try:
        _live_marker(client,marker,expires)
        return client.public_feed_available(actor,marker["card_id"],marker["slot"],marker["kind"])
    except CanonicalError:
        return False


def prepare(client, actor, fallback, marker, transport, *, expires):
    """Return sanitized body and transient native attachment(s)."""
    try:
        _live_marker(client,marker,expires)
    except CanonicalError:
        return removed(fallback),()
    if transport is None or not transport.enabled:return fallback,()
    kind=marker["kind"]
    try:
        # TG shows the primary result; the complete publication is in the app.
        if not transport.upload_hosts.get(kind):
            return fallback,()
        handle=client.public_feed_handle(actor,marker["card_id"],marker["slot"],kind)
        file,mime,size=client.media(actor,handle)
        with file:
            if datetime.now(timezone.utc)>expires or mime not in FILENAME:
                return fallback,()
            name="preview."+FILENAME[mime]
            if kind=="image" and mime in IMAGE_MIMES and 0<size<=MAX_MEDIA_BYTES:
                data=file.read(size+1)
                fmt=image_type(data)
                dims=dimensions(data,mime)
                if len(data)!=size or not fmt or fmt[0]!=mime or (dims and (min(dims)<1 or max(dims)>7680)):
                    return fallback,()
                output=Output(data,name,mime)
                attachment=transport.upload(kind,output)
            elif kind=="video" and mime in VIDEO_MIMES and 0<size<=transport.video_result_max_bytes:
                with tempfile.TemporaryDirectory(prefix="max-public-card-") as directory:
                    path=Path(directory)/name
                    ensure_media_space(path.parent,size)
                    with path.open("xb") as target:shutil.copyfileobj(file,target,64*1024)
                    if path.stat().st_size!=size:return fallback,()
                    duration=duration_us_path(path,"video")
                    if duration is None:return fallback,()
                    digest=hashlib.sha256()
                    with path.open("rb") as source:
                        for chunk in iter(lambda:source.read(64*1024),b""):digest.update(chunk)
                    attachment=transport.upload(kind,StreamedOutput(path,name,mime,size,digest.hexdigest(),duration))
            else:return fallback,()
        if not isinstance(attachment,dict) or attachment.get("type")!=kind:return fallback,()
        return fallback,(attachment,)
    except CanonicalError as exc:
        if exc.status in (403,404):return removed(fallback),()
        return fallback,()
    except (ValueError,httpx.HTTPError,OSError,TypeError,KeyError):
        return fallback,()
