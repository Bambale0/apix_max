"""Second-version offline transport candidates. Never registered/activated by default."""
from .model_registry import load_candidates
from .generation import VerifiedModel
from .neironych import Route
from .happywan_billing import REFERENCE_TOTAL_VERSION, REFERENCE_LIMITS, REFERENCE_TOTAL_BYTES, EDIT_VERSION

HAPPYWAN_RATIOS=('9:16','adaptive','1:1','16:9','4:3','3:4','21:9')

def happywan_candidate(*,legacy=False,expanded=False,edit=False):
    if edit and not expanded:raise ValueError("Edit requires expanded HappyWan contract")
    if legacy and expanded:raise ValueError("Conflicting HappyWan route versions")
    base=next(r for r in load_candidates() if r['key']=='happywan')
    version=EDIT_VERSION if edit else REFERENCE_TOTAL_VERSION if expanded else 'sdk-d27b658-omni-v1:happywan' if legacy else 'sdk-d27b658-omni-v2:happywan-ratios'
    # Documented same-rate video-reference seconds; fractional durations measured
    # server-side, credits rounded to the smallest ledger unit. Actual confirmed
    # usage must be verified within the immutable admitted cap or settlement stays unconfirmed.
    generation=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,
        'modes':['text','image','video','audio']+(['edit'] if edit else []),'max_refs':70 if expanded else 50,'reference_kinds':['image','video','audio'],
        'reference_limits':REFERENCE_LIMITS,'max_reference_bytes':REFERENCE_TOTAL_BYTES,
        'pricing':'per_second_with_video_refs','generate_audio_option':True,
        'aspect_ratio':list(base['generation']['aspect_ratio'] if legacy else HAPPYWAN_RATIOS),
        **({'aspect_ratio_modes':['text','image','video','audio']} if edit else {})})
    route=Route('happywan','video','video',('duration','resolution','aspect_ratio'),version=version,
        omni_refs=True,require_billed_duration=True,generate_audio_option=True,
        video_ratios=() if legacy else HAPPYWAN_RATIOS,
        allowed_modes=('text','image','video','audio','edit') if edit else (),
        video_durations=tuple(range(2,46)) if edit else (),video_resolutions=('480p','720p','1080p') if edit else ())
    return generation,route

def seedance25_transport_candidate():
    # The SDK documents all three reference arrays and caps 30/10/10/50.
    # No guessed edit/extend/draft tariff or input-video billing formula.
    # This route is transport-only until the exact admission/billing contract
    # is separately reviewed. The generic registry stays text-only.
    return Route('seedance-2.5','video','video',('duration','resolution','aspect_ratio'),
        version='sdk-d27b658-omni-transport-v1:seedance-2.5',omni_refs=True)

# These revisions are deliberately separate from the initial registry. No
# video inputs are quotable until actual upstream billed-seconds arithmetic
# is confirmed. Source Wan has measured output+input, not proof of upstream.
from copy import deepcopy
from sqlalchemy import select
from .catalog import CatalogDenied,CatalogConflict
from .db import CatalogAdmin,CatalogModel,CatalogChange,GenerationJob,User
from .reference_policy import ReferencePolicy

WAN_KEYS=('wan/3-0-video','wan/3-0-video-prime')
KLING_KEY='kling-4.0/reference-to-video'
SEEDANCE_KEYS=('bytedance/seedance-2','bytedance/seedance-2-5')
GROK_KEY='grok-imagine-video-1-5-preview'
GROK_RATIOS=('1:1','16:9','9:16','3:2','2:3')
SEEDANCE_RATIOS=('1:1','16:9','9:16','4:3','3:4','21:9')
SEEDANCE_GATEWAY_COMMIT='66b756459c2153d39df3b803db3724cac9499c7a'


def advanced_candidates():
    out={}
    for key in (*WAN_KEYS,KLING_KEY):
        base=next(r for r in load_candidates() if r['key']==key)
        version=base['version'].replace('matched-v2','ref-v3')
        # Verified default tier pricing for references without VIDEO. Audio
        # is deliberately only allowed alongside an image for both Wan models.
        limits={'image':10,'audio':5} if key in WAN_KEYS else {'image':10}
        p=ReferencePolicy(limits=limits,total=sum(limits.values()),max_bytes=96*1024*1024,
            max_duration_us={'audio':15_000_000} if key in WAN_KEYS else {},
            max_total_duration_us={'audio':15_000_000} if key in WAN_KEYS else {},audio_requires_visual=key in WAN_KEYS)
        gen=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,'modes':['text','image'],
            'reference_kinds':list(limits),'max_refs':p.total,'reference_limits':limits,'max_reference_bytes':p.max_bytes,
            'reference_policy':p.model_dump(),'reject_reference_markers':False,'require_billed_duration':True,
            'generate_audio_option':key!=WAN_KEYS[1]})
        route=Route(base['upstream_model'],'video','video',version=version,**{**base['route'],'omni_refs':True,
            'reference_policy':p,'allowed_modes':('text','image'),'reject_reference_markers':False,
            'generate_audio_option':gen.generate_audio_option,'require_billed_duration':True})
        out[key]=(base,gen,route)
    # Exact original source neironych_seedance_contract.py and gateway
    # registry + video_edit_pricing.py: image-only refs use the default rate,
    # output duration only. Video refs/edit/extend/draft and audio stay closed.
    for key,cap in zip(SEEDANCE_KEYS,(9,30)):
        base=next(r for r in load_candidates() if r['key']==key)
        version=base['version'].replace('matched-v1','seedance-image-v2')
        p=ReferencePolicy(limits={'image':cap},total=cap,max_bytes=96*1024*1024)
        gen=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,'modes':['text','image'],
            'reference_kinds':['image'],'max_refs':cap,'reference_limits':{'image':cap},'max_reference_bytes':p.max_bytes,
            'reference_policy':p.model_dump(),'aspect_ratio':list(SEEDANCE_RATIOS),'require_billed_duration':True,'generate_audio_option':key==SEEDANCE_KEYS[1]})
        route=Route(base['upstream_model'],'video','video',('duration','resolution','aspect_ratio'),version=version,
            omni_refs=True,reference_policy=p,allowed_modes=('text','image'),generate_audio_option=gen.generate_audio_option,
            require_billed_duration=True,video_durations=tuple(gen.duration),video_resolutions=tuple(gen.resolution),video_ratios=SEEDANCE_RATIOS)
        out[key]=(base,gen,route)
    # Dedicated 1.5 source adapter (never legacy Grok), pinned gateway and
    # ArgoLink reference docs: same output seconds, 7 images, no 1080p refs.
    base=next(r for r in load_candidates() if r['key']==GROK_KEY)
    version=base['version'].replace('matched-v1','grok-image-v2')
    p=ReferencePolicy(limits={'image':7},total=7,max_bytes=48*1024*1024,max_file_bytes=10*1024*1024,marker_style='grok_zero_based')
    gen=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,'modes':['text','image'],
        'reference_kinds':['image'],'max_refs':7,'reference_limits':{'image':7},'max_reference_bytes':p.max_bytes,
        'reference_policy':p.model_dump(),'aspect_ratio':list(GROK_RATIOS),'require_billed_duration':True})
    route=Route(base['upstream_model'],'video','video',('duration','resolution','aspect_ratio'),version=version,
        omni_refs=True,reference_policy=p,allowed_modes=('text','image'),require_billed_duration=True,
        video_durations=tuple(gen.duration),video_resolutions=tuple(gen.resolution),video_ratios=GROK_RATIOS)
    out[GROK_KEY]=(base,gen,route)
    return out


def advanced_transport_candidates():
    """Strict transport-only policy, not admission or tariff evidence."""
    common=dict(max_bytes=96*1024*1024)
    wan=ReferencePolicy(limits={'image':10,'video':5,'audio':5},total=20,
        max_total_duration_us={'video':15_000_000,'audio':15_000_000},output_plus_video_max_us=30_000_000,
        audio_requires_visual=True,**common)
    h3=ReferencePolicy(limits={'image':9,'video':3,'audio':3},total=12,
        min_duration_us={'video':2_000_000,'audio':2_000_000},max_duration_us={'video':15_000_000,'audio':15_000_000},
        max_total_duration_us={'video':15_000_000,'audio':15_000_000},audio_requires_visual=True,**common)
    kling=ReferencePolicy(limits={'image':10,'video':5},total=15,min_duration_us={'video':3_000_000},
        max_duration_us={'video':30_000_000},max_total_duration_us={'video':30_000_000},**common)
    # Policies may be used for synthetic transport validation only. They are
    # not registered as enabled adapters, and no quote uses these policies.
    return {'wan-3':wan,'wan-3-prime':wan,'minimax-h3':h3,'kling-4.0':kling}


def upgrade_local_references(store,max_user_id):
    """Audited explicit upgrade; preserve edited prices and require no jobs."""
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
    upgraded=unchanged=0
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        for key,(base,gen,route) in advanced_candidates().items():
            row=s.get(CatalogModel,key)
            if row is None or row.enabled or row.kind!='video':raise CatalogConflict('Stage disabled base contracts first')
            old=row.contract;old_version=old.get('provider',{}).get('version')
            if old_version==route.version:
                unchanged+=1;continue
            if old.get('provider')!={'upstream_model':base['upstream_model'],'endpoint':base['endpoint'],'version':base['version']} or old.get('candidate_evidence',{}).get('route_version')!=base['version'] or s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==key).limit(1)) is not None:
                raise CatalogConflict('Existing contract or job needs separate review')
            prev=VerifiedModel.model_validate(old['generation'])
            # Never backdate a price change or assume new rates for references.
            if set(prev.resolution_price_minor)!=set(gen.resolution_price_minor) or prev.provider_route_version!=base['version']:
                raise CatalogConflict('Tariff or route changed')
            expected=VerifiedModel.model_validate({**base['generation'],'provider_route_version':base['version']})
            if prev.model_dump(exclude={'resolution_price_minor'})!=expected.model_dump(exclude={'resolution_price_minor'}):raise CatalogConflict('Prior capabilities changed')
            spec=VerifiedModel.model_validate({**gen.model_dump(),'resolution_price_minor':prev.resolution_price_minor})
            after={**deepcopy(old),'generation':spec.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
                'candidate_evidence':{**old['candidate_evidence'],'route_version':route.version,'supersedes':base['version'],
                    'notes':'Offline image references; Wan audio with image. Video inputs remain unquotable; require exact billed duration.' if key!=GROK_KEY else 'Grok 1.5 canonical @Image N maps to provider zero-based <IMAGE_N>; exact output seconds only.',
                    **({'gateway_contract_commit':SEEDANCE_GATEWAY_COMMIT} if key in (*SEEDANCE_KEYS,GROK_KEY) else {})},
                'available_in_studio':False}
            row.contract=after;row.revision+=1
            s.add(CatalogChange(model_key=key,admin_user_id=actor.id,revision=row.revision,before=deepcopy(old),after=after));upgraded+=1
    return {'upgraded':upgraded,'unchanged':unchanged,'enabled':0}

def seedance25_audio_candidate():
    from .seedance_audio import VERSION,MODEL_KEY
    base,prior,old=advanced_candidates()[MODEL_KEY]
    policy=ReferencePolicy(limits={'image':30,'audio':10},total=40,max_bytes=96*1024*1024,
        min_duration_us={'audio':2_000_000},max_duration_us={'audio':30_000_000},
        max_total_duration_us={'audio':30_000_000})
    spec=VerifiedModel.model_validate({**prior.model_dump(),'provider_route_version':VERSION,
        'modes':['text','image','audio'],'reference_kinds':['image','audio'],'max_refs':40,
        'reference_limits':policy.limits,'reference_policy':policy.model_dump()})
    route=Route(old.upstream_model,'video','video',old.allowed_options,version=VERSION,omni_refs=True,
        reference_policy=policy,allowed_modes=('text','image','audio'),generate_audio_option=True,
        require_billed_duration=True,video_durations=old.video_durations,video_resolutions=old.video_resolutions,video_ratios=old.video_ratios)
    return base,spec,route
