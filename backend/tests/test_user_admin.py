from datetime import datetime,timezone
import time
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,update,delete,func
from sqlalchemy.exc import DBAPIError
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import Store,User,UserAccessEvent,GenerationJob,CatalogModel,WalletReservation,BotReply,PaymentInvoice
from apix_max.user_admin import UserAdmin,AccessChange,UserAdminDenied,UserAdminConflict
from apix_max.wallet import Wallet
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
from test_foundation import TOKEN,SECRET,auth
from test_payments import setup as payment_setup,Adapter,proof,due


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'users.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        admin=store.get_or_create(s,Identity(1,'Admin','',None,'ru')).id
        ordinary=store.get_or_create(s,Identity(2,'Target','',None,'ru')).id
        catalog=store.get_or_create(s,Identity(3,'Catalog','',None,'ru')).id
        other=store.get_or_create(s,Identity(2**62+1,'Other','',None,'ru')).id
        s.get(User,ordinary).username='target_person'
        s.add(CatalogModel(key='synthetic',kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    service=UserAdmin(store,enabled=True);service.grant_local(1);Catalog(store).grant_local_admin(3)
    return url,store,service,admin,ordinary,catalog,other


def test_directory_role_bounded_search_and_exact_stats(env):
    _,store,svc,admin,target,catalog,other=env
    assert not UserAdmin(store).granted(admin) and svc.granted(admin)
    for actor in (target,catalog,other):
        with pytest.raises(UserAdminDenied):svc.listing(actor)
    assert svc.listing(admin,q='@target')['items'][0]['id']==target
    assert svc.listing(admin,q=str(2**62+1))['items'][0]['max_user_id']==str(2**62+1)
    assert not svc.listing(admin,q='%')['items']
    page=svc.listing(admin,limit=2);assert len(page['items'])==2 and page['next_before']
    next_page=svc.listing(admin,before=page['next_before'],limit=2);assert not {x['id'] for x in page['items']}&{x['id'] for x in next_page['items']}
    wallet=Wallet(store);wallet.credit(target,'synthetic',500)
    gen=GenerationService(store,enabled=True);p=GenerationInput(model='synthetic',prompt='sensitive synthetic prompt')
    q=gen.quote(target,'image',p);gen.submit(target,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    row=svc.listing(admin,q='target')['items'][0]
    assert row['credits_minor']==400 and row['held_minor']==100 and row['generation_counts']=={'pending':1} and row['registered_at']
    assert 'prompt' not in row and 'chat_id' not in row
    pay,uid,payment=payment_setup(store)
    invoice=pay.submit(uid,payment)['id'];adapter=Adapter()
    assert pay.create_once(adapter)=='awaiting_payment'
    adapter.result=proof(store,invoice,adapter.external);due(store,invoice);assert pay.reconcile_once(adapter)=='paid'
    paid=next(x for x in svc.listing(admin)['items'] if x['id']==uid)
    assert paid['net_paid_rub_minor']==15050 and 'email' not in paid


def test_versioned_block_unblock_no_money_and_immutable_audit(env):
    _,store,svc,admin,target,catalog,other=env
    wallet=Wallet(store);wallet.credit(target,'synthetic',900)
    change=AccessChange(expected_revision=1,blocked=True,reason='security')
    for protected in (admin,catalog):
        with pytest.raises(UserAdminDenied):svc.change(admin,protected,change)
    assert svc.change(admin,target,change)=={'id':target,'blocked':True,'access_revision':2}
    with pytest.raises(UserAdminConflict):svc.change(admin,target,change)
    assert wallet.balance(target)==900
    with pytest.raises(UserAdminConflict):svc.change(admin,target,AccessChange(expected_revision=2,blocked=False,reason='security'))
    assert svc.change(admin,target,AccessChange(expected_revision=2,blocked=False,reason='resolved'))['access_revision']==3
    assert [r['reason'] for r in svc.audit(admin,target)]==['resolved','security']
    with pytest.raises(DBAPIError):
        with store.transaction() as s:s.execute(update(UserAccessEvent).where(UserAccessEvent.user_id==target).values(reason='policy'))
    with pytest.raises(DBAPIError):
        with store.transaction() as s:s.execute(delete(UserAccessEvent).where(UserAccessEvent.user_id==target))
    assert len(svc.audit(admin,target))==2 and wallet.balance(target)==900


def test_native_http_permission_and_blocked_sessions(env):
    url,store,svc,admin,target,catalog,other=env;settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    c=TestClient(create_app(settings,store,user_admin_enabled=True));root='/api/v1/max-admin/users'
    assert c.get('/api/v1/me',headers=auth(1)).json()['user_admin'] is True
    assert c.get('/api/v1/me',headers=auth(3)).json()['user_admin'] is False
    assert c.get(root,headers=auth(3)).status_code==403
    disabled=TestClient(create_app(settings,store,user_admin_enabled=False));assert disabled.get(root,headers=auth(1)).status_code==403
    assert c.get(root,headers=auth(1)).status_code==200
    assert c.patch(f'{root}/{target}/access',json={'expected_revision':1,'blocked':True,'reason':'abuse'},headers=auth(1)).status_code==200
    assert c.get('/api/v1/me',headers=auth(2)).status_code==403
    update={'update_type':'bot_started','timestamp':int(time.time()*1000),'chat_id':45,'user':{'user_id':2,'first_name':'Test','is_bot':False},'user_locale':'ru'}
    assert c.post('/api/max/webhook',json=update,headers={'X-Max-Bot-Api-Secret':SECRET}).json()['queued'] is False
    assert c.get(f'{root}/{target}/audit',headers=auth(1)).json()[0]['reason']=='abuse'
    assert c.patch(f'{root}/{target}/access',json={'expected_revision':2,'blocked':False,'reason':'resolved'},headers=auth(1)).status_code==200
    assert c.get('/api/v1/me',headers=auth(2)).status_code==200
