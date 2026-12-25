import httpx
import pytest
import shutil
import subprocess
from datetime import datetime,timezone
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,BotMediaImport,GenerationJob,MediaObject
from apix_max.wallet import Wallet
from apix_max.max_media import MaxMediaTransport,attachment_source,import_once
from test_foundation import TOKEN,SECRET
from test_bot_flow import callback,message,send,choose

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'
HOST='media.example.invalid'
def item(kind,name=None):
    raw={'type':kind,'payload':{'url':f'https://{HOST}/{kind}'}}
    if name:raw['payload'].update(filename=name,size=10)
    return raw

def test_transport_exact_host_no_cookie_no_credential_and_original_bytes():
    calls=[]
    def handler(req):
        calls.append(req);assert req.url.host==HOST
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    with httpx.Client(transport=httpx.MockTransport(handler),headers={'Authorization':'unrelated'},cookies={'secret':'bad'}) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True)
        assert tr.fetch(attachment_source(item('image'))).data==PNG
        assert tr.fetch(attachment_source({'type':'file','payload':{'url':f'https://{HOST}/file','filename':'test.png','size':10}})).data==PNG
        for url in ('http://'+HOST+'/photo','https://'+HOST+'.evil.invalid/photo','https://'+HOST+'@evil.invalid/photo','https://127.0.0.1/photo'):
            with pytest.raises(ValueError):tr.fetch({'kind':'image','url':url})
    assert len(calls)==2

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'media.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CatalogModel(key='qa-omni',kind='video',enabled=True,revision=1,contract={
            'display_name':'QA Omni','credits_minor':100,'credits':1,'generation':{'verified':True,'modes':['text','image','video','audio'],
            'counts':[1],'max_prompt':10000,'max_refs':5,'reference_kinds':['image','video','audio'],'reference_limits':{'image':3,'video':2,'audio':2},
            'pricing':'per_second_with_video_refs','duration':[5],'resolution':['720p'],'aspect_ratio':['9:16'],'generate_audio_option':True}}))
    Wallet(store).credit(uid,'seed',2000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,bot_media_enabled=True)) as c:
        yield store,uid,c

def enter_reference(env):
    start=send(env,message('/video'))
    model=send(env,callback(choose(start,'QA Omni')))
    mode=send(env,callback(choose(model,'С референсами')))
    return send(env,callback(choose(mode,'Без звука')))

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_mixed_reference_flow_private_ordered_exact_duration_and_duplicate_event(tmp_path,env):
    store,uid,c=env;prompt=enter_reference(env)
    mp4=tmp_path/'clip.mp4';wav=tmp_path/'audio.wav'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=10:d=2','-c:v','mpeg4','-y',str(mp4)],check=True,timeout=10)
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','anullsrc=r=8000:cl=mono','-t','1','-y',str(wav)],check=True,timeout=10)
    contents={'/image':('image/png',PNG),'/video':('video/mp4',mp4.read_bytes()),'/audio':('audio/wav',wav.read_bytes())}
    event=message('Сцена @Image 1 @Video 1 @Audio 1',attachments=[item('video'),item('image'),item('audio')])
    accepted=send(env,event);assert 'приняты в очередь' in accepted['text'] and send(env,event) is None
    blocked=send(env,callback(choose(accepted,'Проверить цену')));assert 'Дождитесь загрузки' in blocked['text']
    calls=[]
    def h(r):
        calls.append(r.url.path);assert 'authorization' not in r.headers
        mime,data=contents[r.url.path];return httpx.Response(200,headers={'Content-Type':mime},content=data)
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(h)),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr)=='disabled'
    assert [import_once(store,tr,enabled=True) for _ in range(4)]==['done','done','done','idle']
    assert calls==['/video','/image','/audio']
    current=send(env,callback(choose(blocked,'Проверить файлы')))
    assert '@Image 1: готов' in current['text']
    quote=send(env,callback(choose(current,'Проверить цену')))
    assert '7.00 кр.' in quote['text'] and '7 сек' in quote['text'] and Wallet(store).balance(uid)==2000
    confirm=send(env,callback(choose(quote,'Запустить')));assert 'принята' in confirm['text']
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob));refs=[s.get(MediaObject,r) for r in job.payload['reference_ids']]
        assert [x.kind for x in refs]==['image','video','audio'];assert [x.data for x in refs]==[PNG,mp4.read_bytes(),wav.read_bytes()]
        assert all(x.user_id==uid for x in refs) and job.payload['generate_audio'] is False
        assert job.payload['billable_duration_us']==7000000
    assert Wallet(store).balance(uid)==1300

def test_unreviewed_host_never_calls_transport_and_clear_preserves_prompt(env):
    store,uid,c=env;prompt=enter_reference(env)
    raw={'type':'image','payload':{'url':'https://external.invalid/no'}}
    msg=send(env,message('keep this caption',attachments=[raw]))
    calls=[]
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r))),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr,enabled=True)=='failed' and not calls
    status=send(env,callback(choose(msg,'Проверить файлы')))
    assert 'ошибка' in status['text']
    cleared=send(env,callback(choose(status,'Сбросить референсы')))
    assert '17/10000' in cleared['text'] and 'Пока нет референсов' in cleared['text']
    with store.transaction() as s:
        row=s.scalar(select(BotMediaImport));assert row.status=='cancelled' and row.source=={}

def test_cancel_while_downloading_never_links_to_new_draft(env):
    store,uid,c=env;enter_reference(env)
    send(env,message('old draft',attachments=[item('image')]))
    def handler(req):
        assert send(env,message('/cancel'))
        assert send(env,message('/video'))
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    transport=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(handler)),'mock',download_hosts=[HOST],enabled=True)
    assert import_once(store,transport,enabled=True)=='superseded'
    with store.transaction() as s:
        assert s.scalar(select(MediaObject)) is None
        row=s.scalar(select(BotMediaImport));assert row.status=='cancelled' and row.source=={}

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_video_token_lookup_uses_only_official_api_and_highest_reviewed_mp4(tmp_path):
    path=tmp_path/'clip.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    calls=[]
    def handler(req):
        calls.append((req.url.host,req.url.path))
        if req.url.host=='platform-api2.max.ru':
            assert req.headers['Authorization']=='synthetic'
            return httpx.Response(200,json={'token':'video-token','urls':{'mp4_720':f'https://{HOST}/720','mp4_480':f'https://{HOST}/480','hls':'https://external.invalid/no'}})
        assert req.url.host==HOST and 'Authorization' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'video/mp4'},content=path.read_bytes())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True)
        assert tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}})).data==path.read_bytes()
    assert calls==[('platform-api2.max.ru','/videos/video-token'),(HOST,'/720')]
