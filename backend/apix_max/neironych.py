"""Opt-in Neironych transport. Never registered by the default app or started here.

Contract: neuronych/api-integrations d27b658 (OpenAPI + model catalog).
Only the official origin receives the separate API key. Use once-only POSTs,
read-only status/receipt lookup, bounded result bytes and no redirects.
"""
from dataclasses import dataclass, replace
import base64
import hashlib
import binascii
import json
import re
import tempfile
from pathlib import Path
from typing import Literal
from uuid import UUID
import httpx
from decimal import Decimal, InvalidOperation
from .upload_tickets import UploadTicketTransport,UploadTicketError
from .generation import ProviderOutcome
from .media import MediaStore, MediaError, Output, StreamedOutput, MAX_MEDIA_BYTES, native_video_result_limit, native_image_result_limit,spill_http_response,ensure_media_space
from .vision_frames import sampled_frames
from .reference_policy import ReferencePolicy
from .seedance_audio import VERSION as SEEDANCE_AUDIO_VERSION, verify_audio
from .happywan_billing import actual_cost, parse_usage, REFERENCE_TOTAL_VERSION, REFERENCE_LIMITS, REFERENCE_TOTAL_BYTES, EDIT_VERSION

ORIGIN='https://api.xn--e1aikcel5c5a.online'
MAX_JSON=96*1024*1024
MAX_IMAGE_JSON=128*1024*1024

@dataclass(frozen=True)
class Route:
    upstream_model:str
    kind:Literal['image','video','analysis','assistant']
    endpoint:Literal['image','video','chat','responses']
    allowed_options:tuple[str,...]=()
    image_edits:bool=False
    fixed_resolution:str|None=None
    max_output_tokens:int|None=None
    chat_token_field:Literal['max_tokens','max_completion_tokens']='max_completion_tokens'
    version:str='v1'
    quality_as_resolution:bool=False
    omni_refs:bool=False
    require_billed_duration:bool=False
    generate_audio_option:bool=False
    vision_mode:Literal['image','video_frames']|None=None
    allowed_modes:tuple[str,...]=()
    image_size_matrix:dict[str,dict[str,str]]|None=None
    image_quality_value:str|None=None
    reject_reference_markers:bool=False
    reference_policy:ReferencePolicy|None=None
    image_reference_limit:int|None=None
    image_ratios:tuple[str,...]=()
    image_resolutions:tuple[str,...]=()
    image_max_outputs:int|None=None
    video_durations:tuple[int,...]=()
    video_resolutions:tuple[str,...]=()
    video_ratios:tuple[str,...]=()

    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}',self.version):raise ValueError('Invalid route version')
        if not re.fullmatch(r'[A-Za-z0-9._/-]{1,128}',self.upstream_model):raise ValueError('Invalid model mapping')
        if (self.kind=='image' and self.endpoint!='image') or (self.kind=='video' and self.endpoint!='video') or (self.kind in ('analysis','assistant') and self.endpoint not in ('chat','responses')):raise ValueError('Invalid endpoint mapping')
        legal={'image':{'aspect_ratio','resolution','quality'},'video':{'duration','aspect_ratio','resolution'},'chat':set(),'responses':set()}
        if not set(self.allowed_options)<=legal[self.endpoint]:raise ValueError('Invalid route options')
        if self.endpoint in ('chat','responses') and (type(self.max_output_tokens) is not int or not 1<=self.max_output_tokens<=8192):raise ValueError('Explicit text output limit required')
        if self.image_edits and self.endpoint!='image':raise ValueError('Invalid edit route')
        if self.image_reference_limit is not None and (not self.image_edits or type(self.image_reference_limit) is not int or not 1<=self.image_reference_limit<=16):raise ValueError('Invalid image reference cap')
        if (self.image_ratios or self.image_resolutions or self.image_max_outputs is not None) and self.endpoint!='image':raise ValueError('Invalid image bounds')
        if self.image_max_outputs is not None and (type(self.image_max_outputs) is not int or not 1<=self.image_max_outputs<=4):raise ValueError('Invalid image output cap')
        legal_modes=('text','image','video','audio') if self.omni_refs else ('image',) if self.vision_mode=='image' else ('video',) if self.vision_mode=='video_frames' else ('text','image') if self.image_edits else ('text',)
        if self.version==EDIT_VERSION and self.upstream_model=='happywan' and self.omni_refs:legal_modes=(*legal_modes,'edit')
        if self.allowed_modes and (not set(self.allowed_modes)<=set(legal_modes) or len(self.allowed_modes)!=len(set(self.allowed_modes))):raise ValueError('Invalid mode mapping')
        if self.image_size_matrix is not None:
            if self.endpoint!='image' or self.quality_as_resolution or not {'quality','aspect_ratio'}<=set(self.allowed_options) or not self.image_size_matrix:raise ValueError('Invalid size route')
            if any(k not in ('1K','2K','4K') or not ratios or any(not re.fullmatch(r'[1-9][0-9]{0,3}x[1-9][0-9]{0,3}',v) for v in ratios.values()) for k,ratios in self.image_size_matrix.items()):raise ValueError('Invalid size matrix')
        if self.image_quality_value is not None and (not self.image_size_matrix or self.image_quality_value not in ('high','medium','low')):raise ValueError('Invalid fixed image quality')
        if self.quality_as_resolution and (self.endpoint!='image' or 'quality' not in self.allowed_options or 'resolution' in self.allowed_options):raise ValueError('Invalid resolution mapping')
        if (self.video_durations or self.video_resolutions or self.video_ratios) and self.endpoint!='video':raise ValueError('Invalid video bounds')
        if (self.omni_refs or self.require_billed_duration or self.generate_audio_option) and self.endpoint!='video':raise ValueError('Invalid reference route')
        if self.reference_policy is not None and (not self.omni_refs or self.reject_reference_markers):raise ValueError('Invalid typed reference policy')
        if self.vision_mode is not None and (self.kind!='analysis' or self.endpoint!='chat'):raise ValueError('Invalid vision route')


def uuid_string(value):
    try:return str(UUID(value)) if isinstance(value,str) and str(UUID(value))==value else None
    except (ValueError,TypeError):return None


def image_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):return 'image/png','png'
    if data.startswith(b'\xff\xd8\xff'):return 'image/jpeg','jpg'
    if data.startswith((b'GIF87a',b'GIF89a')):return 'image/gif','gif'
    if data.startswith(b'RIFF') and data[8:12]==b'WEBP':return 'image/webp','webp'
    if data.startswith(b'BM'):return 'image/bmp','bmp'
    return None

class NeironychAdapter:
    def __init__(self,client:httpx.Client,api_key:str,routes:dict[str,Route],media:MediaStore,*,enabled=False,upload_transport:UploadTicketTransport|None=None,video_result_max_bytes=MAX_MEDIA_BYTES,image_result_max_bytes=MAX_MEDIA_BYTES,stream_image_results=False):
        if not api_key or '\r' in api_key or '\n' in api_key:raise ValueError('Separate provider credential required')
        self.client=client;self._key=api_key;self.routes=dict(routes);self.media=media;self.enabled=enabled;self.upload_transport=upload_transport
        self.video_result_max_bytes=native_video_result_limit(video_result_max_bytes)
        self.image_result_max_bytes=native_image_result_limit(image_result_max_bytes)
        self.stream_image_results=bool(stream_image_results or self.image_result_max_bytes>MAX_MEDIA_BYTES)

    def _json(self,method,path,*,operation=None,body=None,form=None,files=None):
        headers={'Authorization':'Bearer '+self._key,'Accept':'application/json'}
        if operation:headers.update({'Idempotency-Key':operation,'X-Client-Request-Id':operation})
        with self.client.stream(method,ORIGIN+path,headers=headers,json=body,data=form,files=files,
                                follow_redirects=False,timeout=httpx.Timeout(30.0,connect=5.0)) as r:
            raw=bytearray()
            bound=(MAX_IMAGE_JSON if self.stream_image_results and path in ('/v1/images/generations','/v1/images/edits') else MAX_JSON) if 200<=r.status_code<300 else 1024*1024
            for chunk in r.iter_bytes():
                if len(raw)+len(chunk)>bound:raise ValueError('Oversized provider response')
                raw.extend(chunk)
            if not raw:return r.status_code,{}
            obj=json.loads(raw)
            raw.clear()
            if not isinstance(obj,dict):raise ValueError('Invalid provider response')
            return r.status_code,obj

    def _lookup(self,operation):
        if not uuid_string(operation):return None
        try:
            status,body=self._json('GET','/api/v1/generations/by-client-request-id/'+operation)
            if status!=200 or operation not in (body.get('client_request_id'),body.get('idempotency_key')):return None
            return body
        except (httpx.HTTPError,ValueError,TypeError):return None

    @staticmethod
    def _nonchargeable(body):
        # Do not infer not-chargeable from a missing charge, 404, or failure alone.
        return isinstance(body,dict) and body.get('status') in ('failed','cancelled') and body.get('billing_status')=='not_chargeable' and 'actual_charge_rub' in body and body['actual_charge_rub'] is None

    def _after_rejection(self,operation,*,expected_model=None,task_id=None):
        receipt=self._lookup(operation)
        matching=receipt is not None and (expected_model is None or receipt.get('model_slug')==expected_model) and (task_id is None or receipt.get('id')==task_id)
        return ProviderOutcome('rejected') if matching and self._nonchargeable(receipt) else ProviderOutcome('unknown')

    def _prepare(self,route,kind,payload,actor_id):
        if payload.get('provider_route_version')!=route.version:raise ValueError('Route version not confirmed')
        modes=route.allowed_modes or (('text','image','video','audio') if route.omni_refs else ('image',) if route.vision_mode=='image' else ('video',) if route.vision_mode=='video_frames' else ('text','image'))
        if kind!=route.kind or payload.get('mode') not in modes:raise ValueError('Unsupported route')
        if route.reject_reference_markers and '@' in payload['prompt']:raise ValueError('Reference marker without supported material')
        refs=payload.get('reference_ids') or []
        if refs and not (route.image_edits or route.omni_refs or route.vision_mode):raise ValueError('Reference route pending')
        if not refs and payload.get('mode')!='text':raise ValueError('Missing reference')
        body={'model':route.upstream_model,'prompt':payload['prompt']}
        for field in ('aspect_ratio','quality','resolution','duration'):
            value=payload.get(field)
            if value is not None:
                if field not in route.allowed_options:raise ValueError('Unverified option')
                if field=='quality' and route.quality_as_resolution:body['resolution']=value.lower()
                else:body[field]=value
        if route.image_size_matrix is not None:
            size=route.image_size_matrix.get(body.pop('quality',None),{}).get(body.pop('aspect_ratio',None))
            if not size:raise ValueError('Unverified image size combination')
            body['size']=size
            if route.image_quality_value:body['quality']=route.image_quality_value
        if route.fixed_resolution is not None:
            if body.get('resolution',route.fixed_resolution).lower()!=route.fixed_resolution.lower():raise ValueError('Wrong resolution tariff')
            body['resolution']=route.fixed_resolution
        if route.endpoint=='image':
            if route.image_reference_limit is not None and (len(refs)>route.image_reference_limit or (bool(refs)!=(payload['mode']=='image'))):raise ValueError('Unverified image reference count or mode')
            if route.image_ratios and body.get('aspect_ratio') not in route.image_ratios:raise ValueError('Unverified image ratio')
            if route.image_resolutions and body.get('resolution') not in route.image_resolutions:raise ValueError('Unverified image resolution')
            if route.image_max_outputs is not None and (type(payload['count']) is not int or not 1<=payload['count']<=route.image_max_outputs):raise ValueError('Unverified image output count')
            body.update({'n':payload['count'],'response_format':'b64_json'})
            if refs:
                files=[]; total=0
                for ref in refs:
                    obj=self.media.get(actor_id,ref,'reference')
                    if obj.kind!='image':raise ValueError('Unverified reference type')
                    total+=obj.size_bytes
                    if total>48*1024*1024:raise ValueError('Reference too large')
                    files.append(('image[]',(obj.filename,obj.data,obj.content_type)))
                return '/v1/images/edits',None,{k:str(v) for k,v in body.items()},files
            return '/v1/images/generations',body,None,None
        if payload['count']!=1:raise ValueError('Multiple jobs not supported by this endpoint')
        if route.endpoint=='video':
            edit=payload.get('mode')=='edit'
            if edit:
                if route.upstream_model!='happywan' or route.version!=EDIT_VERSION or 'duration' in body or 'aspect_ratio' in body or not refs:raise ValueError('Unverified edit request')
                body['omni_reference_task_type']='edit'
            if not edit and route.video_durations and (type(body.get('duration')) is not int or body['duration'] not in route.video_durations):raise ValueError('Unverified duration')
            if route.video_resolutions and body.get('resolution') not in route.video_resolutions:raise ValueError('Unverified video resolution')
            if not edit and route.video_ratios and body.get('aspect_ratio') not in route.video_ratios:raise ValueError('Unverified video ratio')
            if not edit and not body.get('duration'):raise ValueError('Duration required')
            if payload.get('generate_audio') is not None:
                if not route.generate_audio_option or type(payload['generate_audio']) is not bool:raise ValueError('Audio control not verified')
                body['generate_audio']=payload['generate_audio']
            files=[self.media.get(actor_id,ref,'reference') for ref in refs] if route.reference_policy is not None else None
            if route.reference_policy is not None:
                if route.version==SEEDANCE_AUDIO_VERSION:
                    for f in files:
                        if f.kind=='audio':verify_audio(f.content_type,f.size_bytes,f.data[:12])
                route.reference_policy.check(mode=payload['mode'],prompt=payload['prompt'],duration=payload.get('duration'),refs=[(f.kind,f.size_bytes,f.duration_us) for f in files])
                body['prompt']=route.reference_policy.provider_prompt(payload['prompt'])
            if refs:
                if not route.omni_refs or self.upload_transport is None:raise ValueError('Reference upload not configured')
                if files is None and route.upstream_model=='happywan':
                    # Before asking for any signed tickets, bound even a corrupted
                    # persisted recipe by type, count, cumulative bytes and duration.
                    cap=70 if route.version in (REFERENCE_TOTAL_VERSION,EDIT_VERSION) else 50
                    if len(refs)>cap or payload['mode']=='text':raise ValueError('Unverified HappyWan reference count')
                    files=[]; total=0; counts={}; video_us=0
                    for ref in refs:
                        f=self.media.get(actor_id,ref,'reference')
                        counts[f.kind]=counts.get(f.kind,0)+1;total+=f.size_bytes
                        if counts[f.kind]>REFERENCE_LIMITS.get(f.kind,0) or total>REFERENCE_TOTAL_BYTES:raise ValueError('Unverified HappyWan reference bound')
                        if f.kind=='video':
                            if type(f.duration_us) is not int or f.duration_us<=0:raise ValueError('Unverified video duration')
                            video_us+=f.duration_us
                            if video_us>45_000_000:raise ValueError('Video reference duration exceeds bound')
                        files.append(f)
                    if ('video' if edit else payload['mode']) not in counts:raise ValueError('Reference mode mismatch')
                if files is None:files=[self.media.get(actor_id,ref,'reference') for ref in refs]
                if any(f.kind not in ('image','video','audio') for f in files):raise ValueError('Unsupported reference type')
                if sum(f.size_bytes for f in files)>96*1024*1024:raise ValueError('Reference bytes exceed local bound')
                # All bytes/ownership validated before asking for any ticket.
                for f in files:
                    status,ticket=self._json('POST','/v1/media/uploads',body={'model':route.upstream_model,'type':f.kind,
                        'content_type':f.content_type,'size_bytes':f.size_bytes})
                    if not 200<=status<300:raise UploadTicketError('Upload ticket not confirmed')
                    url=self.upload_transport.upload(ticket,data=f.data,content_type=f.content_type)
                    field={'image':'reference_images','video':'reference_videos','audio':'reference_audios'}[f.kind]
                    body.setdefault(field,[]).append({'url':url})
            return '/v1/videos/generations',body,None,None
        if route.endpoint=='chat':
            messages=[]
            if route.vision_mode:
                if len(refs)!=1:raise ValueError('Exactly one private source required')
                obj=self.media.get(actor_id,refs[0],'reference')
                content=[{'type':'text','text':payload['prompt']}]
                def image_part(data,mime):
                    return {'type':'image_url','image_url':{'url':f'data:{mime};base64,'+base64.b64encode(data).decode('ascii')}}
                if route.vision_mode=='image':
                    fmt=image_type(obj.data)
                    if obj.kind!='image' or not fmt or fmt[0] not in ('image/png','image/jpeg','image/webp','image/gif') or fmt[0]!=obj.content_type or obj.size_bytes>20*1024*1024:
                        raise ValueError('Invalid photo source')
                    content.append(image_part(obj.data,fmt[0]))
                    messages.append({'role':'system','content':'Describe visible composition, lighting, subject, style and details as a reusable creative prompt. Do not invent identity or unseen details.'})
                else:
                    if obj.kind!='video' or obj.duration_us is None:raise ValueError('Invalid video source')
                    messages.append({'role':'system','content':'Create a reusable video prompt from timestamped sampled visual frames only. Describe observed shots, movement, lighting and visual style. Audio is not provided; do not infer dialogue or soundtrack.'})
                    for ts,data in sampled_frames(obj.data,obj.duration_us):
                        content.extend([{'type':'text','text':f'Frame timestamp {ts/1000000:.6f} seconds'},image_part(data,'image/jpeg')])
                messages.append({'role':'user','content':content})
            else:
                history=payload.get('conversation') or []
                if history and (route.kind!='assistant' or len(history)>10 or any(t.get('role') not in ('user','assistant') or not isinstance(t.get('content'),str) or not 0<len(t['content'])<=4000 for t in history) or sum(len(t['content']) for t in history)+len(payload['prompt'])>20000):raise ValueError('Invalid dialogue')
                messages.extend(history)
                messages.append({'role':'user','content':payload['prompt']})
            return '/v1/chat/completions',{'model':route.upstream_model,'messages':messages,
                'stream':False,route.chat_token_field:route.max_output_tokens},None,None
        if payload.get('conversation'):raise ValueError('Conversation transport not verified')
        return '/v1/responses',{'model':route.upstream_model,'input':payload['prompt'],'stream':False,
                  'max_output_tokens':route.max_output_tokens},None,None

    def _stream_image_result(self,body,count):
        from .image_probe import verify_image
        rows=body.get('data')
        if self.media.store.engine.dialect.name!='sqlite' or not isinstance(rows,list) or len(rows)!=count:return ProviderOutcome('unknown')
        outputs=[];temporary=None
        try:
            for i,row in enumerate(rows):
                value=row.get('b64_json') if isinstance(row,dict) else None
                if not isinstance(value,str) or not value or len(value)%4 or len(value)>((self.image_result_max_bytes+2)//3)*4:
                    raise MediaError('Image transport bound')
                temporary=tempfile.TemporaryDirectory(prefix='apix-max-image-result-')
                path=Path(temporary.name)/'image'
                ensure_media_space(path.parent,min(self.image_result_max_bytes,len(value)//4*3))
                digest=hashlib.sha256();size=0
                with path.open('xb') as f:
                    for offset in range(0,len(value),65536):
                        part=value[offset:offset+65536]
                        if '=' in part and offset+len(part)<len(value):raise MediaError('Invalid base64')
                        chunk=base64.b64decode(part,validate=True)
                        size+=len(chunk)
                        if size>self.image_result_max_bytes:raise MediaError('Image transport bound')
                        f.write(chunk);digest.update(chunk)
                with path.open('rb') as f:fmt=image_type(f.read(12))
                if not fmt or not size or not verify_image(path,fmt[0]):raise MediaError('Image bytes not confirmed')
                outputs.append(StreamedOutput(path,f'result-{i+1}.{fmt[1]}',fmt[0],size,digest.hexdigest(),None,temporary))
                temporary=None
            return ProviderOutcome('done',media=tuple(outputs))
        except (MediaError,ValueError,binascii.Error,OSError):
            if temporary is not None:temporary.cleanup()
            for output in outputs:output.close()
            return ProviderOutcome('unknown')

    def _image_result(self,body,count):
        if self.stream_image_results:return self._stream_image_result(body,count)
        rows=body.get('data')
        if not isinstance(rows,list) or len(rows)!=count:return ProviderOutcome('unknown')
        outputs=[]
        for i,row in enumerate(rows):
            value=row.get('b64_json') if isinstance(row,dict) else None
            if not isinstance(value,str) or len(value)>((self.media.max_bytes+2)//3)*4:return ProviderOutcome('unknown')
            try:data=base64.b64decode(value,validate=True)
            except (ValueError,binascii.Error):return ProviderOutcome('unknown')
            fmt=image_type(data)
            if not fmt or not 0<len(data)<=self.media.max_bytes:return ProviderOutcome('unknown')
            # Keep bytes exactly as returned, including JPEG/WebP/GIF/BMP.
            outputs.append(Output(data,f'result-{i+1}.{fmt[1]}',fmt[0]))
        return ProviderOutcome('done',media=tuple(outputs))

    def _text_result(self,body,endpoint):
        try:
            if endpoint=='chat':
                choice=body['choices'][0];message=choice['message']
                if choice.get('finish_reason') in ('content_filter','tool_calls') or message.get('refusal'):return ProviderOutcome('unknown')
                text=message['content']
            else:
                if body.get('status') not in (None,'completed'):return ProviderOutcome('unknown')
                parts=[c['text'] for item in body['output'] if item.get('type')=='message' for c in item.get('content',[]) if c.get('type')=='output_text']
                text='\n'.join(parts)
            if isinstance(text,str) and 0<len(text)<=100000:return ProviderOutcome('done',result={'text':text})
        except (KeyError,IndexError,TypeError,AttributeError):pass
        return ProviderOutcome('unknown')

    def submit(self,*,request_key,actor_id,kind,payload):
        if not self.enabled:return ProviderOutcome('unknown')
        if not uuid_string(request_key):return ProviderOutcome('unknown')
        route=self.routes.get(payload.get('model'))
        if route is None:return ProviderOutcome('rejected')  # no POST was attempted
        try:path,body,form,files=self._prepare(route,kind,payload,actor_id)
        except (ValueError,KeyError,TypeError,AttributeError,MediaError,httpx.HTTPError):return ProviderOutcome('rejected')
        try:
            status,result=self._json('POST',path,operation=request_key,body=body,form=form,files=files)
            if not 200<=status<300:return self._after_rejection(request_key,expected_model=route.upstream_model)
            if route.endpoint=='video':
                task=uuid_string(result.get('request_id'))
                return ProviderOutcome('accepted',task_id=task) if status==202 and task and result.get('client_request_id') in (None,request_key) else ProviderOutcome('unknown')
            if not status==200:return ProviderOutcome('unknown')
            if route.endpoint=='image':return self._image_result(result,payload['count'])
            return self._text_result(result,route.endpoint)
        except (httpx.HTTPError,ValueError,TypeError,KeyError):return ProviderOutcome('unknown')

    def _video_bytes(self,task_id):
        if self.video_result_max_bytes>MAX_MEDIA_BYTES:
            if self.media.store.engine.dialect.name!='sqlite':return ProviderOutcome('unknown')
            temporary=tempfile.TemporaryDirectory(prefix='apix-max-video-result-')
            try:
                path=Path(temporary.name)/'video'
                with self.client.stream('GET',ORIGIN+'/v1/videos/'+task_id+'/content',
                  headers={'Authorization':'Bearer '+self._key,'Accept-Encoding':'identity'},
                  follow_redirects=False,timeout=httpx.Timeout(30.0,connect=5.0)) as r:
                    size,digest=spill_http_response(r,path,self.video_result_max_bytes,seconds=180)
                with path.open('rb') as f:header=f.read(12)
                if len(header)<12:raise MediaError('Invalid video')
                if header[4:8]==b'ftyp':fmt=('video/quicktime','mov') if header[8:12]==b'qt  ' else ('video/mp4','mp4')
                elif header[:4]==b'\x1a\x45\xdf\xa3':fmt=('video/webm','webm')
                else:raise MediaError('Invalid video')
                return ProviderOutcome('done',media=(StreamedOutput(path,'result.'+fmt[1],fmt[0],size,digest,None,temporary),))
            except (MediaError,httpx.HTTPError,OSError):
                temporary.cleanup()
                return ProviderOutcome('unknown')
        with self.client.stream('GET',ORIGIN+'/v1/videos/'+task_id+'/content',headers={'Authorization':'Bearer '+self._key},
                                follow_redirects=False,timeout=httpx.Timeout(30.0,connect=5.0)) as r:
            if r.status_code!=200:return ProviderOutcome('unknown')
            data=bytearray()
            for chunk in r.iter_bytes():
                if len(data)+len(chunk)>self.media.max_bytes:return ProviderOutcome('unknown')
                data.extend(chunk)
            if len(data)<12:return ProviderOutcome('unknown')
            if data[4:8]==b'ftyp':fmt=('video/quicktime','mov') if data[8:12]==b'qt  ' else ('video/mp4','mp4')
            elif data[:4]==b'\x1a\x45\xdf\xa3':fmt=('video/webm','webm')
            else:return ProviderOutcome('unknown')
            return ProviderOutcome('done',media=(Output(bytes(data),'result.'+fmt[1],fmt[0]),))

    def poll(self,*,task_id,request_key,actor_id,payload=None):
        if not self.enabled or not uuid_string(task_id) or not uuid_string(request_key):return ProviderOutcome('unknown')
        try:
            status,body=self._json('GET','/v1/videos/'+task_id)
            if status!=200 or body.get('request_id')!=task_id or body.get('client_request_id') not in (None,request_key):return ProviderOutcome('unknown')
            state=body.get('status')
            if state=='done':
                route=self.routes.get((payload or {}).get('model'))
                actual=None
                if (payload or {}).get('billable_duration_us') is not None or route is not None and route.require_billed_duration:
                    if route is None or payload.get('provider_route_version')!=route.version or not route.require_billed_duration:
                        return ProviderOutcome('unknown',result={'reason':'billing_mismatch'})
                    try:
                        expected=payload.get('billable_duration_us')
                        reported=body.get('usage',{}).get('billed_seconds')
                        if payload.get('settlement_policy') is not None:
                            actual=parse_usage(reported)
                            if actual_cost(route.upstream_model,payload,actual) is None:return ProviderOutcome('unknown',result={'reason':'billing_mismatch'})
                        else:
                            billed=Decimal(str(reported))*1_000_000
                            if type(expected) is not int or expected<=0 or not billed.is_finite() or billed!=expected:return ProviderOutcome('unknown',result={'reason':'billing_mismatch'})
                    except (InvalidOperation,TypeError,AttributeError):return ProviderOutcome('unknown',result={'reason':'billing_mismatch'})
                result=self._video_bytes(task_id)
                return replace(result,billed_duration_us=actual) if result.state=='done' and actual is not None else result
            if state in ('failed','expired','cancelled'):return self._after_rejection(request_key,task_id=task_id)
            if state in ('pending','processing','running','submitted'):return ProviderOutcome('accepted',task_id=task_id)
        except (httpx.HTTPError,ValueError,TypeError):pass
        return ProviderOutcome('unknown')

    def _recover_nb21_image(self,body,route,payload,operation,actor_id):
        """Recover only the documented persisted single NB2.1 raster.

        The authenticated partner lookup binds the result to the original
        client operation. The media UUID is distinct from the generation UUID.
        Never fetch the signed public share URL or a third-party provider URL.
        """
        from .image_probe import verify_image
        if (route.version!='sdk-d27b658-image-edit-v2:nano-banana-2.1' or route.upstream_model!='nano-banana-2.1'
            or route.kind!='image' or route.endpoint!='image' or route.image_max_outputs!=1 or payload.get('model')!='nano-banana-2.1'
            or type(actor_id) is not int or actor_id<=0 or type(payload.get('count')) is not int or payload['count']!=1
            or not uuid_string(body.get('id')) or body.get('client_request_id')!=operation or body.get('idempotency_key')!=operation
            or body.get('status')!='completed' or body.get('billing_status') not in (None,'charged') or body.get('public_error_code') is not None):
            return ProviderOutcome('unknown')
        refs=payload.get('reference_ids') or []
        mode=payload.get('mode');quality=payload.get('quality');resolution=body.get('resolution')
        if (mode not in ('text','image') or bool(refs)!=(mode=='image') or
            body.get('mode')!=('images/edits' if refs else 'images/generations') or type(body.get('duration_seconds')) is not int or body['duration_seconds']!=1
            or not isinstance(quality,str) or quality.lower() not in route.image_resolutions or not isinstance(resolution,str) or resolution.lower()!=quality.lower()
            or body.get('aspect_ratio') not in (None,payload.get('aspect_ratio'))):
            return ProviderOutcome('unknown')
        try:
            actual=body.get('actual_charge_rub')
            if isinstance(actual,bool) or actual is None:return ProviderOutcome('unknown')
            charge=Decimal(str(actual))
            if not charge.is_finite() or charge<=0:return ProviderOutcome('unknown')
        except (InvalidOperation,TypeError,ValueError):return ProviderOutcome('unknown')
        result_urls=body.get('result_urls');result_url=body.get('result_url')
        authenticated=body.get('authenticated_result_url')
        if not isinstance(result_url,str) or not result_url or result_urls!=[result_url] or not isinstance(authenticated,str):
            return ProviderOutcome('unknown')
        match=re.fullmatch(re.escape(ORIGIN)+r'/api/v1/media/([0-9a-f-]{36})/content',authenticated)
        if not match or not uuid_string(match.group(1)):return ProviderOutcome('unknown')
        if self.stream_image_results and self.media.store.engine.dialect.name!='sqlite':return ProviderOutcome('unknown')
        temporary=None
        try:
            temporary=tempfile.TemporaryDirectory(prefix='apix-max-owned-image-recovery-')
            path=Path(temporary.name)/'original'
            # Fetch the exact authenticated media asset with bounded bytes.
            # The stored raster response has a Content-Length; require it
            # to distinguish an incomplete transport from a successful result.
            with self.client.stream('GET',ORIGIN+'/api/v1/media/'+match.group(1)+'/content',
                  headers={'Authorization':'Bearer '+self._key,'Accept-Encoding':'identity'},follow_redirects=False,
                  timeout=httpx.Timeout(30.0,connect=5.0)) as response:
                if response.headers.get('Content-Length') is None:raise MediaError('Missing stored image length')
                mime=response.headers.get('Content-Type','').split(';',1)[0].strip().lower()
                size,digest=spill_http_response(response,path,self.image_result_max_bytes,seconds=180)
            with path.open('rb') as f:fmt=image_type(f.read(12))
            if not fmt or mime not in (fmt[0],'application/octet-stream') or not verify_image(path,fmt[0]):
                raise MediaError('Stored image bytes not confirmed')
            if self.stream_image_results:
                output=StreamedOutput(path,'result.'+fmt[1],fmt[0],size,digest,None,temporary)
                temporary=None
            else:
                data=path.read_bytes()
                if len(data)!=size or hashlib.sha256(data).hexdigest()!=digest:raise MediaError('Stored image changed')
                output=Output(data,'result.'+fmt[1],fmt[0])
            return ProviderOutcome('done',media=(output,))
        except (MediaError,httpx.HTTPError,OSError,ValueError,TypeError):
            return ProviderOutcome('unknown')
        finally:
            if temporary is not None:temporary.cleanup()

    def recover(self,*,request_key,actor_id,kind,payload):
        if not self.enabled:return ProviderOutcome('unknown')
        body=self._lookup(request_key);route=self.routes.get(payload.get('model'))
        if not body or route is None or payload.get('provider_route_version')!=route.version or body.get('model_slug')!=route.upstream_model:return ProviderOutcome('unknown')
        if self._nonchargeable(body):return ProviderOutcome('rejected')
        # Only NB2.1 persists a documented authenticated single-image asset.
        if kind=='image' and route.upstream_model=='nano-banana-2.1':return self._recover_nb21_image(body,route,payload,request_key,actor_id)
        if kind=='video' and route.endpoint=='video' and body.get('status') in ('submitted','processing','running','pending','done'):
            task=uuid_string(body.get('id'))
            if task:return ProviderOutcome('accepted',task_id=task)
        return ProviderOutcome('unknown')
