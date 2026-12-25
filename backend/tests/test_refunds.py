from dataclasses import replace
from uuid import uuid4
import pytest
import httpx
from sqlalchemy import select,func,update
from apix_max.db import Store,User,PaymentInvoice,PaymentRefundEvent,ReferralAccount,ReferralRefundEvent,ReferralFirstReward,WalletDebtEntry
from apix_max.payments import PaymentService
from apix_max.refunds import RefundService,RefundError,VerifiedCumulativeRefund,proportional,reconcile_tbank_once,tbank_full_receipt
from apix_max.wallet import Wallet,InsufficientCredits
from apix_max.tbank import TbankAdapter
from test_payments import Adapter,proof,due
from test_referrals import chain,seed,active_policy,pay_input
from test_tbank import setup_tbank,raw,TERMINAL,PASSWORD,CONTEXT,HOSTS


@pytest.fixture
def store(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'refund.db'));store.initialize_local_schema()
    yield store
    store.engine.dispose()


def paid_referral(store,merchant="synthetic",key="refund"):
    a,b,c,d=chain(store);refs=active_policy(store,a);seed(store,key,merchant_ref=merchant)
    svc=PaymentService(store,enabled=True,merchant_ref=merchant,referral_commissions_enabled=True)
    invoice=svc.submit(d,pay_input(svc,key,"pay"))
    adapter=Adapter();adapter.merchant_ref=merchant;assert svc.create_once(adapter)=="awaiting_payment"
    adapter.result=proof(store,invoice["id"],adapter.external);due(store,invoice["id"])
    assert svc.reconcile_once(adapter)=="paid"
    receipt=VerifiedCumulativeRefund("lava",merchant,adapter.external,invoice["id"],15050,15050,"RUB","synthetic_test","a"*64)
    return (a,b,c,d),refs,svc,receipt


def test_partial_full_duplicate_and_owed_credits(store):
    (a,b,c,d),refs,svc,receipt=paid_referral(store)
    w=Wallet(store);r=RefundService(store)
    w.reserve(d,"spent",1300);w.capture(d,"spent")
    with store.transaction() as s:
        account=s.get(ReferralAccount,c);account.balance_minor=100;account.held_minor=5000
    partial=replace(receipt,cumulative_minor=7525)
    assert r.apply(partial)=="partial_refund"
    assert r.apply(partial)=="duplicate"
    assert r.apply(replace(receipt,cumulative_minor=5000))=="duplicate"
    with store.transaction() as s:
        assert s.get(User,d).credits_minor==0 and s.get(User,d).credit_debt_minor==550
        parent=s.get(ReferralAccount,c)
        assert parent.balance_minor==0 and parent.held_minor==5000 and parent.debt_minor==2910
        assert s.get(PaymentInvoice,receipt.invoice_id).refunded_credits_minor==750
    assert refs.stats(c)["earned_minor"]==3010 and refs.stats(c)["ledger"][0]["event"]=="reversal"
    # Gross credits settle debt first; existing reservation/running job remains intact.
    assert w.credit(d,"repay",600)==50
    assert w.credit(d,"repay",600)==50
    with store.transaction() as s:assert s.get(User,d).credit_debt_minor==0
    assert r.apply(receipt)=="refunded" and r.apply(receipt)=="duplicate"
    assert svc.get(d,receipt.invoice_id)["status"]=="refunded"
    with store.transaction() as s:
        assert s.get(User,d).credit_debt_minor==700 and s.get(User,d).credits_minor==0
        assert s.get(ReferralAccount,c).debt_minor==5920 and s.get(ReferralAccount,c).held_minor==5000
        assert s.scalar(select(func.count(PaymentRefundEvent.id)))==2
        assert s.scalar(select(func.count(ReferralRefundEvent.id)))==6
        assert s.scalar(select(func.count(ReferralFirstReward.payer_id)))==1
    assert [refs.stats(x)["earned_minor"] for x in (a,b,c)]==[0,0,0]
    assert w.balance(c)==300 # source's original one-time bonus survives but is never reissued
    with pytest.raises(InsufficientCredits):w.reserve(d,"cannot-spend",1)
    assert w.credit(d,"settle-owed",1000)==300
    assert [e["amount_minor"] for e in w.debt_entries(d)]==[-700,700,-550,550]
    # New paid invoice cannot grant a second first-payment bonus after a full refund.
    inv=svc.submit(d,pay_input(svc,"refund","pay-again"));adapter=Adapter()
    svc.create_once(adapter);adapter.result=proof(store,inv["id"],adapter.external);due(store,inv["id"])
    assert svc.reconcile_once(adapter)=="paid" and w.balance(c)==300
    assert refs.stats(c)["debt_minor"]==0 and refs.stats(c)["balance_minor"]==100


def test_bad_proof_never_mutates_and_atomic_failure(store):
    (_,_,c,d),refs,svc,receipt=paid_referral(store);r=RefundService(store)
    for wrong in (replace(receipt,original_minor=15051),replace(receipt,currency="USD"),replace(receipt,merchant_ref="other"),
                  replace(receipt,external_id=str(uuid4())),replace(receipt,cumulative_minor=15051),replace(receipt,cumulative_minor=True)):
        with pytest.raises(RefundError):r.apply(wrong)
    assert Wallet(store).balance(d)==1500
    with store.transaction() as s:s.get(ReferralAccount,c).debt_minor=10**14;s.get(ReferralAccount,c).balance_minor=0
    with pytest.raises(RefundError):r.apply(receipt)
    assert Wallet(store).balance(d)==1500
    with store.transaction() as s:
        assert s.get(PaymentInvoice,receipt.invoice_id).refunded_minor==0
        assert s.scalar(select(func.count(PaymentRefundEvent.id)))==0
    assert proportional(1,1,2)==1 and proportional(1500,15050,15050)==1500


def test_read_only_tbank_full_and_ambiguous_partial(store):
    hub,bank,uid,_,req=setup_tbank(store);iid=hub.submit(uid,req)["id"];calls=[];response=raw(iid)
    def handler(request):
        calls.append(request.url.path)
        if request.url.path=="/v2/Init":
            return httpx.Response(200,json={**raw(iid,status="NEW"),"PaymentURL":"https://checkout.example.test/pay"})
        assert request.url.path=="/v2/GetState"
        return httpx.Response(200,json=response)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="awaiting_payment"
        due(store,iid);assert bank.reconcile_once(adapter)=="paid"
        calls.clear()
        assert reconcile_tbank_once(store,adapter)=="disabled" and calls==[]
        for value,expected in [(raw(iid,status="PARTIAL_REFUNDED",amount=7500),"partial_unknown"),(raw(iid,status="REFUNDING"),"refund_pending"),(raw(iid,status="REFUNDED",amount=1),"unknown"),
            (raw(iid,status="REFUNDED",amount=0,terminal="other"),"unknown")]:
            response=value
            with store.transaction() as s:s.get(PaymentInvoice,iid).refund_next_at=None
            assert reconcile_tbank_once(store,adapter,enabled=True)==expected
            assert Wallet(store).balance(uid)==1500
        response=raw(iid,status="REFUNDED",amount=0)
        with store.transaction() as s:s.get(PaymentInvoice,iid).refund_next_at=None
        assert reconcile_tbank_once(store,adapter,enabled=True)=="refunded"
        assert reconcile_tbank_once(store,adapter,enabled=True)=="idle"
    assert calls==["/v2/GetState"]*5 and Wallet(store).balance(uid)==0
    assert hub.get(uid,iid)["status"]=="refunded"
