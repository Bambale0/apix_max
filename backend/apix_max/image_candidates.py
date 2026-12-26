"""Disabled Nano image edit revisions, exact source and gateway intersections."""
from copy import deepcopy
from sqlalchemy import select
from .catalog import CatalogDenied,CatalogConflict
from .db import CatalogAdmin,CatalogModel,CatalogChange,GenerationJob,User
from .model_registry import load_candidates
from .generation import VerifiedModel
from .neironych import Route

GATEWAY_COMMIT='66b756459c2153d39df3b803db3724cac9499c7a'
BASIC=('1:1','16:9','9:16','4:3','3:4')
EXTENDED=BASIC+('3:2','2:3','5:4','4:5','21:9')
# APIX image_service limits: 4 / 4 / 4 / 10. Gateway registry and
# inference/router multipart limit: 3 / 14 / 14 / 3. Use intersection.
CAPS={'nano-banana-2':(3,BASIC),'nano-banana-2.1':(4,EXTENDED+('1:4','4:1','1:8','8:1')),
      'nano-banana-pro':(4,EXTENDED),'nano-banana-2-lite':(3,BASIC)}


def reviewed_image_candidates():
    out={}
    for key,(cap,ratios) in CAPS.items():
        base=next(r for r in load_candidates() if r['key']==key)
        version=base['version'].replace('matched-v1','image-edit-v2')
        gen=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,'modes':['text','image'],
            'max_refs':cap,'reference_kinds':['image'],'max_reference_bytes':48*1024*1024,'aspect_ratio':list(ratios)})
        route=Route(base['upstream_model'],'image','image',('quality','aspect_ratio'),version=version,image_edits=True,
            quality_as_resolution=True,allowed_modes=('text','image'),image_reference_limit=cap,image_ratios=ratios,
            image_resolutions=tuple(x.lower() for x in gen.quality),image_max_outputs=1)
        out[key]=(base,gen,route)
    return out


def upgrade_local_images(store,max_user_id):
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
    upgraded=unchanged=0
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        for key,(base,gen,route) in reviewed_image_candidates().items():
            row=s.get(CatalogModel,key)
            if row is None or row.enabled or row.kind!='image':raise CatalogConflict('Stage disabled base contracts first')
            old=row.contract;old_version=old.get('provider',{}).get('version')
            if old_version==route.version:
                if old.get('provider')!={'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version} or old.get('candidate_evidence',{}).get('route_version')!=route.version:raise CatalogConflict('Existing revised mapping needs review')
                unchanged+=1;continue
            if old.get('provider')!={'upstream_model':base['upstream_model'],'endpoint':base['endpoint'],'version':base['version']} or old.get('candidate_evidence',{}).get('route_version')!=base['version'] or s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==key).limit(1)) is not None:
                raise CatalogConflict('Existing contract or job needs separate review')
            prev=VerifiedModel.model_validate(old['generation'])
            expected=VerifiedModel.model_validate({**base['generation'],'provider_route_version':base['version']})
            if prev.model_dump(exclude={'quality_price_minor'})!=expected.model_dump(exclude={'quality_price_minor'}) or set(prev.quality_price_minor)!=set(gen.quality_price_minor):raise CatalogConflict('Prior capabilities or tariff changed')
            spec=VerifiedModel.model_validate({**gen.model_dump(),'quality_price_minor':prev.quality_price_minor})
            after={**deepcopy(old),'generation':spec.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
                'candidate_evidence':{**old['candidate_evidence'],'route_version':route.version,'supersedes':base['version'],
                    'gateway_contract_commit':GATEWAY_COMMIT,'notes':'Source/gateway multipart file cap and ratios intersect; same existing quality tiers; local 48 MiB bound; one output.'},'available_in_studio':False}
            row.contract=after;row.revision+=1
            s.add(CatalogChange(model_key=key,admin_user_id=actor.id,revision=row.revision,before=deepcopy(old),after=after));upgraded+=1
    return {'upgraded':upgraded,'unchanged':unchanged,'enabled':0}
