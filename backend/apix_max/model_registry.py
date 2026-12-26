"""Pinned documentation-derived model candidates, staged locally and never activated.

Source prices are APIX credit-unit metadata, not upstream RUB costs. Price
conversion, procurement margin, billing finality and account entitlement need
separate review before activating any candidate in an actual MAX environment.
"""
from pathlib import Path
import json
from decimal import Decimal
from sqlalchemy import select
from .catalog import CatalogDenied,CatalogConflict
from .db import CatalogAdmin,CatalogModel,CatalogChange,User
from .generation import VerifiedModel
from .neironych import Route
from .wallet import validate_amount

REGISTRY=Path(__file__).with_name('data')/'model_contract_candidates.json'
SDK_COMMIT='d27b65889075fec36cf87f657bd9e6fa2710378f'
SOURCE_COMMIT='c310c499d9a5717c71b58d4edd941d07503c667f'

def load_candidates():
    out=json.loads(REGISTRY.read_text())
    if out.get('schema_version')!=1 or out.get('sdk_commit')!=SDK_COMMIT or out.get('source_catalog_commit')!=SOURCE_COMMIT or out.get('status')!='offline_candidates_only':
        raise ValueError('Unreviewed candidate registry')
    rows=out['models']
    if len(rows)!=len({r['key'] for r in rows}) or len(rows)!=len({r['version'] for r in rows}):raise ValueError('Duplicate candidate')
    for row in rows:
        if row['status']!='offline_candidate':raise ValueError('Candidate activation is prohibited')
        spec=VerifiedModel.model_validate({**row['generation'],'provider_route_version':row['version']})
        route=Route(row['upstream_model'],row['kind'],row['endpoint'],version=row['version'],**row['route'])
        if route.allowed_modes and set(route.allowed_modes)!=set(spec.modes):raise ValueError('Model/route modes differ')
        if route.image_size_matrix is not None and (set(route.image_size_matrix)!=set(spec.quality) or any(set(ratios)!=set(spec.aspect_ratio) for ratios in route.image_size_matrix.values())):raise ValueError('Incomplete documented size matrix')
        if spec.reject_reference_markers!=route.reject_reference_markers:raise ValueError('Reference marker policy mismatch')
        if spec.require_billed_duration and not route.require_billed_duration:raise ValueError('Missing billed-duration transport proof')
        prices=spec.quality_price_minor or spec.resolution_price_minor
        if set(prices)!=set(row['evidence']):raise ValueError('Missing source tier evidence')
        for tier,evidence in row['evidence'].items():
            if prices[tier]!=evidence['source_credits_minor'] or Decimal(evidence['upstream_public_rub'])<=0:
                raise ValueError('Invalid source tier evidence')
    return rows

def candidate_routes():
    """Explicit offline/mock use only. No worker calls this automatically."""
    return {r['key']:Route(r['upstream_model'],r['kind'],r['endpoint'],version=r['version'],**r['route']) for r in load_candidates()}

class ModelRegistry:
    def __init__(self,store):self.store=store
    def stage_local(self,max_user_id):
        if self.store.engine.dialect.name!='sqlite':raise CatalogDenied('Registry staging is local-only')
        rows=load_candidates()
        staged=0;unchanged=0
        with self.store.transaction() as s:
            actor=s.scalar(select(User).where(User.max_user_id==max_user_id,User.is_blocked.is_(False)))
            if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
            for item in rows:
                row=s.scalar(select(CatalogModel).where(CatalogModel.key==item['key']).with_for_update())
                if row is None or row.kind!=item['kind'] or row.enabled:raise CatalogConflict('Seed disabled catalog first')
                old=row.contract
                if old.get('candidate_evidence',{}).get('route_version')==item['version']:
                    unchanged+=1;continue
                # Explicitly upgraded offline reference contracts are never overwritten by base staging.
                if item['key'] in ('wan/3-0-video','wan/3-0-video-prime','kling-4.0/reference-to-video') and old.get('candidate_evidence',{}).get('supersedes')==item['version'] and old.get('candidate_evidence',{}).get('route_version')==item['version'].replace('matched-v2','ref-v3') and old.get('provider',{}).get('version')==old['candidate_evidence']['route_version']:
                    unchanged+=1;continue
                if item['key'] in ('nano-banana-2','nano-banana-2.1','nano-banana-pro','nano-banana-2-lite') and old.get('candidate_evidence',{}).get('supersedes')==item['version'] and old.get('candidate_evidence',{}).get('route_version')==item['version'].replace('matched-v1','image-edit-v2') and old.get('provider',{}).get('version')==old['candidate_evidence']['route_version']:
                    unchanged+=1;continue
                if item['key'] in ('bytedance/seedance-2','bytedance/seedance-2-5') and old.get('candidate_evidence',{}).get('supersedes')==item['version'] and old.get('candidate_evidence',{}).get('route_version')==item['version'].replace('matched-v1','seedance-image-v2') and old.get('provider',{}).get('version')==old['candidate_evidence']['route_version']:
                    unchanged+=1;continue
                if item['key']=='grok-imagine-video-1-5-preview' and old.get('candidate_evidence',{}).get('supersedes')==item['version'] and old.get('candidate_evidence',{}).get('route_version')==item['version'].replace('matched-v1','grok-image-v2') and old.get('provider',{}).get('version')==old['candidate_evidence']['route_version']:
                    unchanged+=1;continue
                if old.get('generation') or old.get('provider'):raise CatalogConflict('Existing contract needs separate review')
                spec={**item['generation'],'provider_route_version':item['version']}
                dimension='quality_price_minor' if spec.get('quality_price_minor') else 'resolution_price_minor'
                # Use current independently reviewed source-variant credit prices.
                # Never overwrite previously edited retail prices with upstream RUB values.
                prices={}
                for tier,proof in item['evidence'].items():
                    variant=s.get(CatalogModel,proof['source_key'])
                    if variant is None or variant.enabled or variant.kind!=row.kind:raise CatalogConflict('Source tier missing or active')
                    value=variant.contract.get('credits_minor')
                    validate_amount(value);prices[tier]=value
                spec[dimension]=prices
                VerifiedModel.model_validate(spec)
                baseline=min(prices.values())
                before=dict(old)
                after={**before,'credits_minor':baseline,'credits':baseline/100,'generation':spec,
                    'provider':{'upstream_model':item['upstream_model'],'endpoint':item['endpoint'],'version':item['version']},
                    'candidate_evidence':{'route_version':item['version'],'status':'offline_candidate','sdk_commit':SDK_COMMIT,
                        'source_catalog_commit':SOURCE_COMMIT,'source_tiers':item['evidence'],'notes':item['notes']},'available_in_studio':False}
                row.contract=after;row.revision+=1
                s.add(CatalogChange(model_key=row.key,admin_user_id=actor.id,revision=row.revision,before=before,after=after))
                staged+=1
        return {'staged':staged,'unchanged':unchanged,'enabled':0}
