"""Private MAX result delivery. Explicitly disabled by default; no blind POST retries."""
from datetime import datetime,timedelta,timezone
from contextlib import closing,ExitStack
import hashlib
import json
import os
import re
import time
import httpx
from sqlalchemy import select,update
from sqlalchemy.orm import defer
from .db import BotResultRequest,BotResultPart,BotDispatchGate,GenerationJob,MediaObject,User
from .max_media import MaxMediaTransport,MAX_ORIGIN
from .media import MAX_MEDIA_BYTES,safe_filename,Output,StreamedOutput,MediaStore,MediaTemporaryUnavailable,native_video_result_limit,native_image_result_limit
from .neironych import image_type
from .media_probe import duration_us,duration_us_path
from .image_dimensions import dimensions
from .image_probe import probe_dimensions,MIMES as VERIFIED_IMAGE_MIMES

TOKEN=re.compile(r'[!-~]{1,4096}')
IMAGE_MIMES={'image/jpeg','image/png','image/gif','image/bmp','image/tiff','image/heic'}
VIDEO_MIMES={'video/mp4','video/quicktime','video/webm','video/x-matroska'}
MAX_NATIVE_IMAGE_BYTES=50_000_000
MAX_NATIVE_IMAGE_EDGE=7680
AUDIO_MIMES={'audio/mpeg','audio/mp4','audio/wav','audio/aac','audio/ogg','audio/flac'}

class _DeadlineUploadFile:
    """Check absolute transfer deadline in addition to socket timeouts."""
    def __init__(self,file,seconds=180):
        self._file=file;self._deadline=time.monotonic()+seconds
    def __getattr__(self,key):return getattr(self._file,key)
    def read(self,size=-1):
        if time.monotonic()>self._deadline:raise ValueError('MAX upload deadline exceeded')
        return self._file.read(size)

def image_delivery_kind(mime,size,dims):
    if mime not in IMAGE_MIMES or size>MAX_NATIVE_IMAGE_BYTES or (dims and max(dims)>MAX_NATIVE_IMAGE_EDGE):return 'file'
    return 'image'

class MaxResultTransport(MaxMediaTransport):
    def __init__(self,client,token,*,upload_hosts=None,enabled=False,video_result_max_bytes=MAX_MEDIA_BYTES,image_result_max_bytes=MAX_MEDIA_BYTES):
        super().__init__(client,token,enabled=enabled)
        if any(k not in ('image','video','audio','file') for k in (upload_hosts or {})):raise ValueError('Unknown upload type')
        self.upload_hosts={kind:self._hosts(hosts) for kind,hosts in (upload_hosts or {}).items()}
        self.video_result_max_bytes=native_video_result_limit(video_result_max_bytes)
        self.image_result_max_bytes=native_image_result_limit(image_result_max_bytes)
    def upload(self,kind,output):
        if not self.enabled or not self.upload_hosts.get(kind):raise ValueError('Reviewed upload host required')
        with closing(self._request('POST',MAX_ORIGIN+'/uploads?type='+kind,api=True)) as r:
            ticket=json.loads(self._read(r,512*1024))
        if not isinstance(ticket,dict):raise ValueError('Invalid MAX upload ticket')
        url=self._url(ticket.get('url'),self.upload_hosts[kind])
        if kind in ('video','audio') and not valid_token(ticket.get('token')):raise ValueError('Media token missing')
        with ExitStack() as stack:
            if isinstance(output,StreamedOutput):
                allowed=(kind=='video' and output.content_type in VIDEO_MIMES and 0<output.size_bytes<=self.video_result_max_bytes) or (kind in ('image','file') and output.content_type in VERIFIED_IMAGE_MIMES and 0<output.size_bytes<=self.image_result_max_bytes)
                if not allowed:raise ValueError('Unverified streamed upload')
                data=_DeadlineUploadFile(stack.enter_context(output.path.open('rb')))
            else:data=output.data
            with closing(self._request('POST',url,files={'data':(safe_filename(output.filename),data,output.content_type)})) as r:
                raw=self._read(r,512*1024)
        if kind in ('video','audio'):
            if raw.strip()!=b'<retval>1</retval>':raise ValueError('Upload not confirmed')
            token=ticket['token']
        else:
            body=json.loads(raw)
            if not isinstance(body,dict):raise ValueError('Invalid upload response')
            if kind=='image':
                photos=body.get('photos')
                if not isinstance(photos,dict) or len(photos)!=1:raise ValueError('Photo upload not confirmed')
                photo=next(iter(photos.values()))
                if not isinstance(photo,dict):raise ValueError('Invalid photo token')
                token=photo.get('token')
            else:
                if body.get('fileId') is None:raise ValueError('File upload not confirmed')
                token=body.get('token')
        if not valid_token(token):raise ValueError('Invalid upload token')
        return {'type':kind,'payload':{'token':token}}
    def deliver(self,max_user_id,text,attachment,*,keyboard=None):
        if not self.enabled:return 'unknown',None
        if type(max_user_id) is not int or max_user_id<=0:return 'rejected',None
        body={'text':text}
        if attachment is not None:
            if attachment.get('type') not in ('image','video','audio','file') or not valid_token(attachment.get('payload',{}).get('token')):return 'rejected',None
            body['attachments']=[attachment]
        if keyboard:
            body.setdefault('attachments',[]).append({'type':'inline_keyboard','payload':{'buttons':keyboard}})
        try:
            with closing(self._request('POST',MAX_ORIGIN+'/messages?user_id='+str(max_user_id),api=True,body=body)) as r:
                status=r.status_code
                # Only exact HTTP 200 success or documented 400 non-delivery
                # can resolve this request. All other ambiguous outcomes held.
                if status==200:result=json.loads(self._read(r,512*1024))
                elif status==400:
                    raw=bytearray()
                    for chunk in r.iter_bytes():
                        if len(raw)+len(chunk)>512*1024:return 'unknown',None
                        raw.extend(chunk)
                    result=json.loads(raw)
                    if isinstance(result,dict) and result.get('code')=='attachment.not.ready' and result.get('message')=='Key: errors.process.attachment.file.not.processed' and attachment is not None:
                        return 'not_ready',None
                    return 'rejected',None
                elif 400<=status<500 and status not in (408,429):return 'rejected',None
                else:return 'unknown',None
            message=result.get('message') if isinstance(result,dict) else None
            if not isinstance(message,dict):return 'unknown',None
            recipient=message.get('recipient') or {}
            if recipient.get('user_id') is not None and recipient['user_id']!=max_user_id:return 'unknown',None
            if recipient.get('chat_type') not in (None,'dialog'):return 'unknown',None
            mid=(message.get('body') or {}).get('mid')
            if isinstance(mid,str) and 1<=len(mid)<=256:return 'sent',mid
        except (httpx.HTTPError,ValueError,TypeError,AttributeError):pass
        return 'unknown',None

def valid_token(token):return isinstance(token,str) and TOKEN.fullmatch(token) is not None

def request_result(store,s,user_id,job_id,*,retry_blocked=False):
    job=s.scalar(select(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.user_id==user_id))
    if job is None:raise ValueError('Задача не найдена')
    s.execute(store.insert(BotResultRequest).values(job_id=job_id,user_id=user_id,status='waiting',created_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=[BotResultRequest.job_id]))
    row=s.get(BotResultRequest,job_id)
    if row.user_id!=user_id:raise ValueError('Задача не найдена')
    if retry_blocked:
        s.execute(update(BotResultPart).where(BotResultPart.job_id==job_id,BotResultPart.status=='blocked').values(status='pending_upload',next_at=datetime.now(timezone.utc)))
    return row

def result_status(s,user_id,job_id):
    req=s.get(BotResultRequest,job_id)
    if req is None or req.user_id!=user_id:return None
    if req.status!='materialized':return req.status
    statuses=s.scalars(select(BotResultPart.status).where(BotResultPart.job_id==job_id)).all()
    if statuses and all(x=='sent' for x in statuses):return 'sent'
    if any(x in ('unknown','upload_unknown','uploading','sending') for x in statuses):return 'checking'
    if any(x=='rejected' for x in statuses):return 'rejected'
    if any(x=='blocked' for x in statuses):return 'blocked'
    return 'queued'

def materialize_once(store,*,enabled=False,now=None):
    if not enabled:return 'disabled'
    now=now or datetime.now(timezone.utc)
    with store.transaction() as s:
        row=s.scalar(select(BotResultRequest).join(GenerationJob,GenerationJob.id==BotResultRequest.job_id).where(
            BotResultRequest.status=='waiting',GenerationJob.status.in_(['done','failed'])).order_by(BotResultRequest.job_id).limit(1).with_for_update())
        if row is None:return 'idle'
        job=s.get(GenerationJob,row.job_id);user=s.get(User,row.user_id)
        if row.status!='waiting':return 'busy'
        if not user or user.is_blocked or job is None or job.user_id!=row.user_id:row.status='rejected';return 'rejected'
        parts=[]
        if job.status=='failed':parts=[(None,f'Задача #{job.id} не выполнена. Статус доступен в студии.')]
        else:
            result=job.result or {};text=result.get('text')
            if job.kind in ('assistant','analysis') and isinstance(text,str) and text:
                # Exact text chunks, one ordered private send per chunk.
                chunks=[text[i:i+3500] for i in range(0,len(text),3500)]
                parts=[(None,f'Задача #{job.id} · {i+1}/{len(chunks)}\n'+part) for i,part in enumerate(chunks)]
            elif job.kind in ('image','video','music') and isinstance(result.get('media_ids'),list) and 1<=len(result['media_ids'])<=4:
                kind='audio' if job.kind=='music' else job.kind
                for i,mid in enumerate(result['media_ids']):
                    obj=s.get(MediaObject,mid,options=[defer(MediaObject.data)])
                    if not obj or obj.user_id!=row.user_id or obj.purpose!='result' or obj.kind!=kind:
                        row.status='rejected';return 'rejected'
                    parts.append((mid,f'Задача #{job.id} · результат {i+1}/{len(result["media_ids"])}'))
        if not parts:row.status='rejected';return 'rejected'
        claimed=s.scalar(update(BotResultRequest).where(BotResultRequest.job_id==job.id,BotResultRequest.status=='waiting').values(status='materialized').returning(BotResultRequest.job_id))
        if claimed is None:return 'busy'
        for i,(mid,text) in enumerate(parts):
            s.add(BotResultPart(job_id=job.id,ordinal=i,media_id=mid,text=text,status='pending_upload' if mid else 'ready',attempts=0,next_at=now))
        return 'materialized'

def _output(obj,job,user_id):
    if not obj or obj.user_id!=user_id or obj.purpose!='result' or obj.id not in (job.result or {}).get('media_ids',[]):raise ValueError('Result ownership mismatch')
    if not 0<len(obj.data)<=MAX_MEDIA_BYTES or len(obj.data)!=obj.size_bytes or hashlib.sha256(obj.data).hexdigest()!=obj.sha256:raise ValueError('Result bytes not confirmed')
    mime=obj.content_type
    if obj.kind=='image':
        fmt=image_type(obj.data)
        if not fmt or fmt[0]!=mime:raise ValueError('Result type mismatch')
        kind=image_delivery_kind(mime,obj.size_bytes,dimensions(obj.data,mime))
    elif obj.kind=='video' and mime in VIDEO_MIMES:
        if duration_us(obj.data,'video') is None:raise ValueError('Video not confirmed')
        kind='video'
    elif obj.kind=='audio' and mime in AUDIO_MIMES:
        if duration_us(obj.data,'audio') is None:raise ValueError('Audio not confirmed')
        kind='audio'
    else:kind='file'
    return kind,Output(obj.data,obj.filename,mime)

def drain_result_once(store,transport:MaxResultTransport,*,enabled=False,now=None,flow=None):
    with ExitStack() as stack:
        return _drain_result_once(store,transport,stack,enabled=enabled,now=now,flow=flow)

def _drain_result_once(store,transport,stack,*,enabled=False,now=None,flow=None):
    if not enabled or not transport.enabled:return 'disabled'
    now=now or datetime.now(timezone.utc)
    keyboard=None
    with store.transaction() as s:
        # Keep each job's parts ordered: an uncertain previous part is never
        # bypassed by later parts. Other recipients remain independent.
        from sqlalchemy.orm import aliased
        prev=aliased(BotResultPart)
        row=s.scalar(select(BotResultPart).where(BotResultPart.status.in_(['pending_upload','ready']),BotResultPart.next_at<=now,
            ~select(prev.id).where(prev.job_id==BotResultPart.job_id,prev.ordinal<BotResultPart.ordinal,prev.status!='sent').exists()).order_by(BotResultPart.id).limit(1))
        if row is None:return 'idle'
        req=s.get(BotResultRequest,row.job_id);job=s.get(GenerationJob,row.job_id);user=s.get(User,req.user_id) if req else None
        if not req or not job or not user or user.is_blocked or job.user_id!=req.user_id or job.status not in ('done','failed'):
            row.status='rejected';return 'rejected'
        if row.status=='pending_upload':
            try:
                obj=s.get(MediaObject,row.media_id,options=[defer(MediaObject.data)])
                if obj and ((obj.kind=='video' and transport.video_result_max_bytes>MAX_MEDIA_BYTES) or (obj.kind=='image' and transport.image_result_max_bytes>MAX_MEDIA_BYTES)):
                    supported=obj.content_type in (VIDEO_MIMES if obj.kind=='video' else VERIFIED_IMAGE_MIMES)
                    if store.engine.dialect.name!='sqlite' or obj.user_id!=user.id or obj.purpose!='result' or obj.id not in (job.result or {}).get('media_ids',[]) or not supported:
                        raise ValueError('Result ownership or type mismatch')
                    cap=transport.video_result_max_bytes if obj.kind=='video' else transport.image_result_max_bytes
                    output=MediaStore(store).export_streamed_in(s,obj,user.id,'result',max_bytes=cap)
                    stack.callback(output.close)
                    if obj.kind=='video':
                        if duration_us_path(output.path,'video') is None:raise ValueError('Video not confirmed')
                        kind='video'
                    else:
                        with output.path.open('rb') as f:fmt=image_type(f.read(12))
                        dims=probe_dimensions(output.path,obj.content_type)
                        if not fmt or fmt[0]!=obj.content_type or not dims:raise ValueError('Image not confirmed')
                        kind=image_delivery_kind(obj.content_type,output.size_bytes,dims)
                else:kind,output=_output(obj,job,user.id)
            except (MediaTemporaryUnavailable,OSError):
                # No upload/ticket or wallet action occurred; safely wait for disk.
                row.next_at=now+timedelta(seconds=60);return 'storage_wait'
            except ValueError:row.status='rejected';return 'rejected'
            if not transport.upload_hosts.get(kind):row.status='blocked';return 'host_unconfigured'
            state='uploading'
        else:
            kind=output=None;state='sending'
            # Media ownership may change while a MAX upload is pending. Recheck
            # membership before sending the already uploaded token, not just at
            # materialization time. Failed/text/audio delivery stays unchanged.
            if row.media_id:
                obj=s.get(MediaObject,row.media_id,options=[defer(MediaObject.data)])
                expected='audio' if job.kind=='music' else job.kind
                ids=(job.result or {}).get('media_ids')
                if not obj or obj.user_id!=user.id or obj.purpose!='result' or obj.kind!=expected or job.status!='done' or not isinstance(ids,list) or not 0<=row.ordinal<len(ids) or ids[row.ordinal]!=row.media_id:
                    row.status='rejected';return 'rejected'
                if flow is not None and job.kind in ('image','video'):
                    from .native_result_actions import rows as result_rows
                    keyboard=result_rows(flow,s,user,job,row.ordinal,row.media_id)
            s.execute(store.insert(BotDispatchGate).values(max_user_id=user.max_user_id,not_before=now).on_conflict_do_nothing(index_elements=[BotDispatchGate.max_user_id]))
            gate=s.scalar(update(BotDispatchGate).where(BotDispatchGate.max_user_id==user.max_user_id,BotDispatchGate.not_before<=now)
                .values(not_before=now+timedelta(milliseconds=510)).returning(BotDispatchGate.max_user_id))
            if gate is None:return 'rate_limited'
        changed=s.scalar(update(BotResultPart).where(BotResultPart.id==row.id,BotResultPart.status==row.status)
            .values(status=state,attempts=BotResultPart.attempts+(1 if state=='sending' else 0)).returning(BotResultPart.id))
        if changed is None:return 'busy'
        rid,max_uid,text,attachment,attempts=row.id,user.max_user_id,row.text,row.attachment,row.attempts
    if state=='uploading':
        try:attachment=transport.upload(kind,output);next_state='ready'
        except (ValueError,httpx.HTTPError,TypeError,KeyError):attachment=None;next_state='upload_unknown'
        values={'status':next_state,'attachment':attachment,'next_at':datetime.now(timezone.utc)+timedelta(seconds=3)}
    else:
        status,mid=transport.deliver(max_uid,text,attachment,keyboard=keyboard)
        if status=='not_ready' and attempts<4:
            next_state='ready';values={'status':next_state,'next_at':datetime.now(timezone.utc)+timedelta(seconds=3*2**attempts)}
        else:
            next_state='rejected' if status=='not_ready' else status
            values={'status':next_state,'sent_mid':mid,'attachment':None if next_state=='sent' else attachment}
    with store.transaction() as s:
        s.execute(update(BotResultPart).where(BotResultPart.id==rid,BotResultPart.status==state).values(**values))
    return next_state

def main():
    if os.environ.get('MAX_ENABLE_RESULT_DELIVERY')!='1':
        print('MAX result delivery disabled');return
    from .app import Settings
    from .db import Store
    settings=Settings.from_env();hosts=json.loads(os.environ.get('MAX_RESULT_UPLOAD_HOSTS_JSON','{}'))
    if not isinstance(hosts,dict):raise ValueError('Reviewed per-type upload hosts required')
    store=Store(settings.database_url)
    with httpx.Client(timeout=httpx.Timeout(20,connect=5),trust_env=False,follow_redirects=False) as client:
        tr=MaxResultTransport(client,settings.bot_token,upload_hosts=hosts,enabled=True)
        # The generic delivery CLI has no native app policy context. Keep it
        # media-only rather than promising buttons the app may not admit.
        print(materialize_once(store,enabled=True));print(drain_result_once(store,tr,enabled=True))

if __name__=='__main__':main()
