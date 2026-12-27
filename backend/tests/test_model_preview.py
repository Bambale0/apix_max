import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from apix_max.app import Settings, create_app
from apix_max.auth import Identity
from apix_max.db import Store, CatalogModel, BotFlowState, GenerationJob, BotMediaImport
from apix_max.model_preview import reviewed_previews
from apix_max.model_policy import public_model_ids
from apix_max.wallet import Wallet
from test_bot_flow import send, choose, message, callback
from test_foundation import TOKEN, SECRET


def labels(payload):
    return [b['text'] for row in payload['attachments'][0]['payload']['buttons'] for b in row]


def test_preview_registry_is_only_reviewed_neironych_models():
    rows = reviewed_previews()
    assert len({r.key for r, _ in rows}) == len(rows) == 32
    assert {r.upstream for r, _ in rows} <= public_model_ids()
    assert len({r.upstream for r, _ in rows if r.kind == 'image'}) == 14
    assert len({r.upstream for r, _ in rows if r.kind == 'video'}) == 13


def test_preview_browsing_never_creates_jobs_or_media(tmp_path):
    url = 'sqlite:///'+str(tmp_path/'preview.db')
    store = Store(url)
    store.initialize_local_schema()
    with store.transaction() as s:
        uid = store.get_or_create(s, Identity(1,'QA','',None,'ru')).id
    Wallet(store).credit(uid,'seed',1000)
    settings = Settings(url,TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        env = store, uid, c
        start = send(env,message('/start'))
        hub = send(env,callback(choose(start,'✨ Создать')))
        video = send(env,callback(choose(hub,'🎬 Видео')))
        assert 'Тестовый режим' in video['text']
        assert all(r.label in labels(video) for r, _ in reviewed_previews() if r.kind=='video')
        mode = send(env,callback(choose(video,'HappyWan')))
        assert 'С референсами' in labels(mode)
        page = send(env,callback(choose(mode,'С референсами')))
        for label in ('9:16','720p','12 с','Со звуком'):
            if label in labels(page):
                page = send(env,callback(choose(page,label)))
        # Every option must be reachable; use first current parameter if the model adds controls.
        for _ in range(10):
            if 'Проверить настройки' in labels(page):
                break
            options = page['attachments'][0]['payload']['buttons'][0]
            page = send(env,callback(options[0]['payload']))
        assert 'Проверить настройки' in labels(page)
        assert 'Загрузка файлов' in page['text']
        page = send(env,message('caption',attachments=[{'type':'image','payload':{'url':'https://external.invalid/photo'}}]))
        assert 'файл не загружен' in page['text']
        page = send(env,message('Тестовое описание'))
        checked = send(env,callback(choose(page,'Проверить настройки')))
        assert 'Задача не создана' in checked['text']
        assert 'Запустить' not in labels(checked)
        with store.transaction() as s:
            d = s.scalar(select(BotFlowState)).data
            assert d['preview'] is True and d['quote'] is None
            assert d['model']=='happywan'
            nonce=d['nonce']
        denied=send(env,callback('apix:'+nonce+':confirm'))
        assert 'Запуск в тестовом режиме закрыт' in denied['text']
        assert Wallet(store).balance(uid)==1000
        send(env,message('/cancel'))
        photos=send(env,message('/photo'))
        assert len([b for b in labels(photos) if b.endswith('по фото')])==2
        assert '🍌 Nano Banana 3' in labels(photos)
        send(env,message('/cancel'))
        assistant=send(env,message('/assistant'))
        assert 'AI-помощник' in labels(assistant)
        assert c.get('/api/v1/public/models').status_code==200
        with store.transaction() as s:
            assert s.scalar(select(func.count(GenerationJob.id)))==0
            assert s.scalar(select(func.count(BotMediaImport.id)))==0
            assert s.scalar(select(func.count()).select_from(CatalogModel).where(CatalogModel.enabled.is_(True)))==0

    # A saved preview cannot be resumed in a non-preview, billable runtime.
    with TestClient(create_app(settings,store,bot_flows_enabled=True,generation_enabled=True)) as c:
        result=send((store,uid,c),message('/resume'))
        assert 'Тестовый режим закрыт' in result['text']


def test_preview_cannot_be_enabled_with_admission(tmp_path):
    url='sqlite:///'+str(tmp_path/'invalid.db')
    store=Store(url)
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    for flags in ({'generation_enabled':True},{'bot_media_enabled':True},{'synthetic_model_catalog':True}):
        with pytest.raises(ValueError,match='isolated'):
            create_app(settings,store,bot_flows_enabled=True,test_model_preview_enabled=True,**flags)
