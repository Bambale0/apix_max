"""Repeat the original recipe with new owner-provided ordered input slots.

The source prompt remains private and original source files are never reused.
The direct publication and initial creator are recorded atomically with the job;
a repeat of a repeat inherits the root creator. Reward terms snapshot at admission only.
"""
import hashlib
import json
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from .db import CatalogModel, FeedPublication, GenerationJob, MediaObject, User
from .generation import GenerationInput, GenerationService, SubmitInput, GenerationError, GenerationDisabled
from .wallet import validate_key
from .feed_rewards import FeedRewardService
from .feed_funding import ForwardFunding


class RepeatInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    recipe_key: str = Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    reference_ids: list[str] = Field(default_factory=list,max_length=50)


class RepeatSubmit(RepeatInput):
    request_key: str = Field(min_length=1,max_length=128)
    quote_revision: int = Field(ge=1,strict=True)
    quoted_minor: int = Field(ge=1,le=10**12,strict=True)


class RepeatMissing(GenerationError):
    pass


from .private_recipe import is_service_recipe

def source_eligible(s,job,store=None):
    if is_service_recipe(job) or job.status!='done' or job.kind not in ('image','video') or job.payload.get('mode') not in ('text','image'):
        return False
    model=s.get(CatalogModel,job.model_key)
    if not model or not model.enabled or store is not None and not store.model_allowed(model) or not isinstance(model.contract.get('generation'),dict) or model.contract['generation'].get('verified') is not True:
        return False
    ids=job.payload.get('reference_ids') or []
    if (job.payload['mode']=='text' and ids) or (job.payload['mode']=='image' and not ids):
        return False
    if not ids:
        return True
    # Inspect only metadata; never read the original reference bytes.
    rows=dict(s.execute(select(MediaObject.id,MediaObject.kind).where(MediaObject.id.in_(ids),
        MediaObject.user_id==job.user_id,MediaObject.purpose=='reference')).all())
    return all(rows.get(i)=='image' for i in ids)


class RepeatService:
    def __init__(self,store,generation:GenerationService,*,enabled=False,reward_admission_enabled=False):
        self.store=store
        self.generation=generation
        self.enabled=enabled
        self.rewards=FeedRewardService(store,admission_enabled=reward_admission_enabled)

    def _source(self,s,job_id,recipe_key=None,*,lock=False):
        if not self.enabled or not self.generation.enabled:
            raise GenerationDisabled('Повторы пока недоступны')
        query=select(GenerationJob).where(GenerationJob.id==job_id)
        job=s.scalar(query.with_for_update() if lock else query)
        published=s.get(FeedPublication,job_id)
        if job is None or published is None or (recipe_key is not None and published.public_key!=recipe_key):
            raise RepeatMissing('Публикация недоступна')
        author=s.get(User,job.user_id)
        if author is None or author.is_blocked or not source_eligible(s,job,self.store):
            raise RepeatMissing('Повтор недоступен')
        return job,published

    def plan(self,job_id):
        with self.store.transaction() as s:
            return self.plan_in(s,job_id)

    def plan_in(self,s,job_id):
        job,published=self._source(s,job_id)
        return {'recipe_key':published.public_key,'model':job.model_key,'kind':job.kind,
                'reference_count':len(job.payload.get('reference_ids') or []),'count':job.payload['count'],
                'mode':job.payload['mode'],'duration':job.payload.get('duration'),
                'aspect_ratio':job.payload.get('aspect_ratio'),'quality':job.payload.get('quality'),
                'resolution':job.payload.get('resolution')}

    @staticmethod
    def _input(job,request):
        source=job.payload
        if len(request.reference_ids)!=len(source.get('reference_ids') or []):
            raise GenerationError('Добавьте все свои референсы в исходном порядке')
        values={k:source[k] for k in GenerationInput.model_fields if k in source and k!='reference_ids'}
        values['reference_ids']=request.reference_ids
        return GenerationInput.model_validate(values)

    def _validate_new_refs(self,s,actor,params):
        for ref in params.reference_ids:
            row=s.scalar(select(MediaObject.id).where(MediaObject.id==ref,MediaObject.user_id==actor,
                MediaObject.purpose=='reference',MediaObject.kind=='image'))
            if row is None:
                raise GenerationError('Референс недоступен')

    def quote(self,actor,job_id,request):
        with self.store.transaction() as s:
            return self.quote_in(s,actor,job_id,request)

    def quote_in(self,s,actor,job_id,request):
        job,_=self._source(s,job_id,request.recipe_key)
        params=self._input(job,request)
        self._validate_new_refs(s,actor,params)
        return self.generation._quote_in(s,actor,job.kind,params)

    def submit(self,actor,job_id,request:RepeatSubmit):
        with self.store.transaction() as s:
            return self.submit_in(s,actor,job_id,request)

    def submit_in(self,s,actor,job_id,request:RepeatSubmit):
        validate_key(request.request_key)
        fingerprint=hashlib.sha256(json.dumps({'repeat_source':job_id,**request.model_dump(exclude={'request_key'})},
            sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        # Existing request can recover even if the owner subsequently revokes a publication.
        prior=self.generation.prior_in(s,actor,request.request_key,fingerprint)
        if prior is not None:
            return self.generation._view(prior)
        job,published=self._source(s,job_id,request.recipe_key,lock=True)
        prior=self.generation.prior_in(s,actor,request.request_key,fingerprint)
        if prior is not None:return self.generation._view(prior)
        params=self._input(job,request)
        self._validate_new_refs(s,actor,params)
        submit=SubmitInput(**params.model_dump(),request_key=request.request_key,
            quote_revision=request.quote_revision,quoted_minor=request.quoted_minor)
        def on_admitted(session,new_job):
            ForwardFunding(self.store).stage_in(session,new_job,job,published)
            self.rewards.stage_in(session,new_job,job,published)
        result=self.generation.admit_in(s,actor,job.kind,submit,params.model_dump(mode='json'),fingerprint,
            attribution={'repeat_source_id':job.id,'root_source_id':job.root_source_id or job.id,
                         'root_author_id':job.root_author_id or job.user_id},on_admitted=on_admitted)
        return result
