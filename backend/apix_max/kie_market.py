"""Offline KIE Market image transport: one POST, authenticated status, private bytes.

No client-request-ID lookup or definitive nonchargeable receipt is documented
for this route. Never retry a submission or release a held debit on upstream
failure, absent ID, ambiguous receipt or unexpected reported usage.
"""
from dataclasses import dataclass
from decimal import Decimal
import json
import re
from uuid import UUID
import httpx
from .generation import ProviderOutcome
from .media import MediaStore,Output,MediaError
from .media_probe import duration_us
from .reference_policy import ReferencePolicy
from .kie_upload import PrivateMarketUpload,UploadConflict
from .neironych import image_type
from .payment_runtime import checkout_url,reviewed_host

ORIGIN='https://api.kie.ai'
MAX_JSON=1024*1024
SEEDREAM_KEY='seedream/4.5-text-to-image'
SEEDREAM_VERSION='kie-market-seedream45-text-v1'
EDIT_KEY='seedream/4.5-edit'
EDIT_VERSION='kie-market-seedream45-edit-v1'
GROK_TEXT_KEY='grok-imagine/text-to-image'
GROK_TEXT_VERSION='kie-market-grok-text-bundle-v1'
GROK_TEXT_RATIOS=('1:1','2:3','3:2','16:9','9:16')
GROK_VIDEO_KEY='grok-imagine/text-to-video'
GROK_VIDEO_VERSION='kie-market-grok-video-text-v1'
GROK_ANIMATE_KEY='grok-imagine/image-to-video'
GROK_ANIMATE_VERSION='kie-market-grok-video-image-v1'
GROK_VIDEO_RATIOS=('2:3','3:2','1:1','16:9','9:16')
GROK_VIDEO_DURATIONS=(6,10,15,20,30)
KLING_TURBO_TEXT_KEY='kling/v3-turbo-text-to-video'
KLING_TURBO_TEXT_VERSION='kie-market-kling-v3-turbo-text-v1'
KLING_TURBO_IMAGE_KEY='kling/v3-turbo-image-to-video'
KLING_TURBO_IMAGE_VERSION='kie-market-kling-v3-turbo-image-v1'
KLING_TURBO_DURATIONS=(3,5,8,10,15)
KLING_TURBO_RATIOS=('16:9','9:16','1:1')
WAN27_TEXT_KEY='wan/2-7-text-to-video'
WAN27_TEXT_VERSION='kie-market-wan27-text-v1'
WAN27_IMAGE_KEY='wan/2-7-image-to-video'
WAN27_IMAGE_VERSION='kie-market-wan27-image-v1'
WAN27_DURATIONS=(2,3,5,8,10,12,15)
WAN27_RATIOS=('16:9','9:16','1:1','4:3','3:4')
KLING30_KEY='kling-3.0/video'
KLING30_VERSION='kie-market-kling30-single-shot-v1'
KLING30_DURATIONS=tuple(range(3,16))
HAPPYHORSE_TEXT_KEY='happyhorse/text-to-video'
HAPPYHORSE_IMAGE_KEY='happyhorse/image-to-video'
HAPPYHORSE_TEXT_VERSION='kie-market-happyhorse-text-v1'
HAPPYHORSE_IMAGE_VERSION='kie-market-happyhorse-image-v1'
HAPPYHORSE_DURATIONS=(3,5,8,10,12,15)
WAN27_PHOTO_KEY='wan/2-7-image'
WAN27_PHOTO_PRO_KEY='wan/2-7-image-pro'
WAN27_PHOTO_VERSION='kie-market-wan27-photo-v2'
WAN27_PHOTO_PRO_VERSION='kie-market-wan27-photo-pro-v2'
WAN27_PHOTO_RATIOS=('1:1','16:9','4:3','21:9','3:4','9:16','8:1','1:8')
WAN27_PHOTO_COUNTS=(1,2,4)
SEEDREAM_RATIOS=('1:1','4:3','3:4','16:9','9:16','2:3','3:2','21:9')


@dataclass(frozen=True)
class MarketImageRoute:
    upstream_model:str
    version:str
    ratios:tuple[str,...]
    quality_map:tuple[tuple[str,str],...]
    max_prompt:int
    public_credits:Decimal
    kind:str='image'
    references:int=0
    output_count:int=1
    variable_counts:tuple[int,...]=()
    dual_mode:bool=False
    edit_quality:tuple[str,...]=()
    reference_max_bytes:int|None=None
    reference_mimes:tuple[str,...]=()
    reference_min_dimension:int|None=None
    reference_max_aspect_milli:int|None=None


@dataclass(frozen=True)
class MarketVideoRoute:
    upstream_model:str
    version:str
    ratios:tuple[str,...]
    durations:tuple[int,...]
    credits_per_second:tuple[tuple[str,Decimal],...]
    max_prompt:int
    kind:str='video'
    references:int=0
    output_count:int=1
    reference_policy:ReferencePolicy|None=None
    aspect_ratio_min_refs:int=0
    fixed_mode:str|None='normal'
    reference_max_bytes:int|None=None
    reference_mimes:tuple[str,...]=()
    reference_min_dimension:int|None=None
    reference_max_aspect_milli:int|None=None
    reference_max_file_bytes:int|None=None
    dual_mode:bool=False
    silent_credits_per_second:tuple[tuple[str,Decimal],...]=()


def market_routes():
    return {SEEDREAM_KEY:MarketImageRoute(SEEDREAM_KEY,SEEDREAM_VERSION,SEEDREAM_RATIOS,
        (('2K','basic'),('4K','high')),3000,Decimal('6.5')),
        EDIT_KEY:MarketImageRoute(EDIT_KEY,EDIT_VERSION,SEEDREAM_RATIOS,(('2K','basic'),('4K','high')),3000,Decimal('6.5'),references=3),
        GROK_TEXT_KEY:MarketImageRoute(GROK_TEXT_KEY,GROK_TEXT_VERSION,GROK_TEXT_RATIOS,(),2000,Decimal('4'),output_count=2),
        WAN27_PHOTO_KEY:MarketImageRoute(WAN27_PHOTO_KEY,WAN27_PHOTO_VERSION,WAN27_PHOTO_RATIOS,(('1K','1K'),('2K','2K')),5000,Decimal('4.8'),variable_counts=WAN27_PHOTO_COUNTS,dual_mode=True,references=9,edit_quality=('1K','2K'),reference_max_bytes=10*1024*1024,reference_mimes=('image/jpeg','image/png','image/webp'),reference_min_dimension=240),
        WAN27_PHOTO_PRO_KEY:MarketImageRoute(WAN27_PHOTO_PRO_KEY,WAN27_PHOTO_PRO_VERSION,WAN27_PHOTO_RATIOS,(('1K','1K'),('2K','2K'),('4K','4K')),5000,Decimal('12'),variable_counts=WAN27_PHOTO_COUNTS,dual_mode=True,references=9,edit_quality=('1K','2K'),reference_max_bytes=10*1024*1024,reference_mimes=('image/jpeg','image/png','image/webp'),reference_min_dimension=240),
        GROK_VIDEO_KEY:MarketVideoRoute(GROK_VIDEO_KEY,GROK_VIDEO_VERSION,GROK_VIDEO_RATIOS,GROK_VIDEO_DURATIONS,(('480p',Decimal('2.4')),('720p',Decimal('4.5'))),5000),
        GROK_ANIMATE_KEY:MarketVideoRoute(GROK_ANIMATE_KEY,GROK_ANIMATE_VERSION,GROK_VIDEO_RATIOS,GROK_VIDEO_DURATIONS,(('480p',Decimal('2.4')),('720p',Decimal('4.5'))),5000,references=7,reference_policy=ReferencePolicy(limits={'image':7},total=7,max_bytes=48*1024*1024,max_file_bytes=10*1024*1024,marker_style='grok_one_based'),aspect_ratio_min_refs=2),
        KLING_TURBO_TEXT_KEY:MarketVideoRoute(KLING_TURBO_TEXT_KEY,KLING_TURBO_TEXT_VERSION,KLING_TURBO_RATIOS,KLING_TURBO_DURATIONS,(('720p',Decimal('20.2')),('1080p',Decimal('25.2'))),2500,fixed_mode=None),
        KLING_TURBO_IMAGE_KEY:MarketVideoRoute(KLING_TURBO_IMAGE_KEY,KLING_TURBO_IMAGE_VERSION,(),KLING_TURBO_DURATIONS,(('720p',Decimal('20.2')),('1080p',Decimal('25.2'))),2500,references=1,fixed_mode=None,reference_max_bytes=10*1024*1024,reference_mimes=('image/jpeg','image/png')),
        WAN27_TEXT_KEY:MarketVideoRoute(WAN27_TEXT_KEY,WAN27_TEXT_VERSION,WAN27_RATIOS,WAN27_DURATIONS,(('720p',Decimal('16')),('1080p',Decimal('24'))),5000,fixed_mode=None),
        KLING30_KEY:MarketVideoRoute(KLING30_KEY,KLING30_VERSION,KLING_TURBO_RATIOS,KLING30_DURATIONS,(('std',Decimal('22.7')),('pro',Decimal('30.2')),('4K',Decimal('75.5'))),2500,references=2,fixed_mode=None,reference_max_bytes=20*1024*1024,reference_mimes=('image/jpeg','image/png'),reference_max_file_bytes=10*1024*1024,dual_mode=True,silent_credits_per_second=(('std',Decimal('15.1')),('pro',Decimal('20.2')),('4K',Decimal('75.5')))),
        HAPPYHORSE_TEXT_KEY:MarketVideoRoute(HAPPYHORSE_TEXT_KEY,HAPPYHORSE_TEXT_VERSION,WAN27_RATIOS,HAPPYHORSE_DURATIONS,(('720p',Decimal('28')),('1080p',Decimal('48'))),5000,fixed_mode=None),
        HAPPYHORSE_IMAGE_KEY:MarketVideoRoute(HAPPYHORSE_IMAGE_KEY,HAPPYHORSE_IMAGE_VERSION,(),HAPPYHORSE_DURATIONS,(('720p',Decimal('28')),('1080p',Decimal('48'))),5000,references=1,fixed_mode=None,reference_max_bytes=10*1024*1024,reference_mimes=('image/jpeg','image/png','image/webp'),reference_min_dimension=300,reference_max_aspect_milli=2500),
        WAN27_IMAGE_KEY:MarketVideoRoute(WAN27_IMAGE_KEY,WAN27_IMAGE_VERSION,(),WAN27_DURATIONS,(('720p',Decimal('16')),('1080p',Decimal('24'))),5000,references=1,fixed_mode=None,reference_max_bytes=20*1024*1024,reference_mimes=('image/jpeg','image/png','image/webp'))}


def strict_json(data):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError('Duplicate provider field')
            result[k]=v
        return result
    def constant(_):raise ValueError('Invalid provider number')
    result=json.loads(data,object_pairs_hook=pairs,parse_float=Decimal,parse_constant=constant)
    if not isinstance(result,dict):raise ValueError('Provider object required')
    return result


def task_id(value):
    return value if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,256}',value) else None


class MarketAdapter:
    def __init__(self,api:httpx.Client,raw:httpx.Client,api_key:str,routes,media:MediaStore,*,result_hosts,enabled=False,upload_reviewed=False):
        if api is raw:raise ValueError('Distinct credential-free media client required')
        if not isinstance(api_key,str) or not api_key or any(ord(c)<33 or ord(c)>126 for c in api_key):raise ValueError('Separate provider credential required')
        known=market_routes()
        if any(known.get(k)!=v for k,v in routes.items()):raise ValueError('Unreviewed Market route')
        self.routes=dict(routes);self.api=api;self.raw=raw;self.media=media;self._key=api_key;self.enabled=enabled
        self.upload=PrivateMarketUpload(media,api,api_key,strict_json) if upload_reviewed else None
        self.hosts=frozenset(result_hosts)
        if len(self.hosts)>20 or any(not reviewed_host(h) or h in ('api.kie.ai','kieai.redpandaai.co','tempfile.redpandaai.co') for h in self.hosts):raise ValueError('Exact reviewed CDN hosts required')

    def _api(self,method,path,*,body=None,params=None):
        # Build explicit requests instead of inheriting default cookies/headers.
        req=httpx.Request(method,ORIGIN+path,json=body,params=params,
            headers={'Authorization':'Bearer '+self._key,'Accept':'application/json'})
        r=self.api.send(req,auth=None,stream=True,follow_redirects=False)
        try:
            if r.status_code!=200:return None
            raw=bytearray()
            for chunk in r.iter_bytes():
                if len(raw)+len(chunk)>MAX_JSON:raise ValueError('Oversized provider JSON')
                raw.extend(chunk)
            obj=strict_json(raw)
            if type(obj.get('code')) is not int or obj['code']!=200 or not isinstance(obj.get('data'),dict):return None
            return obj['data']
        finally:r.close()

    def _route(self,payload,kind=None):
        if not isinstance(payload,dict):raise ValueError('Unsupported Market kind')
        route=self.routes.get(payload.get('model'))
        if route is None or kind is not None and kind!=route.kind or payload.get('provider_route_version')!=route.version:raise ValueError('Unsupported Market version')
        return route

    def _prepare(self,payload,route):
        if isinstance(route,MarketVideoRoute):
            allowed={'model','provider_route_version','prompt','mode','count','aspect_ratio','quality','reference_ids','duration','resolution','generate_audio','conversation','billable_duration_us'}
            prompt=payload.get('prompt');seconds=payload.get('duration');billed=payload.get('billable_duration_us')
            refs=payload.get('reference_ids');ratio=payload.get('aspect_ratio');mode=payload.get('mode');audio=payload.get('generate_audio')
            modes=('text','image') if route.dual_mode else ('image',) if route.references else ('text',)
            ratio_choices=route.ratios if not route.aspect_ratio_min_refs or isinstance(refs,list) and len(refs)>=route.aspect_ratio_min_refs else ()
            if route.dual_mode and mode=='image':ratio_choices=()
            if (set(payload)-allowed or mode not in modes or type(payload.get('count')) is not int or payload['count']!=1
                or not isinstance(refs,list) or (not 1<=len(refs)<=route.references if mode=='image' else refs!=[]) or any(payload.get(k) is not None for k in ('quality','conversation'))
                or (audio is not None and (not route.silent_credits_per_second or type(audio) is not bool))
                or type(seconds) is not int or seconds not in route.durations or type(billed) is not int or billed!=seconds*1_000_000
                or not isinstance(prompt,str) or not prompt.strip() or len(prompt)>route.max_prompt
                or (ratio not in ratio_choices if ratio_choices else ratio is not None) or payload.get('resolution') not in dict(route.credits_per_second)):
                raise ValueError('Unverified Market video parameters')
            if route.reference_policy is not None:
                route.reference_policy.check(mode=payload['mode'],prompt=prompt,duration=seconds,refs=[('image',1,None) for _ in refs])
                prompt=route.reference_policy.provider_prompt(prompt)
            elif '@' in prompt:raise ValueError('Unverified Market video reference')
            if route.upstream_model==KLING30_KEY:
                body={'prompt':prompt,'duration':str(seconds),'mode':payload['resolution'],'sound':audio is not False,'multi_shots':False}
                if ratio is not None:body['aspect_ratio']=ratio
                return {'model':route.upstream_model,'input':body}
            if route.upstream_model in (HAPPYHORSE_TEXT_KEY,HAPPYHORSE_IMAGE_KEY):
                body={'prompt':prompt,'duration':seconds,'resolution':payload['resolution'],'seed':0}
                if ratio is not None:body['aspect_ratio']=ratio
                return {'model':route.upstream_model,'input':body}
            if route.upstream_model in (WAN27_TEXT_KEY,WAN27_IMAGE_KEY):
                body={'prompt':prompt,'duration':seconds,'resolution':payload['resolution'],'prompt_extend':False,'watermark':False}
                if ratio is not None:body['ratio']=ratio
                return {'model':route.upstream_model,'input':body}
            body={'prompt':prompt,'duration':str(seconds),'resolution':payload['resolution']}
            if route.fixed_mode is not None:body['mode']=route.fixed_mode
            if ratio is not None:body['aspect_ratio']=ratio
            return {'model':route.upstream_model,'input':body}
        prompt=payload.get('prompt');quality=dict(route.quality_map).get(payload.get('quality'))
        allowed={'model','provider_route_version','prompt','mode','count','aspect_ratio','quality','reference_ids','duration','resolution','generate_audio','conversation'}
        refs=payload.get('reference_ids');mode=payload.get('mode')
        modes=('text','image') if route.dual_mode else ('image',) if route.references else ('text',)
        if set(payload)-allowed or mode not in modes or type(payload.get('count')) is not int or payload['count'] not in (route.variable_counts or (route.output_count,)) or not isinstance(refs,list) or (not 1<=len(refs)<=route.references if mode=='image' else refs!=[]) or any(payload.get(k) is not None for k in ('duration','resolution','generate_audio','conversation')):
            raise ValueError('Unverified Market options')
        ratios=() if route.dual_mode and mode=='image' else route.ratios
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>route.max_prompt or (quality is None if route.quality_map else payload.get('quality') is not None) or (payload.get('aspect_ratio') not in ratios if ratios else payload.get('aspect_ratio') is not None):
            raise ValueError('Unverified Market image parameters')
        if route.variable_counts:
            if '@' in prompt or mode=='image' and quality not in route.edit_quality:raise ValueError('Unverified Market image reference or quality')
            body={'prompt':prompt,'resolution':quality,'n':payload['count'],'enable_sequential':False,'thinking_mode':False,'watermark':False,'seed':0}
            if ratios:body['aspect_ratio']=payload['aspect_ratio']
            return {'model':route.upstream_model,'input':body}
        body={'prompt':prompt,'aspect_ratio':payload['aspect_ratio']}
        if route.quality_map:body['quality']=quality
        return {'model':route.upstream_model,'input':body}

    def submit(self,*,request_key,actor_id,kind,payload):
        if not self.enabled or not self.hosts:return ProviderOutcome('unknown')
        try:
            if str(UUID(request_key))!=request_key:raise ValueError('Invalid local operation')
            route=self._route(payload,kind);body=self._prepare(payload,route)
        except (ValueError,TypeError,AttributeError):return ProviderOutcome('rejected')
        if payload['reference_ids']:
            if self.upload is None:return ProviderOutcome('unknown')
            try:
                urls=self.upload.prepare(actor_id,request_key,payload,kind=route.kind,policy=route.reference_policy if isinstance(route,MarketVideoRoute) else None,
                    max_bytes=route.reference_max_bytes if isinstance(route,MarketVideoRoute) else None,
                    allowed_mimes=route.reference_mimes, max_file_bytes=(route.reference_max_file_bytes if isinstance(route,MarketVideoRoute) and route.reference_max_file_bytes else route.reference_max_bytes if route.reference_min_dimension else None),
                    min_dimension=route.reference_min_dimension,max_aspect_milli=route.reference_max_aspect_milli)
                if route.upstream_model==WAN27_IMAGE_KEY:
                    if len(urls)!=1:raise ValueError('One first frame required')
                    body['input']['first_frame_url']=urls[0]
                else:body['input']['input_urls' if isinstance(route,MarketImageRoute) and route.dual_mode else 'image_urls']=urls
            except UploadConflict:return ProviderOutcome('unknown')
            except (MediaError,httpx.HTTPError,ValueError,TypeError,AttributeError,RecursionError):
                # KIE documents free uploads; paid createTask has not been called.
                return ProviderOutcome('rejected')
        try:
            data=self._api('POST','/api/v1/jobs/createTask',body=body)
            task=task_id(data.get('taskId')) if data is not None else None
            return ProviderOutcome('accepted',task_id=task) if task else ProviderOutcome('unknown')
        except (httpx.HTTPError,ValueError,TypeError):return ProviderOutcome('unknown')

    def _download(self,url,*,video_seconds=None):
        if not checkout_url(url,self.hosts):raise ValueError('Unreviewed result URL')
        # Never pass the provider bearer or cookies to result storage.
        req=httpx.Request('GET',url,headers={'Accept':'video/mp4' if video_seconds is not None else 'image/*','Accept-Encoding':'identity'})
        r=self.raw.send(req,auth=None,stream=True,follow_redirects=False)
        try:
            if r.status_code!=200:raise ValueError('Result unavailable')
            length=r.headers.get('content-length')
            if length is not None and (not length.isdecimal() or not 0<int(length)<=self.media.max_bytes):raise ValueError('Result exceeds bound')
            data=bytearray()
            for chunk in r.iter_bytes():
                if len(data)+len(chunk)>self.media.max_bytes:raise ValueError('Result exceeds bound')
                data.extend(chunk)
            if length is not None and int(length)!=len(data):raise ValueError('Incomplete result')
            if video_seconds is not None:
                if len(data)<12 or data[4:8]!=b'ftyp' or data[8:12]==b'qt  ':raise ValueError('Unrecognized MP4 result')
                measured=duration_us(bytes(data),'video')
                # Exact receipt proves billed seconds; metadata catches truncated or wrong clips.
                if measured is None or abs(measured-video_seconds*1_000_000)>100_000:raise ValueError('Video duration differs from receipt')
                output=Output(bytes(data),'result.mp4','video/mp4');self.media.validate(output);return output
            fmt=image_type(data)
            if fmt is None:raise ValueError('Unrecognized image bytes')
            output=Output(bytes(data),'result.'+fmt[1],fmt[0]);self.media.validate(output)
            return output
        finally:r.close()

    def poll(self,*,task_id: str,request_key,actor_id,payload=None):
        if not self.enabled or not self.hosts:return ProviderOutcome('unknown')
        try:
            route=self._route(payload);expected=self._prepare(payload,route)
            if not isinstance(task_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}',task_id):return ProviderOutcome('unknown')
            data=self._api('GET','/api/v1/jobs/recordInfo',params={'taskId':task_id})
            if data is None or data.get('taskId')!=task_id or data.get('model')!=route.upstream_model:return ProviderOutcome('unknown')
            # The documented record contains the original model and nested
            # input JSON. Cross-check it before trusting media or a final state.
            param=data.get('param')
            if not isinstance(param,str) or len(param)>MAX_JSON:return ProviderOutcome('unknown')
            original=strict_json(param);original_input=original.get('input')
            if isinstance(original_input,str):original_input=strict_json(original_input)
            if original.get('model')!=expected['model'] or not isinstance(original_input,dict) or any(original_input.get(k)!=v for k,v in expected['input'].items()):
                return ProviderOutcome('unknown')
            if isinstance(route,MarketVideoRoute):
                allowed=set(expected['input'])|({'aspect_ratio','nsfw_checker'} if route.fixed_mode is not None else set())|(({'first_frame_url'} if route.upstream_model==WAN27_IMAGE_KEY else {'image_urls'}) if payload['reference_ids'] else set())
                if route.upstream_model in (WAN27_TEXT_KEY,WAN27_IMAGE_KEY):
                    allowed.add('nsfw_checker')
                    if (type(original_input.get('duration')) is not int or original_input.get('prompt_extend') is not False or original_input.get('watermark') is not False
                        or original_input.get('nsfw_checker',True) is not True):return ProviderOutcome('unknown')
                if route.upstream_model==KLING30_KEY:
                    allowed.update(('multi_prompt','kling_elements'))
                    if (type(original_input.get('sound')) is not bool or original_input.get('multi_shots') is not False or any(original_input.get(k,[])!=[] for k in ('multi_prompt','kling_elements'))):return ProviderOutcome('unknown')
                if route.upstream_model in (HAPPYHORSE_TEXT_KEY,HAPPYHORSE_IMAGE_KEY) and (type(original_input.get('duration')) is not int or type(original_input.get('seed')) is not int):return ProviderOutcome('unknown')
                if set(original_input)-allowed:return ProviderOutcome('unknown')
            if isinstance(route,MarketImageRoute) and route.variable_counts:
                if (set(original_input)-(set(expected['input'])|{'nsfw_checker'}|({'input_urls'} if payload['reference_ids'] else set())) or original_input.get('nsfw_checker',True) is not True
                    or type(original_input.get('n')) is not int or type(original_input.get('seed')) is not int or any(original_input.get(k) is not False for k in ('enable_sequential','thinking_mode','watermark'))):return ProviderOutcome('unknown')
            if route.upstream_model==GROK_TEXT_KEY and (original_input.get('enable_pro',False) is not False or set(original_input)-{'prompt','aspect_ratio','enable_pro','nsfw_checker'}):return ProviderOutcome('unknown')
            if isinstance(route,MarketVideoRoute) and 'aspect_ratio' not in expected['input'] and original_input.get('aspect_ratio') is not None:return ProviderOutcome('unknown')
            if payload['reference_ids']:
                echoed=[original_input.get('first_frame_url')] if route.upstream_model==WAN27_IMAGE_KEY else original_input.get('input_urls' if isinstance(route,MarketImageRoute) and route.dual_mode else 'image_urls')
                if self.upload is None or not self.upload.matches(actor_id,request_key,payload,echoed,kind=route.kind):
                    return ProviderOutcome('unknown')
            state=data.get('state')
            if state in ('waiting','queuing','generating'):return ProviderOutcome('accepted',task_id=task_id)
            if state=='fail':return ProviderOutcome('unknown',result={'reason':'terminal_unverified'})
            if state!='success':return ProviderOutcome('unknown')
            # Public per-output price is not proof of actual usage. Require
            # explicit matching usage; absence or mismatch goes to review.
            consumed=data.get('creditsConsumed')
            required= Decimal(payload['duration'])*dict(route.silent_credits_per_second if route.silent_credits_per_second and payload.get('generate_audio') is False else route.credits_per_second)[payload['resolution']] if isinstance(route,MarketVideoRoute) else route.public_credits*(payload['count'] if route.variable_counts else 1)
            if type(consumed) not in (int,Decimal) or consumed!=required:
                return ProviderOutcome('unknown',result={'reason':'billing_mismatch'})
            result=data.get('resultJson')
            if not isinstance(result,str) or len(result)>MAX_JSON:return ProviderOutcome('unknown')
            urls=strict_json(result).get('resultUrls')
            if not isinstance(urls,list) or len(urls)!=(payload['count'] if isinstance(route,MarketImageRoute) and route.variable_counts else route.output_count) or any(not isinstance(u,str) or not checkout_url(u,self.hosts) for u in urls) or len(set(urls))!=len(urls):return ProviderOutcome('unknown')
            return ProviderOutcome('done',media=tuple(self._download(u,video_seconds=payload['duration'] if isinstance(route,MarketVideoRoute) else None) for u in urls))
        except (httpx.HTTPError,ValueError,TypeError,AttributeError,RecursionError):return ProviderOutcome('unknown')

    def recover(self,*,request_key,actor_id,kind,payload):
        # Market has no documented lookup by our local UUID. A lost task ID
        # stays held for operator reconciliation, not resubmitted or refunded.
        return ProviderOutcome('unknown')
