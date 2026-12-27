"""Owner-only, separate SQLite preproduction admission.

Never affects the default production worker or enables a payment merchant.
The allowlist is configured after account/catalog and upload-host review.
"""
from dataclasses import dataclass
from sqlalchemy import select
from .db import User, CatalogAdmin, CatalogModel
from .generation_runtime import GenerationRuntime
from .model_policy import NeironychOnly


@dataclass(frozen=True)
class Preprod:
    owner_max_id: int
    owner_id: int
    runtime: GenerationRuntime


def configuration(store, env):
    if env.get('MAX_DEDICATED_TEST_RUNTIME')!='1' or env.get('MAX_DEDICATED_PREPROD')!='1':
        raise ValueError('Dedicated preproduction is not explicitly enabled')
    if store.engine.dialect.name!='sqlite' or not str(store.engine.url.database).startswith('/data/'):
        raise ValueError('Dedicated private /data SQLite database required')
    owner=env.get('MAX_PREPROD_OWNER_MAX_ID','')
    if not owner.isdecimal() or not 1<=int(owner)<2**63:raise ValueError('Explicit tester identity required')
    runtime=GenerationRuntime.from_env(env)
    if not runtime.dispatch_ready or not runtime.recovery_ready:
        raise ValueError('Exact reviewed route, storage and recovery configuration required')
    store.model_policy=NeironychOnly()
    with store.transaction() as s:
        user=s.scalar(select(User).where(User.max_user_id==int(owner),User.is_blocked.is_(False)))
        if not user or not s.get(CatalogAdmin,user.id):raise ValueError('Verified existing MAX tester/admin required')
        for row in s.scalars(select(CatalogModel).where(CatalogModel.enabled.is_(True))):
            route=runtime.routes.get(row.key)
            if not route or not store.model_allowed(row) or row.contract['provider']['version']!=route.version:
                raise ValueError('Active catalog outside reviewed preproduction scope')
        return Preprod(int(owner),user.id,runtime)
