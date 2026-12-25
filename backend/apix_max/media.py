"""Bounded private byte store for development. No URL fetch or transcoding.

The database-backed implementation is explicit local/CI wiring, not a
production object-storage configuration. All access requires the owner ID.
"""
from dataclasses import dataclass
import hashlib
import re
import uuid
from sqlalchemy import select
from .db import MediaObject, Store
from .media_probe import duration_us

MAX_MEDIA_BYTES = 20 * 1024 * 1024

class MediaError(ValueError):
    pass
class MediaMissing(MediaError):
    pass

@dataclass(frozen=True)
class Output:
    data: bytes
    filename: str
    content_type: str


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
