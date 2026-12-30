"""Activate already verified, explicitly priced routes in the owner test DB."""
from copy import deepcopy
from sqlalchemy import select,update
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


def upgrade_happywan_ratios(store,config):
    """One explicit owner-only catalog upgrade; never changes prices/jobs.

    Deploy code supporting both immutable routes first. Quiesce generation
    and bot/quote admission, call using the old reviewed allowlist, then
    switch that explicit environment entry to the new route version.
    """
    from .preprod_runtime import Preprod
    if not isinstance(config,Preprod) or store.engine.dialect.name!='sqlite':
        raise ValueError('Dedicated owner preproduction required')
    legacy_spec,legacy=happywan_candidate(legacy=True)
    spec,route=happywan_candidate()
    with store.transaction() as s:
        user=s.get(User,config.owner_id)
        if not user or user.is_blocked or user.max_user_id!=config.owner_max_id or not s.get(CatalogAdmin,user.id):
            raise ValueError('Verified tester/admin required')
        row=s.scalar(select(CatalogModel).where(CatalogModel.key=='happywan').with_for_update())
        if row is None or not row.enabled:raise ValueError('Active HappyWan required')
        if row.contract.get('provider',{}).get('version')==route.version:return False
        changed=s.scalar(update(CatalogModel).where(CatalogModel.key==row.key,CatalogModel.revision==row.revision)
            .values(revision=CatalogModel.revision).returning(CatalogModel.key))
        if changed is None:raise ValueError('Catalog changed during upgrade')
        if config.runtime.routes.get(row.key)!=legacy or row.contract.get('provider')!={'upstream_model':legacy.upstream_model,'endpoint':legacy.endpoint,'version':legacy.version}:
            raise ValueError('Reviewed legacy route required')
        if s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==row.key,GenerationJob.status.not_in(('done','failed'))).limit(1)) is not None:
            raise ValueError('Quiesce unfinished HappyWan jobs before catalog upgrade')
        before=deepcopy(row.contract);prior=VerifiedModel.model_validate(before['generation'])
        expected=VerifiedModel.model_validate({**legacy_spec.model_dump(),'require_billed_duration':True})
        if prior.model_dump(exclude={'resolution_price_minor'})!=expected.model_dump(exclude={'resolution_price_minor'}) or set(prior.resolution_price_minor)!=set(expected.resolution_price_minor):
            raise ValueError('Unreviewed prior HappyWan capabilities')
        new=VerifiedModel.model_validate({**prior.model_dump(),'aspect_ratio':spec.aspect_ratio,'provider_route_version':route.version})
        row.contract={**before,'generation':new.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**before.get('candidate_evidence',{}),'route_version':route.version,'supersedes':legacy.version}}
        if not store.model_allowed(row):raise ValueError('Unreviewed ratio route')
        row.revision+=1;s.add(CatalogChange(model_key=row.key,admin_user_id=user.id,revision=row.revision,before=before,after=row.contract))
        return True


def upgrade_happywan_reference_total(store,config):
    """Owner-only v2 -> v3 upgrade after quote/worker quiescence.

    The explicit v2 route stays registered for historical jobs. No price, media
    or wallet data changes; the catalog revision invalidates stale quotes.
    """
    from .preprod_runtime import Preprod
    if not isinstance(config,Preprod) or store.engine.dialect.name!='sqlite':
        raise ValueError('Dedicated owner preproduction required')
    prior_spec,prior_route=happywan_candidate()
    spec,route=happywan_candidate(expanded=True)
    with store.transaction() as s:
        user=s.get(User,config.owner_id)
        if not user or user.is_blocked or user.max_user_id!=config.owner_max_id or not s.get(CatalogAdmin,user.id):
            raise ValueError('Verified tester/admin required')
        row=s.scalar(select(CatalogModel).where(CatalogModel.key=='happywan').with_for_update())
        if row is None or not row.enabled:raise ValueError('Active HappyWan required')
        if row.contract.get('provider',{}).get('version')==route.version:return False
        changed=s.scalar(update(CatalogModel).where(CatalogModel.key==row.key,CatalogModel.revision==row.revision)
            .values(revision=CatalogModel.revision).returning(CatalogModel.key))
        if changed is None:raise ValueError('Catalog changed during upgrade')
        if config.runtime.routes.get(row.key)!=prior_route or row.contract.get('provider')!={'upstream_model':prior_route.upstream_model,'endpoint':prior_route.endpoint,'version':prior_route.version}:
            raise ValueError('Reviewed v2 route required')
        if s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==row.key,GenerationJob.status.not_in(('done','failed'))).limit(1)) is not None:
            raise ValueError('Quiesce unfinished HappyWan jobs before catalog upgrade')
        before=deepcopy(row.contract);prior=VerifiedModel.model_validate(before['generation'])
        expected=VerifiedModel.model_validate({**prior_spec.model_dump(),'require_billed_duration':True})
        if prior.model_dump(exclude={'resolution_price_minor'})!=expected.model_dump(exclude={'resolution_price_minor'}) or set(prior.resolution_price_minor)!=set(expected.resolution_price_minor):
            raise ValueError('Unreviewed prior HappyWan capabilities')
        new=VerifiedModel.model_validate({**prior.model_dump(),'max_refs':spec.max_refs,'provider_route_version':route.version})
        row.contract={**before,'generation':new.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**before.get('candidate_evidence',{}),'route_version':route.version,'supersedes':prior_route.version}}
        if not store.model_allowed(row):raise ValueError('Unreviewed expanded reference route')
        row.revision+=1;s.add(CatalogChange(model_key=row.key,admin_user_id=user.id,revision=row.revision,before=before,after=row.contract))
        return True


def upgrade_happywan_edit(store,config):
    """Owner-only v3 -> v4 upgrade after quote/worker quiescence.

    The explicit v3 route stays registered for historical jobs. No price, media
    or wallet data changes; the catalog revision invalidates stale quotes.
    """
    from .preprod_runtime import Preprod
    if not isinstance(config,Preprod) or store.engine.dialect.name!='sqlite':
        raise ValueError('Dedicated owner preproduction required')
    prior_spec,prior_route=happywan_candidate(expanded=True)
    spec,route=happywan_candidate(expanded=True,edit=True)
    with store.transaction() as s:
        user=s.get(User,config.owner_id)
        if not user or user.is_blocked or user.max_user_id!=config.owner_max_id or not s.get(CatalogAdmin,user.id):
            raise ValueError('Verified tester/admin required')
        row=s.scalar(select(CatalogModel).where(CatalogModel.key=='happywan').with_for_update())
        if row is None or not row.enabled:raise ValueError('Active HappyWan required')
        if row.contract.get('provider',{}).get('version')==route.version:return False
        changed=s.scalar(update(CatalogModel).where(CatalogModel.key==row.key,CatalogModel.revision==row.revision)
            .values(revision=CatalogModel.revision).returning(CatalogModel.key))
        if changed is None:raise ValueError('Catalog changed during upgrade')
        if config.runtime.routes.get(row.key)!=prior_route or row.contract.get('provider')!={'upstream_model':prior_route.upstream_model,'endpoint':prior_route.endpoint,'version':prior_route.version}:
            raise ValueError('Reviewed v3 route required')
        if s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==row.key,GenerationJob.status.not_in(('done','failed'))).limit(1)) is not None:
            raise ValueError('Quiesce unfinished HappyWan jobs before catalog upgrade')
        before=deepcopy(row.contract);prior=VerifiedModel.model_validate(before['generation'])
        expected=VerifiedModel.model_validate({**prior_spec.model_dump(),'require_billed_duration':True})
        if prior.model_dump(exclude={'resolution_price_minor'})!=expected.model_dump(exclude={'resolution_price_minor'}) or set(prior.resolution_price_minor)!=set(expected.resolution_price_minor):
            raise ValueError('Unreviewed prior HappyWan capabilities')
        new=VerifiedModel.model_validate({**prior.model_dump(),'modes':spec.modes,'aspect_ratio_modes':spec.aspect_ratio_modes,'provider_route_version':route.version})
        row.contract={**before,'generation':new.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**before.get('candidate_evidence',{}),'route_version':route.version,'supersedes':prior_route.version}}
        if not store.model_allowed(row):raise ValueError('Unreviewed edit route')
        row.revision+=1;s.add(CatalogChange(model_key=row.key,admin_user_id=user.id,revision=row.revision,before=before,after=row.contract))
        return True


def upgrade_seedance25_audio(store,config):
    """Owner-only image-v2 -> photo/audio-v3, preserving existing rates."""
    from .preprod_runtime import Preprod
    from .omni_candidates import advanced_candidates,seedance25_audio_candidate
    from .seedance_audio import MODEL_KEY
    if not isinstance(config,Preprod) or store.engine.dialect.name!='sqlite':
        raise ValueError('Dedicated owner preproduction required')
    _,prior_spec,prior_route=advanced_candidates()[MODEL_KEY]
    _,spec,route=seedance25_audio_candidate()
    with store.transaction() as s:
        user=s.get(User,config.owner_id)
        if not user or user.is_blocked or user.max_user_id!=config.owner_max_id or not s.get(CatalogAdmin,user.id):
            raise ValueError('Verified tester/admin required')
        row=s.scalar(select(CatalogModel).where(CatalogModel.key==MODEL_KEY).with_for_update())
        if row is None or not row.enabled:raise ValueError('Active Seedance 2.5 required')
        if row.contract.get('provider',{}).get('version')==route.version:return False
        changed=s.scalar(update(CatalogModel).where(CatalogModel.key==row.key,CatalogModel.revision==row.revision)
            .values(revision=CatalogModel.revision).returning(CatalogModel.key))
        if changed is None:raise ValueError('Catalog changed during upgrade')
        if config.runtime.routes.get(row.key)!=prior_route or row.contract.get('provider')!={'upstream_model':prior_route.upstream_model,'endpoint':prior_route.endpoint,'version':prior_route.version}:
            raise ValueError('Reviewed image-only route required')
        if s.scalar(select(GenerationJob.id).where(GenerationJob.model_key==row.key,GenerationJob.status.not_in(('done','failed'))).limit(1)) is not None:
            raise ValueError('Quiesce unfinished Seedance 2.5 jobs before catalog upgrade')
        before=deepcopy(row.contract);prior=VerifiedModel.model_validate(before['generation'])
        if prior.model_dump(exclude={'resolution_price_minor'})!=prior_spec.model_dump(exclude={'resolution_price_minor'}) or set(prior.resolution_price_minor)!=set(prior_spec.resolution_price_minor):
            raise ValueError('Unreviewed prior Seedance 2.5 capabilities')
        new=VerifiedModel.model_validate({**spec.model_dump(),'resolution_price_minor':prior.resolution_price_minor})
        row.contract={**before,'generation':new.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**before.get('candidate_evidence',{}),'route_version':route.version,'supersedes':prior_route.version,'notes':'Photo and MP3/WAV audio; exact selected output receipt. Video input/edit/extend/draft closed.'}}
        if not store.model_allowed(row):raise ValueError('Unreviewed audio route')
        row.revision+=1;s.add(CatalogChange(model_key=row.key,admin_user_id=user.id,revision=row.revision,before=before,after=row.contract))
        return True
