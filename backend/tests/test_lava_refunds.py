from datetime import timedelta
from uuid import uuid4
import hashlib,hmac,json
import httpx
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import Store,LavaRefundNotice,PaymentInvoice,PaymentRefundEvent,ReferralAccount,ReferralPayoutReviewer
from apix_max.lava import LavaAdapter
from apix_max.lava_refunds import LavaRefundInbox,NoticeError,reconcile_lava_once
from apix_max.payments import now,PaymentService
from apix_max.referral_cashout import CashoutService,CashoutQuote,CashoutSubmit,CashoutReview
from apix_max.referrals import ReferralConflict,ReferralDenied
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET
from test_payments import Adapter,proof,due
from test_referrals import chain,seed,active_policy,pay_input
from test_refunds import paid_referral

WHSEC="whsec_synthetic_refund_test_secret"

@pytest.fixture
def store(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'lava-refund.db'));store.initialize_local_schema()
    yield store
    store.engine.dispose()

def original(store,iid):
    with store.transaction() as s:
        row=s.get(PaymentInvoice,iid)
        return {"id":row.external_id,"type":"ONE_TIME","status":"COMPLETED","source":"API",
            "amount":{"currency":"RUB","total":row.price_rub_minor/100},"buyer":{"email":"buyer@example.test"},
            "product":{"name":row.product_name,"offer":{"id":row.offer_id,"name":row.offer_name}},
            "utm":{"source":"apix_max","campaign":row.plan_key,"content":row.id}}

def body_for(store,iid,kind="FULL",amount=150.50,event_id=None,object_id=None):
    original_proof=original(store,iid)
    return {"version":3,"eventId":event_id or str(uuid4()),"eventType":"chargeback.initiated" if kind=="DISPUTE" else "refund.success",
        "createdAt":now().isoformat(),"data":{"object":{"id":object_id or str(uuid4()),"paymentIntentId":original_proof["id"],
            "type":kind,"amount":{"currency":"RUB","total":amount},"buyer":original_proof["buyer"],"product":original_proof["product"]}}}

def sign(value,stamp=None,secret=WHSEC):
    raw=json.dumps(value,separators=(",",":")).encode()
    stamp=stamp or now()
    ts=str(int(stamp.timestamp()))
    signature=hmac.new(secret.encode(),ts.encode()+b"."+raw,hashlib.sha256).hexdigest()
    return raw,{"Lava-Signature":f"t={ts},v1={'0'*64},v1={signature}","Lava-Event-Id":value["eventId"],"Lava-Event-Type":value["eventType"]}

def receive(inbox,value):
    raw,headers=sign(value)
    return inbox.receive(raw,headers["Lava-Signature"],headers["Lava-Event-Id"],headers["Lava-Event-Type"])

def run_worker(store,response,merchant="synthetic"):
    calls=[]
    def handler(req):
        calls.append((req.method,req.url.path))
        assert req.method=="GET" and req.url.host=="gate.lava.top" and req.headers["X-Api-Key"]=="synthetic"
        return httpx.Response(200,json=response)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=LavaAdapter(client,api_key="synthetic",merchant_ref=merchant,checkout_hosts={"checkout.example.test"},enabled=True)
        assert reconcile_lava_once(store,adapter)=="disabled"
        result=reconcile_lava_once(store,adapter,enabled=True)
    return result,calls

def test_signed_inbox_authenticity_duplicate_and_full_read_proof(store):
    (a,b,c,d),refs,svc,receipt=paid_referral(store)
    inbox=LavaRefundInbox(store,merchant_ref="synthetic",secret=WHSEC,enabled=True)
    body=body_for(store,receipt.invoice_id);raw,headers=sign(body)
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,lava_refund_inbox=inbox)) as client:
        assert client.post("/api/max-payments/lava/refund-events",content=raw,headers={**headers,"Lava-Signature":"bad"}).status_code==400
        assert client.post("/api/max-payments/lava/refund-events",content=raw+b" ",headers=headers).status_code==400
        stale,stale_headers=sign(body,now()-timedelta(minutes=6))
        assert client.post("/api/max-payments/lava/refund-events",content=stale,headers=stale_headers).status_code==400
        assert client.post("/api/max-payments/lava/refund-events",content=raw,headers=headers).status_code==204
        assert client.post("/api/max-payments/lava/refund-events",content=raw,headers=headers).status_code==204
    assert Wallet(store).balance(d)==1500 and refs.stats(c)["refund_review_hold"] and refs.stats(c)["available_minor"]==0
    with store.transaction() as s:
        assert s.scalar(select(func.count(LavaRefundNotice.id)))==1
        assert s.scalar(select(func.count(PaymentRefundEvent.id)))==0
    bad=original(store,receipt.invoice_id);bad["utm"]["content"]="wrong"
    result,calls=run_worker(store,bad)
    assert result=="identity_unknown" and calls==[("GET","/api/v1/payment-intents/"+receipt.external_id)]
    assert Wallet(store).balance(d)==1500
    with store.transaction() as s:s.scalar(select(LavaRefundNotice)).next_at=now()
    assert run_worker(store,original(store,receipt.invoice_id))[0]=="refunded"
    assert Wallet(store).balance(d)==0 and not refs.stats(c)["refund_review_hold"]
    assert run_worker(store,original(store,receipt.invoice_id))[0]=="idle"
    with store.transaction() as s:
        assert s.scalar(select(LavaRefundNotice)).status=="applied"
        assert s.scalar(select(func.count(PaymentRefundEvent.id)))==1

def test_partial_and_chargeback_hold_not_mutate_or_review_payout(store):
    (a,b,c,d),refs,svc,receipt=paid_referral(store)
    cash=CashoutService(store,enabled=True,review_enabled=True)
    with store.transaction() as s:
        s.get(ReferralAccount,c).balance_minor=200000
        s.add(ReferralPayoutReviewer(user_id=a))
    q=cash.quote(c,CashoutQuote(kind="withdrawal",amount_minor=100000))
    req=CashoutSubmit(kind="withdrawal",amount_minor=100000,expected_revision=q["revision"],quoted_credits_minor=0,
        request_key="first-withdraw",destination_method="bank",destination_tail="1234")
    withdrawal=cash.submit(c,req)
    inbox=LavaRefundInbox(store,merchant_ref="synthetic",secret=WHSEC,enabled=True)
    assert receive(inbox,body_for(store,receipt.invoice_id,"PARTIAL",50))=="queued"
    assert run_worker(store,original(store,receipt.invoice_id))[0]=="partial_review"
    assert Wallet(store).balance(d)==1500 and cash.quote(c,CashoutQuote(kind="exchange",amount_minor=10000))["can_submit"] is False
    with pytest.raises(ReferralConflict):cash.review(a,withdrawal["id"],CashoutReview(expected_version=1,action="approve"))
    assert receive(inbox,body_for(store,receipt.invoice_id,"DISPUTE"))=="queued"
    assert run_worker(store,original(store,receipt.invoice_id))[0]=="chargeback_review"
    with store.transaction() as s:
        assert s.scalar(select(func.count(PaymentRefundEvent.id)))==0
        assert s.get(ReferralAccount,c).held_minor==100000
    cash.review(a,withdrawal["id"],CashoutReview(expected_version=1,action="reject"))
    assert receive(inbox,body_for(store,receipt.invoice_id,"FULL",100))=="queued" # not the original amount
    assert run_worker(store,original(store,receipt.invoice_id))[0]=="partial_review"
    assert Wallet(store).balance(d)==1500

def test_prepaid_notification_prevents_credit(store):
    a,b,c,d=chain(store);refs=active_policy(store,a);seed(store,"before",merchant_ref="synthetic")
    service=PaymentService(store,enabled=True,merchant_ref="synthetic",referral_commissions_enabled=True)
    inv=service.submit(d,pay_input(service,"before","one"));adapter=Adapter()
    assert service.create_once(adapter)=="awaiting_payment"
    inbox=LavaRefundInbox(store,merchant_ref="synthetic",secret=WHSEC,enabled=True)
    body=body_for(store,inv["id"])
    assert receive(inbox,body)=="queued"
    # Same valid id with different payload must never overwrite durable evidence.
    body["data"]["object"]["amount"]["total"]=1
    with pytest.raises(NoticeError):receive(inbox,body)
    adapter.result=proof(store,inv["id"],adapter.external);due(store,inv["id"])
    assert service.reconcile_once(adapter)=="unknown_payment" and Wallet(store).balance(d)==0
    assert run_worker(store,original(store,inv["id"]))[0]=="prepaid_review"
    assert service.active(d)["checkout_url"] is None
