from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import Store,User,CreditPlan,PaymentBinding,PaymentInvoice,BotFlowState
from apix_max.payment_admin import PaymentAdmin,PaymentConfig,PaymentDenied
from apix_max.payment_runtime import PaymentRuntime,checkout_url
from apix_max.payment_worker import run_once,scrub_expired_bot_emails
from apix_max.payments import PaymentService,PaymentQuote,PaymentConflict,PaymentDisabled,now
from test_foundation import TOKEN,SECRET,auth
from test_payments import setup,Adapter,proof,due


@pytest.fixture
def env(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'padmin.db'));store.initialize_local_schema()
    svc,uid,p=setup(store)
    with store.transaction() as s:
        mid=s.get(User,uid).max_user_id
        other=User(max_user_id=uuid4().int%(2**62)+1);s.add(other);s.flush();other_id=other.id
    admin=PaymentAdmin(store,enabled=True,merchant_ref='synthetic',allow_activation=True);admin.grant_local(mid)
    yield store,svc,uid,p,admin,mid,other_id
    store.engine.dispose()


def change(row,**updates):
    return PaymentConfig(expected_plan_revision=row['plan_revision'],expected_binding_revision=row['binding_revision'],
        credits_minor=row['credits_minor'],price_rub_minor=row['price_rub_minor'],offer_id=row['offer_id'],
        product_name=row['product_name'],offer_name=row['offer_name'],enabled=True).model_copy(update=updates)


def test_separate_role_revision_audit_and_accepted_snapshot(env):
    store,svc,uid,p,admin,_,other=env
    with pytest.raises(PaymentDenied):admin.list(other)
    row=admin.list(uid)['plans'][0]
    invoice=svc.submit(uid,p)
    updated=admin.change(uid,p.plan_key,change(row,price_rub_minor=20000,credits_minor=1750))
    assert updated['plan_revision']==row['plan_revision']+1 and updated['binding_revision']==row['binding_revision']+1
    assert admin.audit(uid,p.plan_key)[0]['before']==row
    assert svc.get(uid,invoice['id'])['price_rub_minor']==15050
    assert svc.get(uid,invoice['id'])['credits_minor']==1500
    assert svc.quote(PaymentQuote(plan_key=p.plan_key))['quote']!=p.quote
    with pytest.raises(PaymentConflict):admin.change(uid,p.plan_key,change(row))
    staged=PaymentAdmin(store,enabled=True,merchant_ref='synthetic')
    with pytest.raises(PaymentDisabled):staged.change(uid,p.plan_key,change(updated))
    off=staged.change(uid,p.plan_key,change(updated,enabled=False))
    assert not off['plan_enabled'] and svc.plans()==[]
    assert svc.active(uid)['id']==invoice['id']


def test_config_deny_merchant_rotation_with_unresolved_invoice(env):
    store,svc,uid,p,admin,_,_=env
    svc.submit(uid,p);row=admin.list(uid)['plans'][0]
    other=PaymentAdmin(store,enabled=True,merchant_ref='another',allow_activation=False)
    with pytest.raises(PaymentConflict):other.change(uid,p.plan_key,change(row,enabled=False))


def test_api_admin_and_owner_history(env):
    store,svc,uid,p,admin,mid,other=env
    invoice=svc.submit(uid,p)
    with store.transaction() as s:other_mid=s.get(User,other).max_user_id
    app=create_app(Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET),store,payments_enabled=True,
        payment_merchant_ref='synthetic',payment_admin_enabled=True)
    with TestClient(app) as c:
        assert c.get('/api/v1/me',headers=auth(mid)).json()['payment_admin']
        assert not c.get('/api/v1/me',headers=auth(other_mid)).json()['payment_admin']
        assert c.get('/api/v1/max-admin/payments',headers=auth(other_mid)).status_code==403
        row=c.get('/api/v1/max-admin/payments',headers=auth(mid)).json()['plans'][0]
        body=change(row,price_rub_minor=16050).model_dump()
        assert c.patch('/api/v1/max-admin/payments/'+p.plan_key,headers=auth(other_mid),json=body).status_code==403
        assert c.patch('/api/v1/max-admin/payments/'+p.plan_key,headers=auth(mid),json={**body,'api_key':'not-allowed'}).status_code==422
        assert c.patch('/api/v1/max-admin/payments/'+p.plan_key,headers=auth(mid),json=body).status_code==200
        assert c.get('/api/v1/max-admin/payments/'+p.plan_key+'/audit',headers=auth(mid)).json()[0]['before']==row
        a=c.get('/api/v1/payments/history',headers=auth(mid)).json()
        assert a[0]['id']==invoice['id'] and a[0]['checkout_url'] is None and 'email' not in a[0]
        assert c.get('/api/v1/payments/history',headers=auth(other_mid)).json()==[]


def test_runtime_gates_and_exact_hosts():
    e={'MAX_PAYMENT_MERCHANT_REF':'synthetic','MAX_PAYMENT_LAVA_CHECKOUT_HOSTS':'checkout.example.test',
        'MAX_PAYMENT_LAVA_REVIEWED':'1','MAX_PAYMENT_ADMIN_ENABLED':'1','MAX_PAYMENT_WORKER_ENABLED':'1',
        'MAX_PAYMENT_CREATE_ENABLED':'1','MAX_PAYMENT_ADMISSION_ENABLED':'1'}
    cfg=PaymentRuntime.from_env(e);assert cfg.admission_enabled and cfg.worker_enabled and cfg.admin_enabled
    for gate in ('MAX_PAYMENT_LAVA_REVIEWED','MAX_PAYMENT_WORKER_ENABLED','MAX_PAYMENT_CREATE_ENABLED','MAX_PAYMENT_ADMISSION_ENABLED'):
        assert not PaymentRuntime.from_env({**e,gate:'0'}).admission_enabled
    for host in ('*','127.0.0.1','localhost','https://checkout.example.test','checkout.example.test.evil.test,127.0.0.1'):
        assert not PaymentRuntime.from_env({**e,'MAX_PAYMENT_LAVA_CHECKOUT_HOSTS':host}).worker_enabled
    assert checkout_url('https://checkout.example.test/pay',cfg.checkout_hosts)
    assert not checkout_url('https://checkout.example.test.evil.test/pay',cfg.checkout_hosts)


def test_worker_reconcile_without_new_creates_and_scrub(env):
    store,svc,uid,p,_,_,other=env
    id=svc.submit(uid,p)['id'];adapter=Adapter()
    with store.transaction() as s:
        s.add(BotFlowState(user_id=uid,data={'step':'payment','pay_step':'confirm','email':'buyer@example.test','email_until':int(now().timestamp())-1,'nonce':'stale','resume':{'prompt':'preserve'}},updated_at=now()-timedelta(minutes=11)))
        s.add(BotFlowState(user_id=other,data={'step':'payment','pay_step':'confirm','email':'other@example.test','email_until':int(now().timestamp())+1000,'nonce':'valid'},updated_at=now()))
    disabled=PaymentRuntime.from_env({})
    assert run_once(store,disabled,adapter)=={'status':'disabled','scrubbed':1}
    with store.transaction() as s:
        data=s.get(BotFlowState,uid).data;assert 'email' not in data and data['nonce']!='stale' and data['resume']=={'prompt':'preserve'}
        assert s.get(BotFlowState,other).data['nonce']=='valid'
    assert adapter.calls==0
    cfg=PaymentRuntime('synthetic',frozenset({'checkout.example.test'}),True,False,False,False)
    assert run_once(store,cfg,adapter)['created']=='disabled' and adapter.calls==0
    cfg=PaymentRuntime('synthetic',frozenset({'checkout.example.test'}),True,True,True,True)
    assert run_once(store,cfg,adapter)['created']=='awaiting_payment'
    assert adapter.calls==1
    rotated=PaymentService(store,enabled=True,merchant_ref='synthetic',checkout_hosts=frozenset({'new.example.test'}))
    assert rotated.get(uid,id)['checkout_url'] is None
    adapter.result=proof(store,id,adapter.external);due(store,id)
    cfg=PaymentRuntime('synthetic',frozenset({'checkout.example.test'}),True,False,False,False)
    assert run_once(store,cfg,adapter)['reconciled']=='paid'
