"""Offline disabled Market candidates, separate from Neironych routes/costs."""
from copy import deepcopy
from sqlalchemy import select
from .catalog import CatalogDenied,CatalogConflict
from .db import CatalogAdmin,CatalogModel,CatalogChange,User
from .generation import VerifiedModel
from .kie_market import market_routes,SEEDREAM_KEY
from .model_registry import SOURCE_COMMIT
from .wallet import validate_amount

# Exact source tier identifiers; MAX retailers use APIX credit units, not KIE credits.
SOURCE_TIERS={'2K':SEEDREAM_KEY+'__quality=basic','4K':SEEDREAM_KEY+'__quality=high'}


def stage_local(store,max_user_id):
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
    route=market_routes()[SEEDREAM_KEY]
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        row=s.get(CatalogModel,SEEDREAM_KEY)
        if row is None or row.enabled or row.kind!='image':raise CatalogConflict('Seed disabled source catalog first')
        old=row.contract
        mapping={'provider':'kie-market','upstream_model':route.upstream_model,'endpoint':'image','version':route.version}
        if old.get('provider')==mapping and old.get('candidate_evidence',{}).get('route_version')==route.version:
            current=VerifiedModel.model_validate(old['generation'])
            if current.provider_route_version!=route.version or current.modes!=['text'] or current.counts!=[1] or current.aspect_ratio!=list(route.ratios) or current.quality!=list(SOURCE_TIERS):raise CatalogConflict('Existing KIE contract needs review')
            return {'staged':0,'unchanged':1,'enabled':0}
        if old.get('generation') or old.get('provider'):raise CatalogConflict('Existing contract needs separate review')
        prices={}
        for tier,key in SOURCE_TIERS.items():
            variant=s.get(CatalogModel,key)
            if variant is None or variant.enabled or variant.kind!='image':raise CatalogConflict('Source tier missing or active')
            value=variant.contract.get('credits_minor');validate_amount(value);prices[tier]=value
        spec=VerifiedModel(verified=True,modes=['text'],counts=[1],max_prompt=route.max_prompt,max_refs=0,
            reference_kinds=[],pricing='fixed',provider_route_version=route.version,aspect_ratio=list(route.ratios),
            quality=list(SOURCE_TIERS),quality_price_minor=prices)
        before=deepcopy(old);baseline=min(prices.values())
        after={**before,'credits_minor':baseline,'credits':baseline/100,'generation':spec.model_dump(),
            'provider':mapping,'available_in_studio':False,
            'candidate_evidence':{'route_version':route.version,'status':'offline_candidate','source_catalog_commit':SOURCE_COMMIT,
                'source_tiers':dict(SOURCE_TIERS),'upstream_public_kie_credits_per_image':str(route.public_credits),
                'upstream_public_usd_per_image':'0.0325','notes':'Documented single-image text route; actual account price/finality and CDN allowlist unverified.'}}
        row.contract=after;row.revision+=1
        s.add(CatalogChange(model_key=row.key,admin_user_id=actor.id,revision=row.revision,before=before,after=after))
        return {'staged':1,'unchanged':0,'enabled':0}
