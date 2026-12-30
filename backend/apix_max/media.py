"""Bounded private byte store for development. No URL fetch or transcoding.

The database-backed implementation is explicit local/CI wiring, not a
production object-storage configuration. All access requires the owner ID.
"""
from dataclasses import dataclass,field
import hashlib
import os
import shutil
import tempfile
import time
from datetime import datetime,timezone
from pathlib import Path
import re
import uuid
from sqlalchemy import select,insert,func,text
from .db import MediaObject, Store
from .media_probe import duration_us

MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_VIDEO_REFERENCE_BYTES = 96 * 1024 * 1024
IO_CHUNK = 64 * 1024
MAX_VIDEO_RESULT_BYTES = 200 * 1024 * 1024
MAX_IMAGE_RESULT_BYTES = 96 * 1024 * 1024
MEDIA_FREE_RESERVE = 512 * 1024 * 1024

def native_image_result_limit(value=None):
    if value is None:
        value=int(os.environ.get('MAX_TEST_NATIVE_IMAGE_RESULT_MAX_BYTES',str(MAX_MEDIA_BYTES)))
    if type(value) is not int or not MAX_MEDIA_BYTES<=value<=MAX_IMAGE_RESULT_BYTES:
        raise ValueError('Native image result cap must be 20–96 MiB')
    return value

def native_video_result_limit(value=None):
    if value is None:
        value=int(os.environ.get('MAX_TEST_NATIVE_VIDEO_RESULT_MAX_BYTES',str(MAX_MEDIA_BYTES)))
    if type(value) is not int or not MAX_MEDIA_BYTES<=value<=MAX_VIDEO_RESULT_BYTES:
        raise ValueError('Native video result cap must be 20–200 MiB')
    return value

def ensure_media_space(path,needed):
    if shutil.disk_usage(path).free<MEDIA_FREE_RESERVE+needed:
        raise MediaTemporaryUnavailable('Недостаточно места для безопасной обработки файла')

def spill_http_response(response,path,bound,*,seconds=45):
    if response.status_code!=200 or response.headers.get('Content-Encoding','identity').lower()!='identity':
        raise MediaError('Media request not confirmed')
    length=response.headers.get('Content-Length')
    if length is not None and (not length.isdecimal() or not 0<int(length)<=bound):raise MediaError('Media size outside bound')
    ensure_media_space(path.parent,int(length) if length is not None else bound)
    digest=hashlib.sha256();size=0;deadline=time.monotonic()+seconds
    with path.open('xb') as f:
        for chunk in response.iter_bytes(chunk_size=IO_CHUNK):
            if time.monotonic()>deadline:raise MediaError('Media request deadline exceeded')
            size+=len(chunk)
            if size>bound:raise MediaError('Media size outside bound')
            f.write(chunk);digest.update(chunk)
    if not size or (length is not None and size!=int(length)):raise MediaError('Incomplete media')
    return size,digest.hexdigest()


def native_av_reference_limit(value=None):
    if value is None:
        value=int(os.environ.get('MAX_TEST_NATIVE_AV_REFERENCE_MAX_BYTES',str(MAX_MEDIA_BYTES)))
    if type(value) is not int or not MAX_MEDIA_BYTES<=value<=MAX_VIDEO_REFERENCE_BYTES:
        raise ValueError('Native AV reference cap must be 20–96 MiB')
    return value


class MediaError(ValueError):
    pass
class MediaTemporaryUnavailable(MediaError):
    pass

class MediaMissing(MediaError):
    pass

@dataclass(frozen=True)
class Output:
    data: bytes
    filename: str
    content_type: str


@dataclass(frozen=True)
class StreamedOutput:
    path: Path
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    duration: int | None
    temporary: object | None=field(default=None,repr=False,compare=False)

    def close(self):
        if self.temporary is not None:self.temporary.cleanup()

@dataclass(frozen=True)
class StoredMediaRef:
    id: str
    kind: str


def media_kind(content_type):
    value=content_type.lower().split(';',1)[0].strip()
    return value.split('/',1)[0] if value.split('/',1)[0] in ('image','video','audio') else 'file'


def safe_filename(filename):
    if not isinstance(filename,str): raise MediaError('Имя файла недопустимо')
    value=filename.replace('\\','/').rsplit('/',1)[-1].strip()
    if not value or len(value)>255 or re.search(r'[\x00-\x1f\x7f]',value): raise MediaError('Имя файла недопустимо')
    return value

class MediaStore:
    def __init__(self,store:Store,max_bytes=MAX_MEDIA_BYTES):
        self.store=store; self.max_bytes=max_bytes

    def validate(self,output:Output):
        if not isinstance(output,Output) or not isinstance(output.data,bytes) or not 0<len(output.data)<=self.max_bytes:
            raise MediaError('Недопустимый размер файла')
        safe_filename(output.filename)
        if not isinstance(output.content_type,str) or not re.fullmatch(r'[A-Za-z0-9!#$&^_.+-]{1,63}/[A-Za-z0-9!#$&^_.+-]{1,63}', output.content_type):
            raise MediaError('Недопустимые метаданные файла')
        return media_kind(output.content_type)

    def create_in(self,s,user_id,purpose,output:Output):
        if purpose not in ('reference','result'):raise MediaError('Unknown media purpose')
        kind=self.validate(output)
        row=MediaObject(id=str(uuid.uuid4()),user_id=user_id,purpose=purpose,kind=kind,
            filename=safe_filename(output.filename),content_type=output.content_type.lower(),size_bytes=len(output.data),
            duration_us=duration_us(output.data,kind) if purpose=='reference' else None,
            sha256=hashlib.sha256(output.data).hexdigest(),data=output.data)
        s.add(row); s.flush(); return row

    def create_streamed_in(self,s,user_id,purpose,output:StreamedOutput):
        """Atomically persist verified bytes with SQLite incremental BLOB I/O.

        The trusted temporary file is private, bounded and re-hashed while
        writing. No schema change, partial BLOB or unverified link on failure.
        PostgreSQL retains its existing bounded bytes implementation.
        """
        if self.store.engine.dialect.name!='sqlite':
            raise MediaError('Streaming storage requires dedicated SQLite runtime')
        if purpose not in ('reference','result') or not isinstance(output,StreamedOutput) or not 0<output.size_bytes<=self.max_bytes:
            raise MediaError('Недопустимый размер файла')
        safe_filename(output.filename)
        if not re.fullmatch(r'[A-Za-z0-9!#$&^_.+-]{1,63}/[A-Za-z0-9!#$&^_.+-]{1,63}',output.content_type):
            raise MediaError('Недопустимые метаданные файла')
        kind=media_kind(output.content_type)
        if purpose=='reference' and kind in ('video','audio') and output.duration is None:
            raise MediaError('Media duration not confirmed')
        database=self.store.engine.url.database
        if database and database!=':memory:':ensure_media_space(Path(database).absolute().parent,2*output.size_bytes)
        mid=str(uuid.uuid4())
        s.execute(insert(MediaObject).values(id=mid,user_id=user_id,purpose=purpose,kind=kind,
            filename=safe_filename(output.filename),content_type=output.content_type,
            size_bytes=output.size_bytes,duration_us=output.duration if purpose=='reference' else None,
            sha256=output.sha256,data=func.zeroblob(output.size_bytes),created_at=datetime.now(timezone.utc)))
        rowid=s.execute(text('SELECT rowid FROM max_media_objects WHERE id=:id AND user_id=:uid'),{'id':mid,'uid':user_id}).scalar_one()
        connection=s.connection().connection.driver_connection
        digest=hashlib.sha256();size=0
        with output.path.open('rb') as source, connection.blobopen('max_media_objects','data',rowid,readonly=False) as dest:
            while chunk:=source.read(IO_CHUNK):
                size+=len(chunk)
                if size>output.size_bytes:raise MediaError('Media size changed')
                digest.update(chunk);dest.write(chunk)
        if size!=output.size_bytes or digest.hexdigest()!=output.sha256:raise MediaError('Media bytes changed')
        return StoredMediaRef(mid,kind)

    def export_streamed_in(self,s,obj,user_id,purpose,*,max_bytes):
        """Spill exact owner-scoped SQLite BLOB to temporary private storage."""
        if self.store.engine.dialect.name!='sqlite' or obj.user_id!=user_id or obj.purpose!=purpose:
            raise MediaMissing('Файл не найден')
        if not 0<obj.size_bytes<=max_bytes:
            raise MediaError('Media size outside bound')
        temporary=tempfile.TemporaryDirectory(prefix='apix-max-export-')
        path=Path(temporary.name)/'data'
        try:
            ensure_media_space(path.parent,obj.size_bytes)
            rowid=s.execute(text('SELECT rowid FROM max_media_objects WHERE id=:id AND user_id=:uid AND purpose=:purpose'),
                {'id':obj.id,'uid':user_id,'purpose':purpose}).scalar_one()
            connection=s.connection().connection.driver_connection
            digest=hashlib.sha256();size=0
            with connection.blobopen('max_media_objects','data',rowid,readonly=True) as blob,path.open('xb') as dest:
                while chunk:=blob.read(IO_CHUNK):
                    size+=len(chunk)
                    if size>obj.size_bytes:raise MediaError('Media bytes changed')
                    digest.update(chunk);dest.write(chunk)
            if size!=obj.size_bytes or digest.hexdigest()!=obj.sha256:raise MediaError('Media bytes changed')
            return StreamedOutput(path,obj.filename,obj.content_type,size,obj.sha256,obj.duration_us,temporary)
        except BaseException:
            temporary.cleanup()
            raise

    def create_reference(self,user_id,output):
        with self.store.transaction() as s:return self.metadata(self.create_in(s,user_id,'reference',output))

    @staticmethod
    def metadata(row):
        return {'id':row.id,'filename':row.filename,'content_type':row.content_type,'kind':row.kind,
                'size':row.size_bytes,'duration_us':row.duration_us,'sha256':row.sha256,'purpose':row.purpose}

    def owned_in(self,s,user_id,media_id,purpose=None):
        if not isinstance(media_id,str) or len(media_id)!=36: raise MediaMissing('Файл не найден')
        q=select(MediaObject).where(MediaObject.id==media_id,MediaObject.user_id==user_id)
        if purpose is not None:q=q.where(MediaObject.purpose==purpose)
        row=s.scalar(q)
        if row is None:raise MediaMissing('Файл не найден')
        return row

    def get(self,user_id,media_id,purpose=None):
        with self.store.transaction() as s:return self.owned_in(s,user_id,media_id,purpose)
