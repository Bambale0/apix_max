import json
import shutil
import subprocess
from datetime import datetime,timezone
import httpx
import pytest
from sqlalchemy import select,delete
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import BotReply,BotDispatchGate,GenerationJob
from apix_max.card_preview import MARKER,UPLOAD_HOSTS
from apix_max.max_results import MaxResultTransport
from apix_max.worker import drain_once
from apix_max.feed import FeedService
from apix_max.trends import TrendService,TrendDraft
from apix_max.media import MediaStore,Output
from apix_max.generation import ProviderOutcome
from test_generation import env,payload,MockProvider,SAMPLE
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,message,callback,choose

@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr("apix_max.worker.time.sleep",lambda _:None)

def app(env):
    url,store,*_=env
    return create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
        native_card_previews_enabled=True,publication_enabled=True,trends_enabled=True,bot_flows_enabled=True)

def clear_gate(store):
    with store.transaction() as s:s.execute(delete(BotDispatchGate))

def drain(store,handler,*,transport=True):
    clear_gate(store)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxResultTransport(client,'synthetic',enabled=True,upload_hosts=UPLOAD_HOSTS) if transport else None
        return drain_once(store,client,token='synthetic',enabled=True,preview_transport=tr)

def success(req):
    if req.url.path=='/answers':return httpx.Response(200,json={'success':True})
    return httpx.Response(200,json={'message':{'body':{'mid':'m'},'recipient':{'user_id':int(req.url.params['user_id']),'chat_type':'dialog'}}})

def parse(req):
    assert req.url.host=='platform-api2.max.ru'
    data=json.loads(req.content)
    data=data['message'] if req.url.path=='/answers' else data
    assert MARKER not in data
    return data

def fixture_job(env,*,kind='image',bytes1=SAMPLE,count=1):
    _,store,svc,w,a,b=env
    output=Output(bytes1,'private-original-name.png' if kind=='image' else 'private-original-name.mp4','image/png' if kind=='image' else 'video/mp4')
    params=payload(model='synthetic-'+kind,count=count,quoted_minor=(100*count if kind=='image' else 500),duration=5 if kind=='video' else None)
    job=svc.submit(a,kind,params)
    outputs=(output,Output(SAMPLE+b'2','second.png','image/png')) if count==2 else (output,)
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=outputs)))
    return job['id']

def test_native_feed_card_and_owner_results_preserve_privacy_and_order(env):
    _,store,svc,w,a,b=env
    jid=fixture_job(env,count=2)
    feed=FeedService(store,enabled=True);feed.publish(a,jid)
    with store.transaction() as s:ids=s.get(GenerationJob,jid).result['media_ids']
    with TestClient(app(env)) as c:
        bot=store,b,c
        card=send(bot,message('/feed',uid=2))
        assert card[MARKER]['scope']=='feed' and all(i not in str(card) for i in ids)
        calls=[]
        def handler(req):
            calls.append(req.url.path)
            if req.url.path=='/uploads':
                assert req.headers['Authorization']=='synthetic' and req.url.params['type']=='image'
                return httpx.Response(200,json={'url':'https://iu.oneme.ru/uploadImage'})
            if req.url.host=='iu.oneme.ru':
                assert 'Authorization' not in req.headers and 'Cookie' not in req.headers
                assert b'private-original-name' not in req.content and b'preview.png' in req.content
                return httpx.Response(200,json={'photos':{'id':{'token':'photo-'+str(calls.count('/uploadImage'))}}})
            data=parse(req)
            assert all(i not in str(data) for i in ids)
            if req.url.params.get('user_id')=='2':
                assert data['attachments'][0]=={'type':'image','payload':{'token':'photo-1'}}
                assert any(b.get('payload')==f'feedview_{jid}' for row in data['attachments'][-1]['payload']['buttons'] for b in row)
            elif req.url.params.get('user_id')=='1':
                assert [x['payload']['token'] for x in data['attachments'][:-1]]==['photo-2','photo-3']
            return success(req)
        assert drain(store,handler)=='sent'
        status=send(bot,message('/status '+str(jid),uid=1))
        assert status[MARKER]=={'scope':'own','key':jid}
        assert drain(store,handler)=='sent'
        assert calls.count('/uploads')==3
        denied=send(bot,message('/status '+str(jid),uid=2))
        assert MARKER not in denied and 'не найдена' in denied['text']
        assert drain(store,lambda req:success(req))=='sent'

@pytest.mark.parametrize('when',['before','during'])
def test_publication_revocation_never_delivers_uploaded_token(env,when):
    _,store,svc,w,a,b=env
    jid=fixture_job(env);feed=FeedService(store,enabled=True);feed.publish(a,jid)
    with TestClient(app(env)) as c:
        bot=store,b,c;send(bot,message('/feed',uid=2))
        if when=='before':feed.remove(a,jid);feed.publish(a,jid)
        calls=[]
        def handler(req):
            calls.append(req.url.host)
            if req.url.path=='/uploads':return httpx.Response(200,json={'url':'https://iu.oneme.ru/uploadImage'})
            if req.url.host=='iu.oneme.ru':
                feed.remove(a,jid)
                return httpx.Response(200,json={'photos':{'id':{'token':'undeliverable'}}})
            data=parse(req)
            assert data['text']=='Работа больше недоступна.' and 'undeliverable' not in str(data)
            assert all(x['type']=='inline_keyboard' for x in data['attachments'])
            return success(req)
        assert drain(store,handler)=='sent'
        assert calls.count('iu.oneme.ru')==(1 if when=='during' else 0)

@pytest.mark.parametrize('failure',['unconfigured','foreign_host','not_ready','uncertain'])
def test_safe_fallback_and_no_send_retry_after_unknown(env,failure):
    _,store,svc,w,a,b=env
    jid=fixture_job(env);feed=FeedService(store,enabled=True);feed.publish(a,jid)
    with TestClient(app(env)) as c:
        bot=store,b,c
        send(bot,message('/feed',uid=2))
        posts=[]
        def handler(req):
            if req.url.path=='/uploads':
                host='evil.example' if failure=='foreign_host' else 'iu.oneme.ru'
                return httpx.Response(200,json={'url':f'https://{host}/uploadImage'})
            if req.url.host=='iu.oneme.ru':
                return httpx.Response(200,json={'photos':{'id':{'token':'photo'}}})
            data=parse(req);posts.append(data)
            if failure=='uncertain':raise httpx.ReadTimeout('unknown',request=req)
            if failure=='not_ready' and len(posts)<=2:
                assert data['attachments'][0]['type']=='image'
                return httpx.Response(400,json={'code':'attachment.not.ready','message':'Key: errors.process.attachment.file.not.processed'})
            assert data['attachments'][0]['type']=='inline_keyboard'
            assert f'feedview_{jid}' in str(data)
            return success(req)
        assert drain(store,handler,transport=failure!='unconfigured')==('unknown' if failure=='uncertain' else 'sent')
        assert len(posts)==(3 if failure=='not_ready' else 1)
        if failure=='not_ready':assert posts[0]==posts[1]
        assert drain(store,handler)=='idle'

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_trend_video_native_callback_and_archive(tmp_path,env):
    _,store,svc,w,a,b=env
    mp4=tmp_path/'clip.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1','-c:v','mpeg4','-y',str(mp4)],check=True,timeout=10)
    data=mp4.read_bytes()
    cover=MediaStore(store).create_reference(a,Output(data,'private-cover.mp4','video/mp4'))['id']
    trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    trend=trends.create(a,TrendDraft(title='Video trend',category='Video',kind='video',model='synthetic-video',prompt='secret recipe',duration=5,reference_slots=[],cover_id=cover))
    trends.transition(a,trend['id'],1,'publish')
    with TestClient(app(env)) as c:
        bot=store,b,c
        folders=send(bot,message('/trends',uid=2))
        assert drain(store,lambda req:success(req))=='sent'
        card=send(bot,callback(choose(folders,'📁 Video'),uid=2))
        assert card[MARKER]['scope']=='trend' and cover not in str(card) and 'secret recipe' not in str(card)
        calls=[]
        def handler(req):
            calls.append(req.url.path)
            if req.url.path=='/uploads':
                assert req.url.params['type']=='video'
                return httpx.Response(200,json={'url':'https://omub.okcdn.ru/upload.do','token':'video-token'})
            if req.url.host=='omub.okcdn.ru':
                assert data in req.content and 'Authorization' not in req.headers and b'private-cover' not in req.content
                return httpx.Response(200,content=b'<retval>1</retval>')
            assert req.url.path=='/answers'
            body=parse(req)
            assert body['attachments'][0]=={'type':'video','payload':{'token':'video-token'}}
            assert 'trendview_'+str(trend['id']) in str(body) and cover not in str(body)
            return success(req)
        assert drain(store,handler)=='sent'
        assert calls==['/uploads','/upload.do','/answers']
        send(bot,callback(choose(folders,'📁 Video'),uid=2))
        trends.transition(a,trend['id'],2,'archive')
        def revoked(req):
            assert req.url.path=='/answers'
            assert parse(req)['text']=='Работа больше недоступна.'
            return success(req)
        assert drain(store,revoked)=='sent'

def test_viewer_blocked_during_upload_never_receives_message(env):
    _,store,svc,w,a,b=env
    jid=fixture_job(env);FeedService(store,enabled=True).publish(a,jid)
    with TestClient(app(env)) as c:
        send((store,b,c),message('/feed',uid=2))
        def handler(req):
            if req.url.path=='/uploads':return httpx.Response(200,json={'url':'https://iu.oneme.ru/uploadImage'})
            if req.url.host=='iu.oneme.ru':
                from apix_max.db import User
                with store.transaction() as s:s.get(User,b).is_blocked=True
                return httpx.Response(200,json={'photos':{'id':{'token':'photo'}}})
            pytest.fail('A blocked viewer must not receive any message')
        assert drain(store,handler)=='cancelled'
