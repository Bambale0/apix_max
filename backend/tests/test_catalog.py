from fastapi.testclient import TestClient
from sqlalchemy import func,select
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog,PriceChange
from apix_max.db import CatalogChange,CatalogModel,CreditPlan,Store
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth


def test_catalog_seed_is_complete_and_disabled(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'catalog.db')); store.initialize_local_schema(); c=Catalog(store)
    expected={'cards':44,'variants':170,'plans':6}
    assert c.seed()==c.seed()==expected
    assert {k:len(v) for k,v in c.summary().items()}=={'image':18,'video':24,'music':2}
    variants=c.reference(); assert len(variants)==170 and all(not v['available'] for v in variants)
    assert store.catalog('image')==[] and store.catalog('video')==[]
    with store.transaction() as s:
        assert s.scalar(select(func.count(CreditPlan.key)))==6
        assert all(not x.enabled for x in s.scalars(select(CreditPlan)).all())


def test_price_admin_auth_revision_and_owner_ledger(tmp_path):
    url='sqlite:///'+str(tmp_path/'api.db'); store=Store(url); store.initialize_local_schema()
    c=Catalog(store); c.seed()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'Admin','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'User','',None,'ru')).id
    c.grant_local_admin(1)
    wallet=Wallet(store); wallet.credit(a,'test',123); wallet.credit(b,'test',456)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True)) as client:
        assert client.get('/api/v1/max-admin/catalog',headers=auth(2)).status_code==403
        assert len(client.get('/api/v1/max-admin/catalog',headers=auth(1)).json())==170
        path='/api/v1/max-admin/catalog/muse-image-2'
        data={'expected_revision':1,'credits_minor':123}
        assert client.patch(path,headers=auth(2),json=data).status_code==403
        good=client.patch(path,headers=auth(1),json=data); assert good.status_code==200
        assert good.json()['revision']==2 and good.json()['contract']['credits']==1.23
        assert client.patch(path,headers=auth(1),json=data).status_code==409
        assert client.patch(path,headers=auth(1),json={'expected_revision':2,'credits_minor':-1}).status_code==422
        assert client.patch(path,headers=auth(1),json={'expected_revision':2,'credits_minor':123,'enabled':True}).status_code==422
        catalog=client.get('/api/v1/catalog',headers=auth(2)).json(); assert catalog['generation_enabled'] is False
        assert all(not row['available'] for row in catalog['variants'])
        one=client.get('/api/v1/wallet/ledger',headers=auth(1)).json()
        two=client.get('/api/v1/wallet/ledger',headers=auth(2)).json()
        assert one['balance_minor']==123 and two['balance_minor']==456
        assert one['entries'][0]['amount_minor']==123 and two['entries'][0]['amount_minor']==456
        assert client.post('/api/v1/wallet/credit',headers=auth(1),json={}).status_code==404
    c.seed()
    with store.transaction() as s:
        assert s.get(CatalogModel,'muse-image-2').contract['credits_minor']==123
        assert s.scalar(select(func.count(CatalogChange.id)))==1
        change=s.scalar(select(CatalogChange)); assert change.before['credits_minor']==100 and change.after['credits_minor']==123
