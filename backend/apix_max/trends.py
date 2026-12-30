"""Curated MAX templates: private prompt, explicit typed slots, exact quote and debit."""
from datetime import datetime,timezone
from contextlib import nullcontext
import hashlib,json
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel,ConfigDict,Field,ValidationError
from sqlalchemy import select,func
from .db import CatalogModel,CuratedTrend,GenerationJob,MediaObject,TrendManager,User
from .feed import PUBLIC_TYPES
from .generation import GenerationInput,SubmitInput,VerifiedModel,GenerationError,GenerationDisabled
from .repeat import RepeatInput,RepeatSubmit
from .wallet import validate_key

class TrendMissing(GenerationError):pass
class TrendDenied(GenerationError):pass
class TrendConflict(GenerationError):pass

class TrendDraft(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    title:str=Field(min_length=3,max_length=120)
    description:str=Field(default='',max_length=500)
    category:str=Field(min_length=1,max_length=80)
    kind:Literal['image','video']
    model:str=Field(min_length=1,max_length=128)
    prompt:str=Field(min_length=1,max_length=20000)
    mode:Literal['text','image']='text'
    count:int=Field(default=1,ge=1,le=4,strict=True)
    duration:int|None=Field(default=None,ge=1,le=120,strict=True)
    aspect_ratio:str|None=Field(default=None,max_length=24)
    quality:str|None=Field(default=None,max_length=32)
    resolution:str|None=Field(default=None,max_length=32)
    reference_slots:list[str]=Field(default_factory=list,max_length=50)
    cover_id:str|None=Field(default=None,max_length=36)

class TrendChange(TrendDraft):
    expected_revision:int=Field(ge=1,strict=True)
class TrendRevision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision:int=Field(ge=1,strict=True)

class TrendService:
    def __init__(self,store,generation,*,enabled=False):self.store=store;self.generation=generation;self.enabled=enabled
    def _require(self):
        if not self.enabled:raise GenerationDisabled('Тренды пока недоступны')
    def manager(self,actor):
        if not self.enabled:return False
        with self.store.transaction() as s:return s.get(TrendManager,actor) is not None
    def grant_local_manager(self,max_id):
        if self.store.engine.dialect.name!='sqlite':raise TrendDenied('Local only')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_id,User.is_blocked.is_(False)))
            if user is None:raise TrendDenied('User unavailable')
            s.execute(self.store.insert(TrendManager).values(user_id=user.id).on_conflict_do_nothing(index_elements=[TrendManager.user_id]))
    def _admin(self,s,actor):
        self._require()
        if s.get(TrendManager,actor) is None:raise TrendDenied('Доступ ограничен')
    def _validate(self,s,actor,data):
        model=s.get(CatalogModel,data.model)
        if not model or model.kind!=data.kind or not model.enabled or not self.store.model_allowed(model):raise GenerationError('Модель недоступна')
        try:spec=VerifiedModel.model_validate(model.contract.get('generation'))
        except ValidationError:raise GenerationError('Контракт модели не подтверждён') from None
        if data.mode not in spec.modes or data.count not in spec.counts or len(data.prompt)>spec.max_prompt:raise GenerationError('Параметры модели недоступны')
        if spec.reject_reference_markers and '@' in data.prompt:raise GenerationError('Промпт содержит ссылку на недоступный материал')
        for k in ('duration','quality','aspect_ratio','resolution'):
            val=getattr(data,k);choices=spec.options_for(k,data.mode,len(data.reference_slots))
            if (choices and val not in choices) or (not choices and val is not None):raise GenerationError('Недопустимый параметр '+k)
        if any(not isinstance(sl,str) or not sl.strip() or len(sl.strip())>100 for sl in data.reference_slots):raise GenerationError('Некорректная подпись референса')
        if len(data.reference_slots)>spec.max_refs or (data.mode=='text' and data.reference_slots) or (data.mode=='image' and (not data.reference_slots or 'image' not in spec.reference_kinds)):
            raise GenerationError('Некорректное количество референсов')
        if data.cover_id:
            cover=s.scalar(select(MediaObject.content_type).where(MediaObject.id==data.cover_id,MediaObject.user_id==actor,MediaObject.purpose=='reference'))
            if cover not in PUBLIC_TYPES[data.kind]:raise GenerationError('Обложка недоступна')
        return GenerationInput(model=data.model,prompt=data.prompt,mode=data.mode,count=data.count,duration=data.duration,
            aspect_ratio=data.aspect_ratio,quality=data.quality,resolution=data.resolution,reference_ids=[]).model_dump(mode='json')
    @staticmethod
    def _admin_view(row):
        return {'id':row.id,'title':row.title,'description':row.description,'category':row.category,'kind':row.kind,
                'status':row.status,'revision':row.revision,'reference_slots':row.reference_slots,'cover_id':row.cover_id,**{k:v for k,v in row.recipe.items() if k!='reference_ids'}}
    def admin_list(self,actor,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._admin(s,actor)
            return [self._admin_view(r) for r in s.scalars(select(CuratedTrend).where(CuratedTrend.owner_id==actor).order_by(CuratedTrend.id.desc()).limit(100))]
    def create(self,actor,data,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._admin(s,actor);recipe=self._validate(s,actor,data)
            row=CuratedTrend(owner_id=actor,model_key=data.model,kind=data.kind,title=data.title,description=data.description,category=data.category,
                recipe=recipe,reference_slots=[x.strip() for x in data.reference_slots],cover_id=data.cover_id,status='draft',revision=1,public_key=str(uuid4()))
            s.add(row);s.flush();return self._admin_view(row)
    def _owned(self,s,actor,trend_id,revision):
        self._admin(s,actor)
        row=s.scalar(select(CuratedTrend).where(CuratedTrend.id==trend_id,CuratedTrend.owner_id==actor).with_for_update())
        if row is None:raise TrendMissing('Тренд не найден')
        if row.revision!=revision:raise TrendConflict('Тренд изменился')
        return row
    def edit(self,actor,trend_id,data,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            row=self._owned(s,actor,trend_id,data.expected_revision)
            if row.status=='published':raise TrendConflict('Сначала снимите тренд с публикации')
            recipe=self._validate(s,actor,data)
            row.recipe=recipe;row.model_key=data.model;row.kind=data.kind;row.title=data.title;row.description=data.description
            row.category=data.category;row.reference_slots=[x.strip() for x in data.reference_slots];row.cover_id=data.cover_id
            row.status='draft';row.revision+=1;row.public_key=str(uuid4());return self._admin_view(row)
    def transition(self,actor,trend_id,revision,action,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            row=self._owned(s,actor,trend_id,revision)
            if action=='publish':
                if row.status=='published':return self._admin_view(row)
                data=TrendDraft(**{k:v for k,v in self._admin_view(row).items() if k in TrendDraft.model_fields})
                self._validate(s,actor,data)
                row.status='published';row.published_at=datetime.now(timezone.utc)
            else:row.status='archived'
            row.revision+=1;row.public_key=str(uuid4());return self._admin_view(row)
    def _visible(self,s):
        query=select(CuratedTrend).join(User,User.id==CuratedTrend.owner_id).join(CatalogModel,CatalogModel.key==CuratedTrend.model_key).where(
            CuratedTrend.status=='published',User.is_blocked.is_(False),CatalogModel.enabled.is_(True))
        if self.store.model_policy is not None:query=query.where(CatalogModel.key.in_(self.store.available_model_keys(s)))
        return query
    def _public(self,s,row):
        uses=s.scalar(select(func.count(GenerationJob.id)).where(GenerationJob.trend_source_id==row.id,GenerationJob.status=='done'))
        return {'id':row.id,'native_trend':True,'kind':row.kind,'title':row.title,'description':row.description,
                'category':self.category_key(row.category),'category_title':row.category,'model':row.model_key,'uses_count':uses,
                'preview_url':f'/api/v1/trend-cover/{row.public_key}' if row.cover_id else None,'reference_count':len(row.reference_slots)}
    def list(self,kind=None,limit=96):
        if not self.enabled:return []
        with self.store.transaction() as s:
            q=self._visible(s)
            if kind:q=q.where(CuratedTrend.kind==kind)
            return [self._public(s,r) for r in s.scalars(q.order_by(CuratedTrend.published_at.desc(),CuratedTrend.id.desc()).limit(limit))]
    @staticmethod
    def category_key(title):
        return "cat-"+hashlib.sha256(title.encode()).hexdigest()[:24]
    def categories(self,offset,limit):
        with self.store.transaction() as s:return self.categories_in(s,offset,limit)
    def categories_in(self,s,offset,limit):
        if not self.enabled:return {'items':[],'has_more':False,'next_cursor':None}
        visible=self._visible(s).subquery()
        values=s.execute(select(visible.c.category,func.count(visible.c.id)).group_by(visible.c.category)
            .order_by(visible.c.category).offset(offset).limit(limit+1)).all()
        items=[]
        for pos,(title,count) in enumerate(values[:limit],offset):
            rows=s.scalars(self._visible(s).where(CuratedTrend.category==title).order_by(CuratedTrend.published_at.desc(),CuratedTrend.id.desc()).limit(6)).all()
            items.append({'key':self.category_key(title),'title':title,'sort_order':pos,'trend_count':count,'preview_items':[self._public(s,row) for row in rows]})
        return {'items':items,'has_more':len(values)>limit,'next_cursor':str(offset+limit) if len(values)>limit else None}
    def category_items(self,key,offset,limit):
        with self.store.transaction() as s:return self.category_items_in(s,key,offset,limit)
    def category_items_in(self,s,key,offset,limit):
        self._require()
        titles=list(s.scalars(select(self._visible(s).subquery().c.category).distinct().order_by('category')))
        chosen=next(((i,t) for i,t in enumerate(titles) if self.category_key(t)==key),None)
        if chosen is None:raise TrendMissing('Категория не найдена')
        pos,title=chosen
        rows=s.scalars(self._visible(s).where(CuratedTrend.category==title).order_by(CuratedTrend.published_at.desc(),CuratedTrend.id.desc()).offset(offset).limit(limit+1)).all()
        return {'category':{'key':key,'title':title,'sort_order':pos},'items':[self._public(s,r) for r in rows[:limit]],
            'has_more':len(rows)>limit,'next_cursor':str(offset+limit) if len(rows)>limit else None}
    def _source(self,s,trend_id,recipe_key=None,lock=False):
        self._require()
        if not self.generation.enabled:raise GenerationDisabled('Запуск пока недоступен')
        if lock:s.scalar(select(CuratedTrend.id).where(CuratedTrend.id==trend_id).with_for_update())
        row=s.scalar(self._visible(s).where(CuratedTrend.id==trend_id))
        if row is None or recipe_key is not None and row.public_key!=recipe_key:raise TrendMissing('Тренд недоступен')
        return row
    def item(self,trend_id):
        self._require()
        with self.store.transaction() as s:
            row=s.scalar(self._visible(s).where(CuratedTrend.id==trend_id))
            if row is None:raise TrendMissing('Тренд недоступен')
            return self._public(s,row)
    def plan(self,trend_id):
        with self.store.transaction() as s:
            return self.plan_in(s,trend_id)

    def plan_in(self,s,trend_id):
        row=self._source(s,trend_id)
        return {'recipe_key':row.public_key,'model':row.model_key,'kind':row.kind,'reference_count':len(row.reference_slots),
            'reference_slots':row.reference_slots,**{k:row.recipe.get(k) for k in ('count','mode','duration','aspect_ratio','quality','resolution')}}
    def _params(self,s,actor,row,data):
        if len(data.reference_ids)!=len(row.reference_slots):raise GenerationError('Добавьте все свои референсы в исходном порядке')
        for ref in data.reference_ids:
            if s.scalar(select(MediaObject.id).where(MediaObject.id==ref,MediaObject.user_id==actor,MediaObject.purpose=='reference',MediaObject.kind=='image')) is None:
                raise GenerationError('Референс недоступен')
        return GenerationInput.model_validate({**row.recipe,'reference_ids':data.reference_ids})
    def quote(self,actor,trend_id,data:RepeatInput):
        with self.store.transaction() as s:
            return self.quote_in(s,actor,trend_id,data)

    def quote_in(self,s,actor,trend_id,data:RepeatInput):
        row=self._source(s,trend_id,data.recipe_key)
        params=self._params(s,actor,row,data)
        return self.generation._quote_in(s,actor,row.kind,params)
    def submit(self,actor,trend_id,data:RepeatSubmit):
        with self.store.transaction() as s:
            return self.submit_in(s,actor,trend_id,data)

    def submit_in(self,s,actor,trend_id,data:RepeatSubmit):
        validate_key(data.request_key)
        fingerprint=hashlib.sha256(json.dumps({'trend_source':trend_id,**data.model_dump(exclude={'request_key'})},sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        prior=self.generation.prior_in(s,actor,data.request_key,fingerprint)
        if prior is not None:return self.generation._view(prior)
        row=self._source(s,trend_id,data.recipe_key,lock=True)
        params=self._params(s,actor,row,data)
        submit=SubmitInput(**params.model_dump(),request_key=data.request_key,quote_revision=data.quote_revision,quoted_minor=data.quoted_minor)
        return self.generation.admit_in(s,actor,row.kind,submit,params.model_dump(mode='json'),fingerprint,attribution={'trend_source_id':row.id,'root_author_id':row.owner_id})
    def cover(self,key):
        self._require()
        with self.store.transaction() as s:
            row=s.scalar(self._visible(s).where(CuratedTrend.public_key==key))
            if row is None or not row.cover_id:raise TrendMissing('Обложка не найдена')
            media=s.scalar(select(MediaObject).where(MediaObject.id==row.cover_id,MediaObject.user_id==row.owner_id,MediaObject.purpose=='reference'))
            if media is None or media.content_type not in PUBLIC_TYPES[row.kind]:raise TrendMissing('Обложка не найдена')
            return media
