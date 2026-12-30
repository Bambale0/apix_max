"""MAX-only generation intent, quote, durable job and wallet settlement.

No network provider is registered by default. Tests inject a synthetic adapter.
Incomplete model contracts and foreign media fail closed. No paid calls here.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import uuid
from typing import Literal, Protocol
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator, StrictInt
from sqlalchemy import and_, false, func, or_, select, true, update
from .db import CatalogModel, GenerationJob, MarketTaskClaim, MediaObject, Store, User
from .wallet import Wallet, validate_key, validate_amount, WalletConflict
from .media import MediaStore, MediaError, MediaMissing, Output, StreamedOutput, MAX_MEDIA_BYTES, native_video_result_limit, native_image_result_limit
from .reference_policy import ReferencePolicy
from .image_dimensions import minimum_dimensions
from .private_recipe import is_service_recipe
from .seedance_audio import VERSION as SEEDANCE_AUDIO_VERSION, verify_audio
from .happywan_billing import POLICY, round_reserve, actual_cost, REFERENCE_TOTAL_VERSION, REFERENCE_LIMITS, REFERENCE_TOTAL_BYTES, EDIT_VERSION, EDIT_OUTPUT_CAP_US

Kind = Literal['image', 'video', 'music', 'analysis', 'assistant']

class GenerationError(ValueError):
    pass
class GenerationDisabled(GenerationError):
    pass
class GenerationConflict(GenerationError):
    pass
class QuoteChanged(GenerationConflict):
    pass
class GenerationMissing(GenerationError):
    pass

class VerifiedModel(BaseModel):
    model_config=ConfigDict(extra='forbid')
    verified: Literal[True]
    modes: list[Literal['text','image','video','audio','edit']]
    counts: list[int]
    max_prompt: int = Field(ge=1,le=20000,strict=True)
    max_refs: int = Field(ge=0,le=70,strict=True)
    reference_kinds: list[Literal['image','video','audio','file']]
    reference_content_types: list[Literal['image/jpeg','image/png','image/webp']] = Field(default_factory=list)
    generate_audio_option: bool = False
    require_billed_duration: bool = False
    reject_reference_markers: bool = False
    sponsored_actor_limit: int = Field(default=0,ge=0,le=100,strict=True)
    sponsored_global_limit: int = Field(default=0,ge=0,le=10000,strict=True)
    reference_limits: dict[str,StrictInt] = Field(default_factory=dict)
    reference_policy: ReferencePolicy | None = None
    max_reference_bytes: int | None = Field(default=None,ge=1,le=256*1024*1024,strict=True)
    pricing: Literal['fixed','per_second','per_second_with_video_refs']
    fixed_bundle_outputs: int|None=Field(default=None,ge=2,le=4,strict=True)
    task_price_for_counts: bool=False
    provider_route_version: str | None = Field(default=None,max_length=128)
    aspect_ratio: list[str] = Field(default_factory=list)
    aspect_ratio_modes: list[Literal['text','image','video','audio']] = Field(default_factory=list)
    quality_by_mode: dict[str,list[str]] = Field(default_factory=dict)
    reference_max_file_bytes: int|None=Field(default=None,ge=1,le=20*1024*1024,strict=True)
    reference_min_dimension: int|None=Field(default=None,ge=1,le=4096,strict=True)
    reference_max_aspect_milli: int|None=Field(default=None,ge=1000,le=10000,strict=True)
    aspect_ratio_min_refs: int=Field(default=0,ge=0,le=50,strict=True)
    quality: list[str] = Field(default_factory=list)
    resolution: list[str] = Field(default_factory=list)
    duration: list[int] = Field(default_factory=list)
    quality_price_minor: dict[str,StrictInt] = Field(default_factory=dict)
    resolution_price_minor: dict[str,StrictInt] = Field(default_factory=dict)

    def options_for(self,name,mode,refs):
        if mode=='edit' and name in ('duration','aspect_ratio'):return []
        choices=getattr(self,name)
        if name=='aspect_ratio' and ((self.aspect_ratio_modes and mode not in self.aspect_ratio_modes) or (self.aspect_ratio_min_refs and refs<self.aspect_ratio_min_refs)):return []
        if name=='quality' and self.quality_by_mode:return self.quality_by_mode.get(mode,[])
        return choices

    @model_validator(mode='after')
    def tier_contract(self):
        if ('edit' in self.modes)!=(self.provider_route_version==EDIT_VERSION):raise ValueError('Unreviewed edit mode')
        if self.max_refs>50 or self.provider_route_version in (REFERENCE_TOTAL_VERSION,EDIT_VERSION):
            if (self.provider_route_version not in (REFERENCE_TOTAL_VERSION,EDIT_VERSION) or self.max_refs!=70 or self.reference_limits!=REFERENCE_LIMITS
                or set(self.reference_kinds)!=set(REFERENCE_LIMITS) or self.max_reference_bytes!=REFERENCE_TOTAL_BYTES
                or self.pricing!='per_second_with_video_refs' or self.reference_policy is not None):
                raise ValueError('Expanded reference contract is HappyWan only')
        if self.aspect_ratio_modes and (not self.aspect_ratio or not set(self.aspect_ratio_modes)<=set(self.modes)):raise ValueError('Invalid ratio modes')
        if self.quality_by_mode and (set(self.quality_by_mode)!=set(self.modes) or any(not opts or not set(opts)<=set(self.quality) for opts in self.quality_by_mode.values())):raise ValueError('Invalid mode quality')
        if self.reference_max_aspect_milli and not self.reference_min_dimension:raise ValueError('Aspect limit requires photo dimensions')
        if self.reference_min_dimension and (self.reference_kinds!=['image'] or not self.reference_content_types or not self.reference_max_file_bytes):raise ValueError('Invalid image dimensions contract')
        if self.aspect_ratio_min_refs and (self.aspect_ratio_min_refs<2 or self.aspect_ratio_min_refs>self.max_refs or not self.aspect_ratio or self.modes!=['image']):raise ValueError('Invalid conditional aspect ratio')
        if self.fixed_bundle_outputs is not None and (self.pricing!='fixed' or self.counts!=[self.fixed_bundle_outputs] or self.duration or self.sponsored_actor_limit or self.sponsored_global_limit):raise ValueError('Invalid fixed output bundle')
        if self.task_price_for_counts and (self.pricing!='fixed' or self.fixed_bundle_outputs is not None or len(self.counts)<2 or self.counts!=sorted(set(self.counts)) or any(n not in (1,2,3,4) for n in self.counts) or self.duration or self.sponsored_actor_limit or self.sponsored_global_limit):raise ValueError('Invalid variable task price')
        if bool(self.sponsored_actor_limit)!=bool(self.sponsored_global_limit) or self.sponsored_actor_limit>self.sponsored_global_limit:raise ValueError('Invalid sponsored quota')
        if any(k not in self.reference_kinds or not 1<=v<=self.max_refs for k,v in self.reference_limits.items()):raise ValueError('Invalid reference limits')
        if self.reference_content_types and (self.reference_kinds!=['image'] or not self.max_refs):raise ValueError('Photo content types require an image-only contract')
        if self.reference_policy is not None:
            p=self.reference_policy
            if p.limits!=self.reference_limits or set(p.limits)!=set(self.reference_kinds) or p.total!=self.max_refs or p.max_bytes!=self.max_reference_bytes or self.reject_reference_markers:
                raise ValueError('Reference policy differs from model bounds')
        if self.pricing=='per_second_with_video_refs' and ('video' not in self.reference_kinds or not self.duration):raise ValueError('Video duration contract required')
        if self.require_billed_duration and (self.pricing not in ('per_second','per_second_with_video_refs') or not self.duration):raise ValueError('Explicit duration proof requires a timed price')
        if self.quality_price_minor and self.resolution_price_minor:
            raise ValueError('Ambiguous price dimensions')
        for prices,options in ((self.quality_price_minor,self.quality),(self.resolution_price_minor,self.resolution)):
            if prices and (set(prices)!=set(options) or any(type(v) is not int or not 1<=v<=10**12 for v in prices.values())):
                raise ValueError('Incomplete tier prices')
        return self

class ConversationTurn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    role: Literal['user','assistant']
    content: str=Field(min_length=1,max_length=4000)

class GenerationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=20000)
    mode: Literal['text','image','video','audio','edit'] = 'text'
    count: int = Field(default=1, ge=1, le=4, strict=True)
    duration: int | None = Field(default=None, ge=1, le=120, strict=True)
    aspect_ratio: str | None = Field(default=None, max_length=24)
    quality: str | None = Field(default=None, max_length=32)
    resolution: str | None = Field(default=None, max_length=32)
    # Owner-owned opaque references only. The separate upload slice will bind them.
    reference_ids: list[str] = Field(default_factory=list, max_length=70)
    generate_audio: bool | None = Field(default=None,strict=True)
    conversation: list[ConversationTurn] | None = Field(default=None,max_length=10)

    @model_validator(mode='after')
    def extended_reference_scope(self):
        if self.model!='happywan' and self.mode=='edit':raise ValueError('Edit mode is HappyWan only')
        if self.model!='happywan' and len(self.reference_ids)>50:raise ValueError('Reference limit exceeded')
        return self

class SubmitInput(GenerationInput):
    request_key: str = Field(min_length=1,max_length=128)
    quote_revision: int = Field(ge=1,strict=True)
    quoted_minor: int = Field(ge=0,le=10**12,strict=True)

@dataclass(frozen=True)
class Quote:
    revision: int
    cost_minor: int
    balance_minor: int
    provider_route_version: str | None = None
    billable_duration_us: int | None = None
    unit_price_minor: int | None = None

@dataclass(frozen=True)
class ProviderOutcome:
    # rejected means provider definitively did not accept/charge. An ambiguous
    # failure must be unknown, never refunded and blindly resubmitted.
    state: Literal['accepted','done','rejected','unknown']
    task_id: str | None = None
    result: dict | None = None
    media: tuple[Output | StreamedOutput, ...] = ()
    billed_duration_us: int | None = None

class Provider(Protocol):
    def submit(self, *, request_key: str, actor_id: int, kind: Kind, payload: dict) -> ProviderOutcome: ...
    def poll(self, *, task_id: str, request_key: str, actor_id: int, payload: dict | None = None) -> ProviderOutcome: ...
    def recover(self, *, request_key: str, actor_id: int, kind: Kind, payload: dict) -> ProviderOutcome: ...

class GenerationService:
    def __init__(self,store:Store,*,enabled:bool=False,route_scope=None,owner_scope=None,video_result_max_bytes=MAX_MEDIA_BYTES,image_result_max_bytes=MAX_MEDIA_BYTES):
        self.store=store; self.wallet=Wallet(store); self.media=MediaStore(store); self.enabled=enabled
        self.video_result_max_bytes=native_video_result_limit(video_result_max_bytes)
        self.image_result_max_bytes=native_image_result_limit(image_result_max_bytes)
        if max(self.video_result_max_bytes,self.image_result_max_bytes)>MAX_MEDIA_BYTES and (owner_scope is None or store.engine.dialect.name!='sqlite'):raise ValueError('Large video results require dedicated owner SQLite runtime')
        # None retains the isolated service/test behavior. Every external
        # worker must supply an explicit (key, kind, immutable route version)
        # set; an empty set never claims or modifies any job.
        self.owner_scope=owner_scope
        if owner_scope is not None and (type(owner_scope) is not int or owner_scope<1):raise ValueError("Invalid owner scope")
        self.route_scope=None if route_scope is None else frozenset(route_scope)
        if self.route_scope is not None and (len(self.route_scope)>64 or any(not isinstance(x,tuple) or len(x)!=3 or any(not isinstance(v,str) or not 1<=len(v)<=128 for v in x) for x in self.route_scope)):
            raise ValueError('Invalid worker route scope')

    def _worker_scope(self):
        actor=true() if self.owner_scope is None else GenerationJob.user_id==self.owner_scope
        if self.route_scope is None:return actor
        if not self.route_scope:return false()
        return and_(actor,or_(*(and_(GenerationJob.model_key==key,GenerationJob.kind==kind,
            GenerationJob.payload['model'].as_string()==key,GenerationJob.payload['provider_route_version'].as_string()==version)
            for key,kind,version in sorted(self.route_scope))))

    def _quote_in(self,s,user_id,kind,params,*,lock=False):
        if not self.enabled or self.owner_scope is not None and user_id!=self.owner_scope: raise GenerationDisabled('Генерация пока недоступна')
        model=s.scalar(select(CatalogModel).where(CatalogModel.key==params.model).with_for_update(read=getattr(params,"quoted_minor",1)>0) if lock else select(CatalogModel).where(CatalogModel.key==params.model))
        if model is None or model.kind!=kind or not model.enabled or not self.store.model_allowed(model):
            raise GenerationDisabled('Модель пока недоступна')
        try:
            spec=VerifiedModel.model_validate(model.contract.get('generation'));config=spec.model_dump()
        except ValidationError as exc:raise GenerationDisabled('Контракт модели не подтверждён') from exc
        if self.route_scope is not None and (model.key,kind,spec.provider_route_version) not in self.route_scope:raise GenerationDisabled('Модель пока недоступна')
        if (config['fixed_bundle_outputs'] is not None or config['task_price_for_counts']) and kind!='image':raise GenerationError('Неподдерживаемый пакет результатов')
        if params.mode=='edit' and (model.key!='happywan' or config['provider_route_version']!=EDIT_VERSION):raise GenerationError('Редактирование пока недоступно')
        if params.mode not in config.get('modes',[]) or params.count not in config.get('counts',[]):
            raise GenerationError('Неподдерживаемые параметры')
        if not params.prompt.strip(): raise GenerationError('Введите промпт')
        if params.conversation is not None and (kind!='assistant' or len(params.prompt)+sum(len(t.content) for t in params.conversation)>20000):raise GenerationError('Недопустимый контекст диалога')
        if len(params.prompt)>config.get('max_prompt',0): raise GenerationError('Промпт слишком длинный')
        if config['reject_reference_markers'] and '@' in params.prompt:raise GenerationError('Промпт содержит ссылку на недоступный материал')
        if params.generate_audio is not None and not config['generate_audio_option']:raise GenerationError('Управление звуком не поддерживается')
        for name,value in [('aspect_ratio',params.aspect_ratio),('quality',params.quality),('resolution',params.resolution),('duration',params.duration)]:
            choices=spec.options_for(name,params.mode,len(params.reference_ids))
            if (choices and value not in choices) or (not choices and value is not None):
                raise GenerationError('Неподдерживаемый параметр: '+name)
        ids=params.reference_ids
        if (len(ids)>50 and model.key!='happywan') or len(ids)>config.get('max_refs',0) or (params.mode!='text' and not ids) or (params.mode=='text' and ids):
            raise GenerationError('Недопустимое число референсов')
        extra_us=0
        measured_refs=[]
        if ids:
            rows={key:(kind,size,duration,mime) for key,kind,size,duration,mime in s.execute(select(MediaObject.id,MediaObject.kind,MediaObject.size_bytes,MediaObject.duration_us,MediaObject.content_type).where(
                MediaObject.id.in_(ids),MediaObject.user_id==user_id,MediaObject.purpose=='reference'))}
            total=0
            counts={}
            for media_id in ids:
                if media_id not in rows:raise GenerationError('Референс недоступен')
                media_kind,media_size,measured_us,mime=rows[media_id]
                if config['provider_route_version']==SEEDANCE_AUDIO_VERSION and media_kind=='audio':
                    prefix=s.scalar(select(func.substr(MediaObject.data,1,12)).where(MediaObject.id==media_id,MediaObject.user_id==user_id,MediaObject.purpose=='reference'))
                    try:verify_audio(mime,media_size,prefix)
                    except ValueError as exc:raise GenerationError(str(exc)) from exc
                if config['reference_content_types'] and mime not in config['reference_content_types']:raise GenerationError('Эта модель не принимает формат референса')
                if config['reference_max_file_bytes'] and media_size>config['reference_max_file_bytes']:raise GenerationError('Размер фото превышает лимит модели')
                measured_refs.append((media_kind,media_size,measured_us))
                if media_kind not in config.get('reference_kinds',[]):raise GenerationError('Тип референса не поддерживается')
                counts[media_kind]=counts.get(media_kind,0)+1
                if media_kind in config['reference_limits'] and counts[media_kind]>config['reference_limits'][media_kind]:raise GenerationError('Превышен лимит референсов этого типа')
                if config['pricing']=='per_second_with_video_refs' and media_kind=='video':
                    if type(measured_us) is not int or measured_us<=0:raise GenerationError('Не удалось измерить длительность видеореференса')
                    extra_us+=measured_us
                total+=media_size
            if config['reference_limits'] and ('video' if params.mode=='edit' else params.mode) not in counts:raise GenerationError('Режим не совпадает с референсами')
            if config['max_reference_bytes'] is not None and total>config['max_reference_bytes']:
                raise GenerationError('Общий размер референсов превышает лимит')
            if config['reference_min_dimension']:
                for mid in set(ids):
                    data=s.scalar(select(MediaObject.data).where(MediaObject.id==mid,MediaObject.user_id==user_id,MediaObject.purpose=='reference'))
                    if data is None or len(data)!=rows[mid][1] or not minimum_dimensions(data,rows[mid][3],config['reference_min_dimension'],config['reference_max_aspect_milli']):raise GenerationError('Размеры фото не соответствуют требованиям модели')
        if config['reference_policy'] is not None:
            try:ReferencePolicy.model_validate(config['reference_policy']).check(mode=params.mode,prompt=params.prompt,duration=params.duration,refs=measured_refs)
            except ValueError as exc:raise GenerationError(str(exc)) from exc
        unit=model.contract.get('credits_minor')
        if config['quality_price_minor']:unit=config['quality_price_minor'].get(params.quality)
        if config['resolution_price_minor']:unit=config['resolution_price_minor'].get(params.resolution)
        sponsored=type(unit) is int and unit==0 and kind in ('assistant','analysis') and config['pricing']=='fixed' and params.count==1 and config['sponsored_actor_limit']>0
        if sponsored:
            # Admission holds the model write lock; count all jobs, including
            # failures and ambiguous outcomes, to cap sponsored spend.
            today=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
            q=select(func.count(GenerationJob.id)).where(GenerationJob.model_key==model.key,GenerationJob.cost_minor==0,GenerationJob.created_at>=today)
            if s.scalar(q)>=config['sponsored_global_limit'] or s.scalar(q.where(GenerationJob.user_id==user_id))>=config['sponsored_actor_limit']:
                raise GenerationDisabled('Бесплатный лимит исчерпан. Попробуйте завтра.')
        else:
            try: validate_amount(unit)
            except ValueError as exc: raise GenerationDisabled('Стоимость неизвестна') from exc
        billable_us=None; settlement_rate=None
        if config.get('pricing')=='fixed': cost=unit if config['fixed_bundle_outputs'] is not None or config['task_price_for_counts'] else unit*params.count
        elif config.get('pricing')=='per_second' and params.duration:
            cost=unit*params.duration*params.count
            if config['require_billed_duration']:billable_us=params.duration*1_000_000*params.count
        elif config.get('pricing')=='per_second_with_video_refs' and (params.duration or params.mode=='edit'):
            if params.mode=='edit' and not extra_us:raise GenerationError('Для редактирования нужен видеореференс')
            billable_us=(EDIT_OUTPUT_CAP_US if params.mode=='edit' else params.duration*1_000_000)+extra_us
            if model.key=='happywan' and extra_us:
                if extra_us>45_000_000 or params.count!=1:
                    raise GenerationError('Общая длительность видеореференсов превышает лимит')
                billable_us=round_reserve(billable_us)
                if billable_us<4_000_000:raise GenerationError('Суммарная длительность должна быть не менее 4 секунд')
                settlement_rate=unit
            cost=(unit*billable_us*params.count+999999)//1000000
        else: raise GenerationDisabled('Стоимость неизвестна')
        if not sponsored:
            try: validate_amount(cost)
            except ValueError as exc: raise GenerationError('Стоимость вне диапазона') from exc
        user=s.get(User,user_id)
        if not user or user.is_blocked: raise GenerationDisabled('Аккаунт недоступен')
        return Quote(model.revision,cost,user.credits_minor,config.get('provider_route_version'),billable_us,settlement_rate)

    def quote(self,user_id,kind,params):
        with self.store.transaction() as s: return self._quote_in(s,user_id,kind,params)

    @staticmethod
    def _view(row):
        # Only own history/read paths call this serializer. No provider IDs/raw
        # responses exposed. Unknown means held awaiting reconciliation.
        media_ids=(row.result or {}).get('media_ids',[]) if row.status=='done' else []
        urls=['/api/v1/media/'+item for item in media_ids]
        hidden=row.repeat_source_id is not None or row.trend_source_id is not None or is_service_recipe(row)
        return {**({'service_id':'pinterest'} if is_service_recipe(row) else {}),'native_generation':True,'publication_allowed':False,'result_url':urls[0] if urls else None,'result_urls':urls,'id':row.id,'model':row.model_key,'gen_type':row.kind,'prompt':None if hidden else row.payload['prompt'],
                'prompt_hidden':hidden,'source_feed_gen_id':row.repeat_source_id,'curated_trend_id':row.trend_source_id,
                'status': 'processing' if row.status in ('submitting','unknown') else row.status,
                'recovery_required':row.status=='unknown','credits_spent':row.cost_minor/100 if row.status=='done' else 0,
                'cost_minor':row.cost_minor,'result':row.result if row.status=='done' else None,
                'error': 'Не удалось создать результат' if row.status=='failed' else None,
                'created_at':row.created_at.isoformat(),'completed_at':row.completed_at.isoformat() if row.completed_at else None}

    def submit(self,user_id,kind,params:SubmitInput):
        with self.store.transaction() as s:return self.submit_in(s,user_id,kind,params)

    def submit_in(self,s,user_id,kind,params:SubmitInput):
        validate_key(params.request_key)
        payload=GenerationInput.model_validate(params.model_dump(exclude={'request_key','quote_revision','quoted_minor'})).model_dump(mode='json')
        if payload.get('generate_audio') is None:payload.pop('generate_audio',None)
        if payload.get('conversation') is None:payload.pop('conversation',None)
        fingerprint=hashlib.sha256(json.dumps({'kind':kind,'payload':payload,'revision':params.quote_revision,'cost':params.quoted_minor},sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        return self.admit_in(s,user_id,kind,params,payload,fingerprint)

    def prior_in(self,s,user_id,key,fingerprint):
        prior=s.scalar(select(GenerationJob).where(GenerationJob.user_id==user_id,GenerationJob.request_key==key))
        if prior is not None and prior.request_hash!=fingerprint:
            raise GenerationConflict('Ключ уже использован для другой задачи')
        return prior

    def admit_in(self,s,user_id,kind,params,payload,fingerprint,*,attribution=None,on_admitted=None):
        # Shared atomic admission for direct and strictly server-derived repeat inputs.
        prior=self.prior_in(s,user_id,params.request_key,fingerprint)
        if prior is not None:
            return self._view(prior)
        # Serialize sponsored admission before the second idempotency lookup.
        if params.quoted_minor==0:
            s.execute(update(CatalogModel).where(CatalogModel.key==params.model).values(revision=CatalogModel.revision))
            prior=self.prior_in(s,user_id,params.request_key,fingerprint)
            if prior is not None:return self._view(prior)
        quote=self._quote_in(s,user_id,kind,params,lock=True)
        if quote.revision!=params.quote_revision or quote.cost_minor!=params.quoted_minor:
            raise QuoteChanged('Цена изменилась. Подтвердите новый расчёт')
        payload['provider_route_version']=quote.provider_route_version
        if quote.billable_duration_us is not None:payload['billable_duration_us']=quote.billable_duration_us
        if quote.unit_price_minor is not None:payload.update(settlement_policy=POLICY,reserved_cost_minor=quote.cost_minor,unit_price_minor=quote.unit_price_minor)
        claim=self.store.insert(GenerationJob).values(user_id=user_id,request_key=params.request_key,
            request_hash=fingerprint,kind=kind,model_key=params.model,catalog_revision=quote.revision,
            cost_minor=quote.cost_minor,payload=payload,status='pending',provider_client_id=str(uuid.uuid4()),
            **(attribution or {})).on_conflict_do_nothing(index_elements=[GenerationJob.user_id,GenerationJob.request_key])
        inserted=s.scalar(claim.returning(GenerationJob.id)) is not None
        row=self.prior_in(s,user_id,params.request_key,fingerprint)
        if row is None: raise GenerationConflict('Задача не подтверждена')
        if inserted and quote.cost_minor>0:
            self.wallet.reserve_in(s,user_id,f'generation:{row.id}',quote.cost_minor)
        if inserted and on_admitted is not None:
            on_admitted(s,row)
        return self._view(row)

    def get(self,user_id,job_id):
        with self.store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.user_id==user_id,GenerationJob.id==job_id))
            if row is None: raise GenerationMissing('Задача не найдена')
            return self._view(row)

    def by_request(self,user_id,key):
        validate_key(key)
        with self.store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.user_id==user_id,GenerationJob.request_key==key))
            if row is None:raise GenerationMissing('Задача не найдена')
            return self._view(row)

    def history(self,user_id,limit=100,offset=0):
        with self.store.transaction() as s:
            rows=s.scalars(select(GenerationJob).where(GenerationJob.user_id==user_id).order_by(GenerationJob.id.desc()).limit(limit).offset(offset)).all()
            return [self._view(row) for row in rows]

    def _settle(self,job_id,expected,outcome:ProviderOutcome):
        try:return self._settle_in_transaction(job_id,expected,outcome)
        finally:
            if isinstance(outcome,ProviderOutcome):
                for output in outcome.media:
                    if isinstance(output,StreamedOutput):output.close()

    def _result_kind(self,output):
        if isinstance(output,StreamedOutput):
            if self.owner_scope is None or self.store.engine.dialect.name!='sqlite':raise MediaError('Unverified streamed result')
            if output.content_type in ('video/mp4','video/quicktime','video/webm') and 0<output.size_bytes<=self.video_result_max_bytes:return 'video'
            if output.content_type in ('image/png','image/jpeg','image/webp','image/gif','image/bmp') and 0<output.size_bytes<=self.image_result_max_bytes:return 'image'
            raise MediaError('Unverified streamed result')
        return self.media.validate(output)

    def _settle_in_transaction(self,job_id,expected,outcome:ProviderOutcome):
        if not isinstance(outcome,ProviderOutcome): outcome=ProviderOutcome('unknown')
        with self.store.transaction() as s:
            # Lock the job before creating any result object; a competing poll
            # must not create duplicates or settle the wallet twice.
            row=s.scalar(select(GenerationJob).where(GenerationJob.id==job_id,self._worker_scope()).with_for_update())
            if row is None or row.status!=expected:return False
            state=outcome.state; result=None; task_id=None; error=None; completed=None
            if state=='accepted' and isinstance(outcome.task_id,str) and 0<len(outcome.task_id)<=256:
                status='processing'; task_id=outcome.task_id
                if str(row.payload.get('provider_route_version','')).startswith('kie-market-'):
                    s.execute(self.store.insert(MarketTaskClaim).values(task_id=task_id,job_id=row.id).on_conflict_do_nothing())
                    binding=s.get(MarketTaskClaim,task_id)
                    if binding is None or binding.job_id!=row.id:
                        status='unknown';task_id=None;error='provider_task_conflict'
            elif state=='done' and row.kind in ('analysis','assistant') and not outcome.media and isinstance(outcome.result,dict) and set(outcome.result)=={'text'} and isinstance(outcome.result['text'],str) and 0<len(outcome.result['text'])<=100000:
                status='done'; result={'text':outcome.result['text']}; completed=datetime.now(timezone.utc)
            elif state=='done' and row.kind in ('image','video','music') and outcome.result is None:
                expected_kind='audio' if row.kind=='music' else row.kind
                try:
                    valid=len(outcome.media)==row.payload['count'] and all(self._result_kind(x)==expected_kind for x in outcome.media)
                except (MediaError,TypeError):valid=False
                if valid:
                    status='done'; completed=datetime.now(timezone.utc)
                else: status='unknown'; error='invalid_result'
            elif state=='rejected':
                status='failed'; error='not_accepted'; completed=datetime.now(timezone.utc)
            else: status='unknown'; error=outcome.result['reason'] if outcome.result in ({'reason':'billing_mismatch'},{'reason':'terminal_unverified'}) else 'outcome_unknown'
            final_cost=None
            if status=='done' and row.payload.get('settlement_policy') is not None:
                final_cost=actual_cost(row.model_key,row.payload,outcome.billed_duration_us)
                if final_cost is None or row.payload.get('reserved_cost_minor')!=row.cost_minor:
                    status='unknown'; error='billing_mismatch'; completed=None; result=None; final_cost=None
            values={'status':status,'result':result,'error_code':error,'completed_at':completed}
            if task_id is not None:
                values['provider_task_id']=task_id; values['poll_after']=datetime.now(timezone.utc)
            elif status=='unknown':values['poll_after']=datetime.now(timezone.utc)
            changed=s.scalar(update(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.status==expected,self._worker_scope()).values(**values).returning(GenerationJob.id))
            if changed is None:return False
            if status=='done' and row.kind in ('image','video','music'):
                row.result={'media_ids':[(MediaStore(self.store,self.image_result_max_bytes if row.kind=='image' else self.video_result_max_bytes).create_streamed_in(s,row.user_id,'result',x) if isinstance(x,StreamedOutput) else self.media.create_in(s,row.user_id,'result',x)).id for x in outcome.media]}
            if final_cost is not None:
                self.wallet.capture_actual_in(s,row.user_id,f'generation:{job_id}',final_cost)
                row.payload={**row.payload,'actual_billable_duration_us':outcome.billed_duration_us}
                row.cost_minor=final_cost
            elif status in ('done','failed') and row.cost_minor>0:
                self.wallet.transition_in(s,row.user_id,f'generation:{job_id}','captured' if status=='done' else 'refunded')
            return True

    def run_once(self,provider:Provider):
        if not self.enabled: return False
        with self.store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.status=='pending',self._worker_scope()).order_by(GenerationJob.id).limit(1))
            if row is None:return False
            job_id=row.id; actor_id=row.user_id; kind=row.kind; payload=row.payload
            operation_id=row.provider_client_id or str(uuid.uuid4())
            claimed=s.scalar(update(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.status=='pending',self._worker_scope()).values(status='submitting',claimed_at=datetime.now(timezone.utc),provider_client_id=operation_id).returning(GenerationJob.id))
            if claimed is None: return False
        # The durable claim commits before external submit; an interrupted
        # submitting job is never automatically selected again.
        try: outcome=provider.submit(request_key=operation_id,actor_id=actor_id,kind=kind,payload=payload)
        except Exception: outcome=ProviderOutcome('unknown')
        self._settle(job_id,'submitting',outcome)
        return True

    def mark_stale_submissions(self, now=None, *, stale_after=timedelta(minutes=2)):
        """Never requeue a crash-interrupted submit; keep the held funds."""
        now=now or datetime.now(timezone.utc)
        if not timedelta(minutes=2)<=stale_after<=timedelta(hours=4):raise ValueError('Invalid stale submission lease')
        with self.store.transaction() as s:
            changed=s.scalars(update(GenerationJob).where(GenerationJob.status=='submitting',self._worker_scope(),
                GenerationJob.claimed_at<=now-stale_after).values(status='unknown',error_code='submission_interrupted',poll_after=now).returning(GenerationJob.id)).all()
            return len(changed)

    def poll_once(self,provider:Provider,*,now=None):
        if not self.enabled:return False
        now=now or datetime.now(timezone.utc)
        with self.store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.status=='processing',self._worker_scope(),GenerationJob.provider_task_id.is_not(None),
                GenerationJob.poll_after<=now).order_by(GenerationJob.poll_after,GenerationJob.id).limit(1))
            if row is None:return False
            job_id=row.id; task_id=row.provider_task_id; operation_id=row.provider_client_id; actor_id=row.user_id;payload=row.payload
            if str(payload.get('provider_route_version','')).startswith('kie-market-'):
                binding=s.get(MarketTaskClaim,task_id)
                if binding is None or binding.job_id!=job_id:
                    s.execute(update(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.status=='processing',self._worker_scope()).values(status='unknown',error_code='provider_task_conflict',poll_after=now))
                    return False
            changed=s.scalar(update(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.status=='processing',self._worker_scope(),GenerationJob.poll_after<=now)
                .values(poll_after=now+timedelta(seconds=10)).returning(GenerationJob.id).execution_options(synchronize_session=False))
            if changed is None:return False
        # A read-only poll timeout retains processing rather than losing the
        # recorded upstream ID. A terminal transition remains CAS-protected.
        if not operation_id:return False
        try: outcome=provider.poll(task_id=task_id,request_key=operation_id,actor_id=actor_id,payload=payload)
        except Exception:return False
        if outcome.state=='unknown' and outcome.result in ({'reason':'billing_mismatch'},{'reason':'terminal_unverified'}):
            return self._settle(job_id,'processing',outcome)
        if outcome.state in ('accepted','unknown'):return False
        return self._settle(job_id,'processing',outcome)

    def reconcile_unknown_once(self,provider:Provider,*,now=None):
        """Only a read-only provider receipt can advance an unknown submission."""
        if not self.enabled:return False
        now=now or datetime.now(timezone.utc)
        with self.store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.status=='unknown',self._worker_scope(),GenerationJob.provider_client_id.is_not(None),
              or_(GenerationJob.poll_after.is_(None),GenerationJob.poll_after<=now)).order_by(GenerationJob.poll_after,GenerationJob.id).limit(1))
            if row is None:return False
            job_id=row.id; operation_id=row.provider_client_id; actor_id=row.user_id; kind=row.kind; payload=row.payload
            changed=s.scalar(update(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.status=='unknown',self._worker_scope(),
                or_(GenerationJob.poll_after.is_(None),GenerationJob.poll_after<=now)).values(poll_after=now+timedelta(seconds=30))
                .returning(GenerationJob.id).execution_options(synchronize_session=False))
            if changed is None:return False
        try: outcome=provider.recover(request_key=operation_id,actor_id=actor_id,kind=kind,payload=payload)
        except Exception:return False
        if not isinstance(outcome,ProviderOutcome) or outcome.state=='unknown':return False
        return self._settle(job_id,'unknown',outcome)
