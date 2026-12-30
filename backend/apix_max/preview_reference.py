"""Private reference ingestion for the isolated, non-billable MAX runtime."""
from collections import Counter
from datetime import datetime, timezone
from sqlalchemy import select, func, case
from .db import BotMediaImport, MediaObject
from .max_media import attachment_source, MaxMediaTransport
from .media import MAX_MEDIA_BYTES,native_av_reference_limit
import os

# i.oneme.ru was verified on real MAX image attachments in the dedicated
# tester dialog. Additional exact origins may be explicitly configured.
def download_hosts():
    return tuple(dict.fromkeys(('i.oneme.ru', *(
        x.strip() for x in os.environ.get('MAX_TEST_REFERENCE_DOWNLOAD_HOSTS','').split(',') if x.strip()))))

def refresh(bot,s,user,d):
    rows=bot._refs(s,user,d)
    counts=Counter(r.kind for r in rows)
    return {**bot._summary(s,user,d),
            'planned_refs':counts.get('image',0) if d.get('photo_editor') else d.get('planned_refs',0),
            'planned_video_refs':dict(counts) if d.get('video_editor') else d.get('planned_video_refs',{}),
            'ref_ready':sum(r.status=='done' for r in rows),
            'ref_total':len(rows)}

def queue(bot,s,user,d,event,caps,max_refs):
    try:
        if not event.attachments:raise ValueError('Вложение не подтверждено')
        av_cap=native_av_reference_limit() if bot.native_paid_enabled else MAX_MEDIA_BYTES
        sources=[attachment_source(item,av_max_bytes=av_cap) for item in event.attachments]
        rows=bot._refs(s,user,d)
        counts=Counter(r.kind for r in rows)+Counter(x['kind'] for x in sources)
        if sum(counts.values())>max_refs or any(n>caps.get(k,0) for k,n in counts.items()):
            raise ValueError('Тип или количество референсов не подходят модели')
        for src in sources:
            if src.get('url'):
                try:MaxMediaTransport._url(src['url'],bot.preview_reference_hosts)
                except ValueError:
                    # Do not fetch an unreviewed direct URL. Authenticated MAX
                    # token metadata can only return a separately reviewed MP4 host.
                    if src['kind']!='video' or not src.get('video_token'):raise
                    src['url']=None
        # Limit the bounded SQLite test store, separately from model limits.
        used=s.scalar(select(func.coalesce(func.sum(MediaObject.size_bytes),0)).where(MediaObject.purpose=='reference')) or 0
        pending=s.scalar(select(func.coalesce(func.sum(case((BotMediaImport.kind.in_(('video','audio')),av_cap),else_=MAX_MEDIA_BYTES)),0)).where(BotMediaImport.status.in_(('pending','fetching')))) or 0
        incoming=sum(av_cap if src['kind'] in ('video','audio') else MAX_MEDIA_BYTES for src in sources)
        if used+pending+incoming>512*1024*1024:
            raise ValueError('Тестовое хранилище заполнено')
        from .prompt_compose import compose
        state,notice,ok=compose(d,event)
        if not ok:return state,notice,False
    except ValueError as exc:
        # Never include the raw URL, token or filename in replies.
        notice=str(exc)
        if notice=='Unreviewed media host':notice='Источник файла MAX пока не подтверждён. Попробуйте отправить изображение.'
        return d,notice,False
    ordinal=s.scalar(select(func.max(BotMediaImport.ordinal)).where(BotMediaImport.user_id==user.id,BotMediaImport.draft_id==d['draft_id'])) or 0
    for i,src in enumerate(sources,1):
        s.add(BotMediaImport(user_id=user.id,draft_id=d['draft_id'],ordinal=ordinal+i,kind=src['kind'],
            source=src,status='pending',attempts=0,created_at=datetime.now(timezone.utc)))
    s.flush()
    return refresh(bot,s,user,{**state,'quote':None}), 'Файлы приняты в очередь. Проверьте статус загрузки. Генерация не запущена.',True

def remove(bot,s,user,d,kind=None,keep=0):
    rows=bot._refs(s,user,d)
    selected=[r for r in rows if kind is None or r.kind==kind]
    for row in selected[keep:]:
        borrowed=row.source.get('borrowed_owned_reference') is True
        row.status='cancelled';row.source={};row.claim_token=None
        # These media IDs are never admitted to a generation. The explicit
        # removal cancels the draft reference and releases private test storage.
        mid=row.media_id;row.media_id=None
        if mid and not borrowed:
            obj=s.scalar(select(MediaObject).where(MediaObject.id==mid,MediaObject.user_id==user.id,MediaObject.purpose=='reference'))
            if obj:s.delete(obj)
    s.flush()
    return refresh(bot,s,user,d)
