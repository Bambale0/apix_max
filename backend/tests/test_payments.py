from datetime import timedelta
from decimal import Decimal
import json
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import Store,CreditPlan,PaymentBinding,PaymentInvoice,User
from apix_max.wallet import Wallet
from apix_max.payments import PaymentService,PaymentQuote,PaymentSubmit,PaymentConflict,PaymentDisabled,now
from apix_max.lava import LavaAdapter
from test_foundation import TOKEN,SECRET,auth


def setup(store,key="test-plan"):
    with store.transaction() as s:
        user=User(max_user_id=uuid4().int%(2**62)+1)
        s.add(user);s.flush()
        uid=user.id
        s.add(CreditPlan(key=key,label="15",credits_minor=1500,price_rub_minor=15050,enabled=True,position=1))
        s.flush()
        s.add(PaymentBinding(plan_key=key,provider="lava",merchant_ref="synthetic",offer_id=str(uuid4()),
            product_name="Synthetic product",offer_name="Synthetic offer",enabled=True))
    svc=PaymentService(store,enabled=True,merchant_ref="synthetic")
    q=svc.quote(PaymentQuote(plan_key=key))
    p=PaymentSubmit(plan_key=key,email="Buyer@example.test",request_key="one",quote=q["quote"],
        price_rub_minor=q["price_rub_minor"],credits_minor=q["credits_minor"])
    return svc,uid,p


@pytest.fixture
def env(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"pay.db"));store.initialize_local_schema()
    svc,uid,p=setup(store)
    yield store,svc,uid,p
    store.engine.dispose()


def proof(store,id,external,status="COMPLETED",amount=Decimal("150.50")):
    with store.transaction() as s:
        r=s.get(PaymentInvoice,id)
        return {"id":external,"type":"INVOICE","status":status,"receipt":{"amount":amount,"currency":"RUB"},
            "clientUtm":{"utm_source":"apix_max","utm_campaign":r.plan_key,"utm_content":r.id},
            "buyer":{"email":"buyer@example.test"},"product":{"name":r.product_name,"offer":r.offer_name}}


def due(store,id):
    with store.transaction() as s:s.get(PaymentInvoice,id).next_at=now()-timedelta(seconds=1)


class Adapter:
    enabled=True
    merchant_ref="synthetic"
    def __init__(self):self.external=str(uuid4());self.result=None;self.calls=0;self.recovery=None
    def create(self,row):self.calls+=1;return self.external,"https://checkout.example.test/pay" if self.external else None
    def read(self,external):return self.result
    def recover(self,row):return self.recovery


def test_invoice_replay_cancel_and_requote(env):
    store,svc,uid,p=env
    assert PaymentService(store).plans()==[]
    with pytest.raises(PaymentDisabled):PaymentService(store).submit(uid,p)
    a=svc.submit(uid,p)
    assert svc.submit(uid,p)==a and svc.active(uid)==a and svc.by_request(uid,"one")==a
    with pytest.raises(PaymentConflict):svc.submit(uid,p.model_copy(update={"request_key":"two"}))
    with pytest.raises(PaymentConflict):svc.submit(uid,p.model_copy(update={"email":"other@example.test"}))
    assert svc.cancel(uid,a["id"])["status"]=="cancelled"
    assert svc.active(uid) is None
    with store.transaction() as s:s.get(CreditPlan,p.plan_key).price_rub_minor+=1
    with pytest.raises(PaymentConflict):svc.submit(uid,p.model_copy(update={"request_key":"two"}))
    assert Wallet(store).balance(uid)==0


def test_exact_proof_and_late_payment(env):
    store,svc,uid,p=env
    id=svc.submit(uid,p)["id"];adapter=Adapter()
    assert svc.create_once(adapter)=="awaiting_payment"
    assert svc.create_once(adapter)=="idle" and adapter.calls==1
    assert svc.get(uid,id)["checkout_url"]
    with pytest.raises(PaymentConflict):svc.cancel(uid,id)
    with store.transaction() as s:s.get(PaymentInvoice,id).expires_at=now()-timedelta(seconds=1)
    assert not svc.get(uid,id)["checkout_url"] and svc.active(uid)
    wrong=proof(store,id,adapter.external,amount=Decimal("150.49"))
    adapter.result=wrong;due(store,id)
    assert svc.reconcile_once(adapter)=="unknown_payment" and Wallet(store).balance(uid)==0
    adapter.result=proof(store,id,adapter.external);due(store,id)
    assert svc.reconcile_once(adapter)=="paid" and svc.active(uid) is None
    assert svc.reconcile_once(adapter)=="idle" and Wallet(store).balance(uid)==1500
    assert len(Wallet(store).entries(uid))==1 and svc.submit(uid,p)["status"]=="paid"


def test_recover_ambiguous_create_without_retry(env):
    store,svc,uid,p=env
    id=svc.submit(uid,p)["id"];adapter=Adapter();external=adapter.external;adapter.external=None
    assert svc.create_once(adapter)=="unknown_create"
    assert svc.create_once(adapter)=="idle" and svc.active(uid)
    adapter.recovery=proof(store,id,external);due(store,id)
    assert svc.reconcile_once(adapter)=="recovered" and adapter.calls==1
    adapter.result=adapter.recovery;due(store,id)
    assert svc.reconcile_once(adapter)=="paid" and Wallet(store).balance(uid)==1500
    with store.transaction() as s:assert s.get(PaymentInvoice,id).email is None


def test_transport_exact_host_body_and_receipt(env):
    store,svc,uid,p=env
    id=svc.submit(uid,p)["id"];external=str(uuid4());calls=[]
    def handler(req):
        calls.append(req.method)
        assert req.url.host=="gate.lava.top" and req.headers["x-api-key"]=="synthetic-key"
        if req.method=="POST":
            body=json.loads(req.content,parse_float=Decimal)
            assert body["amount"]==Decimal("150.50") and body["periodicity"]=="ONE_TIME"
            assert body["clientUtm"]["utm_content"]==id
            return httpx.Response(201,json={"id":external,"status":"new","amountTotal":{"amount":150.5,"currency":"RUB"},"paymentUrl":"https://checkout.example.test/pay"})
        assert req.url.path=="/api/v2/invoices/"+external
        v=proof(store,id,external,amount=150.5)
        return httpx.Response(200,json=v)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=LavaAdapter(client,api_key="synthetic-key",merchant_ref="synthetic",checkout_hosts=("checkout.example.test",),enabled=True)
        assert svc.create_once(adapter)=="awaiting_payment"
        due(store,id)
        assert svc.reconcile_once(adapter)=="paid"
    assert calls==["POST","GET"] and Wallet(store).balance(uid)==1500


def test_owner_api_and_disabled_default(env):
    store,svc,uid,p=env
    with store.transaction() as s:external=s.get(User,uid).max_user_id
    app=create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,payments_enabled=True,payment_merchant_ref="synthetic")
    with TestClient(app) as c:
        h=auth(external);other=auth(101)
        assert c.get("/api/v1/capabilities",headers=h).json()["payments"]
        r=c.post("/api/v1/payments/invoices",headers=h,json=p.model_dump());assert r.status_code==202
        invoice=r.json()
        assert "email" not in invoice and "merchant_ref" not in invoice
        assert c.get("/api/v1/payments/invoices/"+invoice["id"],headers=other).status_code==404
        assert c.get("/api/v1/payments/active",headers=other).json() is None
        assert c.post("/api/v1/payments/invoices/"+invoice["id"]+"/cancel",headers=other).status_code==404
        assert c.post("/api/v1/payments/invoices",headers=h,json={**p.model_dump(),"paid":True}).status_code==422

def test_wrong_product_and_redirect_never_credited(env):
    store,svc,uid,p=env
    id=svc.submit(uid,p)["id"];external=str(uuid4());calls=[]
    def handler(req):
        calls.append(req.method)
        if req.method=="POST":
            return httpx.Response(201,json={"id":external,"status":"new","amountTotal":{"amount":150.5,"currency":"RUB"},
                "paymentUrl":"https://checkout.example.test.evil.test/pay"})
        return httpx.Response(302,headers={"Location":"https://evil.test"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=LavaAdapter(client,api_key="synthetic-key",merchant_ref="synthetic",checkout_hosts=("checkout.example.test",),enabled=True)
        assert svc.create_once(adapter)=="unknown_payment" and svc.get(uid,id)["checkout_url"] is None
        due(store,id)
        assert svc.reconcile_once(adapter)=="unknown_payment"
    adapter=Adapter();adapter.external=external
    adapter.result=proof(store,id,external);adapter.result["product"]["offer"]="Wrong offer"
    due(store,id)
    assert svc.reconcile_once(adapter)=="unknown_payment"
    assert Wallet(store).balance(uid)==0 and calls==["POST","GET"]


def test_expired_unsent_and_verified_failure(env):
    store,svc,uid,p=env
    id=svc.submit(uid,p)["id"];adapter=Adapter()
    with store.transaction() as s:s.get(PaymentInvoice,id).expires_at=now()-timedelta(seconds=1)
    assert svc.create_once(adapter)=="expired" and adapter.calls==0
    id=svc.submit(uid,p.model_copy(update={"request_key":"next"}))["id"]
    assert svc.create_once(adapter)=="awaiting_payment"
    adapter.result=proof(store,id,adapter.external,status="FAILED");adapter.result["receipt"]=None
    due(store,id)
    assert svc.reconcile_once(adapter)=="failed" and svc.active(uid) is None and Wallet(store).balance(uid)==0
