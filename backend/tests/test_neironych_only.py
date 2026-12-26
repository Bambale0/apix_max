"""Public MAX scope, including accidental legacy activation, does not permit direct providers."""
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import CatalogModel,GenerationJob,Store
from apix_max.model_registry import ModelRegistry
from apix_max.model_policy import NeironychOnly,public_model_ids
from apix_max.kie_candidates import stage_local
from apix_max.kie_market import WAN27_PHOTO_KEY
from apix_max.generation import GenerationService
from apix_max.bot_flow import BotFlow
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth

def test_public_catalog_excludes_direct_provider_even_if_old_row_enabled(tmp_path):
    url='sqlite:///'+str(tmp_path/'policy.db');store=Store(url);store.initialize_local_schema()
    cat=Catalog(store);cat.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    cat.grant_local_admin(1);ModelRegistry(store).stage_local(1)
    stage_local(store,1,key=WAN27_PHOTO_KEY) # archived synthetic fixture only
    with store.transaction() as s:
        for key in ('muse-image-2',WAN27_PHOTO_KEY,'nano-banana-3'):
            s.get(CatalogModel,key).enabled=True
        # A reviewed key with a substituted provider must not bypass policy.
        row=s.get(CatalogModel,'nano-banana-3');row.contract={**row.contract,'provider':{**row.contract['provider'],'provider':'kie-market'}}
    Wallet(store).credit(uid,'synthetic',1000)
    policy=NeironychOnly();assert len(public_model_ids())==60 and len(policy.base_keys)==32
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True)) as c:
        headers=auth(1)
        route='/api/v1/models/image'
        assert [x['key'] for x in c.get(route,headers=headers).json()]==['muse-image-2']
        summary=c.get('/api/v1/public/models').json()
        assert summary['music']==[] and all('WAN 2.7' not in name for names in summary.values() for name in names)
        catalog=c.get('/api/v1/catalog',headers=headers).json()
        variants={x['key']:x for x in catalog['variants']}
        assert variants['muse-image-2']['available'] and WAN27_PHOTO_KEY not in variants and 'nano-banana-3' not in variants
        assert 'suno/v5.5' not in variants and 'kling-3.0/video' not in variants and 'happyhorse/text-to-video' not in variants
        admin=c.get('/api/v1/max-admin/catalog',headers=headers).json()
        assert all(r['key']!=WAN27_PHOTO_KEY for r in admin)
        request={'model':WAN27_PHOTO_KEY,'prompt':'Synthetic','mode':'text','count':1,'quality':'1K','aspect_ratio':'1:1'}
        assert c.post('/api/v1/generate/image/quote',headers=headers,json=request).status_code==503
        assert c.post('/api/v1/generate/image',headers=headers,json={**request,'request_key':uuid4().hex,'quoted_minor':150,'quote_revision':2}).status_code==503
        with store.transaction() as s:
            flow=BotFlow(store,GenerationService(store,enabled=True),'test_max_bot')
            assert [r.key for r,_ in flow._active(s,'image')]==['muse-image-2']
            assert s.scalar(select(func.count(GenerationJob.id)))==0
        assert Wallet(store).balance(uid)==1000
        good={**request,'model':'muse-image-2'}
        assert c.post('/api/v1/generate/image/quote',headers=headers,json=good).status_code==200
        assert Wallet(store).balance(uid)==1000

def test_retired_kie_worker_cannot_read_env_or_dispatch(monkeypatch,capsys):
    from apix_max import kie_worker
    import pytest
    monkeypatch.setattr(kie_worker.KieRuntime,'from_env',lambda *a,**k:pytest.fail('Retired worker inspected environment'))
    monkeypatch.setattr(kie_worker,'Store',lambda *a,**k:pytest.fail('Retired worker opened DB'))
    kie_worker.main()
    assert 'Neironych-only' in capsys.readouterr().out

def test_text_catalog_real_policy_when_generation_disabled(tmp_path):
    from test_bot_flow import message,callback,H
    url='sqlite:///'+str(tmp_path/'catalog-bot.db');store=Store(url);store.initialize_local_schema()
    Catalog(store).seed()
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True)) as c:
        for event in (message('/models'),callback('apix:menu:catalog'),message('/photo')):
            assert c.post('/api/max/webhook',headers=H,json=event).json()['queued'] is True
        from apix_max.db import BotReply
        with store.transaction() as s:
            replies=s.scalars(select(BotReply).order_by(BotReply.id)).all()
            assert len(replies)==3
            for reply in replies[:2]:
                content=reply.payload['text']
                assert 'Фото · 14' in content and 'Видео · 13' in content and '○ Seedream 5.5' in content
                assert 'KIE' not in content and 'Suno' not in content and 'HappyHorse' not in content
                assert '✓ Доступно' in content
            assert 'Фото · 14' in replies[2].payload['text'] and 'Видео · 13' not in replies[2].payload['text']
            assert s.scalar(select(func.count(GenerationJob.id)))==0
