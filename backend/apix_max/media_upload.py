"""Bounded DB-backed resumable private reference ingress.

The DB is local/CI storage, not a production object-store design. No links
are issued until exact manifest and original bytes are atomically finalized.
"""
from datetime import datetime,timedelta,timezone
import hashlib
import re
from uuid import uuid4
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import delete,func,select,update
from .db import MediaUploadSession as Session,MediaUploadChunk as Chunk,MediaUploadGate as Gate
from .media import MediaStore,MediaError,MediaMissing,Output,safe_filename,media_kind,MAX_MEDIA_BYTES

CHUNK_BYTES=2*1024*1024
MAX_LOCAL_BYTES=100*1024*1024
TTL=timedelta(hours=2)
MAX_ACTIVE_OWNER=3
MAX_ACTIVE_GLOBAL=64
MAX_RESERVED_BYTES=2*1024*1024*1024


def digest(b):return hashlib.sha256(b).hexdigest()


class UploadConflict(MediaError):pass
class UploadExpired(MediaError):pass
class UploadQuota(MediaError):pass


class UploadInit(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_key:str=Field(pattern=r'^[a-f0-9]{64}$')
    filename:str=Field(min_length=1,max_length=255)
    content_type:str=Field(pattern=r'^[A-Za-z0-9!#$&^_.+-]{1,63}/[A-Za-z0-9!#$&^_.+-]{1,63}$')
    size_bytes:int=Field(gt=0,le=MAX_LOCAL_BYTES,strict=True)
    manifest_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')


def upload_limit(value):
    if type(value) is not int or not MAX_MEDIA_BYTES<=value<=MAX_LOCAL_BYTES:raise ValueError('Local upload cap must be 20–100 MiB')
    return value


class MediaUploads:
    def __init__(self,store,*,max_bytes=MAX_MEDIA_BYTES):
        self.store=store;self.max_bytes=upload_limit(max_bytes);self.media=MediaStore(store,self.max_bytes)

    @staticmethod
    def _time(now):return now or datetime.now(timezone.utc)

    def _gate(self,s):
        s.execute(self.store.insert(Gate).values(id=1).on_conflict_do_nothing())
        # No-op write serializes initial admission and cleanup on both engines.
        s.execute(update(Gate).where(Gate.id==1).values(id=1))

    def _lock(self,s,uid,sid):
        if not isinstance(sid,str) or not re.fullmatch(r'[0-9a-f-]{36}',sid):raise MediaMissing('Загрузка не найдена')
        found=s.scalar(update(Session).where(Session.id==sid,Session.user_id==uid).values(status=Session.status).returning(Session.id))
        if found is None:raise MediaMissing('Загрузка не найдена')
        return s.get(Session,found)

    @staticmethod
    def _active(row,now):
        if row.status!='active' or row.expires_at.replace(tzinfo=timezone.utc)<=now:raise UploadExpired('Сессия загрузки истекла')

    @staticmethod
    def _count(row):return (row.size_bytes+CHUNK_BYTES-1)//CHUNK_BYTES

    def _view(self,s,row):
        if row.status=='complete':
            return {'id':row.id,'status':'complete','media':self.media.metadata(self.media.owned_in(s,row.user_id,row.media_id,'reference'))}
        items=s.execute(select(Chunk.index,Chunk.sha256).where(Chunk.session_id==row.id).order_by(Chunk.index)).all()
        return {'id':row.id,'status':row.status,'chunk_bytes':CHUNK_BYTES,'size_bytes':row.size_bytes,
                'received':[{'index':i,'sha256':sha} for i,sha in items]}

    def _expire(self,s,now):
        # Admission gate protects expiry and quota; chunk mutations lock session
        # and recheck expiry. Expired metadata tombstones carry no file bytes.
        rows=s.scalars(select(Session).where(Session.status=='active',Session.expires_at<=now).with_for_update()).all()
        for row in rows:
            # SQLite may have waited on a concurrent writer; recheck current state.
            if row.status=='active':
                s.execute(delete(Chunk).where(Chunk.session_id==row.id))
                row.status='expired'
        return len(rows)

    def sweep(self,now=None):
        with self.store.transaction() as s:
            self._gate(s);return self._expire(s,self._time(now))

    def start(self,uid,body:UploadInit,now=None):
        now=self._time(now);name=safe_filename(body.filename);ctype=body.content_type.lower()
        cap=MAX_MEDIA_BYTES if media_kind(ctype) not in ('audio','video') else self.max_bytes
        if body.size_bytes>cap:raise MediaError('Файл слишком большой')
        with self.store.transaction() as s:
            self._gate(s);self._expire(s,now)
            row=s.scalar(select(Session).where(Session.user_id==uid,Session.request_key==body.request_key).with_for_update())
            identity=(name,ctype,body.size_bytes,body.manifest_sha256)
            if row is not None:
                if (row.filename,row.content_type,row.size_bytes,row.manifest_sha256)!=identity:raise UploadConflict('Ключ загрузки уже занят')
                if row.status!='expired':return self._view(s,row)
            active,used=s.execute(select(func.count(Session.id),func.coalesce(func.sum(Session.size_bytes),0)).where(Session.status=='active')).one()
            owner=s.scalar(select(func.count(Session.id)).where(Session.status=='active',Session.user_id==uid))
            if owner>=MAX_ACTIVE_OWNER or active>=MAX_ACTIVE_GLOBAL or used+body.size_bytes>MAX_RESERVED_BYTES:raise UploadQuota('Слишком много незавершённых загрузок')
            if row is None:
                row=Session(id=str(uuid4()),user_id=uid,request_key=body.request_key,filename=name,content_type=ctype,
                    size_bytes=body.size_bytes,manifest_sha256=body.manifest_sha256,status='active',expires_at=now+TTL)
                s.add(row);s.flush()
            else:row.status='active';row.expires_at=now+TTL
            return self._view(s,row)

    def status(self,uid,sid,now=None):
        with self.store.transaction() as s:
            row=self._lock(s,uid,sid)
            if row.status!='complete':self._active(row,self._time(now))
            return self._view(s,row)

    def put(self,uid,sid,index,sha,data,now=None):
        if type(index) is not int or index<0 or not isinstance(data,bytes) or not isinstance(sha,str) or digest(data)!=sha:raise MediaError('Контрольная сумма части не совпала')
        with self.store.transaction() as s:
            row=self._lock(s,uid,sid);self._active(row,self._time(now))
            if index>=self._count(row) or len(data)!=min(CHUNK_BYTES,row.size_bytes-index*CHUNK_BYTES):raise MediaError('Неверный размер или номер части')
            existing=s.get(Chunk,(row.id,index))
            if existing is not None:
                if existing.sha256!=sha or existing.data!=data:raise UploadConflict('Часть уже загружена с другими данными')
            else:s.add(Chunk(session_id=row.id,index=index,sha256=sha,data=data))
            return {'index':index,'sha256':sha}

    def finalize(self,uid,sid,now=None):
        with self.store.transaction() as s:
            row=self._lock(s,uid,sid)
            if row.status=='complete':return self._view(s,row)
            self._active(row,self._time(now))
            chunks=s.scalars(select(Chunk).where(Chunk.session_id==row.id).order_by(Chunk.index)).all()
            if len(chunks)!=self._count(row):raise UploadConflict('Загрузка ещё не завершена')
            for i,c in enumerate(chunks):
                if c.index!=i or len(c.data)!=min(CHUNK_BYTES,row.size_bytes-i*CHUNK_BYTES) or digest(c.data)!=c.sha256:raise UploadConflict('Данные части повреждены')
            if digest(''.join(c.sha256 for c in chunks).encode('ascii'))!=row.manifest_sha256:raise UploadConflict('Контрольная сумма файла не совпала')
            data=b''.join(c.data for c in chunks)
            asset=self.media.create_in(s,uid,'reference',Output(data,row.filename,row.content_type))
            row.media_id=asset.id;row.status='complete'
            s.execute(delete(Chunk).where(Chunk.session_id==row.id))
            return self._view(s,row)
