"""Standalone Pinterest service contract, never a trend or pasted public prompt.

The reviewed source flows use Nano Banana Pro / 2K; reference order is scene,
primary identity, optional same-person evidence. The private provider recipe
is injected only in isolated local contract tests, not published into a
client response or enabled by an environment flag. The dedicated MAX test
runtime exposes only the price-free configuration shape.
"""
import hashlib
import json
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, ValidationError
from sqlalchemy import select
from .image_dimensions import dimensions
from .db import CatalogModel, MediaObject
from .generation import GenerationInput, SubmitInput, VerifiedModel, GenerationDisabled, GenerationError
from .wallet import validate_key, validate_amount

MODEL='nano-banana-pro'
QUALITY='2K'
SERVICE='pinterest'
HEIGHT_MIN=120
HEIGHT_MAX=230
WEIGHT_MIN=30
WEIGHT_MAX=250
MAX_TOTAL=7
DEFAULT_RATIO='9:16'
MEASUREMENTS_MARKER='{{PINTEREST_MEASUREMENTS}}'


def preview_info(spec):
    limit=min(MAX_TOTAL,spec.max_refs) if 'image' in spec.modes and 'image' in spec.reference_kinds and QUALITY in spec.quality else 0
    return {'id':SERVICE,'title':'Pinterest AI','description':'Повторяй Pinterest-сцены со своей внешностью',
            'model':MODEL,'quality':QUALITY,'height_min_cm':HEIGHT_MIN,'height_max_cm':HEIGHT_MAX,
            'weight_min_kg':WEIGHT_MIN,'weight_max_kg':WEIGHT_MAX,'max_identity_angles':max(0,limit-2),
            'reference_limit':limit,'available':False,'preview_only':limit>=2,'price_credits':None}


class PinterestInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reference_ids:list[str]=Field(min_length=2,max_length=MAX_TOTAL)
    height_cm:int=Field(ge=HEIGHT_MIN,le=HEIGHT_MAX,strict=True)
    weight_kg:int=Field(ge=WEIGHT_MIN,le=WEIGHT_MAX,strict=True)

    @model_validator(mode='after')
    def unique_order(self):
        if len(set(self.reference_ids))!=len(self.reference_ids) or any(not 1<=len(i)<=36 for i in self.reference_ids):
            raise ValueError('Укажите разные фото сцены и внешности')
        return self


class PinterestSubmit(PinterestInput):
    confirmed:Literal[True]
    idempotency_key:str=Field(min_length=8,max_length=110)
    quote_revision:int=Field(ge=1,strict=True)
    quoted_minor:int=Field(ge=1,le=10**12,strict=True)


def matched_ratio(data,mime,ratios):
    if DEFAULT_RATIO not in ratios:raise GenerationDisabled('Формат Pinterest не подтверждён')
    try:
        # Match the source service using already-reviewed bounded header-only
        # dimensions: no re-encode or generic format rejection.
        size=dimensions(data,mime)
        if not size or min(size)<=0:return DEFAULT_RATIO
        target=size[0]/size[1]
        candidates=[(r,int(r.split(':')[0])/int(r.split(':')[1])) for r in ratios if ':' in r]
        return min(candidates,key=lambda item:abs(item[1]-target))[0] if candidates else DEFAULT_RATIO
    except (ValueError,TypeError,ZeroDivisionError):
        return DEFAULT_RATIO


class PinterestService:
    def __init__(self,store,generation,*,enabled=False,private_recipe=None):
        self.store=store;self.generation=generation;self.enabled=enabled
        self.private_recipe=private_recipe
        if enabled and (not isinstance(private_recipe,str) or not private_recipe.strip() or len(private_recipe)>15000 or private_recipe.count(MEASUREMENTS_MARKER)!=1):
            raise ValueError('Explicit private service recipe required')

    def _spec(self,s):
        if not self.enabled or not self.generation.enabled:raise GenerationDisabled('Запуск Pinterest пока недоступен')
        model=s.get(CatalogModel,MODEL)
        if not model or model.kind!='image' or not model.enabled or not self.store.model_allowed(model):raise GenerationDisabled('Модель Pinterest недоступна')
        try:spec=VerifiedModel.model_validate(model.contract.get('generation'))
        except ValidationError:raise GenerationDisabled('Контракт Pinterest не подтверждён') from None
        shape=preview_info(spec)
        if not shape['preview_only'] or 1 not in spec.counts or spec.pricing!='fixed' or spec.fixed_bundle_outputs is not None:
            raise GenerationDisabled('Контракт Pinterest не подтверждён')
        return model,spec,shape

    def info(self,s):
        model,spec,shape=self._spec(s)
        price=spec.quality_price_minor.get(QUALITY) if spec.quality_price_minor else model.contract.get('credits_minor')
        try:validate_amount(price)
        except ValueError:raise GenerationDisabled('Тариф Pinterest не задан') from None
        return {**shape,'available':True,'preview_only':False,'price_credits':price/100}

    def _params(self,s,user_id,data):
        _,spec,shape=self._spec(s)
        if len(data.reference_ids)>shape['reference_limit']:raise GenerationError('Слишком много ракурсов')
        media=dict(s.execute(select(MediaObject.id,MediaObject.kind).where(
            MediaObject.id.in_(data.reference_ids),MediaObject.user_id==user_id,MediaObject.purpose=='reference')).all())
        if any(media.get(i)!='image' for i in data.reference_ids):raise GenerationError('Референс недоступен')
        scene=s.execute(select(MediaObject.data,MediaObject.content_type).where(MediaObject.id==data.reference_ids[0],MediaObject.user_id==user_id,MediaObject.purpose=='reference')).one_or_none()
        if scene is None:raise GenerationError('Референс недоступен')
        ratio=matched_ratio(scene[0],scene[1],spec.options_for('aspect_ratio','image',len(data.reference_ids)))
        # Server-owned recipe, never supplied by a browser. Roles are embedded
        # in the hidden prompt; the Neironych multipart adapter preserves order.
        prompt=self.private_recipe.replace(MEASUREMENTS_MARKER,f'height {data.height_cm} cm, weight {data.weight_kg} kg')
        return GenerationInput(model=MODEL,prompt=prompt,mode='image',count=1,quality=QUALITY,aspect_ratio=ratio,reference_ids=data.reference_ids)

    def quote(self,user_id,data):
        with self.store.transaction() as s:
            params=self._params(s,user_id,data)
            return self.generation._quote_in(s,user_id,'image',params)

    def run(self,user_id,data):
        if not self.enabled or not self.generation.enabled:raise GenerationDisabled('Запуск Pinterest пока недоступен')
        key='pinterest:'+data.idempotency_key
        validate_key(key)
        fingerprint=hashlib.sha256(json.dumps({'service':SERVICE,'recipe_sha':hashlib.sha256(self.private_recipe.encode()).hexdigest(),
            **data.model_dump(exclude={'idempotency_key'})},sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        with self.store.transaction() as s:
            prior=self.generation.prior_in(s,user_id,key,fingerprint)
            if prior is not None:return self.generation._view(prior)
            inp=self._params(s,user_id,data)
            submit=SubmitInput(**inp.model_dump(),request_key=key,quote_revision=data.quote_revision,quoted_minor=data.quoted_minor)
            payload=inp.model_dump(mode='json',exclude_none=True)
            payload.update(service_id=SERVICE,reference_roles=['scene','identity']+['identity_evidence']*(len(data.reference_ids)-2),
                           height_cm=data.height_cm,weight_kg=data.weight_kg)
            return self.generation.admit_in(s,user_id,'image',submit,payload,fingerprint)
