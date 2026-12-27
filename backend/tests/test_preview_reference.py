import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,BotFlowState,BotMediaImport,GenerationJob,MediaObject
from apix_max.max_media import MaxMediaTransport,import_once
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,choose,callback,message

HOST='i.oneme.ru'
PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'preview.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    Wallet(store).credit(uid,'seed',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,
                               test_model_preview_enabled=True,preview_reference_hosts=(HOST,))) as c:
        yield store,uid,c

def attachment(host=HOST):
    return {'type':'image','payload':{'url':f'https://{host}/photo','token':'private-token','photo_id':123}}

def press(env,page,label):
    return send(env,callback(choose(page,label)))

def import_media(store):
    def fetch(req):
        assert req.url.host==HOST
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True)
        return import_once(store,tr,enabled=True)

@pytest.mark.parametrize('kind',['photo','video'])
def test_actual_reference_queue_and_preview_without_admission(env,kind):
    store,uid,c=env
    page=send(env,message('/'+kind))
    page=press(env,page,'🍌 Nano Banana 3' if kind=='photo' else 'HappyWan · Видео')
    e=message('Сохранить подпись',attachments=[attachment()])
    queued=send(env,e)
    assert 'Файлы приняты в очередь' in queued['text']
    assert send(env,e) is None
    blocked=press(env,queued,'Проверить настройки')
    assert 'Дождитесь загрузки' in blocked['text']
    assert import_media(store)=='done'
    page=send(env,message('/resume'))
    assert 'файлов загружено: 1' in page['text'] and 'готов' in page['text']
    assert 'private-token' not in str(page)
    page=press(env,page,'Проверить настройки')
    assert 'Задача не создана' in page['text']
    with store.transaction() as s:
        state=s.get(BotFlowState,uid).data
        row=s.scalar(select(BotMediaImport))
        assert row.status=='done' and row.source=={}
        obj=s.get(MediaObject,row.media_id)
        assert obj.user_id==uid and obj.data==PNG
        assert s.scalar(select(func.count(GenerationJob.id)))==0
    assert 'Запуск в тестовом режиме закрыт' in send(env,callback('apix:'+state['nonce']+':confirm'))['text']
    assert Wallet(store).balance(uid)==1000
    page=send(env,message('/resume'))
    page=press(env,page,'📎 Референсы')
    page=press(env,page,'Очистить референсы' if kind=='photo' else '🗑 Очистить референсы')
    with store.transaction() as s:
        assert s.scalar(select(BotMediaImport)).status=='cancelled'
        assert s.scalar(select(func.count(MediaObject.id)))==0

def test_unreviewed_host_and_cross_actor_are_rejected(env):
    store,uid,c=env
    page=press(env,send(env,message('/photo')),'🍌 Nano Banana 3')
    bad=send(env,message('caption',attachments=[attachment('evil.invalid')]))
    assert 'не подтверждён' in bad['text']
    with store.transaction() as s:assert s.scalar(select(func.count(BotMediaImport.id)))==0
    send(env,message('',uid=2,attachments=[attachment()]))
    with store.transaction() as s:assert s.scalar(select(func.count(BotMediaImport.id)))==0
