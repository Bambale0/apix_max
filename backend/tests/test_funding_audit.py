from decimal import Decimal
from datetime import datetime,timezone
from uuid import uuid4
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,GenerationJob,CatalogModel,PaymentInvoice,WalletEntry,LavaRefundNotice
from apix_max.funding_audit import FundingAudit,MAX_LEDGER
from apix_max.operations_admin import OperationsAdmin,OperationsDenied
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
from apix_max.media import Output
from apix_max.wallet import Wallet
from test_payments import setup as payment_setup,Adapter,proof,due
from test_foundation import TOKEN,SECRET,auth


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'funding.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        admin=store.get_or_create(s,Identity(1,'Ops','',None,'ru')).id
        ordinary=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        s.add(CatalogModel(key='synthetic',kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    pay,uid,p=payment_setup(store)
    OperationsAdmin(store,enabled=True).grant_local(1)
    return url,store,admin,ordinary,uid,pay,p


def paid(store,svc,uid,p):
    iid=svc.submit(uid,p)['id'];adapter=Adapter()
    assert svc.create_once(adapter)=='awaiting_payment'
    adapter.result=proof(store,iid,adapter.external);due(store,iid)
    assert svc.reconcile_once(adapter)=='paid'
    return iid


def job(store,uid,*,done=True):
    svc=GenerationService(store,enabled=True);p=GenerationInput(model='synthetic',prompt='secret synthetic description')
    q=svc.quote(uid,'image',p);jid=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    if done:
        with store.transaction() as s:s.get(GenerationJob,jid).status='submitting'
        assert svc._settle(jid,'submitting',ProviderOutcome('done',media=(Output(b'synthetic','private.png','image/png'),)))
    return jid


def test_funded_lower_bound_prior_debits_and_bonus_never_funded(env):
    _,store,admin,ordinary,uid,pay,p=env;wallet=Wallet(store);audit=FundingAudit(store,enabled=True)
    # First bonus alone cannot prove cash funding, even if a real topup occurs later.
    wallet.credit(uid,'referral:first:999',100);bonus_job=job(store,uid)
    iid=paid(store,pay,uid,p)
    fully=job(store,uid)
    wallet.credit(uid,'referral:exchange:synthetic',60)
    mixed=job(store,uid)
    # An earlier reserve consumes the cash floor even if it is later released;
    # release is conservatively noncash rather than funding a second generation.
    prior=job(store,uid,done=False)
    svc=GenerationService(store,enabled=True)
    with store.transaction() as s:s.get(GenerationJob,prior).status='submitting'
    assert svc._settle(prior,'submitting',ProviderOutcome('rejected'))
    after=job(store,uid)
    before=wallet.balance(uid);entries=wallet.entries(uid)
    assert audit.audit(admin,bonus_job)['state']=='cash_not_proven'
    exact=audit.audit(admin,fully);assert exact['state']=='fully_cash_lower_bound' and exact['minimum_cash_funded_minor']==100 and exact['capture_verified']
    partial=audit.audit(admin,mixed);assert partial['state']=='partial_cash_lower_bound' and partial['minimum_cash_funded_minor']==40
    assert audit.audit(admin,prior)['reason']=='reservation_released'
    assert audit.audit(admin,after)['minimum_cash_funded_minor']==0
    assert not exact['payout_authorized'] and 'user_id' not in exact and 'secret' not in str(exact)
    assert wallet.balance(uid)==before and wallet.entries(uid)==entries
    with pytest.raises(OperationsDenied):audit.audit(ordinary,fully)
    with pytest.raises(OperationsDenied):FundingAudit(store).audit(admin,fully)


def test_refund_dispute_unverified_payment_and_debt_fail_closed(env):
    _,store,admin,ordinary,uid,pay,p=env;wallet=Wallet(store);audit=FundingAudit(store,enabled=True)
    iid=paid(store,pay,uid,p);jid=job(store,uid)
    assert audit.audit(admin,jid)['minimum_cash_funded_minor']==100
    with store.transaction() as s:s.get(PaymentInvoice,iid).refund_review='partial_unknown'
    assert audit.audit(admin,jid)['reason']=='refund_or_dispute_requires_review'
    with store.transaction() as s:s.get(PaymentInvoice,iid).refund_review=None
    with store.transaction() as s:
        invoice=s.get(PaymentInvoice,iid)
        s.add(LavaRefundNotice(merchant_ref=invoice.merchant_ref,event_id=str(uuid4()),object_id=str(uuid4()),external_id=invoice.external_id,event_type='REFUND',refund_type='refund',amount_minor=50,email_hash=invoice.email_hash,offer_id=invoice.offer_id,evidence_digest='a'*64,body_digest='b'*64,status='pending',received_at=datetime.now(timezone.utc),next_at=datetime.now(timezone.utc)))
    assert audit.audit(admin,jid)['reason']=='refund_or_dispute_requires_review'
    with store.transaction() as s:
        for row in s.scalars(select(LavaRefundNotice)).all():s.delete(row) # synthetic fixture only
    wallet.credit(uid,'payment:'+str(uuid4()),100)
    assert audit.audit(admin,jid)['reason']=='payment_credit_unverified'
    with store.transaction() as s:Wallet(store).reverse_payment_in(s,uid,'synthetic-refund',5000)
    assert audit.audit(admin,jid)['reason']=='debt_history_requires_review'


def test_ledger_mismatch_missing_capture_and_manual_noncash(env,monkeypatch):
    _,store,admin,ordinary,uid,pay,p=env;wallet=Wallet(store);audit=FundingAudit(store,enabled=True)
    with store.transaction() as s:wallet.adjust_in(s,uid,'synthetic-manual',300)
    ready=job(store,uid);pending=job(store,uid,done=False)
    assert audit.audit(admin,ready)['state']=='cash_not_proven'
    assert audit.audit(admin,pending)['reason']=='capture_not_verified'
    with store.transaction() as s:s.get(User,uid).credits_minor+=1
    assert audit.audit(admin,ready)['reason']=='ledger_balance_mismatch'
    # Bound means no guessed truncated history; no money mutation.
    import apix_max.funding_audit as mod
    monkeypatch.setattr(mod,'MAX_LEDGER',1)
    assert audit.audit(admin,ready)['reason']=='ledger_bound_exceeded'


def test_read_only_endpoint_and_hard_reward_gate(env,monkeypatch,capsys):
    url,store,admin,ordinary,uid,pay,p=env
    paid(store,pay,uid,p);jid=job(store,uid)
    c=TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,operations_admin_enabled=True))
    path=f'/api/v1/max-admin/operations/jobs/{jid}/funding'
    assert c.get(path,headers=auth(2)).status_code==403
    assert c.get(path,headers=auth(1)).json()['state']=='fully_cash_lower_bound'
    assert c.post(path,headers=auth(1)).status_code==405
    from apix_max import feed_reward_worker
    monkeypatch.setenv('MAX_FEED_REWARD_REVIEWED','1');monkeypatch.setenv('MAX_FEED_REWARD_WORKER_ENABLED','1')
    monkeypatch.setattr(feed_reward_worker,'Store',lambda *a,**k:pytest.fail('Unreviewed worker opened DB'))
    feed_reward_worker.main();assert 'disabled' in capsys.readouterr().out
