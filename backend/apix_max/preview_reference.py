"""Private reference ingestion for the isolated, non-billable MAX runtime."""
from collections import Counter
from datetime import datetime, timezone
from sqlalchemy import select, func
from .db import BotMediaImport, MediaObject
from .max_media import attachment_source, MaxMediaTransport
from .media import MAX_MEDIA_BYTES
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
        sources=[attachment_source(item) for item in event.attachments]
        rows=bot._refs(s,user,d)
        counts=Counter(r.kind for r in rows)+Counter(x['kind'] for x in sources)
        if sum(counts.values())>max_refs or any(n>caps.get(k,0) for k,n in counts.items()):
            raise ValueError('Тип или количество референсов не подходят модели')
        for src in sources:
            if src.get('url'):
                MaxMediaTransport._url(src['url'],bot.preview_reference_hosts)
        # Limit the bounded SQLite test store, separately from model limits.
        used=s.scalar(select(func.coalesce(func.sum(MediaObject.size_bytes),0)).where(MediaObject.purpose=='reference')) or 0
        pending=s.scalar(select(func.count(BotMediaImport.id)).where(BotMediaImport.status.in_(('pending','fetching')))) or 0
        if used+(pending+len(sources))*MAX_MEDIA_BYTES>512*1024*1024:
            raise ValueError('Тестовое хранилище заполнено')
        prompt=event.value.strip() if d.get('replace_prompt') and event.value.strip() else '\n'.join(filter(None,[d.get('prompt',''),event.value.strip()]))
        if len(prompt)>d['max_prompt']:raise ValueError('Лимит промпта превышен')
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
    return refresh(bot,s,user,{**d,'prompt':prompt,'replace_prompt':False,'quote':None}), 'Файлы приняты в очередь. Проверьте статус загрузки. Генерация не запущена.',True

def remove(bot,s,user,d,kind=None,keep=0):
    rows=bot._refs(s,user,d)
    selected=[r for r in rows if kind is None or r.kind==kind]
    for row in selected[keep:]:
        row.status='cancelled';row.source={};row.claim_token=None
        # These media IDs are never admitted to a generation. The explicit
        # removal cancels the draft reference and releases private test storage.
        mid=row.media_id;row.media_id=None
        if mid:
            obj=s.scalar(select(MediaObject).where(MediaObject.id==mid,MediaObject.user_id==user.id,MediaObject.purpose=='reference'))
            if obj:s.delete(obj)
    s.flush()
    return refresh(bot,s,user,d)
