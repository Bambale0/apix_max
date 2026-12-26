from datetime import datetime,timedelta,timezone
from io import BytesIO
import wave
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,MediaUploadSession,MediaUploadChunk,MediaObject
from apix_max.media_upload import MediaUploads,UploadInit,UploadConflict,UploadExpired,UploadQuota,CHUNK_BYTES,digest
from apix_max.media import MediaError,MediaMissing,MediaStore
from test_foundation import TOKEN,SECRET,auth


def init(data,name='test.wav',ctype='audio/wav',key=None):
    chunks=[data[i:i+CHUNK_BYTES] for i in range(0,len(data),CHUNK_BYTES)]
    h=[digest(c) for c in chunks]
    return UploadInit(request_key=key or digest(uuid4().bytes),filename=name,content_type=ctype,size_bytes=len(data),manifest_sha256=digest(''.join(h).encode())),chunks,h


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'upload.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'A','',None,'ru')).id;b=store.get_or_create(s,Identity(2,'B','',None,'ru')).id
    return url,store,a,b


def test_resume_restart_owner_exact_parts_and_original(env):
    url,store,a,b=env
    f=BytesIO()
    with wave.open(f,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(b'\0\0'*48000)
    data=f.getvalue();body,chunks,hashes=init(data)
    up=MediaUploads(store);session=up.start(a,body);sid=session['id']
    assert up.start(a,body)==session
    with pytest.raises(UploadConflict):up.start(a,body.model_copy(update={'filename':'other.wav'}))
    with pytest.raises(MediaMissing):up.status(b,sid)
    with pytest.raises(MediaMissing):up.put(b,sid,0,hashes[0],chunks[0])
    with pytest.raises(MediaMissing):up.finalize(b,sid)
    with pytest.raises(UploadConflict):up.finalize(a,sid)
    with pytest.raises(MediaError):up.put(a,sid,0,'0'*64,chunks[0])
    receipt=up.put(a,sid,0,hashes[0],chunks[0])
    assert up.put(a,sid,0,hashes[0],chunks[0])==receipt
    changed=b'x'*len(chunks[0])
    with pytest.raises(UploadConflict):up.put(a,sid,0,digest(changed),changed)
    resumed=MediaUploads(Store(url));assert resumed.start(a,body)['received']==[receipt]
    done=resumed.finalize(a,sid);mid=done['media']['id']
    assert done['media']['duration_us']==1000000 and done['media']['sha256']==digest(data)
    assert resumed.finalize(a,sid)==done and resumed.start(a,body)==done
    assert MediaStore(store).get(a,mid,'reference').data==data
    with store.transaction() as s:
        assert s.scalar(select(func.count(MediaUploadChunk.index)))==0
        assert s.scalar(select(func.count(MediaObject.id)))==1


def test_out_of_order_manifest_expiry_and_quota(env):
    _,store,a,b=env;up=MediaUploads(store);now=datetime.now(timezone.utc)
    body,chunks,h=init(b'x'*(CHUNK_BYTES+3),ctype='video/mp4',name='test.mp4')
    sid=up.start(a,body,now)['id'];up.put(a,sid,1,h[1],chunks[1],now)
    with pytest.raises(UploadConflict):up.finalize(a,sid,now)
    other=up.start(a,init(b'x')[0],now);up.start(a,init(b'y')[0],now)
    with pytest.raises(UploadQuota):up.start(a,init(b'z')[0],now)
    assert up.start(b,body,now)['id']!=sid
    with pytest.raises(UploadExpired):up.status(a,sid,now+timedelta(hours=3))
    assert up.sweep(now+timedelta(hours=3))==4
    resumed=up.start(a,body,now+timedelta(hours=3));assert resumed['id']==sid and resumed['received']==[]
    up.put(a,sid,1,h[1],chunks[1],now+timedelta(hours=3));wrong=b'y'*len(chunks[0])
    up.put(a,sid,0,digest(wrong),wrong,now+timedelta(hours=3))
    with pytest.raises(UploadConflict):up.finalize(a,sid,now+timedelta(hours=3))
    with store.transaction() as s:assert s.scalar(select(func.count(MediaObject.id)))==0


def test_api_resumable_original_gates_and_larger_local_cap(env,monkeypatch):
    url,store,a,b=env;settings=Settings(url,TOKEN,'test_bot',SECRET)
    data=b'\x89PNG\r\n\x1a\nsynthetic';body,chunks,h=init(data,'photo.png','image/png')
    disabled=TestClient(create_app(settings,store))
    assert disabled.post('/api/v1/media-uploads',json=body.model_dump(),headers=auth(1)).status_code==503
    monkeypatch.setenv('MAX_MEDIA_RESUMABLE_MAX_BYTES',str(30*1024*1024))
    c=TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True));root='/api/v1/media-uploads'
    assert c.get(root+'/policy',headers=auth(1)).json()['max_bytes']==30*1024*1024
    result=c.post(root,json=body.model_dump(),headers=auth(1));assert result.status_code==200;sid=result.json()['id']
    url=root+'/'+sid
    assert c.get(url,headers=auth(2)).status_code==404
    assert c.put(url+'/chunks/0',content=chunks[0],headers={**auth(1),'X-Chunk-SHA256':h[0]}).status_code==200
    finished=c.post(url+'/finalize',headers=auth(1));assert finished.status_code==200;mid=finished.json()['media']['id']
    assert c.get('/api/v1/media/'+mid,headers=auth(1)).content==data
    assert c.get('/api/v1/media/'+mid,headers=auth(2)).status_code==404
    # Raw endpoint stays unchanged; larger cap only applies to staged audio/video.
    huge=body.model_copy(update={'size_bytes':21*1024*1024,'request_key':digest(b'large')})
    assert c.post(root,json=huge.model_dump(),headers=auth(1)).status_code==422
    large=huge.model_copy(update={'content_type':'video/mp4','filename':'large.mp4'})
    assert c.post(root,json=large.model_dump(),headers=auth(1)).status_code==200


def test_large_video_finalized_original_with_explicit_local_cap(env):
    _,store,a,b=env
    # Deliberately opaque synthetic container bytes; duration is unknown and
    # measured-duration generation contracts must not infer it from input.
    data=b'x'*(21*1024*1024)
    body,chunks,h=init(data,'large.mp4','video/mp4')
    up=MediaUploads(store,max_bytes=30*1024*1024);sid=up.start(a,body)['id']
    for i in reversed(range(len(chunks))):up.put(a,sid,i,h[i],chunks[i])
    done=up.finalize(a,sid)['media']
    assert done['size']==len(data) and done['sha256']==digest(data) and done['duration_us'] is None
    assert MediaStore(store).get(a,done['id'],'reference').data==data
