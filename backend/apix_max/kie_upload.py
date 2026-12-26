"""KIE binary stream upload for already-owned immutable private references.

Only the documented fixed authenticated upload origin receives the key.
Temporary provider URLs go only to Market createTask, not to the app/user.
"""
import hashlib
import re
from urllib.parse import urlsplit
from uuid import uuid4
import httpx
from sqlalchemy import select
from .db import GenerationJob,MarketUploadBinding
from .media import MediaError
from .image_dimensions import minimum_dimensions
from .neironych import image_type
from .payment_runtime import checkout_url

UPLOAD_ORIGIN='https://kieai.redpandaai.co'
TEMP_HOST='tempfile.redpandaai.co'
TOTAL_LIMIT=48*1024*1024
FILE_LIMIT=30*1024*1024
MAX_RESPONSE=1024*1024


def digest(value):return hashlib.sha256(value.encode('utf-8')).hexdigest()


class UploadConflict(ValueError):pass


class PrivateMarketUpload:
    def __init__(self,media,client,key,parse):
        self.media=media;self.client=client;self._key=key;self.parse=parse

    def _job(self,s,actor,operation,payload,*,kind="image",lock=False):
        q=select(GenerationJob).where(GenerationJob.user_id==actor,GenerationJob.provider_client_id==operation,
            GenerationJob.kind==kind,GenerationJob.model_key==payload['model'])
        row=s.scalar(q.with_for_update() if lock else q)
        if row is None or row.payload!=payload:raise UploadConflict('Generation identity not confirmed')
        return row

    def _files(self,actor,operation,payload,*,kind="image",policy=None,max_bytes=None,allowed_mimes=(),max_file_bytes=None,min_dimension=None,max_aspect_milli=None):
        with self.media.store.transaction() as s:
            row=self._job(s,actor,operation,payload,kind=kind,lock=True)
            if row.status!='submitting' or s.get(MarketUploadBinding,row.id) is not None:raise UploadConflict('Submission may already exist')
            files=[];total=0
            for mid in payload['reference_ids']:
                obj=self.media.owned_in(s,actor,mid,'reference')
                fmt=image_type(obj.data)
                if (obj.kind!='image' or fmt is None or fmt[0] not in ('image/png','image/jpeg','image/webp')
                    or allowed_mimes and fmt[0] not in allowed_mimes
                    or obj.content_type!=fmt[0] or not 0<len(obj.data)==obj.size_bytes<=min(FILE_LIMIT,self.media.max_bytes,max_file_bytes or FILE_LIMIT)
                    or hashlib.sha256(obj.data).hexdigest()!=obj.sha256):raise MediaError('Invalid owned reference')
                if min_dimension and not minimum_dimensions(obj.data,fmt[0],min_dimension,max_aspect_milli):raise MediaError('Photo dimensions below provider minimum')
                total+=obj.size_bytes
                if total>min(TOTAL_LIMIT,max_bytes or TOTAL_LIMIT):raise MediaError('Reference byte budget exceeded')
                files.append((mid,obj.sha256,obj.data,fmt))
            if policy is not None:
                policy.check(mode=payload["mode"],prompt=payload["prompt"],duration=payload.get("duration"),refs=[("image",len(data),None) for _,_,data,_ in files])
            # Commit a durable upload claim before any external upload. No
            # retry after interruption; an empty evidence list is incomplete.
            s.add(MarketUploadBinding(job_id=row.id,evidence=[]))
            return files

    def _upload(self,data,fmt,folder):
        # Random filename and path, never user's original name or public MAX ID.
        name=uuid4().hex+'.'+fmt[1]
        req=httpx.Request('POST',UPLOAD_ORIGIN+'/api/file-stream-upload',
            headers={'Authorization':'Bearer '+self._key,'Accept':'application/json'},
            files={'file':(name,data,fmt[0])},data={'uploadPath':folder,'fileName':name})
        res=self.client.send(req,auth=None,stream=True,follow_redirects=False)
        try:
            if res.status_code!=200:raise ValueError('Upload not confirmed')
            raw=bytearray()
            for chunk in res.iter_bytes():
                if len(raw)+len(chunk)>MAX_RESPONSE:raise ValueError('Oversized upload response')
                raw.extend(chunk)
            obj=self.parse(raw);receipt=obj.get('data')
            if obj.get('success') is not True or type(obj.get('code')) is not int or obj['code']!=200 or not isinstance(receipt,dict):raise ValueError('Upload not confirmed')
            path=receipt.get('filePath');url=receipt.get('downloadUrl')
            if (receipt.get('fileName')!=name or type(receipt.get('fileSize')) is not int or receipt['fileSize']!=len(data)
                or receipt.get('mimeType')!=fmt[0] or not isinstance(path,str) or len(path)>1024
                or not re.fullmatch(r'[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*',path)
                or any(x in ('.','..') for x in path.split('/'))
                or not (path==folder+'/'+name or path.endswith('/'+folder+'/'+name))
                or not checkout_url(url,{TEMP_HOST})):
                raise ValueError('Invalid upload receipt')
            # KIE documents both account-prefixed and unprefixed filePath.
            # The direct URL path may include an additional safe account prefix.
            parts=urlsplit(url).path.lstrip('/').split('/')
            if any(not re.fullmatch(r'[A-Za-z0-9_.-]+',x) or x in ('.','..') for x in parts) or not (('/'.join(parts)==path) or ('/'.join(parts).endswith('/'+path))):
                raise ValueError('Upload URL does not match receipt path')
            return url
        finally:res.close()

    def prepare(self,actor,operation,payload,*,kind="image",policy=None,max_bytes=None,allowed_mimes=(),max_file_bytes=None,min_dimension=None,max_aspect_milli=None):
        files=self._files(actor,operation,payload,kind=kind,policy=policy,max_bytes=max_bytes,allowed_mimes=allowed_mimes,max_file_bytes=max_file_bytes,min_dimension=min_dimension,max_aspect_milli=max_aspect_milli)
        urls=[];proof=[];folder='max-studio/'+uuid4().hex
        for mid,sha,data,fmt in files:
            url=self._upload(data,fmt,folder)
            urls.append(url);proof.append({'media_id':mid,'media_sha256':sha,'url_sha256':digest(url)})
        if len(set(urls))!=len(urls):raise ValueError('Duplicate upstream upload URL')
        # Persist only binding hashes, before the one paid generation POST.
        # Job row lock also fences simultaneous attempts using the same operation.
        with self.media.store.transaction() as s:
            row=self._job(s,actor,operation,payload,kind=kind,lock=True)
            binding=s.get(MarketUploadBinding,row.id)
            if row.status!='submitting' or binding is None or binding.evidence!=[]:raise UploadConflict('Submission may already exist')
            binding.evidence=proof
        return urls

    def matches(self,actor,operation,payload,urls,*,kind="image"):
        if not isinstance(urls,list) or len(urls)!=len(payload['reference_ids']) or any(not checkout_url(u,{TEMP_HOST}) for u in urls):return False
        with self.media.store.transaction() as s:
            row=self._job(s,actor,operation,payload,kind=kind)
            binding=s.get(MarketUploadBinding,row.id)
            if binding is None:return False
            proof=binding.evidence
            return len(proof)==len(urls) and [p['media_id'] for p in proof]==payload['reference_ids'] and [p['url_sha256'] for p in proof]==[digest(u) for u in urls]
