"""Explicit, revocable publication of completed results only. Never expose source references."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select
from .db import FeedLike, FeedPublication, GenerationJob, MediaObject, Store, User
from .media import MediaStore, MediaMissing
from .repeat import source_eligible

PUBLIC_TYPES = {
    'image': {'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/bmp'},
    'video': {'video/mp4', 'video/webm', 'video/quicktime'},
}


class FeedError(ValueError):
    pass


class FeedMissing(FeedError):
    pass


class FeedDisabled(FeedError):
    pass


class FeedService:
    def __init__(self, store: Store, *, enabled=False, repeat_enabled=False):
        self.store = store
        self.media = MediaStore(store)
        self.enabled = enabled
        self.repeat_enabled = repeat_enabled

    def _require(self):
        if not self.enabled:
            raise FeedDisabled('Публикации пока недоступны')

    def _owner_job(self, s, actor, job_id):
        row = s.scalar(select(GenerationJob).where(
            GenerationJob.id == job_id, GenerationJob.user_id == actor).with_for_update())
        if row is None:
            raise FeedMissing('Работа не найдена')
        return row

    @staticmethod
    def _result_ids(job):
        return (job.result or {}).get('media_ids') or []

    def _publishable(self, s, job):
        if job.status != 'done' or job.kind not in PUBLIC_TYPES:
            return False
        ids = self._result_ids(job)
        if not ids or len(ids) > 4:
            return False
        rows = dict(s.execute(select(MediaObject.id,MediaObject.content_type).where(
            MediaObject.id.in_(ids),MediaObject.user_id==job.user_id,MediaObject.purpose=='result')).all())
        return all(rows.get(media_id) in PUBLIC_TYPES[job.kind] for media_id in ids)

    def enrich(self, actor, views):
        if not self.enabled or not views:
            return views
        candidates = [v['id'] for v in views if v['status']=='done' and v['gen_type'] in PUBLIC_TYPES and v['result_url']]
        if not candidates:
            return views
        with self.store.transaction() as s:
            jobs = s.scalars(select(GenerationJob).where(GenerationJob.user_id==actor,GenerationJob.id.in_(candidates))).all()
            active = set(s.scalars(select(FeedPublication.generation_id).where(FeedPublication.generation_id.in_(candidates))).all())
            allowed = {j.id for j in jobs if self._publishable(s,j)}
            return [dict(v,publication_allowed=v['id'] in allowed,is_public_feed=v['id'] in active) for v in views]

    def publish(self,actor,job_id):
        with self.store.transaction() as s:return self.publish_in(s,actor,job_id)

    def publish_in(self,s,actor,job_id):
        self._require()
        job=self._owner_job(s,actor,job_id)
        if not self._publishable(s,job):raise FeedError('Работу нельзя опубликовать')
        stmt=self.store.insert(FeedPublication).values(generation_id=job.id,public_key=str(uuid4()),
            created_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=[FeedPublication.generation_id])
        s.execute(stmt)
        return {'is_public_feed':True}

    def remove(self, actor, job_id):
        with self.store.transaction() as s:return self.remove_in(s,actor,job_id)

    def remove_in(self,s,actor,job_id,*,public_key=None):
        self._require()
        self._owner_job(s,actor,job_id)
        publication=s.get(FeedPublication,job_id,populate_existing=True,with_for_update=True)
        if public_key is not None and (publication is None or publication.public_key!=public_key):
            raise FeedMissing('Публикация изменилась')
        if publication is not None:s.delete(publication)
        return {'is_public_feed':False}

    @staticmethod
    def _live_query():
        return (select(FeedPublication,GenerationJob,User)
                .join(GenerationJob,GenerationJob.id==FeedPublication.generation_id)
                .join(User,User.id==GenerationJob.user_id)
                .where(GenerationJob.status=='done',User.is_blocked.is_(False)))

    def _view(self, s, publication, job, author, viewer, likes):
        # Use a revocable public alias and slot, never internal private media IDs.
        urls=[f'/api/v1/feed-media/{publication.public_key}/{i}' for i,_ in enumerate(self._result_ids(job))]
        return {'id':job.id,'model':job.model_key,'gen_type':job.kind,'native_generation':True,
                'repeat_available':self.repeat_enabled and source_eligible(s,job,self.store),'prompt_hidden':True,'result_url':urls[0] if urls else '',
                'result_urls':urls,'likes_count':likes,'is_mine':viewer==job.user_id,
                'remixes':s.scalar(select(func.count(GenerationJob.id)).where(GenerationJob.status=='done',
                    (GenerationJob.root_source_id==job.id if job.root_source_id is None else GenerationJob.repeat_source_id==job.id))),
                'aspect_ratio':job.payload.get('aspect_ratio'), 'author':author.first_name or 'Автор'}

    def list(self, viewer, source='recent', limit=96, *, mine=False, offset=0):
        with self.store.transaction() as s:
            return self.list_in(s,viewer,source,limit,mine=mine,offset=offset)

    def list_in(self,s,viewer,source='recent',limit=96,*,mine=False,offset=0):
        if not self.enabled:return []
        votes=select(func.count(FeedLike.user_id)).where(FeedLike.generation_id==FeedPublication.generation_id).correlate(FeedPublication).scalar_subquery()
        query=self._live_query().add_columns(votes)
        if mine:query=query.where(GenerationJob.user_id==viewer)
        if source=='top_day':
            query=query.where(FeedPublication.created_at>=datetime.now(timezone.utc)-timedelta(days=1))
        if source in ('top','top_day'):
            query=query.order_by(votes.desc(),FeedPublication.created_at.desc(),FeedPublication.generation_id.desc())
        else:
            query=query.order_by(FeedPublication.created_at.desc(),FeedPublication.generation_id.desc())
        return [self._view(s,pub,job,author,viewer,likes) for pub,job,author,likes in s.execute(query.offset(offset).limit(limit))]

    def item(self, viewer, job_id):
        with self.store.transaction() as s:return self.item_in(s,viewer,job_id)

    def item_in(self,s,viewer,job_id):
        self._require()
        row=s.execute(self._live_query().where(FeedPublication.generation_id==job_id)).one_or_none()
        if row is None:raise FeedMissing('Публикация не найдена')
        votes=s.scalar(select(func.count(FeedLike.user_id)).where(FeedLike.generation_id==job_id))
        return self._view(s,*row,viewer,votes)

    def like(self, actor, job_id):
        with self.store.transaction() as s:return self.like_in(s,actor,job_id)

    def like_in(self,s,actor,job_id):
        self._require()
        # Same lock order as publish/remove, avoiding a multi-table lock cycle.
        s.scalar(select(GenerationJob.id).where(GenerationJob.id==job_id).with_for_update())
        row=s.execute(self._live_query().where(FeedPublication.generation_id==job_id)).one_or_none()
        if row is None:raise FeedMissing('Публикация не найдена')
        if row[1].user_id != actor:
            stmt=self.store.insert(FeedLike).values(generation_id=job_id,user_id=actor,
                created_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=[FeedLike.generation_id,FeedLike.user_id])
            s.execute(stmt)
        return {'likes_count':s.scalar(select(func.count(FeedLike.user_id)).where(FeedLike.generation_id==job_id))}

    def media_at(self, key, index):
        self._require()
        with self.store.transaction() as s:
            row=s.execute(self._live_query().where(FeedPublication.public_key==key)).one_or_none()
            if row is None:
                raise FeedMissing('Файл не найден')
            _,job,_=row
            ids=self._result_ids(job)
            if index<0 or index>=len(ids):
                raise FeedMissing('Файл не найден')
            try:
                media=self.media.owned_in(s,job.user_id,ids[index],'result')
            except MediaMissing:
                raise FeedMissing('Файл не найден') from None
            if media.content_type not in PUBLIC_TYPES.get(job.kind,set()):
                raise FeedMissing('Файл не найден')
            return media
