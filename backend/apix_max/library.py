"""MAX-only opt-in moderated library. User prompts are public only after approval."""
from contextlib import nullcontext
from datetime import datetime,timezone
import hashlib
import json
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,func,or_
from .db import CatalogModel, GenerationJob, LibraryPrompt, LibraryTag, LibraryReaction, PromptModerator, MediaObject, User
from .feed import PUBLIC_TYPES
from .private_recipe import is_service_recipe

class LibraryError(ValueError): pass
class LibraryMissing(LibraryError): pass
class LibraryDenied(LibraryError): pass
class LibraryDisabled(LibraryError): pass
class LibraryConflict(LibraryError): pass

class PromptSubmission(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    title:str=Field(min_length=3,max_length=120)
    description:str=Field(default='',max_length=500)
    prompt_text:str=Field(min_length=10,max_length=4000)
    model:str=Field(min_length=1,max_length=128)
    tags:list[str]=Field(default_factory=list,max_length=12)
    preview_url:str|None=Field(default=None,max_length=2048)
    consent:Literal[True]

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    reason:str|None=Field(default=None,max_length=500)

class LibraryService:
    def __init__(self,store,*,enabled=False):self.store=store;self.enabled=enabled
    def _require(self):
        if not self.enabled:raise LibraryDisabled('Библиотека пока недоступна')
    def moderator(self,actor):
        if not self.enabled:return False
        with self.store.transaction() as s:return s.get(PromptModerator,actor) is not None
    def grant_local_moderator(self,max_id):
        if self.store.engine.dialect.name!='sqlite':raise LibraryDenied('Local only')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_id,User.is_blocked.is_(False)))
            if user is None:raise LibraryDenied('User unavailable')
            s.execute(self.store.insert(PromptModerator).values(user_id=user.id).on_conflict_do_nothing(index_elements=[PromptModerator.user_id]))
    @staticmethod
    def _tags(tags):
        values=list(dict.fromkeys(t.strip().casefold() for t in tags if t.strip()))
        if any(len(t)>40 for t in values):raise LibraryError('Слишком длинный тег')
        if 'trend' in values:raise LibraryError('Системный тег недоступен')
        return values
    @staticmethod
    def _category(tags):
        mapping={'photo':{'photo','фото','портрет'},'art':{'art','арт','рисунок'},'business':{'business','бизнес'},'marketing':{'marketing','маркетинг'}}
        return next((k for k,v in mapping.items() if v.intersection(tags)),'other')
    def _model(self,s,key):
        row=s.get(CatalogModel,key)
        if not row or not row.enabled or not self.store.model_allowed(row) or row.kind not in ('image','video','music') or not isinstance(row.contract.get('generation'),dict) or row.contract['generation'].get('verified') is not True:raise LibraryError('Модель недоступна')
        return row
    def _insert(self,s,actor,model,title,description,prompt,tags,cover,source=None):
        data={'model':model,'title':title,'description':description,'prompt':prompt,'tags':tags,'cover':cover,'source':source}
        fingerprint=hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        now=datetime.now(timezone.utc)
        stmt=self.store.insert(LibraryPrompt).values(user_id=actor,model_key=model,source_job_id=source,
            fingerprint=fingerprint,title=title,description=description,prompt_text=prompt,category=self._category(tags),
            cover_media_id=cover,public_key=str(uuid4()),status='pending',created_at=now,updated_at=now).on_conflict_do_nothing()
        new_id=s.scalar(stmt.returning(LibraryPrompt.id))
        if new_id is not None:
            for tag in tags:s.add(LibraryTag(prompt_id=new_id,tag=tag))
            return s.get(LibraryPrompt,new_id)
        row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.user_id==actor,LibraryPrompt.fingerprint==fingerprint))
        if row is None and source is not None:
            row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.user_id==actor,LibraryPrompt.source_job_id==source))
        if row is None:raise LibraryConflict('Публикация изменена')
        return row
    def submit(self,actor,data,cover_id):
        with self.store.transaction() as s:return self.submit_in(s,actor,data,cover_id)
    def submit_in(self,s,actor,data,cover_id):
        self._require()
        tags=self._tags(data.tags)
        self._model(s,data.model)
        if cover_id:
            cover=s.execute(select(MediaObject.content_type).where(MediaObject.id==cover_id,MediaObject.user_id==actor,
                MediaObject.purpose=='reference',MediaObject.kind=='image')).scalar_one_or_none()
            if cover not in PUBLIC_TYPES['image']:raise LibraryError('Обложка недоступна')
        row=self._insert(s,actor,data.model,data.title,data.description,data.prompt_text,tags,cover_id)
        return {'id':row.id,'status':row.status}

    def public_search_in(self,s,actor,query,offset=0,limit=8):
        self._require()
        query=query.strip()
        if not 1<=len(query)<=100 or type(offset) is not int or not 0<=offset<=100000 or type(limit) is not int or not 1<=limit<=24:
            raise LibraryError('Некорректный поиск')
        fold=func.apix_casefold if self.store.engine.dialect.name=='sqlite' else func.lower
        needle=query.casefold() if self.store.engine.dialect.name=='sqlite' else query.lower()
        # Search only public catalogue metadata, never hidden or recipe text.
        match=lambda col:fold(col).contains(needle,autoescape=True)
        tagged=select(LibraryTag.prompt_id).where(LibraryTag.prompt_id==LibraryPrompt.id,match(LibraryTag.tag)).exists()
        stmt=self._visible().where(or_(match(LibraryPrompt.title),match(LibraryPrompt.description),match(LibraryPrompt.model_key),tagged)).order_by(LibraryPrompt.id.desc())
        rows=s.execute(stmt.with_only_columns(LibraryPrompt.id,LibraryPrompt.title).offset(offset).limit(limit+1)).all()
        return {'items':[{'id':r.id,'title':r.title} for r in rows[:limit]],'more':len(rows)>limit}
    def from_job(self,actor,job_id):
        with self.store.transaction() as s:return self.from_job_in(s,actor,job_id)
    def from_job_in(self,s,actor,job_id):
        self._require()
        job=s.scalar(select(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.user_id==actor).with_for_update())
        if job is None:raise LibraryMissing('Работа не найдена')
        if is_service_recipe(job) or job.repeat_source_id is not None or job.trend_source_id is not None or job.status!='done':raise LibraryError('Нельзя публиковать закрытый промпт')
        self._model(s,job.model_key)
        text=job.payload.get('prompt')
        if not isinstance(text,str) or not text.strip():raise LibraryError('Промпт недоступен')
        row=self._insert(s,actor,job.model_key,('Промпт '+job.model_key)[:120],'',text,[],None,job.id)
        if row.status=='deactivated':
            row.status='pending';row.public_key=str(uuid4());row.moderator_id=None;row.reject_reason=None;row.updated_at=datetime.now(timezone.utc)
        return {'id':row.id,'is_prompt_library':row.status in ('pending','approved'),'status':row.status}
    def remove_job(self,actor,job_id):
        self._require()
        with self.store.transaction() as s:
            job=s.scalar(select(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.user_id==actor).with_for_update())
            if job is None:raise LibraryMissing('Работа не найдена')
            row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.user_id==actor,LibraryPrompt.source_job_id==job_id).with_for_update())
            if row is not None:self._deactivate(row)
            return {'is_prompt_library':False}
    @staticmethod
    def _deactivate(row):
        row.status='deactivated';row.updated_at=datetime.now(timezone.utc);row.public_key=str(uuid4())
    def enrich(self,actor,views):
        if not self.enabled or not views:return views
        candidates=[v['id'] for v in views if v['status']=='done' and not v.get('prompt_hidden') and v.get('prompt')]
        if not candidates:return views
        with self.store.transaction() as s:
            active=set(s.scalars(select(LibraryPrompt.source_job_id).where(LibraryPrompt.user_id==actor,
                LibraryPrompt.source_job_id.in_(candidates),LibraryPrompt.status.in_(['pending','approved']))).all())
            eligible=set(s.scalars(select(GenerationJob.id).join(CatalogModel,CatalogModel.key==GenerationJob.model_key)
                .where(GenerationJob.id.in_(candidates),GenerationJob.user_id==actor,CatalogModel.enabled.is_(True),
                       CatalogModel.kind.in_(['image','video','music']),CatalogModel.key.in_(self.store.available_model_keys(s)))).all())
            return [dict(v,library_allowed=v['id'] in eligible,is_prompt_library=v['id'] in active) for v in views]
    @staticmethod
    def _visible():
        return select(LibraryPrompt).join(User,User.id==LibraryPrompt.user_id).where(LibraryPrompt.status=='approved',User.is_blocked.is_(False))
    def _view(self,s,row,viewer,*,moderator=False):
        owner=row.user_id==viewer
        tags=list(s.scalars(select(LibraryTag.tag).where(LibraryTag.prompt_id==row.id).order_by(LibraryTag.tag)))
        counts=dict(s.execute(select(LibraryReaction.kind,func.count(LibraryReaction.user_id)).where(LibraryReaction.prompt_id==row.id).group_by(LibraryReaction.kind)).all())
        result={'id':row.id,'native_library':True,'title':row.title,'description':row.description,'prompt_text':row.prompt_text,
                'model':row.model_key,'tags':tags,'category':row.category,'status':row.status,'likes':counts.get('like',0),'uses_count':counts.get('use',0)}
        if row.cover_media_id:
            if row.status=='approved':result['preview_url']=f'/api/v1/prompt-cover/{row.public_key}'
            elif owner:result['preview_url']=f'/api/v1/media/{row.cover_media_id}'
            if moderator:result['moderation_cover']=True
        if owner or moderator:result['reject_reason']=row.reject_reason
        return result
    def list(self,actor,source='catalog',page=1,limit=20,category=None,tag=None,mine=False):
        with self.store.transaction() as s:return self.list_in(s,actor,source,page,limit,category,tag,mine)
    def list_in(self,s,actor,source='catalog',page=1,limit=20,category=None,tag=None,mine=False):
        if not self.enabled:return {'items':[],'total':0}
        if source=='collections' and not mine:
            query=(select(LibraryTag.tag,func.count(LibraryTag.prompt_id)).join(LibraryPrompt,LibraryPrompt.id==LibraryTag.prompt_id)
                .join(User,User.id==LibraryPrompt.user_id).where(LibraryPrompt.status=='approved',User.is_blocked.is_(False))
                .group_by(LibraryTag.tag).order_by(func.count(LibraryTag.prompt_id).desc(),LibraryTag.tag).limit(100))
            items=[{'key':tag,'title':tag,'tag':tag} for tag,_ in s.execute(query)]
            return {'items':items,'total':len(items)}
        query=select(LibraryPrompt).where(LibraryPrompt.user_id==actor) if mine else self._visible()
        if category and not mine:query=query.where(LibraryPrompt.category==category)
        if source=='tag' and not mine:
            if not tag:return {'items':[],'total':0}
            query=query.where(select(LibraryTag.prompt_id).where(LibraryTag.prompt_id==LibraryPrompt.id,LibraryTag.tag==tag.casefold()).exists())
        total=s.scalar(select(func.count()).select_from(query.subquery()))
        if source in ('top','popular') and not mine:
            kind='like' if source=='top' else 'use'
            count=select(func.count(LibraryReaction.user_id)).where(LibraryReaction.prompt_id==LibraryPrompt.id,LibraryReaction.kind==kind).correlate(LibraryPrompt).scalar_subquery()
            query=query.order_by(count.desc())
        query=query.order_by(LibraryPrompt.id.desc()).offset((page-1)*limit).limit(limit)
        return {'items':[self._view(s,r,actor) for r in s.scalars(query)],'total':total}
    def detail(self,actor,prompt_id):
        with self.store.transaction() as s:return self.detail_in(s,actor,prompt_id)
    def detail_in(self,s,actor,prompt_id):
        self._require()
        row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.id==prompt_id,LibraryPrompt.user_id==actor))
        if row is None:row=s.scalar(self._visible().where(LibraryPrompt.id==prompt_id))
        if row is None:raise LibraryMissing('Промпт не найден')
        return self._view(s,row,actor)
    def react(self,actor,prompt_id,kind):
        with self.store.transaction() as s:return self.react_in(s,actor,prompt_id,kind)
    def react_in(self,s,actor,prompt_id,kind):
        self._require()
        # Lock primary row first, serialize with deactivation/review.
        s.scalar(select(LibraryPrompt.id).where(LibraryPrompt.id==prompt_id).with_for_update())
        row=s.scalar(self._visible().where(LibraryPrompt.id==prompt_id))
        if row is None:raise LibraryMissing('Промпт не найден')
        if kind=='use':self._model(s,row.model_key)
        if kind=='use' or row.user_id!=actor:
            s.execute(self.store.insert(LibraryReaction).values(prompt_id=row.id,user_id=actor,kind=kind).on_conflict_do_nothing(index_elements=[LibraryReaction.prompt_id,LibraryReaction.user_id,LibraryReaction.kind]))
        return self._view(s,row,actor)
    def deactivate(self,actor,prompt_id):
        with self.store.transaction() as s:return self.deactivate_in(s,actor,prompt_id)
    def deactivate_in(self,s,actor,prompt_id,*,public_key=None):
        self._require()
        row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.id==prompt_id,LibraryPrompt.user_id==actor).with_for_update().execution_options(populate_existing=True))
        if row is None or public_key is not None and (row.public_key!=public_key or row.status!='approved'):
            raise LibraryMissing('Промпт не найден')
        self._deactivate(row)
        return {'status':row.status}

    def queue(self,actor,status):
        self._require()
        with self.store.transaction() as s:
            if s.get(PromptModerator,actor) is None:raise LibraryDenied('Доступ ограничен')
            rows=s.scalars(select(LibraryPrompt).where(LibraryPrompt.status==status).order_by(LibraryPrompt.id).limit(100)).all()
            return {'items':[self._view(s,r,actor,moderator=True) for r in rows]}
    def review(self,actor,prompt_id,action,data,*,session=None):
        self._require()
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            if s.get(PromptModerator,actor) is None:raise LibraryDenied('Доступ ограничен')
            row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.id==prompt_id).with_for_update())
            if row is None:raise LibraryMissing('Промпт не найден')
            if row.user_id==actor:raise LibraryDenied('Нельзя модерировать свою публикацию')
            next_status='approved' if action=='approve' else 'rejected'
            if row.status==next_status:return {'status':row.status}
            if row.status!='pending':raise LibraryConflict('Статус изменился')
            if action=='approve':
                self._model(s,row.model_key)
                user=s.get(User,row.user_id)
                if user is None or user.is_blocked:raise LibraryError('Автор недоступен')
            elif not data.reason or len(data.reason)<3:raise LibraryError('Укажите причину')
            row.status=next_status;row.reject_reason=data.reason if action=='reject' else None
            row.moderator_id=actor;row.updated_at=datetime.now(timezone.utc)
            return {'status':row.status}
    def cover(self,key):
        self._require()
        with self.store.transaction() as s:
            row=s.scalar(self._visible().where(LibraryPrompt.public_key==key))
            if row is None or not row.cover_media_id:raise LibraryMissing('Обложка не найдена')
            media=s.scalar(select(MediaObject).where(MediaObject.id==row.cover_media_id,MediaObject.user_id==row.user_id,MediaObject.purpose=='reference'))
            if media is None or media.content_type not in PUBLIC_TYPES['image']:raise LibraryMissing('Обложка не найдена')
            return media
    def moderator_cover(self,actor,prompt_id):
        self._require()
        with self.store.transaction() as s:
            if s.get(PromptModerator,actor) is None:raise LibraryDenied('Доступ ограничен')
            row=s.get(LibraryPrompt,prompt_id)
            if row is None or row.status!='pending' or not row.cover_media_id:raise LibraryMissing('Обложка не найдена')
            media=s.scalar(select(MediaObject).where(MediaObject.id==row.cover_media_id,MediaObject.user_id==row.user_id,MediaObject.purpose=='reference'))
            if media is None or media.content_type not in PUBLIC_TYPES['image']:raise LibraryMissing('Обложка не найдена')
            return media
