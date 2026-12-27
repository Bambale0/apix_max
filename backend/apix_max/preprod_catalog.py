"""Activate already verified, explicitly priced routes in the owner test DB."""
from copy import deepcopy
from sqlalchemy import select
from .db import CatalogAdmin, CatalogModel, CatalogChange, GenerationJob, User
from .generation import VerifiedModel
from .omni_candidates import happywan_candidate


def upgrade_happywan(store, owner_id):
    """Preserve exact source tiers and use the registered typed ref revision."""
    spec,route=happywan_candidate()
    with store.transaction() as s:
        if not s.get(CatalogAdmin,owner_id):raise ValueError('Catalog admin required')
        row=s.get(CatalogModel,'happywan')
        if not row or row.enabled:raise ValueError('Disabled HappyWan base is required')
        old=deepcopy(row.contract)
        if old.get('provider',{}).get('version')==route.version:return
        if s.scalar(select(GenerationJob.id).where(GenerationJob.model_key=='happywan').limit(1)) is not None:raise ValueError('Existing jobs require review')
        prior=VerifiedModel.model_validate(old['generation'])
        if set(prior.resolution_price_minor)!=set(spec.resolution_price_minor):raise ValueError('Tariff dimensions differ')
        spec=VerifiedModel.model_validate({**spec.model_dump(),'resolution_price_minor':prior.resolution_price_minor,'require_billed_duration':True})
        row.contract={**old,'generation':spec.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**old['candidate_evidence'],'route_version':route.version,'supersedes':prior.provider_route_version}}
        if not store.model_allowed(row):raise ValueError('Unreviewed route')
        row.revision+=1;s.add(CatalogChange(model_key=row.key,admin_user_id=owner_id,revision=row.revision,before=old,after=row.contract))


def activate_priced(store,config):
    """Only explicit reviewed routes with complete immutable retail price tiers."""
    with store.transaction() as s:
        u=s.get(User,config.owner_id)
        if not u or u.max_user_id!=config.owner_max_id or not s.get(CatalogAdmin,u.id):raise ValueError('Tester identity changed')
        n=0
        for key,route in config.runtime.routes.items():
            row=s.get(CatalogModel,key)
            if not row or row.enabled or not store.model_allowed(row):continue
            if row.contract.get('provider',{}).get('version')!=route.version:continue
            spec=VerifiedModel.model_validate(row.contract['generation'])
            price=row.contract.get('credits_minor')
            if type(price) is not int or (price<=0 and not (spec.sponsored_actor_limit and spec.sponsored_global_limit)):continue
            if route.kind=='video' and not spec.resolution_price_minor:continue
            if route.kind=='image' and spec.quality and not spec.quality_price_minor:continue
            before=deepcopy(row.contract)
            row.enabled=True;row.revision+=1
            s.add(CatalogChange(model_key=key,admin_user_id=u.id,revision=row.revision,before={**before,'preprod_enabled':False},after={**before,'preprod_enabled':True}))
            n+=1
        return n
