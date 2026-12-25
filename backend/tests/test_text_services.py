import base64
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import subprocess
import shutil
import httpx
import pytest
from sqlalchemy import select,func
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,WalletReservation
from apix_max.catalog import Catalog
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,GenerationDisabled
from apix_max.media import MediaStore,Output
from apix_max.neironych import NeironychAdapter
from apix_max.text_candidates import stage_local,text_candidates

@pytest.fixture
def env(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'text.db'));store.initialize_local_schema()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'OTHER','',None,'ru')).id
    Catalog(store).grant_local_admin(1)
    assert stage_local(store,1,actor_limit=2,global_limit=3)=={'staged':3,'enabled':0}
    assert stage_local(store,1,actor_limit=2,global_limit=3)=={'staged':0,'enabled':0}
    assert store.catalog('assistant')==[]
    with store.transaction() as s:
        for key in text_candidates(actor_limit=2,global_limit=3):s.get(CatalogModel,key).enabled=True
    return store,a,b,GenerationService(store,enabled=True)

def request(key,model='max-assistant',**kw):
    return SubmitInput(model=model,prompt='Synthetic prompt',request_key=key,quote_revision=1,quoted_minor=0,**kw)

def test_sponsored_limits_intent_private_and_no_wallet_mutations(env):
    store,a,b,svc=env
    def attempt(i):
        try:return svc.submit(a,'assistant',request('job-'+str(i)))['id']
        except GenerationDisabled:return None
    with ThreadPoolExecutor(max_workers=8) as pool:ids=list(pool.map(attempt,range(8)))
    assert len([i for i in ids if i])==2
    for i,job in enumerate(ids):
        if job:assert svc.submit(a,'assistant',request('job-'+str(i)))['id']==job
    svc.submit(b,'assistant',request('other'))
    with pytest.raises(GenerationDisabled):svc.submit(b,'assistant',request('limit'))
    assert len(svc.history(a))==2 and len(svc.history(b))==1
    with store.transaction() as s:assert s.scalar(select(func.count(WalletReservation.id)))==0

def test_photo_and_assistant_context_original_bytes(env):
    store,a,b,svc=env;media=MediaStore(store);png=b'\x89PNG\r\n\x1a\nsynthetic'
    ref=media.create_reference(a,Output(png,'img.png','image/png'))['id'];calls=[]
    def handler(r):
        body=json.loads(r.content);calls.append(body)
        assert r.url.path=='/v1/chat/completions' and body['model']=='qwen4-max'
        return httpx.Response(200,json={'choices':[{'message':{'content':'synthetic result'}}]})
    routes={k:v[-1] for k,v in text_candidates(actor_limit=2,global_limit=3).items()}
    provider=NeironychAdapter(httpx.Client(transport=httpx.MockTransport(handler)),'mock',routes,media,enabled=True)
    job=svc.submit(a,'analysis',request('photo','max-photo-prompt',mode='image',reference_ids=[ref]))
    assert svc.run_once(provider)
    assert svc.get(a,job['id'])['result']=={'text':'synthetic result'}
    assert base64.b64decode(calls[0]['messages'][1]['content'][1]['image_url']['url'].split(',')[1])==png
    with pytest.raises(ValueError):svc.submit(b,'analysis',request('foreign','max-photo-prompt',mode='image',reference_ids=[ref]))
    job=svc.submit(a,'assistant',request('chat',conversation=[{'role':'user','content':'hello'},{'role':'assistant','content':'hi'}]))
    assert svc.run_once(provider)
    assert calls[-1]['messages']==[{'role':'user','content':'hello'},{'role':'assistant','content':'hi'},{'role':'user','content':'Synthetic prompt'}]
    assert svc.get(a,job['id'])['status']=='done'
    with store.transaction() as s:assert s.scalar(select(func.count(WalletReservation.id)))==0

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_video_analysis_samples_visual_frames_without_source_audio(tmp_path,env):
    store,a,b,svc=env;media=MediaStore(store);path=tmp_path/'sample.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=10:d=2','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    ref=media.create_reference(a,Output(path.read_bytes(),'video.mp4','video/mp4'))['id']
    quote=svc.quote(a,'analysis',GenerationInput(model='max-video-prompt',prompt='describe',mode='video',reference_ids=[ref]))
    assert quote.cost_minor==300
    from apix_max.wallet import Wallet
    w=Wallet(store);w.credit(a,'seed',300);calls=[]
    def handler(r):
        body=json.loads(r.content);calls.append(body)
        content=body['messages'][1]['content']
        assert len(content)==5 and content[1]['text']=='Frame timestamp 0.000000 seconds' and content[3]['text']=='Frame timestamp 1.000000 seconds'
        assert all(item['image_url']['url'].startswith('data:image/jpeg;base64,') for item in (content[2],content[4]))
        assert 'video_url' not in r.content.decode()
        return httpx.Response(200,json={'choices':[{'message':{'content':'synthetic video prompt'}}]})
    provider=NeironychAdapter(httpx.Client(transport=httpx.MockTransport(handler)),'mock',{k:v[-1] for k,v in text_candidates(actor_limit=2,global_limit=3).items()},media,enabled=True)
    job=svc.submit(a,'analysis',SubmitInput(model='max-video-prompt',prompt='describe',mode='video',reference_ids=[ref],request_key='video',quote_revision=1,quoted_minor=300))
    assert svc.run_once(provider) and len(calls)==1
    assert svc.get(a,job['id'])['result']=={'text':'synthetic video prompt'} and w.balance(a)==0
