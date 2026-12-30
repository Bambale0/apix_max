"""Owner-only completed work restoration; no provider/network or new generation."""
import hashlib
import uuid
from sqlalchemy import select
from pydantic import ValidationError
from .db import GenerationJob,MediaObject
from .private_recipe import is_service_recipe
from .generation import GenerationInput,GenerationMissing,GenerationError
from .media import MediaStore,MediaError,MediaMissing,Output,MAX_MEDIA_BYTES
from .media_probe import duration_us

class OwnMedia:
    def __init__(self,store):self.store=store;self.media=MediaStore(store)
    @staticmethod
    def _job(s,user_id,job_id):
        row=s.scalar(select(GenerationJob).where(GenerationJob.id==job_id,GenerationJob.user_id==user_id,GenerationJob.status=='done'))
        if row is None:raise GenerationMissing('Результат не найден')
        return row
    @staticmethod
    def clone_id(user_id,source_id):
        return str(uuid.uuid5(uuid.NAMESPACE_URL,f'apix-max:own-result-reference:v1:{user_id}:{source_id}'))
    def result_options_in(self,s,user_id,job_id):
        job=self._job(s,user_id,job_id)
        ids=(job.result or {}).get('media_ids',[])
        if not isinstance(ids,list) or not all(isinstance(mid,str) for mid in ids):raise MediaMissing('Результат не найден')
        expected='audio' if job.kind=='music' else job.kind
        rows={r.id:r for r in s.execute(select(MediaObject.id,MediaObject.kind,MediaObject.size_bytes,MediaObject.content_type).where(
            MediaObject.id.in_(ids[:4]),MediaObject.user_id==user_id,MediaObject.purpose=='result',MediaObject.kind==expected))}
        return [{'index':i,'id':mid,'kind':rows[mid].kind,'size':rows[mid].size_bytes,'content_type':rows[mid].content_type}
                for i,mid in enumerate(ids[:4]) if mid in rows]
    def clone_result(self,user_id,job_id,index):
        with self.store.transaction() as s:return self.clone_result_in(s,user_id,job_id,index)
    def clone_result_in(self,s,user_id,job_id,index):
        if type(index) is not int or not 0<=index<=3:raise MediaMissing('Результат не найден')
        option=next((x for x in self.result_options_in(s,user_id,job_id) if x['index']==index),None)
        if option is None or option['kind'] not in ('image','video','audio'):raise MediaMissing('Результат не найден')
        # Existing in-memory clone bound applies before materializing a large
        # result. Large streamed cloning is a separate capability.
        if option['size']>MAX_MEDIA_BYTES:raise MediaError('Файл недоступен')
        source=self.media.owned_in(s,user_id,option['id'],'result')
        if source.size_bytes!=len(source.data) or source.sha256!=hashlib.sha256(source.data).hexdigest():raise MediaError('Файл недоступен')
        self.media.validate(Output(source.data,source.filename,source.content_type))
        clone_id=self.clone_id(user_id,source.id)
        prior=s.get(MediaObject,clone_id)
        if prior is None:
            s.execute(self.store.insert(MediaObject).values(id=clone_id,user_id=user_id,purpose='reference',kind=source.kind,
                filename=source.filename,content_type=source.content_type,size_bytes=source.size_bytes,sha256=source.sha256,data=source.data,
                duration_us=duration_us(source.data,source.kind)).on_conflict_do_nothing(index_elements=[MediaObject.id]))
            prior=s.get(MediaObject,clone_id)
        # Deterministic owner+result ID is idempotent; never overwrite a
        # conflicting object or change original result purpose/publication.
        if prior is None or prior.user_id!=user_id or prior.purpose!='reference' or prior.sha256!=source.sha256 or prior.data!=source.data or prior.kind!=source.kind or prior.content_type!=source.content_type:raise MediaError('Файл недоступен')
        return self.media.metadata(prior)
    def recipe(self,user_id,job_id):
        with self.store.transaction() as s:return self.recipe_in(s,user_id,job_id)
    def recipe_in(self,s,user_id,job_id):
        row=self._job(s,user_id,job_id)
        # An inherited prompt is NOT the viewer's own prompt, even if the
        # repeat's rendered result belongs to them. Never expose it.
        if is_service_recipe(row) or row.repeat_source_id is not None or row.trend_source_id is not None or row.kind not in ('image','video'):raise GenerationMissing('Рецепт недоступен')
        fields=set(GenerationInput.model_fields)-{'conversation'}
        try:value=GenerationInput.model_validate({k:v for k,v in row.payload.items() if k in fields})
        except (ValidationError,AttributeError) as exc:raise GenerationMissing('Рецепт недоступен') from exc
        if value.model!=row.model_key:raise GenerationMissing('Рецепт недоступен')
        ids=value.reference_ids
        kinds=dict(s.execute(select(MediaObject.id,MediaObject.kind).where(MediaObject.id.in_(ids),MediaObject.user_id==user_id,MediaObject.purpose=='reference')).all()) if ids else {}
        if any(kinds.get(i) not in ('image','video','audio') for i in ids):raise GenerationMissing('Исходные материалы недоступны')
        return {'job_id':row.id,'kind':row.kind,**value.model_dump(exclude={'conversation','reference_ids'}),
            'references':[{'url':'/api/v1/media/'+i,'kind':kinds[i]} for i in ids]}
