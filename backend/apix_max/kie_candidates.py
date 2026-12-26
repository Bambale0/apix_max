"""Offline disabled Market candidates, separate from Neironych routes/costs."""
from copy import deepcopy
from sqlalchemy import select
from .catalog import CatalogDenied,CatalogConflict
from .db import CatalogAdmin,CatalogModel,CatalogChange,User,GenerationJob
from .generation import VerifiedModel
from .kie_market import market_routes,SEEDREAM_KEY,EDIT_KEY,GROK_TEXT_KEY,GROK_VIDEO_KEY,GROK_ANIMATE_KEY,KLING_TURBO_TEXT_KEY,KLING_TURBO_IMAGE_KEY,WAN27_TEXT_KEY,WAN27_IMAGE_KEY,WAN27_PHOTO_KEY,WAN27_PHOTO_PRO_KEY,HAPPYHORSE_TEXT_KEY,HAPPYHORSE_IMAGE_KEY,KLING30_KEY,MarketVideoRoute
from .kie_upload import TOTAL_LIMIT
from .model_registry import SOURCE_COMMIT
from .wallet import validate_amount

# Exact source tier identifiers; MAX retailers use APIX credit units, not KIE credits.
SOURCE_TIERS={'2K':SEEDREAM_KEY+'__quality=basic','4K':SEEDREAM_KEY+'__quality=high'}


def stage_local(store,max_user_id,*,key=SEEDREAM_KEY):
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
    route=market_routes()[key]
    if isinstance(route,MarketVideoRoute):return stage_video_local(store,max_user_id,key=key)
    variable=bool(route.variable_counts)
    counts=list(route.variable_counts or (route.output_count,))
    tiers={tier:key+'__quality='+tier for tier,_ in route.quality_map} if variable else {tier:key+suffix for tier,suffix in (('2K','__quality=basic'),('4K','__quality=high'))} if route.quality_map else {}
    bundle=route.output_count if route.output_count>1 else None
    modes=['text','image'] if route.dual_mode else ['image'] if route.references else ['text']
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        row=s.get(CatalogModel,key)
        if row is None or row.enabled or row.kind!='image':raise CatalogConflict('Seed disabled source catalog first')
        old=row.contract
        mapping={'provider':'kie-market','upstream_model':route.upstream_model,'endpoint':'image','version':route.version}
        if old.get('provider')==mapping and old.get('candidate_evidence',{}).get('route_version')==route.version:
            current=VerifiedModel.model_validate(old['generation'])
            if current.provider_route_version!=route.version or current.modes!=modes or current.counts!=counts or current.fixed_bundle_outputs!=bundle or current.task_price_for_counts!=variable or current.aspect_ratio!=list(route.ratios) or current.quality!=list(tiers) or current.max_refs!=route.references or route.dual_mode and (current.aspect_ratio_modes!=['text'] or current.quality_by_mode!={'text':list(tiers),'image':list(route.edit_quality)} or current.reference_content_types!=list(route.reference_mimes) or current.reference_max_file_bytes!=route.reference_max_bytes or current.reference_min_dimension!=route.reference_min_dimension):raise CatalogConflict('Existing KIE contract needs review')
            return {'staged':0,'unchanged':1,'enabled':0}
        upgrade=False
        if old.get('generation') or old.get('provider'):
            prev_version={'wan/2-7-image':'kie-market-wan27-photo-text-v1','wan/2-7-image-pro':'kie-market-wan27-photo-pro-text-v1'}.get(key)
            prev_mapping={**mapping,'version':prev_version}
            if not route.dual_mode or old.get('provider')!=prev_mapping or old.get('candidate_evidence',{}).get('route_version')!=prev_version or s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==key).limit(1)) is not None:raise CatalogConflict('Existing contract needs separate review')
            prior=VerifiedModel.model_validate(old['generation'])
            if prior.provider_route_version!=prev_version or prior.modes!=['text'] or prior.counts!=counts or prior.max_refs or prior.quality!=list(tiers) or prior.aspect_ratio!=list(route.ratios) or not prior.task_price_for_counts:raise CatalogConflict('Existing text contract needs review')
            upgrade=True
        prices={}
        for tier,tier_key in tiers.items():
            variant=s.get(CatalogModel,tier_key)
            if variant is None or variant.enabled or variant.kind!='image':raise CatalogConflict('Source tier missing or active')
            value=variant.contract.get('credits_minor');validate_amount(value);prices[tier]=value
        if upgrade:prices=dict(prior.quality_price_minor)
        spec=VerifiedModel(verified=True,modes=modes,counts=counts,fixed_bundle_outputs=bundle,task_price_for_counts=variable,reject_reference_markers=variable,max_prompt=route.max_prompt,max_refs=route.references,
            reference_kinds=['image'] if route.references else [],max_reference_bytes=TOTAL_LIMIT if route.references else None,pricing='fixed',provider_route_version=route.version,aspect_ratio=list(route.ratios),
            quality=list(tiers),quality_price_minor=prices,aspect_ratio_modes=['text'] if route.dual_mode else [],quality_by_mode={'text':list(tiers),'image':list(route.edit_quality)} if route.dual_mode else {},reference_content_types=list(route.reference_mimes),reference_max_file_bytes=route.reference_max_bytes,reference_min_dimension=route.reference_min_dimension)
        before=deepcopy(old);baseline=min(prices.values()) if prices else old.get('credits_minor');validate_amount(baseline)
        after={**before,'credits_minor':baseline,'credits':baseline/100,'generation':spec.model_dump(),
            'provider':mapping,'available_in_studio':False,
            'candidate_evidence':{'route_version':route.version,'status':'offline_candidate','source_catalog_commit':SOURCE_COMMIT,
                'source_tiers':dict(tiers),**({'source_bundle_key':key,'upstream_public_kie_credits_per_task':str(route.public_credits),'upstream_public_usd_per_task':'0.02','outputs_per_task':route.output_count} if bundle else {'upstream_public_kie_credits_per_image':str(route.public_credits),'upstream_public_usd_per_image':('0.024' if key==WAN27_PHOTO_KEY else '0.06' if key==WAN27_PHOTO_PRO_KEY else '0.0325')}),'notes':'Source flat task price for 1/2/4 outputs; supplier bills per output; actual margin, account price and finality unverified.' if variable else 'Exact documented output bundle; actual account price/finality and CDN allowlist unverified.' if bundle else 'Documented single-image route; actual account price/finality and CDN allowlist unverified.'}}
        row.contract=after;row.revision+=1
        s.add(CatalogChange(model_key=row.key,admin_user_id=actor.id,revision=row.revision,before=before,after=after))
        return {'staged':1,'unchanged':0,'enabled':0}



def stage_video_local(store,max_user_id,*,key=GROK_VIDEO_KEY):
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
    route=market_routes()[key]
    if not isinstance(route,MarketVideoRoute):raise CatalogConflict('Unverified video route')
    tiers={tier:key+'__resolution='+tier for tier,_ in route.credits_per_second}
    policy=route.reference_policy;modes=['text','image'] if route.dual_mode else ['image'] if route.references else ['text']
    mapping={'provider':'kie-market','upstream_model':route.upstream_model,'endpoint':'video','version':route.version}
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        row=s.get(CatalogModel,key)
        if row is None or row.enabled or row.kind!='video':raise CatalogConflict('Seed disabled source catalog first')
        old=row.contract
        if old.get('provider')==mapping and old.get('candidate_evidence',{}).get('route_version')==route.version:
            current=VerifiedModel.model_validate(old['generation'])
            if current.provider_route_version!=route.version or current.modes!=modes or current.counts!=[1] or current.aspect_ratio!=list(route.ratios) or current.aspect_ratio_min_refs!=route.aspect_ratio_min_refs or current.duration!=list(route.durations) or current.resolution!=list(tiers) or current.max_refs!=route.references or current.reference_policy!=policy or current.reference_content_types!=list(route.reference_mimes) or current.max_reference_bytes!=(policy.max_bytes if policy else route.reference_max_bytes) or current.reference_min_dimension!=route.reference_min_dimension or current.reference_max_aspect_milli!=route.reference_max_aspect_milli or current.reference_max_file_bytes!=(route.reference_max_file_bytes or (route.reference_max_bytes if route.reference_min_dimension else None)) or current.aspect_ratio_modes!=(['text'] if route.dual_mode else []) or current.generate_audio_option!=bool(route.silent_credits_per_second) or not current.require_billed_duration:raise CatalogConflict('Existing KIE video contract needs review')
            return {'staged':0,'unchanged':1,'enabled':0}
        if old.get('generation') or old.get('provider'):raise CatalogConflict('Existing contract needs separate review')
        prices={}
        for tier,tier_key in tiers.items():
            variant=s.get(CatalogModel,tier_key)
            if variant is None or variant.enabled or variant.kind!='video':raise CatalogConflict('Source tier missing or active')
            value=variant.contract.get('credits_minor');validate_amount(value);prices[tier]=value
        spec=VerifiedModel(verified=True,modes=modes,counts=[1],max_prompt=route.max_prompt,max_refs=route.references,reference_kinds=['image'] if route.references else [],reference_content_types=list(route.reference_mimes),
            reference_policy=policy,reference_limits=policy.limits if policy else {},max_reference_bytes=policy.max_bytes if policy else route.reference_max_bytes,
            pricing='per_second',provider_route_version=route.version,aspect_ratio=list(route.ratios),aspect_ratio_min_refs=route.aspect_ratio_min_refs,duration=list(route.durations),
            resolution=list(tiers),resolution_price_minor=prices,require_billed_duration=True,reject_reference_markers=not bool(policy),reference_min_dimension=route.reference_min_dimension,reference_max_aspect_milli=route.reference_max_aspect_milli,reference_max_file_bytes=route.reference_max_file_bytes or (route.reference_max_bytes if route.reference_min_dimension else None),aspect_ratio_modes=['text'] if route.dual_mode else [],generate_audio_option=bool(route.silent_credits_per_second))
        before=deepcopy(old);baseline=min(prices.values())
        after={**before,'credits_minor':baseline,'credits':baseline/100,'generation':spec.model_dump(),'provider':mapping,
            'available_in_studio':False,'candidate_evidence':{'route_version':route.version,'status':'offline_candidate','source_catalog_commit':SOURCE_COMMIT,
                'source_tiers':tiers,'upstream_public_kie_credits_per_second':{r:str(c) for r,c in route.credits_per_second},
                **({'upstream_public_kie_silent_credits_per_second':{r:str(c) for r,c in route.silent_credits_per_second}} if route.silent_credits_per_second else {}),
                'notes':'Image normal mode; source-derived single-image ratio, explicit ratio for multiple images; exact billed usage and bounded MP4 duration required.' if policy else ('Text-only; native audio always enabled; exact billed usage and bounded MP4 duration required, live account/CDN unverified.' if key==KLING_TURBO_TEXT_KEY else 'Single source photo; native audio fixed; no explicit ratio or numbered markers; exact billing and bounded original MP4.' if key==KLING_TURBO_IMAGE_KEY else 'Text-only Wan API; integer duration and ratio; exact source defaults, no audio URL or seed; exact usage and bounded MP4.' if key==WAN27_TEXT_KEY else 'Source one-photo first frame; integer duration, no ratio or last-frame, exact billing and bounded MP4.' if key==WAN27_IMAGE_KEY else 'Kling 3.0 single shot text or ordered first/last frames, source flat resolution rates with optional sound; upstream exact sound-specific receipt, no multi-shots or elements.' if key==KLING30_KEY else 'Source HappyHorse text mode; exact integer duration, seed zero, ratio, and billed output.' if key==HAPPYHORSE_TEXT_KEY else 'Source HappyHorse one first-frame photo; 300px both sides, max 2.5 aspect, no ratio, seed zero, exact receipt and billed output.' if key==HAPPYHORSE_IMAGE_KEY else 'Text-only normal mode; exact billed usage and bounded MP4 duration required, live account/CDN unverified.')}}
        row.contract=after;row.revision+=1
        s.add(CatalogChange(model_key=key,admin_user_id=actor.id,revision=row.revision,before=before,after=after))
        return {'staged':1,'unchanged':0,'enabled':0}
