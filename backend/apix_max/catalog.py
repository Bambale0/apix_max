"""Independent, disabled-by-default catalog and audited price configuration."""
from contextlib import nullcontext
import json
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select, update
from .generation import VerifiedModel
from .db import CatalogAdmin, CatalogCard, CatalogChange, CatalogModel, CreditPlan, Store, User

SEED = Path(__file__).with_name('data') / 'catalog_seed.json'
KINDS = ('image','video','music')
PLANS = [
    ('credits_15','мини',1500,15000), ('credits_25','старт',2500,25000),
    ('credits_50','оптимальный',5000,50000), ('credits_100_999','профи',10000,100000),
    ('credits_200','студия',20000,190000), ('credits_500','вип',50000,450000),
]

class Variant(BaseModel):
    model_config=ConfigDict(extra='forbid')
    key: str=Field(min_length=1,max_length=128)
    kind: str
    display_name: str=Field(min_length=1,max_length=256)
    credits_minor: int=Field(ge=0,le=10**12,strict=True)
    modes: list[str]

class PriceChange(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision: int=Field(ge=1,strict=True)
    credits_minor: int=Field(ge=0,le=10**12,strict=True)
    quality_price_minor:dict[str,StrictInt]|None=None
    resolution_price_minor:dict[str,StrictInt]|None=None

class CatalogConflict(ValueError):
    pass

class CatalogDenied(ValueError):
    pass


def load_seed():
    value=json.loads(SEED.read_text())
    if value.get('schema_version')!=1 or set(value['cards'])!=set(KINDS):
        raise ValueError('Unknown catalog seed contract')
    variants=[Variant.model_validate(v) for v in value['variants']]
    if len(variants)!=len({v.key for v in variants}) or any(v.kind not in KINDS or not set(v.modes)<={'text','image','video','audio'} for v in variants):
        raise ValueError('Invalid model catalog')
    return value['cards'],variants

class Catalog:
    def __init__(self,store:Store,*,preprod_context=None): self.store=store; self.preprod_context=preprod_context

    def seed(self):
        cards,variants=load_seed()
        with self.store.transaction() as s:
            for kind,names in cards.items():
                for position,name in enumerate(names):
                    s.execute(self.store.insert(CatalogCard).values(kind=kind,display_name=name,position=position)
                        .on_conflict_do_nothing(index_elements=[CatalogCard.kind,CatalogCard.display_name]))
            for v in variants:
                contract={'display_name':v.display_name,'credits_minor':v.credits_minor,'credits':v.credits_minor/100,
                          'modes':v.modes,'available_in_studio':False}
                s.execute(self.store.insert(CatalogModel).values(key=v.key,kind=v.kind,contract=contract,enabled=False,revision=1)
                    .on_conflict_do_nothing(index_elements=[CatalogModel.key]))
            from .extra_candidates import candidates,pending_contract
            extras=candidates()
            for i,(key,(label,_,route,_,_)) in enumerate(extras.items()):
                s.execute(self.store.insert(CatalogCard).values(kind=route.kind,display_name=label,position=len(cards[route.kind])+i)
                    .on_conflict_do_nothing(index_elements=[CatalogCard.kind,CatalogCard.display_name]))
                s.execute(self.store.insert(CatalogModel).values(key=key,kind=route.kind,contract=pending_contract(key),enabled=False,revision=1)
                    .on_conflict_do_nothing(index_elements=[CatalogModel.key]))
            for position,(key,label,credits,price) in enumerate(PLANS):
                s.execute(self.store.insert(CreditPlan).values(key=key,label=label,credits_minor=credits,
                    price_rub_minor=price,enabled=False,position=position).on_conflict_do_nothing(index_elements=[CreditPlan.key]))
        return {'cards':sum(map(len,cards.values()))+len(extras),'variants':len(variants)+len(extras),'plans':len(PLANS)}

    def summary_in(self,s):
        result={kind:[] for kind in KINDS}
        if self.store.model_policy is not None:
            rows=s.scalars(select(CatalogModel).where(CatalogModel.kind.in_(KINDS)).order_by(CatalogModel.kind,CatalogModel.key)).all()
            for row in rows:
                if row.key in self.store.model_policy.base_keys and self.store.model_listed(row) and row.contract['display_name'] not in result[row.kind]:result[row.kind].append(row.contract['display_name'])
            return result
        rows=s.scalars(select(CatalogCard).order_by(CatalogCard.kind,CatalogCard.position)).all()
        for row in rows: result[row.kind].append(row.display_name)
        return result

    def summary(self):
        with self.store.transaction() as s:return self.summary_in(s)

    def reference(self,*,generation_enabled=False):
        with self.store.transaction() as s:
            rows=s.scalars(select(CatalogModel).order_by(CatalogModel.kind,CatalogModel.key)).all()
            return [{'key':r.key,'kind':r.kind,'display_name':r.contract['display_name'],
                     'credits_minor':r.contract['credits_minor'],'modes':r.contract['modes'],
                     'available':bool(generation_enabled and self.store.model_policy is not None and r.enabled and self.store.model_allowed(r)),'revision':r.revision} for r in rows if self.store.model_listed(r)]

    def active_plans(self):
        # Checkout is closed until a separate merchant and reconciliation are reviewed.
        return []

    def grant_local_admin(self,max_user_id:int):
        if self.store.engine.dialect.name!='sqlite':
            raise CatalogDenied('Local admin grant only; production provisioning is separate')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if user is None or user.is_blocked: raise CatalogDenied('User unavailable')
            s.execute(self.store.insert(CatalogAdmin).values(user_id=user.id).on_conflict_do_nothing(index_elements=[CatalogAdmin.user_id]))

    def granted(self,actor_id):
        with self.store.transaction() as s:
            return s.get(CatalogAdmin,actor_id) is not None

    def admin_list(self,actor_id):
        with self.store.transaction() as s:
            if s.get(CatalogAdmin,actor_id) is None: raise CatalogDenied('Permission denied')
            rows=s.scalars(select(CatalogModel).order_by(CatalogModel.kind,CatalogModel.key)).all()
            return [{'key':r.key,'kind':r.kind,'contract':r.contract,'enabled':r.enabled,'revision':r.revision} for r in rows if self.store.model_listed(r)]

    def change_price(self,actor_id,key,change:PriceChange,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            if s.get(CatalogAdmin,actor_id) is None: raise CatalogDenied('Permission denied')
            row=s.get(CatalogModel,key)
            if row is None or not self.store.model_listed(row) or row.revision!=change.expected_revision: raise CatalogConflict('Catalog changed or missing')
            before=dict(row.contract)
            after={**before,'credits_minor':change.credits_minor,'credits':change.credits_minor/100}
            spec=before.get('generation')
            if before.get('pending_price'):
                from .extra_candidates import candidates,pending_contract,priced_contract
                entry=candidates().get(key)
                if entry is None or row.enabled or before!=pending_contract(key):raise CatalogConflict('Контракт требует проверки')
                dimension=entry[3];proposed=getattr(change,dimension)
                other='resolution_price_minor' if dimension=='quality_price_minor' else 'quality_price_minor'
                if not proposed or getattr(change,other) is not None or min(proposed.values())!=change.credits_minor:
                    raise CatalogConflict('Укажите все тарифы и минимальную цену')
                try:after=priced_contract(key,proposed)
                except ValueError as exc:raise CatalogConflict('Недопустимый тариф') from exc
            elif isinstance(spec,dict):
                new_spec=dict(spec)
                for dimension in ('quality_price_minor','resolution_price_minor'):
                    former=spec.get(dimension) or {}
                    proposed=getattr(change,dimension)
                    if former and (proposed is None or set(proposed)!=set(former) or not proposed or min(proposed.values())!=change.credits_minor):
                        raise CatalogConflict('Укажите все тарифы и минимальную цену')
                    if not former and proposed is not None:raise CatalogConflict('Нет подтверждённого измерения тарифа')
                    if former:new_spec[dimension]=proposed
                try:VerifiedModel.model_validate(new_spec)
                except ValueError as exc:raise CatalogConflict('Недопустимый тариф') from exc
                after['generation']=new_spec
            elif change.quality_price_minor is not None or change.resolution_price_minor is not None:
                raise CatalogConflict('Контракт не подтверждён')
            revision=row.revision+1
            enable=row.enabled
            if self.preprod_context and actor_id==self.preprod_context.owner_id and before.get('pending_price'):
                provider=after.get('provider',{});route=self.preprod_context.runtime.routes.get(key)
                enable=bool(route and route.version==provider.get('version') and route.kind==row.kind)
            result=s.scalar(update(CatalogModel).where(CatalogModel.key==key,CatalogModel.revision==change.expected_revision)
                         .values(contract=after,revision=revision,enabled=enable).returning(CatalogModel.key))
            if result is None: raise CatalogConflict('Catalog changed')
            s.add(CatalogChange(model_key=key,admin_user_id=actor_id,revision=revision,before=before,after=after))
            return {'key':key,'revision':revision,'contract':after,'enabled':enable}
