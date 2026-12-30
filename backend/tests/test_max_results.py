import json
import shutil
import subprocess
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,GenerationJob,BotResultPart,BotResultRequest
from apix_max.generation import GenerationService,SubmitInput,ProviderOutcome
from apix_max.media import MediaStore,Output
from apix_max.wallet import Wallet
from apix_max.max_results import MaxResultTransport,request_result,materialize_once,drain_result_once,result_status
from test_foundation import TOKEN,SECRET
from test_bot_flow import callback,message,send,choose

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'
HOST='uploads.example.invalid'

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'result.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        for kind in ('image','video','music','assistant'):
            s.add(CatalogModel(key='qa-'+kind,kind=kind,enabled=True,revision=1,contract={
                'display_name':kind,'credits_minor':100,'credits':1,'generation':{'verified':True,'modes':['text'],
                'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    Wallet(store).credit(uid,'seed',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,bot_flows_enabled=True,bot_delivery_enabled=True)) as c:
        yield store,uid,c

class Provider:
    def __init__(self,result):self.result=result
    def submit(self,**kwargs):return self.result

def make_job(env,kind,output):
    store,uid,c=env;svc=GenerationService(store,enabled=True)
    job=svc.submit(uid,kind,SubmitInput(model='qa-'+kind,prompt='synthetic',request_key=uuid4().hex,quote_revision=1,quoted_minor=100))
    assert svc.run_once(Provider(ProviderOutcome('done',result={'text':output} if isinstance(output,str) else None,media=() if isinstance(output,str) else (output,))))
    return job['id']

def test_automatic_bot_delivery_and_owner_explicit_dedup(env):
    store,uid,c=env
    models=send(env,message('/photo'));prompt=send(env,callback(choose(models,'image')))
    ready=send(env,message('test'));quoted=send(env,callback(choose(ready,'Проверить цену')))
    accepted=send(env,callback(choose(quoted,'Запустить')))
    assert 'Результат будет отправлен' in accepted['text']
    svc=GenerationService(store,enabled=True);assert svc.run_once(Provider(ProviderOutcome('done',media=(Output(PNG,'x.png','image/png'),))))
    with store.transaction() as s:
        req=s.scalar(select(BotResultRequest));jid=req.job_id
    assert 'не найдена' in send(env,callback('apix:deliver:'+str(jid),uid=2))['text']
    send(env,callback('apix:deliver:'+str(jid)));send(env,callback('apix:deliver:'+str(jid)))
    with store.transaction() as s:assert s.scalar(select(func.count(BotResultRequest.job_id)))==1
    assert materialize_once(store)=='disabled'
    assert materialize_once(store,enabled=True)=='materialized'
    assert materialize_once(store,enabled=True)=='idle'
    calls=[]
    def handler(req):
        calls.append((req.method,req.url.host,req.url.path))
        if req.url.path=='/uploads':
            assert req.headers['Authorization']=='synthetic' and req.url.params['type']=='image'
            return httpx.Response(200,json={'url':f'https://{HOST}/image'})
        if req.url.host==HOST:
            assert 'Authorization' not in req.headers and 'Cookie' not in req.headers
            assert PNG in req.content and b'name="data"' in req.content
            return httpx.Response(200,json={'photos':{'id':{'token':'photo-token'}}})
        assert req.url.path=='/messages' and req.url.params['user_id']=='1'
        body=json.loads(req.content);assert body['attachments']==[{'type':'image','payload':{'token':'photo-token'}}]
        return httpx.Response(200,json={'message':{'body':{'mid':'m1'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(handler),headers={'Authorization':'unrelated'},cookies={'old':'cookie'}) as client:
        tr=MaxResultTransport(client,'synthetic',upload_hosts={'image':[HOST]},enabled=True)
        assert drain_result_once(store,tr)=='disabled'
        assert drain_result_once(store,tr,enabled=True)=='ready'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))=='sent'
        assert drain_result_once(store,tr,enabled=True)=='idle'
    with store.transaction() as s:assert result_status(s,uid,jid)=='sent'
    assert len(calls)==3 and Wallet(store).balance(uid)==900

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_video_and_audio_ticket_retval_and_exact_not_ready_retry(tmp_path,env):
    store,uid,_=env;mp4=tmp_path/'clip.mp4';wav=tmp_path/'audio.wav'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1','-c:v','mpeg4','-y',str(mp4)],check=True,timeout=10)
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','anullsrc=r=8000:cl=mono','-t','1','-y',str(wav)],check=True,timeout=10)
    ids=[make_job(env,'video',Output(mp4.read_bytes(),'clip.mp4','video/mp4')),make_job(env,'music',Output(wav.read_bytes(),'audio.wav','audio/wav'))]
    with store.transaction() as s:
        for jid in ids:request_result(store,s,uid,jid)
    assert [materialize_once(store,enabled=True) for _ in range(3)]==['materialized','materialized','idle']
    calls=[];first=True
    def handler(req):
        nonlocal first
        calls.append(req.url.path)
        if req.url.path=='/uploads':
            kind=req.url.params['type'];return httpx.Response(200,json={'url':f'https://{HOST}/{kind}','token':kind+'-token'})
        if req.url.host==HOST:
            assert 'Authorization' not in req.headers
            assert (mp4.read_bytes() if req.url.path=='/video' else wav.read_bytes()) in req.content
            return httpx.Response(200,content=b'<retval>1</retval>')
        data=json.loads(req.content);kind=data['attachments'][0]['type'];assert data['attachments'][0]['payload']['token']==kind+'-token'
        if first:
            first=False;return httpx.Response(400,json={'code':'attachment.not.ready','message':'Key: errors.process.attachment.file.not.processed'})
        return httpx.Response(200,json={'message':{'body':{'mid':'m-'+kind}}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxResultTransport(client,'synthetic',upload_hosts={'video':[HOST],'audio':[HOST]},enabled=True)
        assert drain_result_once(store,tr,enabled=True)=='ready'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=10))=='ready'
        # Retry precisely the same video token, no new upload.
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=30))=='sent'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=31))=='ready'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=40))=='sent'
    assert calls.count('/uploads')==2 and calls.count('/messages')==3
    with store.transaction() as s:assert all(result_status(s,uid,jid)=='sent' for jid in ids)

def test_unknown_send_never_requeues_or_resends_and_text_exact(env):
    store,uid,_=env;txt='a'*7200;jid=make_job(env,'assistant',txt)
    with store.transaction() as s:request_result(store,s,uid,jid)
    assert materialize_once(store,enabled=True)=='materialized'
    with store.transaction() as s:
        parts=s.scalars(select(BotResultPart).where(BotResultPart.job_id==jid).order_by(BotResultPart.ordinal)).all()
        assert ''.join(p.text.split('\n',1)[1] for p in parts)==txt
    calls=[]
    def handler(req):
        calls.append(req.url.path);raise httpx.ReadTimeout('unknown',request=req)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxResultTransport(client,'synthetic',enabled=True)
        assert drain_result_once(store,tr,enabled=True)=='unknown'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(minutes=1))=='idle'
        with store.transaction() as s:request_result(store,s,uid,jid,retry_blocked=True)
        assert drain_result_once(store,tr,enabled=True)=='idle'
    assert calls==['/messages']

def test_unreviewed_upload_ticket_and_redirect_never_send_data_or_auth():
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(200,json={'url':'https://evil.invalid/upload'})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxResultTransport(client,'synthetic',upload_hosts={'image':[HOST]},enabled=True)
        with pytest.raises(ValueError):tr.upload('image',Output(PNG,'x.png','image/png'))
    assert calls==['platform-api2.max.ru']
    calls=[]
    def redirect(req):
        calls.append(req.url.host)
        if req.url.host=='platform-api2.max.ru':return httpx.Response(200,json={'url':f'https://{HOST}/upload'})
        assert 'Authorization' not in req.headers
        return httpx.Response(302,headers={'Location':'https://evil.invalid/steal'})
    with httpx.Client(transport=httpx.MockTransport(redirect),follow_redirects=True) as client:
        tr=MaxResultTransport(client,'synthetic',upload_hosts={'image':[HOST]},enabled=True)
        with pytest.raises(ValueError):tr.upload('image',Output(PNG,'x.png','image/png'))
    assert calls==['platform-api2.max.ru',HOST]


def test_small_original_with_large_image_edge_is_file_not_native_photo(env):
    import struct,zlib
    def chunk(tag,data):return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',8000,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\x00'+bytes(8000*3)))+chunk(b'IEND',b'')
    store,uid,c=env;job=make_job(env,'image',Output(png,'wide.png','image/png'))
    with store.transaction() as s:request_result(store,s,uid,job)
    assert materialize_once(store,enabled=True)=='materialized'
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path=='/uploads':
            assert req.url.params['type']=='file'
            return httpx.Response(200,json={'url':f'https://{HOST}/file'})
        if req.url.host==HOST:
            assert png in req.content and b'wide.png' in req.content
            return httpx.Response(200,json={'fileId':1,'token':'file-token'})
        assert json.loads(req.content)['attachments']==[{'type':'file','payload':{'token':'file-token'}}]
        return httpx.Response(200,json={'message':{'body':{'mid':'m'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        tr=MaxResultTransport(c,'synthetic',upload_hosts={'file':[HOST]},enabled=True)
        assert drain_result_once(store,tr,enabled=True)=='ready'
        assert drain_result_once(store,tr,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=10))=='sent'
    assert calls==['/uploads','/file','/messages']
