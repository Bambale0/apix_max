from uuid import uuid4
import pytest
import httpx
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import CatalogModel,Store
from apix_max.generation import GenerationService,GenerationInput,GenerationDisabled
from apix_max.extra_candidates import candidates,pending_contract
from apix_max.model_policy import NeironychOnly
from apix_max.neironych import NeironychAdapter
from apix_max.media import MediaStore
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth

def test_pending_prices_admin_exact_tiers_and_no_activation(tmp_path):
    url='sqlite:///'+str(tmp_path/'extras.db');store=Store(url);store.initialize_local_schema()
    cat=Catalog(store);cat.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        store.get_or_create(s,Identity(2,'Other','',None,'ru'))
    cat.grant_local_admin(1);Wallet(store).credit(uid,'synthetic',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True)) as c:
        assert c.get('/api/v1/me',headers=auth(1)).json()['catalog_admin'] is True
        assert c.get('/api/v1/me',headers=auth(2)).json()['catalog_admin'] is False
        summary=c.get('/api/v1/public/models').json()
        assert 'Seedream 5.0 Flash' in summary['image'] and 'Gemini Omni 1.2 Flash' in summary['video']
        for key,(label,shape,route,dimension,rates) in candidates().items():
            row=next(x for x in c.get('/api/v1/max-admin/catalog',headers=auth(1)).json() if x['key']==key)
            assert row['contract']==pending_contract(key) and not row['enabled']
            path='/api/v1/max-admin/catalog/'+key
            tiers={tier:100+i*100 for i,tier in enumerate(rates)}
            proposed={'expected_revision':1,'credits_minor':100,dimension:tiers}
            assert c.patch(path,headers=auth(2),json=proposed).status_code==403
            if len(tiers)>1:assert c.patch(path,headers=auth(1),json={**proposed,dimension:{next(iter(tiers)):100}}).status_code==409
            assert c.patch(path,headers=auth(1),json={**proposed,'credits_minor':0,dimension:{k:0 for k in tiers}}).status_code==409
            with store.transaction() as s:
                s.get(CatalogModel,key).enabled=True
            with store.transaction() as s:
                assert not store.model_allowed(s.get(CatalogModel,key))
                s.get(CatalogModel,key).enabled=False
            response=c.patch(path,headers=auth(1),json=proposed)
            assert response.status_code==200 and response.json()['enabled']==False
            assert c.patch(path,headers=auth(1),json=proposed).status_code==409
            assert c.patch(path,headers=auth(1),json={**proposed,'expected_revision':2}).status_code==200
            with store.transaction() as s:
                row=s.get(CatalogModel,key);assert store.model_allowed(row) and not row.enabled
        assert c.get('/api/v1/models/image',headers=auth(1)).json()==[]
        assert c.get('/api/v1/models/video',headers=auth(1)).json()==[]
        cat.seed()
        with store.transaction() as s:
            for key in candidates(): assert not s.get(CatalogModel,key).enabled and s.get(CatalogModel,key).revision==3
        assert Wallet(store).balance(uid)==1000

def test_exact_transport_shapes_no_network(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'transport.db'));store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    routes={k:e[2] for k,e in candidates().items()}
    with httpx.Client(transport=httpx.MockTransport(lambda req:pytest.fail('Unexpected network'))) as client:
        adapter=NeironychAdapter(client,'synthetic',routes,MediaStore(store))
        key='seedream-5.0-flash';route=routes[key]
        payload={'prompt':'Blue cup','mode':'text','count':1,'quality':'2K','aspect_ratio':'9:16','provider_route_version':route.version}
        out=adapter._prepare(route,'image',payload,uid)
        assert out[0]=='/v1/images/generations' and out[1]['resolution']=='2k' and out[1]['model']==key
        key='seedream-5.5';route=routes[key]
        with pytest.raises(ValueError):adapter._prepare(route,'image',{**payload,'provider_route_version':route.version,'mode':'image','reference_ids':[uuid4().hex]},uid)
        key='gemini-omni-1.2-flash';route=routes[key]
        payload={'prompt':'Blue cup','mode':'text','count':1,'duration':15,'resolution':'4k','aspect_ratio':'9:16','generate_audio':False,'provider_route_version':route.version}
        out=adapter._prepare(route,'video',payload,uid)
        assert out[0]=='/v1/videos/generations' and out[1]['resolution']=='4k' and out[1]['generate_audio'] is False
        with pytest.raises(ValueError):adapter._prepare(route,'video',{**payload,'duration':16},uid)

def test_every_public_media_model_represented_and_priced_modes_quote(tmp_path):
    policy=NeironychOnly()
    assert {route.upstream_model for route in policy.routes.values() if route.kind in ('image','video')}=={
        'gemini-omni-1.2-flash','gpt-image-2','gpt-image-2.5-flare','gpt-image-2.5-sunburst',
        'gpt-image-2.6-flare','gpt-image-2.6-sunburst','grok-imagine-video-1.5','happywan',
        'kling-4.0','kling-4.5-preview','minimax-h3','muse-image-2','nano-banana-2',
        'nano-banana-2-lite','nano-banana-2.1','nano-banana-3','nano-banana-pro',
        'seedance-2.0','seedance-2.5','seedance-2.5-flash','seedance-2.6','seedance-2.6-flash',
        'seedream-5.0-flash','seedream-5.0-pro','seedream-5.5','wan-3','wan-3-prime'}
    from apix_max.catalog import PriceChange
    from apix_max.bot_flow import BotFlow
    store=Store('sqlite:///'+str(tmp_path/'quotes.db'));store.initialize_local_schema();store.model_policy=policy
    catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1);Wallet(store).credit(uid,'synthetic',1000)
    svc=GenerationService(store,enabled=True)
    for k,(_,shape,route,dimension,rates) in candidates().items():
        params={'model':k,'prompt':'Synthetic preview','aspect_ratio':shape.aspect_ratio[0]}
        params.update({name:getattr(shape,name)[0] for name in ('quality','resolution','duration') if getattr(shape,name)})
        p=GenerationInput(**params)
        with pytest.raises(GenerationDisabled):svc.quote(uid,route.kind,p)
        pricing={tier:100+100*i for i,tier in enumerate(rates)}
        catalog.change_price(uid,k,PriceChange(expected_revision=1,credits_minor=100,**{dimension:pricing}))
        with store.transaction() as s:s.get(CatalogModel,k).enabled=True  # synthetic activation only
        q=svc.quote(uid,route.kind,p)
        assert q.cost_minor==100*(p.duration or 1) and q.provider_route_version==route.version
        if route.kind=='video':assert q.billable_duration_us==p.duration*1_000_000
        with store.transaction() as s:
            active=BotFlow(store,svc,'test_max_bot')._active(s,route.kind)
            assert k in [row.key for row,_ in active]
        assert k in [row['key'] for row in store.catalog(route.kind)]
    assert Wallet(store).balance(uid)==1000
