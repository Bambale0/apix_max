"""User-requested native cards, with revocable source checks and bounded uploads.

Only the dedicated test poller opts in. The durable reply holds a public alias
(or an actor-owned job ID), never a storage URL, upload token or private ref.
"""
from datetime import datetime, timezone
from dataclasses import dataclass
import hashlib
import re
import httpx
from sqlalchemy import select
from .db import CatalogModel, CuratedTrend, FeedPublication, GenerationJob, MediaObject, User
from .feed import FeedService, PUBLIC_TYPES
from .media import MAX_MEDIA_BYTES, Output
from .media_probe import duration_us
from .max_results import IMAGE_MIMES, VIDEO_MIMES
from .neironych import image_type
from .image_dimensions import dimensions

MARKER='_apix_card_preview'
# Exact upload origins documented in MAX's official media guide. No wildcard,
# redirect or API credential may be sent to these upload hosts.
UPLOAD_HOSTS={'image':('iu.oneme.ru',),'video':('omub.okcdn.ru',)}
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')

class PreviewUnavailable(ValueError):
    pass

@dataclass(frozen=True)
class MediaSlot:
    id:str
    owner:int
    purpose:str
    kind:str
    mime:str
    size:int
    sha:str

def snapshot(store,s,actor,marker):
    if not isinstance(marker,dict) or set(marker)!={'scope','key'}:
        raise PreviewUnavailable()
    scope,key=marker['scope'],marker['key']
    if scope=='feed' and isinstance(key,str) and UUID.fullmatch(key):
        row=s.execute(FeedService._live_query().where(FeedPublication.public_key==key)).one_or_none()
        if row is None:raise PreviewUnavailable()
        job=row[1];ids=FeedService._result_ids(job);owner=job.user_id;kind=job.kind;purpose='result'
        if not isinstance(ids,list):raise PreviewUnavailable()
        ids=ids[:1]
    elif scope=='trend' and isinstance(key,str) and UUID.fullmatch(key):
        row=s.execute(select(CuratedTrend,CatalogModel).join(User,User.id==CuratedTrend.owner_id)
            .join(CatalogModel,CatalogModel.key==CuratedTrend.model_key)
            .where(CuratedTrend.public_key==key,CuratedTrend.status=='published',User.is_blocked.is_(False),
                CatalogModel.enabled.is_(True))).one_or_none()
        if row is None or not store.model_allowed(row[1]):raise PreviewUnavailable()
        trend=row[0]
        ids=[trend.cover_id] if trend.cover_id else [];owner=trend.owner_id;kind=trend.kind;purpose='reference'
    elif scope=='own' and type(key) is int and key>0:
        job=s.scalar(select(GenerationJob).where(GenerationJob.id==key,GenerationJob.user_id==actor,GenerationJob.status=='done'))
        if job is None:raise PreviewUnavailable()
        ids=FeedService._result_ids(job);owner=actor;kind=job.kind;purpose='result'
    else:raise PreviewUnavailable()
    if kind not in PUBLIC_TYPES or not isinstance(ids,list) or not 1<=len(ids)<=4 or any(not isinstance(i,str) or not UUID.fullmatch(i) for i in ids) or len(set(ids))!=len(ids):
        raise PreviewUnavailable()
    rows=s.execute(select(MediaObject.id,MediaObject.content_type,MediaObject.size_bytes,MediaObject.sha256)
        .where(MediaObject.id.in_(ids),MediaObject.user_id==owner,MediaObject.purpose==purpose,MediaObject.kind==kind)).all()
    by_id={row.id:row for row in rows}
    if set(by_id)!=set(ids) or (scope!='own' and any(r.content_type not in PUBLIC_TYPES[kind] for r in rows)):raise PreviewUnavailable()
    return tuple(MediaSlot(i,owner,purpose,kind,by_id[i].content_type,by_id[i].size_bytes,by_id[i].sha256) for i in ids)

def attach_marker(store,s,actor,payload,scope,key):
    marker={'scope':scope,'key':key}
    try:snapshot(store,s,actor,marker)
    except PreviewUnavailable:return payload
    return {**payload,MARKER:marker}

def _read(store,s,slot):
    obj=s.scalar(select(MediaObject).where(MediaObject.id==slot.id,MediaObject.user_id==slot.owner,
        MediaObject.purpose==slot.purpose,MediaObject.kind==slot.kind,MediaObject.size_bytes==slot.size,
        MediaObject.sha256==slot.sha,MediaObject.content_type==slot.mime))
    if obj is None or len(obj.data)!=slot.size or hashlib.sha256(obj.data).hexdigest()!=slot.sha:
        raise PreviewUnavailable()
    if slot.kind=='image':
        fmt=image_type(obj.data)
        if not fmt or fmt[0]!=slot.mime:raise ValueError('Native image unavailable')
        size=dimensions(obj.data,slot.mime)
        if size and (min(size)<1 or max(size)>7680):raise ValueError('Native image unavailable')
    elif duration_us(obj.data,'video') is None:raise ValueError('Native video unavailable')
    # Never echo the user's original filename into a public chat attachment.
    extension={'image/jpeg':'jpg','image/png':'png','image/gif':'gif','image/bmp':'bmp',
        'video/mp4':'mp4','video/quicktime':'mov','video/webm':'webm','video/x-matroska':'mkv'}.get(slot.mime)
    if not extension:raise ValueError('Native format unavailable')
    return Output(obj.data,'preview.'+extension,slot.mime)

def _fresh(store,uid,marker,expected=None,slot=None,*,expires=None):
    if expires is not None and datetime.now(timezone.utc)>expires:raise PreviewUnavailable()
    with store.transaction() as s:
        user=s.scalar(select(User).where(User.max_user_id==uid,User.is_blocked.is_(False)))
        if not user:raise PreviewUnavailable()
        current=snapshot(store,s,user.id,marker)
        if expected is not None and current!=expected:raise PreviewUnavailable()
        return _read(store,s,slot) if slot else current

def unavailable():
    return {'text':'Работа больше недоступна.','attachments':[{'type':'inline_keyboard','payload':
        {'buttons':[[{'type':'callback','text':'🏠 На главную','payload':'apix:menu:home'}]]}}]}

def prepare(store,uid,payload,transport,*,expires=None):
    """Return sanitized payload and optional native parts; never send here."""
    fallback=dict(payload);marker=fallback.pop(MARKER,None)
    if marker is None:return fallback,None
    expected=None
    try:
        expected=_fresh(store,uid,marker,expires=expires)
        # 20 MiB aggregate budget; unsupported/oversized previews remain
        # playable from the exact Mini App link. Do not transcode originals.
        if (transport is None or not transport.enabled or sum(x.size for x in expected)>MAX_MEDIA_BYTES or
            any(not 0<x.size<=MAX_MEDIA_BYTES or x.mime not in (IMAGE_MIMES if x.kind=='image' else VIDEO_MIMES)
                or not transport.upload_hosts.get(x.kind) for x in expected)):
            return fallback,(marker,expected,())
        parts=[]
        for slot in expected:
            output=_fresh(store,uid,marker,expected,slot,expires=expires)
            parts.append(transport.upload(slot.kind,output))
        _fresh(store,uid,marker,expected,expires=expires)
        return fallback,(marker,expected,tuple(parts))
    except PreviewUnavailable:
        return unavailable(),None
    except (ValueError,httpx.HTTPError,TypeError,KeyError):
        # No message POST has happened yet, so sending the fallback once is safe.
        # If visibility changed during an unsuccessful upload, never echo the card.
        try:
            expected=_fresh(store,uid,marker,expected,expires=expires)
            return fallback,(marker,expected,())
        except PreviewUnavailable:return unavailable(),None

def revalidate(store,uid,claim,*,expires=None):
    if claim is None:return True
    marker,expected,_=claim
    try:_fresh(store,uid,marker,expected,expires=expires)
    except PreviewUnavailable:return False
    return True
