from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from sqlalchemy import select,update,delete,func
from sqlalchemy.exc import DBAPIError
from fastapi.testclient import TestClient
from apix_max.auth import Identity
from apix_max.app import Settings,create_app
from apix_max.db import Store,User,ManualCreditIntent,ManualCreditApplied,WalletEntry,WalletDebtEntry,WalletReservation,PaymentInvoice,ReferralAccount
from apix_max.manual_credit import ManualCredit,ManualPreview,ManualConfirm,ManualDenied,ManualConflict,ManualMissing
from apix_max.user_admin import UserAdmin,AccessChange,UserAdminDenied
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'manual.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        admin,other,target,protected=[store.get_or_create(s,Identity(i,'QA','',None,'ru')).id for i in range(1,5)]
    svc=ManualCredit(store,enabled=True);svc.grant_local(1);svc.grant_local(2);UserAdmin(store,enabled=True).grant_local(4)
    Wallet(store).credit(target,'synthetic',1000)
    return url,store,svc,admin,other,target,protected


def preview(delta=250,key=None,target='3',reason='correction'):
    return ManualPreview(target_max_id=target,delta_minor=delta,reason=reason,request_key=key or str(uuid4()))


def test_preview_apply_idempotent_exact_actor_and_no_funded_record(env):
    _,store,svc,admin,other,target,protected=env;wallet=Wallet(store)
    assert not ManualCredit(store).granted(admin)
    with pytest.raises(ManualDenied):svc.preview(target,preview())
    for uid in ('1','2','4'):
        with pytest.raises(ManualDenied):svc.preview(admin,preview(target=uid))
    with pytest.raises(UserAdminDenied):UserAdmin(store,enabled=True).change(protected,admin,AccessChange(expected_revision=1,blocked=True,reason='security'))
    body=preview();quote=svc.preview(admin,body)
    assert quote['status']=='prepared' and quote['funding']=='manual_non_cash' and quote['before_balance']==1000 and quote['after_balance']==1250 and wallet.balance(target)==1000
    assert svc.preview(admin,body)==quote
    with pytest.raises(ManualConflict):svc.preview(admin,body.model_copy(update={'delta_minor':300}))
    with pytest.raises(ManualMissing):svc.status(other,quote['id'])
    with pytest.raises(ManualMissing):svc.apply(other,quote['id'],ManualConfirm(confirmed=True))
    with pytest.raises(ManualDenied):svc.apply(admin,quote['id'],ManualConfirm(confirmed=False))
    result=svc.apply(admin,quote['id'],ManualConfirm(confirmed=True))
    assert result['status']=='applied' and wallet.balance(target)==1250
    assert svc.apply(admin,quote['id'],ManualConfirm(confirmed=True))==result
    assert svc.by_request(admin,body.request_key)==result
    assert svc.history(admin)==[result] and svc.history(other)==[]
    with store.transaction() as s:
        entry=s.scalar(select(WalletEntry).where(WalletEntry.user_id==target,WalletEntry.kind=='admin_adjustment'))
        assert entry.amount_minor==250 and s.get(ManualCreditApplied,quote['id']).wallet_entry_id==entry.id
        assert s.scalar(select(func.count(PaymentInvoice.id)))==0
        assert s.scalar(select(func.count(ReferralAccount.user_id)))==0
    with pytest.raises(DBAPIError):
        with store.transaction() as s:s.execute(update(ManualCreditIntent).where(ManualCreditIntent.id==quote['id']).values(delta_minor=900))
    with pytest.raises(DBAPIError):
        with store.transaction() as s:s.execute(delete(ManualCreditApplied).where(ManualCreditApplied.intent_id==quote['id']))


def test_debt_held_funds_stale_aba_and_expiry(env):
    _,store,svc,admin,other,target,protected=env;wallet=Wallet(store)
    wallet.reserve(target,'held',700)
    with pytest.raises(ManualConflict):svc.preview(admin,preview(-301))
    q1=svc.preview(admin,preview(-100));q2=svc.preview(other,preview(-100))
    assert svc.apply(admin,q1['id'],ManualConfirm(confirmed=True))['after_balance']==200
    with pytest.raises(ManualConflict):svc.apply(other,q2['id'],ManualConfirm(confirmed=True))
    assert svc.status(other,q2['id'])['status']=='stale'
    assert svc.by_request(other,q2['request_key'])['status']=='stale'
    with store.transaction() as s:
        hold=s.scalar(select(WalletReservation).where(WalletReservation.user_id==target))
        assert hold.status=='held' and hold.amount_minor==700
    stale=svc.preview(admin,preview(100))
    wallet.credit(target,'aba',100);wallet.reserve(target,'aba-reserve',100)
    assert wallet.balance(target)==200
    with pytest.raises(ManualConflict):svc.apply(admin,stale['id'],ManualConfirm(confirmed=True))
    assert svc.status(admin,stale['id'])['status']=='stale'
    assert svc.by_request(admin,stale['request_key'])['status']=='stale'
    with store.transaction() as s:wallet.reverse_payment_in(s,target,'synthetic-reversal',350)
    q=svc.preview(admin,preview(200));assert q['before_balance']==0 and q['before_debt']==150 and q['after_balance']==50 and q['after_debt']==0
    result=svc.apply(admin,q['id'],ManualConfirm(confirmed=True))
    assert result['after_debt']==0 and wallet.balance(target)==50
    with store.transaction() as s:assert s.scalar(select(WalletDebtEntry.amount_minor).where(WalletDebtEntry.kind=='admin_adjustment'))==-150
    now=datetime.now(timezone.utc);exp=svc.preview(admin,preview(10),now=now)
    assert svc.status(admin,exp['id'],now+timedelta(minutes=6))['status']=='expired'
    with pytest.raises(ManualConflict):svc.apply(admin,exp['id'],ManualConfirm(confirmed=True),now=now+timedelta(minutes=6))


def test_http_disabled_even_with_role_and_explicit_test_only(env,monkeypatch):
    url,store,svc,admin,other,target,protected=env;settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    # No env variable activates actual admission, even with synthetic grant.
    monkeypatch.setenv('MAX_MANUAL_CREDIT_ENABLED','1')
    root='/api/v1/max-admin/manual-credits';body=preview()
    disabled=TestClient(create_app(settings,store))
    assert not disabled.get('/api/v1/me',headers=auth(1)).json()['manual_credit_admin']
    assert disabled.post(root+'/preview',json=body.model_dump(),headers=auth(1)).status_code==403
    c=TestClient(create_app(settings,store,manual_credit_test_enabled=True))
    assert c.get('/api/v1/me',headers=auth(1)).json()['manual_credit_admin']
    assert c.post(root+'/preview',json=body.model_dump(),headers=auth(3)).status_code==403
    q=c.post(root+'/preview',json=body.model_dump(),headers=auth(1));assert q.status_code==200;iid=q.json()['id']
    assert c.post(f'{root}/{iid}/confirm',json={'confirmed':1},headers=auth(1)).status_code==422
    assert c.post(f'{root}/{iid}/confirm',json={'confirmed':True},headers=auth(2)).status_code==404
    assert c.post(f'{root}/{iid}/confirm',json={'confirmed':True},headers=auth(1)).json()['status']=='applied'
    assert c.get(root+'/by-request/'+body.request_key,headers=auth(1)).json()['status']=='applied'
