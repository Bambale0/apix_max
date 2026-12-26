"""New Neironych models without an inherited APIX retail tariff.

Public RUB rates are upstream evidence, never customer credit prices. Seed
unpriced, disabled cards; an authorized catalog admin must supply all tiers.
"""
from functools import lru_cache
from types import MappingProxyType
from .generation import VerifiedModel
from .neironych import Route
from .reference_policy import ReferencePolicy

RATIOS=('1:1','16:9','9:16','4:3','3:4','3:2','2:3','21:9','2:1','1:2','9:21')
GATEWAY='66b756459c2153d39df3b803db3724cac9499c7a'
SDK='d27b65889075fec36cf87f657bd9e6fa2710378f'

@lru_cache(maxsize=1)
def candidates():
    result={}
    for key,label,rates,edit in (
        ('seedream-5.0-flash','Seedream 5.0 Flash',{'1K':'0.99','2K':'0.99'},True),
        ('seedream-5.5','Seedream 5.5',{'1K':'2.28','2K':'3.99'},False),
    ):
        # 5.5 adds an upstream reference fee; do not offer edit until its
        # reviewed credit tariff can account for each supplied reference.
        version='sdk-d27b658-extra-v1:'+key
        modes=['text','image'] if edit else ['text']
        shape=VerifiedModel(verified=True,modes=modes,counts=[1],max_prompt=4000,
            max_refs=8 if edit else 0,reference_kinds=['image'] if edit else [],
            max_reference_bytes=48*1024*1024 if edit else None,pricing='fixed',
            quality=['1K','2K'],aspect_ratio=list(RATIOS),provider_route_version=version)
        route=Route(key,'image','image',('quality','aspect_ratio'),version=version,
            image_edits=edit,quality_as_resolution=True,allowed_modes=tuple(modes),
            image_reference_limit=8 if edit else None,image_ratios=RATIOS,
            image_resolutions=('1k','2k'),image_max_outputs=1)
        result[key]=(label,shape,route,'quality_price_minor',rates)
    key='gemini-omni-1.2-flash';version='sdk-d27b658-extra-v1:'+key
    shape=VerifiedModel(verified=True,modes=['text'],counts=[1],max_prompt=5000,
        max_refs=0,reference_kinds=[],pricing='per_second',resolution=['720p','1080p','4k'],
        duration=list(range(3,16)),aspect_ratio=['16:9','9:16'],require_billed_duration=True,
        reject_reference_markers=True,generate_audio_option=True,provider_route_version=version)
    route=Route(key,'video','video',('duration','resolution','aspect_ratio'),version=version,
        allowed_modes=('text',),require_billed_duration=True,reject_reference_markers=True,
        generate_audio_option=True,video_durations=tuple(shape.duration),
        video_resolutions=tuple(shape.resolution),video_ratios=tuple(shape.aspect_ratio))
    result[key]=('Gemini Omni 1.2 Flash',shape,route,'resolution_price_minor',{'720p':'2.36','1080p':'2.36','4k':'5.49'})
    # Gateway bills these three GPT models by documented output size tier,
    # independent of its default auto effort. UI quality selects the image
    # size tier, not a separately priced effort level. Respect local output
    # count (up to 4) and multipart aggregate bounds.
    sizes={
        '1:1':('1024x1024','1440x1440','2160x2160'),
        '3:4':('768x1024','1440x1920','2160x2880'),
        '4:3':('1024x768','1920x1440','2880x2160'),
        '2:3':('682x1024','1152x1728','2160x3240'),
        '3:2':('1024x682','1728x1152','3240x2160'),
        '9:16':('576x1024','1152x2048','2160x3840'),
        '16:9':('1024x576','2048x1152','3840x2160'),
        '21:9':('1024x439','2048x878','3840x1646'),
        '5:2':('1024x410','2048x819','3840x1536'),
    }
    matrix={tier:{ratio:pixels[i] for ratio,pixels in sizes.items()} for i,tier in enumerate(('1K','2K','4K'))}
    for key,label,rate4k in (
        ('gpt-image-2.5-flare','GPT Image 2.5 Flare','2.20'),
        ('gpt-image-2.6-flare','GPT Image 2.6 Flare','1.65'),
        ('gpt-image-2.6-sunburst','GPT Image 2.6 Sunburst','1.65'),
    ):
        version='sdk-d27b658-extra-v1:'+key
        shape=VerifiedModel(verified=True,modes=['text','image'],counts=[1,2,3,4],max_prompt=4000,
            max_refs=16,reference_kinds=['image'],max_reference_bytes=48*1024*1024,pricing='fixed',
            quality=list(matrix),aspect_ratio=list(sizes),provider_route_version=version)
        route=Route(key,'image','image',('quality','aspect_ratio'),version=version,
            image_edits=True,allowed_modes=('text','image'),image_size_matrix=matrix,
            image_reference_limit=16,image_max_outputs=4)
        result[key]=(label,shape,route,'quality_price_minor',{'1K':'1.65','2K':'1.65','4K':rate4k})
    # Kling draft and frame-based generation have distinct contracts; expose
    # finished 1080p text-to-video only until those routes are separately reviewed.
    key='kling-4.5-preview';version='sdk-d27b658-extra-v1:'+key
    ratios=('21:9','16:9','4:3','1:1','3:4','9:16');durations=tuple(range(4,46))
    shape=VerifiedModel(verified=True,modes=['text'],counts=[1],max_prompt=10000,
        max_refs=0,reference_kinds=[],pricing='per_second',resolution=['1080p'],
        duration=list(durations),aspect_ratio=list(ratios),require_billed_duration=True,
        reject_reference_markers=True,generate_audio_option=True,provider_route_version=version)
    route=Route(key,'video','video',('duration','resolution','aspect_ratio'),version=version,
        allowed_modes=('text',),require_billed_duration=True,reject_reference_markers=True,
        generate_audio_option=True,video_durations=durations,video_resolutions=('1080p',),video_ratios=ratios)
    result[key]=('Kling 4.5 Preview',shape,route,'resolution_price_minor',{'1080p':'20.49'})
    # Default output-second tariff: text and image-reference modes.
    # Video-input rates and extended/edited output cannot be mixed into that
    # tier. Audio/frames and video-input wait for their own verified receipt.
    for key,label,rates,cap in (
        ('seedance-2.5-flash','Seedance 2.5 Flash',{'480p':'6.53','720p':'14.72'},10),
        ('seedance-2.6','Seedance 2.6',{'720p':'27.95','1080p':'68.77','4k':'111.67'},30),
        ('seedance-2.6-flash','Seedance 2.6 Flash',{'720p':'11.22','1080p':'22.49'},10),
    ):
        version='sdk-d27b658-extra-v1:'+key;dur=tuple(range(4,31))
        ref=ReferencePolicy(limits={'image':cap},total=cap,max_bytes=96*1024*1024)
        shape=VerifiedModel(verified=True,modes=['text','image'],counts=[1],max_prompt=10000,
            max_refs=cap,reference_kinds=['image'],reference_limits={'image':cap},
            max_reference_bytes=ref.max_bytes,reference_policy=ref,pricing='per_second',
            resolution=list(rates),duration=list(dur),aspect_ratio=list(ratios),
            require_billed_duration=True,generate_audio_option=True,provider_route_version=version)
        route=Route(key,'video','video',('duration','resolution','aspect_ratio'),version=version,
            allowed_modes=('text','image'),omni_refs=True,reference_policy=ref,
            require_billed_duration=True,generate_audio_option=True,
            video_durations=dur,video_resolutions=tuple(rates),video_ratios=ratios)
        result[key]=(label,shape,route,'resolution_price_minor',rates)
    return MappingProxyType(result)

def pending_contract(key):
    label,shape,route,dimension,rates=candidates()[key]
    return {'display_name':label,'credits_minor':None,'credits':None,'modes':list(shape.modes),
        'available_in_studio':False,'pending_price':{'dimension':dimension,'tiers':list(rates),
            'upstream_public_rub':dict(rates),'unit':'second' if route.kind=='video' else 'generation',
            'route_version':route.version,'sdk_commit':SDK,'gateway_commit':GATEWAY}}

def priced_contract(key,prices):
    label,shape,route,dimension,rates=candidates()[key]
    if not isinstance(prices,dict) or set(prices)!=set(rates):raise ValueError('All exact retail tiers required')
    spec=VerifiedModel.model_validate({**shape.model_dump(),dimension:prices})
    base=min(prices.values())
    if not spec.model_dump()[dimension]:raise ValueError('Missing retail price')
    before=pending_contract(key)
    evidence=before.pop('pending_price')
    return {**before,'credits_minor':base,'credits':base/100,'generation':spec.model_dump(),
        'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
        'candidate_evidence':{**evidence,'status':'offline_candidate','retail_price_source':'catalog_admin'}}
