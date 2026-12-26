from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,PaymentInvoice,CatalogModel,GenerationJob,WalletEntry
from apix_max.finance_admin import FinanceAdmin,FinanceDenied,FinanceConflict
from apix_max.refunds import RefundService,VerifiedCumulativeRefund
from apix_max.wallet import Wallet
from test_payments import setup,Adapter,proof,due
from test_funding_audit import paid,job
from test_foundation import TOKEN,SECRET,auth


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'finance.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        admin=store.get_or_create(s,Identity(1,'Finance','',None,'ru')).id
        user=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        s.add(CatalogModel(key='synthetic',kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    FinanceAdmin(store,enabled=True).grant_local(1)
    yield url,store,admin,user
    store.engine.dispose()


def test_exact_receipts_dates_refund_non_cash_and_review(env):
    _,store,admin,ordinary=env
    pay,uid,p=setup(store,key='old');old=paid(store,pay,uid,p)
    pay2,uid2,p2=setup(store,key='new');new=paid(store,pay2,uid2,p2)
    # Fixed Moscow midnight: 21:00 UTC. Payment just before belongs to yesterday.
    start=datetime(2026,12,25,21,tzinfo=timezone.utc);end=start+timedelta(hours=5)
    with store.transaction() as s:
        oldrow=s.get(PaymentInvoice,old);oldrow.paid_at=start-timedelta(microseconds=1);oldrow.created_at=oldrow.paid_at
        newrow=s.get(PaymentInvoice,new);newrow.paid_at=start;newrow.created_at=start
        external=oldrow.external_id
    assert RefundService(store).apply(VerifiedCumulativeRefund('lava','synthetic',external,old,15050,15050,'RUB','lava_v3_full','a'*64))=='refunded'
    from apix_max.db import PaymentRefundEvent
    with store.transaction() as s:s.scalar(select(PaymentRefundEvent).where(PaymentRefundEvent.invoice_id==old)).created_at=start+timedelta(minutes=1)
    wallet=Wallet(store);wallet.credit(ordinary,'bonus',300)
    with store.transaction() as s:wallet.adjust_in(s,ordinary,'manual',500)
    wallet.credit(ordinary,'referral-exchange',200)
    jid=job(store,ordinary)
    with store.transaction() as s:s.get(GenerationJob,jid).completed_at=start+timedelta(minutes=2)
    pay3,uid3,p3=setup(store,key='pending');pending=pay3.submit(uid3,p3)['id']
    with store.transaction() as s:s.get(PaymentInvoice,pending).created_at=start+timedelta(minutes=3)
    # An asserted paid row without exact wallet credit cannot become cash.
    pay4,uid4,p4=setup(store,key='corrupt');bad=pay4.submit(uid4,p4)['id']
    with store.transaction() as s:
        row=s.get(PaymentInvoice,bad);row.created_at=start;row.paid_at=start;row.status='paid';row.active=False;row.external_id=str(uuid4())
    report=FinanceAdmin(store,enabled=True);before=wallet.entries(ordinary)
    result=report.report(admin,1,stamp=end)
    assert result['start_utc']==start.isoformat() and result['end_utc']==end.isoformat()
    assert result['totals']=={'gross_minor':'15050','refund_minor':'15050','net_minor':'0','paid_count':1,'refund_count':1}
    assert result['payment_review']['pending_created_count']==1 and result['payment_review']['unverified_paid_count']==1
    assert result['usage']=={'captured_count':1,'captured_credits_minor':'100','sponsored_count':0,'unverified_completed_count':0}
    assert report.report(admin,7,stamp=end)['totals']['net_minor']=='15050'
    assert not result['profit_available'] and wallet.entries(ordinary)==before and old not in str(result) and external not in str(result)
    # Removing a credit in a disposable fixture makes the original refund also unverified.
    with store.transaction() as s:
        e=s.scalar(select(WalletEntry).where(WalletEntry.operation_key=='payment:'+old));s.delete(e)
    q=report.report(admin,1,stamp=end);assert q['totals']['refund_minor']=='0' and q['payment_review']['unverified_refund_count']==1
    with pytest.raises(FinanceDenied):report.report(ordinary,1,stamp=end)
    with pytest.raises(FinanceDenied):FinanceAdmin(store).report(admin,1,stamp=end)
    with pytest.raises(FinanceConflict):report.report(admin,2,stamp=end)


def test_role_http_default_closed_and_bounded(env,monkeypatch):
    url,store,admin,ordinary=env
    pay,uid,p=setup(store);paid(store,pay,uid,p)
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    c=TestClient(create_app(settings,store,finance_admin_enabled=True));path='/api/v1/max-admin/finance'
    assert c.get('/api/v1/me',headers=auth(1)).json()['finance_admin'] is True
    assert c.get(path,headers=auth(1)).status_code==200
    assert c.get(path,headers=auth(2)).status_code==403
    assert c.get(path+'?days=2',headers=auth(1)).status_code==422
    assert c.post(path,headers=auth(1)).status_code==405
    assert TestClient(create_app(settings,store)).get(path,headers=auth(1)).status_code==403
    import apix_max.finance_admin as mod
    monkeypatch.setattr(mod,'MAX_ROWS',0)
    assert c.get(path,headers=auth(1)).status_code==422
