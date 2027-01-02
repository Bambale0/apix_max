"""Actual canonical DEMO app constructor and native HTTP/Mini App paths; no external calls."""
import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.canonical_checkout import CANONICAL_PAYMENT_LIVE_VERIFIED
from apix_max.canonical_payment_demo import DEMO_CHECKOUT_HOSTS
from apix_max.db import Store,User,CanonicalPaymentIntent as Intent,WalletEntry,PaymentInvoice,BotReply
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message

ACTOR=123
KEY=b"synthetic-dedicated-demo-payment-credential"
ORIGIN="https://canonical.example.test"
ACCOUNT=str(uuid4())
INVOICE=str(uuid4())
QUOTE="a"*32+"."+"b"*64
CHECKOUT="https://securepayments.tinkoff.ru/fixture"
BASE="/api/v1/canonical/payments"
ENV={
    "MAX_DEDICATED_PREPROD":"1","MAX_PREPROD_OWNER_MAX_ID":str(ACTOR),
    "APIX_MAX_CANONICAL_READ_ENABLED":"1","APIX_MAX_CANONICAL_ORIGIN":ORIGIN,
    "APIX_MAX_CANONICAL_KEY_ID":"demo-test","APIX_MAX_CANONICAL_SECRET":KEY.decode(),
    "APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED":"1","APIX_MAX_CANONICAL_ACCOUNT_MODE_OWNER_MAX_ID":str(ACTOR),
    "APIX_MAX_CANONICAL_PAYMENT_DEMO_ENABLED":"1","APIX_MAX_CANONICAL_PAYMENT_DEMO_OWNER_MAX_ID":str(ACTOR),
}
@pytest.fixture
def fixture(tmp_path,monkeypatch):
    for k,v in ENV.items():monkeypatch.setenv(k,v)
    store=Store("sqlite:///"+str(tmp_path/"demo.db"));store.initialize_local_schema()
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));uid=user.id;user.credits_minor=1000
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    state={"mode":"telegram_linked","linked":True,"available":False,"admitted":False,"bad_url":False}
    calls=[]
    def remote(req):
        actor=req.headers["x-apix-actor"];target=req.url.raw_path.decode()
        assert req.url.host=="canonical.example.test" and actor==str(ACTOR)
        signing="\n".join(("apix-internal-v1",req.method,target,"demo-test",actor,req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
        assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,signing,hashlib.sha256).hexdigest())
        assert not req.headers.get("x-max-init-data") and not req.headers.get("Authorization")
        calls.append((req.method,req.url.path))
        if target=="/internal/v1/accounts/registration/account":
            if state["mode"]=="down":return httpx.Response(503)
            if state["mode"]=="invalid":return httpx.Response(200,json={"mode":"telegram_linked","payment_eligible":False})
            return httpx.Response(200,json={"mode":state["mode"],"payment_eligible":state["mode"]=="telegram_linked"})
        if target=="/internal/v1/me":return httpx.Response(200,json={"linked":False} if not state["linked"] else {"linked":True,"account_id":ACCOUNT,"credits":"2.00","referral_balance_rub":"0.00"})
        assert target.startswith("/internal/v1/payments/")
        if not state["available"]:return httpx.Response(503,json={"detail":{"code":"canonical_payment_unavailable"}})
        if target.endswith("/plans"):return httpx.Response(200,json={"items":[{"plan_key":"small","label":"15","price_rub_minor":1500,"credits":"15"}]})
        if target.endswith("/quote"):
            assert json.loads(req.content)=={"plan_key":"small"}
            return httpx.Response(200,json={"quote_token":QUOTE,"plan_key":"small","price_rub_minor":1500,"credits":"15","expires_at_unix":int(time.time())+300,"receipt_email_required":True})
        if target.endswith("/admit"):
            body=json.loads(req.content);assert body["quote_token"]==QUOTE and body["receipt_email"]=="demo@example.test"
            state["admitted"]=True
        else:assert state["admitted"]
        return httpx.Response(202 if target.endswith("/admit") else 200,json={"invoice_id":INVOICE,"state":"awaiting","plan_key":"small","price_rub_minor":1500,"credits":"15","refunded_rub_minor":0,"checkout_url":"https://evil.example/checkout" if state["bad_url"] else CHECKOUT})
    real_client=httpx.Client
    def make_http(*args,**kwargs):
        # The real app constructor creates signed HTTP clients. Redirects/proxies
        # are disabled and test transport makes external requests impossible.
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return real_client(*args,transport=httpx.MockTransport(remote),**kwargs)
    monkeypatch.setattr("apix_max.canonical_client.httpx.Client",make_http)
    yield settings,store,uid,state,calls
    store.engine.dispose()

def test_demo_constructor_default_off_and_bad_scope(fixture,monkeypatch):
    settings,store,uid,state,calls=fixture
    assert CANONICAL_PAYMENT_LIVE_VERIFIED is False
    monkeypatch.setenv("APIX_MAX_CANONICAL_PAYMENT_DEMO_ENABLED","0")
    with TestClient(create_app(settings,store)) as web:
        assert web.get(BASE+"/plans",headers=auth()).status_code==404
    assert not calls
    monkeypatch.setenv("APIX_MAX_CANONICAL_PAYMENT_DEMO_ENABLED","1")
    for key,value in (("MAX_DEDICATED_PREPROD","0"),("APIX_MAX_CANONICAL_READ_ENABLED","0"),("APIX_MAX_CANONICAL_PAYMENT_DEMO_OWNER_MAX_ID","124"),("APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED","0"),("APIX_MAX_CANONICAL_PAYMENT_DEMO_OWNER_MAX_ID","")):
        with monkeypatch.context() as m:
            m.setenv(key,value)
            with pytest.raises(ValueError):create_app(settings,store)
    assert not calls

def test_demo_constructor_native_and_signed_miniapp_fences(fixture):
    settings,store,uid,state,calls=fixture
    with TestClient(create_app(settings,store)) as web:
        assert not calls # construction never contacts central or a bank
        assert web.get(BASE+"/plans",headers=auth(124)).status_code==403
        assert not calls
        for mode,linked in (("none",False),("max_only",True),("down",True),("invalid",True),("telegram_linked",False)):
            state.update(mode=mode,linked=linked)
            start=len(calls)
            response=web.get(BASE+"/plans",headers=auth())
            assert response.status_code==403
            assert not any("/payments/" in p for _,p in calls[start:])
            start=len(calls)
            assert web.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":SECRET},json=message("/topup",uid=ACTOR)).json()["queued"]
            with store.transaction() as s:
                payload=s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
                assert "Пополнение недоступно" in payload["text"] and "open_app" not in repr(payload)
            assert not any("/payments/" in p for _,p in calls[start:])
        state.update(mode="telegram_linked",linked=True)
        assert web.get(BASE+"/plans",headers=auth()).status_code==503
        headers={"X-Max-Bot-Api-Secret":SECRET}
        assert web.post("/api/max/webhook",headers=headers,json=message("/topup",uid=ACTOR)).json()["queued"]
        with store.transaction() as s:
            payload=s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
            assert "Пополнение недоступно" in payload["text"]
            assert s.scalar(select(func.count(Intent.id)))==0
        state["available"]=True
        assert web.get(BASE+"/plans",headers=auth()).json()["items"][0]["plan_key"]=="small"
        q=web.post(BASE+"/quote",headers=auth(),json={"plan_key":"small"}).json()
        assert q["state"]=="quoted" and not state["admitted"]
        state["bad_url"]=True
        response=web.post(BASE+"/"+q["id"]+"/admit",headers=auth(),json={"receipt_email":"demo@example.test"})
        assert response.json()["state"]=="unknown" and response.json()["checkout_url"] is None
        state["bad_url"]=False
        ready=web.get(BASE+"/"+q["id"],headers=auth()).json()
        assert ready["checkout_url"]==CHECKOUT
        assert calls.count(("POST","/internal/v1/payments/admit"))==1
        assert DEMO_CHECKOUT_HOSTS==frozenset({"securepayments.tinkoff.ru"})
        with store.transaction() as s:
            assert s.get(User,uid).credits_minor==1000
            assert s.scalar(select(func.count(PaymentInvoice.id)))==0
            assert s.scalar(select(func.count(WalletEntry.id)))==0

@pytest.mark.parametrize("legacy_status,active,review",[("unknown_payment",True,None),("unknown_create",False,None),("paid",False,"pending_review")])
def test_demo_unresolved_legacy_obligation_blocks_before_payment_call(fixture,legacy_status,active,review):
    from test_payments import setup
    settings,store,uid,state,calls=fixture
    legacy,_,request=setup(store,"legacy-pending")
    old=legacy.submit(uid,request)
    with store.transaction() as s:
        row=s.get(PaymentInvoice,old["id"]);row.status=legacy_status;row.active=active;row.refund_review=review
    state["available"]=True
    with TestClient(create_app(settings,store)) as web:
        assert web.get(BASE+"/plans",headers=auth()).status_code==409
        assert web.get(BASE+"/active",headers=auth()).json() is None
        assert web.get(BASE+"/history",headers=auth()).json()==[]
        assert web.get(BASE+"/"+INVOICE,headers=auth()).status_code==404
        assert web.post(BASE+"/quote",headers=auth(),json={"plan_key":"small"}).status_code==409
        assert not any("/payments/" in p for _,p in calls)
    with store.transaction() as s:
        row=s.get(PaymentInvoice,old["id"]);assert (row.status,row.active,row.refund_review)==(legacy_status,active,review)
        assert s.scalar(select(func.count(Intent.id)))==0
        assert s.get(User,uid).credits_minor==1000

def test_demo_receipt_read_only_if_separate_legacy_obligation_appears(fixture):
    from test_payments import setup
    settings,store,uid,state,calls=fixture
    state["available"]=True
    with TestClient(create_app(settings,store)) as web:
        q=web.post(BASE+"/quote",headers=auth(),json={"plan_key":"small"}).json()
        result=web.post(BASE+"/"+q["id"]+"/admit",headers=auth(),json={"receipt_email":"demo@example.test"}).json()
        assert result["checkout_url"]==CHECKOUT
        legacy,_,request=setup(store,"legacy-pending")
        old=legacy.submit(uid,request)
        with store.transaction() as s:
            row=s.get(PaymentInvoice,old["id"]);row.status="unknown_payment"
            original=s.get(Intent,q["id"]);stamp=original.updated_at
        start=len(calls)
        assert web.get(BASE+"/active",headers=auth()).json()["checkout_url"] is None
        assert web.get(BASE+"/history",headers=auth()).json()[0]["checkout_url"] is None
        assert web.get(BASE+"/"+q["id"],headers=auth()).json()["checkout_url"] is None
        assert web.post(BASE+"/"+q["id"]+"/admit",headers=auth(),json={"receipt_email":"demo@example.test"}).status_code==409
        assert not any("/payments/" in p for _,p in calls[start:])
        with store.transaction() as s:
            row=s.get(Intent,q["id"]);assert row.state=="awaiting" and row.invoice_id==INVOICE and row.updated_at==stamp
            assert s.get(PaymentInvoice,old["id"]).status=="unknown_payment"
