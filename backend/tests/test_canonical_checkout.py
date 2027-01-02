import json
import hmac
import hashlib
import time
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,CanonicalPaymentIntent as Intent,WalletEntry,PaymentInvoice,GenerationJob,BotReply
from apix_max.canonical_client import Config
from apix_max.canonical_payment_client import CanonicalPaymentClient
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message,callback

ACTOR=123
KEY=b"offline-test-payment-key-32-bytes-minimum"
ORIGIN="https://canonical.example.test"
ACCOUNT=str(uuid4())
INVOICE=str(uuid4())
QUOTE_TOKEN="a"*32+"."+"b"*64
CHECKOUT="https://checkout.example.test/opaque"
EMAIL="receipt@example.test"

@pytest.fixture
def env(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"checkout.db"));store.initialize_local_schema()
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));uid=user.id;user.credits_minor=1000
    calls=[];state={"phase":"pending","admitted":False,"lose":True,"account":ACCOUNT,"bad_url":False}
    def remote(req):
        actor=req.headers["x-apix-actor"]
        raw="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"payment-test",actor,req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
        assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,raw,hashlib.sha256).hexdigest())
        assert req.headers.get("x-max-init-data") is None
        body=json.loads(req.content) if req.content else None
        calls.append((req.method,req.url.path))
        if actor!=str(ACTOR):return httpx.Response(404,json={"detail":{"code":"not_found"}})
        if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":state["account"],"credits":"125.123456","referral_balance_rub":"5.01"})
        path="/internal/v1/payments"
        if req.url.path==path+"/plans":return httpx.Response(200,json={"items":[{"plan_key":"small","label":"15","price_rub_minor":15050,"credits":"15.000000"}]})
        if req.url.path==path+"/quote":
            assert body=={"plan_key":"small"}
            return httpx.Response(200,json={"quote_token":QUOTE_TOKEN,"plan_key":"small","price_rub_minor":15050,"credits":"15.000000","expires_at_unix":int(time.time())+300,"receipt_email_required":True})
        receipt={"invoice_id":INVOICE,"state":state["phase"],"plan_key":"small","price_rub_minor":15050,"credits":"15.000000","refunded_rub_minor":0,"checkout_url":("https://evil.example/steal" if state["bad_url"] else CHECKOUT) if state["phase"]=="awaiting" else None}
        if req.url.path==path+"/admit":
            assert body["quote_token"]==QUOTE_TOKEN and body["receipt_email"]==EMAIL
            with store.transaction() as s:
                row=s.scalar(select(Intent).where(Intent.request_key==body["request_key"]));assert row.state=="admitting" and row.quote_token is None
            state["admitted"]=True
            if state["lose"]:raise httpx.ReadTimeout("synthetic response lost")
            return httpx.Response(202,json=receipt)
        if req.url.path.startswith(path+"/by-request/") or req.url.path==path+"/"+INVOICE:
            return httpx.Response(200,json=receipt) if state["admitted"] else httpx.Response(404,json={"detail":{"code":"not_found"}})
        raise AssertionError("Unexpected provider path")
    payment=CanonicalPaymentClient(Config(ORIGIN,"payment-test",KEY),httpx.Client(transport=httpx.MockTransport(remote)),checkout_hosts={"checkout.example.test"})
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,canonical_client=payment,canonical_payment_client=payment,canonical_payment_owner=ACTOR)) as web:
        yield store,uid,web,payment,state,calls
    store.engine.dispose()

def test_checkout_lost_response_exact_key_owner_and_no_local_money(env):
    store,uid,web,payment,state,calls=env;base="/api/v1/canonical/payments"
    assert web.get("/api/v1/canonical/me",headers=auth()).json()["payment_pilot_enabled"]
    assert web.get(base+"/plans",headers=auth(124)).status_code==403
    plan=web.get(base+"/plans",headers=auth()).json()["items"][0]
    assert plan["price_rub_minor"]==15050
    q=web.post(base+"/quote",headers=auth(),json={"plan_key":"small"}).json();ident=q["id"]
    assert q["state"]=="quoted" and QUOTE_TOKEN not in repr(q)
    with store.transaction() as s:
        row=s.get(Intent,ident);assert row.quote_token==QUOTE_TOKEN and row.request_key
    route=base+"/"+ident+"/admit"
    assert web.post(route,headers=auth(),json={"receipt_email":"bad"}).status_code==422
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:web.post(route,headers=auth(),json={"receipt_email":EMAIL}).json(),range(2)))
    assert all(v["state"] in ("unknown","pending","admitting") for v in results)
    assert calls.count(("POST","/internal/v1/payments/admit"))==1
    assert web.post(base+"/quote",headers=auth(),json={"plan_key":"small"}).status_code==409
    state["phase"]="awaiting";state["bad_url"]=True
    assert web.get(base+"/"+ident,headers=auth()).json()["checkout_url"] is None
    state["bad_url"]=False
    ready=web.get(base+"/"+ident,headers=auth()).json()
    assert ready["invoice_id"]==INVOICE and ready["checkout_url"]==CHECKOUT
    assert web.get(base+"/"+ident,headers=auth(124)).status_code==403
    state["phase"]="paid";paid=web.get(base+"/"+ident,headers=auth()).json()
    assert paid["state"]=="paid" and paid["checkout_url"] is None
    assert calls.count(("POST","/internal/v1/payments/admit"))==1
    with store.transaction() as s:
        row=s.get(Intent,ident);assert row.quote_token is None and row.invoice_id==INVOICE
        assert EMAIL not in repr(row.__dict__) and CHECKOUT not in repr(row.__dict__)
        assert s.get(User,uid).credits_minor==1000
        for model in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(model.id)))==0

def test_native_amount_direct_checkout_and_durable_status_only_recovery(env):
    from datetime import timedelta
    from apix_max.bot import parse_command
    from apix_max.db import BotFlowState,BotDispatchGate
    from apix_max.canonical_checkout import CanonicalCheckout
    from apix_max.canonical_native_payment import DRAFT,NOTICE,WAIT,now
    from apix_max.worker import drain_once
    store,uid,web,payment,state,calls=env
    checkout=CanonicalCheckout(store,payment,ACTOR)
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        response=web.post("/api/max/webhook",headers=headers,json=event)
        assert response.status_code==200
        if not response.json()["queued"]:return None
        key=parse_command(event,native=True,canonical=True).event_key
        with store.transaction() as s:return s.scalar(select(BotReply).where(BotReply.event_key==key)).payload
    def rows(payload):
        return [v for a in payload.get("attachments",[]) for row in a["payload"]["buttons"] for v in row]
    def choose(payload,label):return next(v["payload"] for v in rows(payload) if v["text"]==label)
    payload=send(message("/topup",uid=ACTOR))
    assert rows(payload)[0]=={"type":"callback","text":"15.000000 кр. · 150.50 ₽","payload":"apix:canonical:payment-plan:small"}
    assert "open_app" not in repr(payload)
    assert not any(path.endswith("/quote") or path.endswith("/admit") for _,path in calls)
    quote=send(callback(choose(payload,"15.000000 кр. · 150.50 ₽"),uid=ACTOR))
    assert "email" in quote["text"] and "open_app" not in repr(quote)
    assert "корректный" in send(message("invalid",uid=ACTOR))["text"]
    consent=send(message(EMAIL,uid=ACTOR))
    assert EMAIL not in repr(consent) and "open_app" not in repr(consent)
    pay=choose(consent,"Перейти к оплате")
    assert "недоступно" in send(callback(pay,uid=ACTOR+1))["text"]
    event=callback(pay,uid=ACTOR)
    pending=send(event)
    assert "Ссылку" in pending["text"] and not rows(pending)
    assert send(event) is None
    assert "устарела" in send(callback(pay,uid=ACTOR))["text"]
    with store.transaction() as s:
        intent=s.scalar(select(Intent));ident=intent.id
        assert intent.state=="unknown" and intent.quote_token is None
        assert DRAFT not in s.get(BotFlowState,uid).data
        assert s.scalar(select(func.count(BotReply.id)).where(BotReply.status==WAIT))==2
        assert EMAIL not in repr([b.payload for b in s.scalars(select(BotReply))])
    assert calls.count(("POST","/internal/v1/payments/admit"))==1
    send(message("/start",uid=ACTOR))  # durable payment survives conversation reset
    sent=[]
    def transport(req):
        value=json.loads(req.content)
        public=value["message"] if req.url.path=="/answers" else value
        assert NOTICE not in public and "_canonical_reply" not in public
        sent.append((req.url.path,public))
        if req.url.path=="/answers":return httpx.Response(200,json={"success":True})
        if any(v.get("url")==CHECKOUT for v in rows(public)):
            assert req.url.params["user_id"]==str(ACTOR)
        return httpx.Response(200,json={"message":{"body":{"mid":"synthetic"},"recipient":{"user_id":int(req.url.params["user_id"]),"chat_type":"dialog"}}})
    def drain():
        with store.transaction() as s:
            for reply in s.scalars(select(BotReply).where(BotReply.status==WAIT)):reply.created_at=now()-timedelta(seconds=1)
        with httpx.Client(transport=httpx.MockTransport(transport)) as max_client:
            for _ in range(50):
                with store.transaction() as s:
                    for gate in s.scalars(select(BotDispatchGate)):gate.not_before=now()-timedelta(seconds=1)
                result=drain_once(store,max_client,token="synthetic",enabled=True,canonical_only=True,canonical_checkout=checkout)
                if result=="idle":return
                assert result in ("sent","cancelled","expired",WAIT)
        pytest.fail("outbox did not drain")
    before=len(calls)
    with httpx.Client(transport=httpx.MockTransport(transport)) as max_client:
        assert drain_once(store,max_client,token="synthetic",enabled=True,canonical_only=True,canonical_checkout=checkout)=="sent"
    # Ordinary user acknowledgement is not delayed by a remote status read.
    assert len(calls)==before
    drain();sent.clear()
    state["phase"]="awaiting";state["bad_url"]=True
    drain();assert sent==[]
    state["bad_url"]=False
    drain()
    assert len(sent)==1 and rows(sent[0][1])==[{"type":"link","text":"Оплатить","url":CHECKOUT}]
    assert sent[0][0]=="/messages";sent.clear()
    drain();assert sent==[]
    state["phase"]="paid";drain()
    assert len(sent)==1 and "Оплата подтверждена" in sent[0][1]["text"] and not rows(sent[0][1])
    drain();assert len(sent)==1
    with store.transaction() as s:
        assert s.get(Intent,ident).state=="paid" and s.get(User,uid).credits_minor==1000
        assert CHECKOUT not in repr([b.payload for b in s.scalars(select(BotReply))])
        for model in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(model.id)))==0
    assert calls.count(("POST","/internal/v1/payments/admit"))==1


def test_native_checkout_direct_reopen_and_expired_email(env):
    from datetime import timedelta
    from apix_max.bot import parse_command
    from apix_max.db import BotFlowState
    from apix_max.canonical_native_payment import DRAFT,NOTICE,scrub
    store,uid,web,_,state,calls=env
    headers={"X-Max-Bot-Api-Secret":SECRET};base="/api/v1/canonical/payments"
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        key=parse_command(event,native=True,canonical=True).event_key
        with store.transaction() as s:return s.scalar(select(BotReply).where(BotReply.event_key==key)).payload
    plans=send(message("/topup",uid=ACTOR))
    send(callback(plans["attachments"][0]["payload"]["buttons"][0][0]["payload"],uid=ACTOR))
    consent=send(message(EMAIL,uid=ACTOR))
    with store.transaction() as s:
        row=s.get(BotFlowState,uid);row.data={**row.data,DRAFT:{**row.data[DRAFT],"expires":int(time.time())-1}}
    assert scrub(store)==1
    with store.transaction() as s:assert DRAFT not in s.get(BotFlowState,uid).data
    pay=consent["attachments"][0]["payload"]["buttons"][0][0]["payload"]
    assert "устарела" in send(callback(pay,uid=ACTOR))["text"]
    assert calls.count(("POST","/internal/v1/payments/admit"))==0
    quote=web.post(base+"/quote",headers=auth(),json={"plan_key":"small"}).json()
    state["lose"]=False;state["phase"]="awaiting"
    assert web.post(base+"/"+quote["id"]+"/admit",headers=auth(),json={"receipt_email":EMAIL}).json()["checkout_url"]==CHECKOUT
    payload=send(message("/topup",uid=ACTOR))
    assert payload[NOTICE]=={"id":quote["id"],"kind":"checkout","direct":True}
    assert CHECKOUT not in repr(payload) and "open_app" not in repr(payload)
    assert calls.count(("POST","/internal/v1/payments/admit"))==1


def test_payment_live_constructor_hard_closed(tmp_path,monkeypatch):
    from apix_max.canonical_checkout import CANONICAL_PAYMENT_LIVE_VERIFIED
    assert not CANONICAL_PAYMENT_LIVE_VERIFIED
    monkeypatch.setenv("APIX_MAX_CANONICAL_PAYMENT_PILOT_ENABLED","1")
    url="sqlite:///"+str(tmp_path/"closed.db")
    store=Store(url);store.initialize_local_schema()
    with pytest.raises(ValueError):create_app(Settings(url,TOKEN,"test_max_bot",SECRET),store)
    store.engine.dispose()


def test_legacy_unresolved_invoice_prevents_new_canonical_charge(env):
    from test_payments import setup
    store,uid,web,_,state,calls=env
    legacy,_,request=setup(store,"legacy-pending")
    old=legacy.submit(uid,request)
    with store.transaction() as s:
        row=s.get(PaymentInvoice,old["id"]);row.status="unknown_payment"
    start=len(calls)
    assert web.get("/api/v1/canonical/payments/plans",headers=auth()).status_code==409
    assert web.post("/api/v1/canonical/payments/quote",headers=auth(),json={"plan_key":"small"}).status_code==409
    assert len(calls)==start
    with store.transaction() as s:
        row=s.get(PaymentInvoice,old["id"]);assert row.status=="unknown_payment" and row.active
        assert s.scalar(select(func.count(Intent.id)))==0
        assert s.get(User,uid).credits_minor==1000


def test_additive_payment_migration_refuses_discard_uncertain_evidence(env):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect,text
    store,uid,web,_,state,calls=env
    module=importlib.import_module("migrations.versions.0036_max_canonical_payment")
    with store.engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade();module.upgrade()
        assert conn.execute(text("select credits_minor from max_users where id=:uid"),{"uid":uid}).scalar_one()==1000
        assert "max_canonical_payment_intents" in inspect(conn).get_table_names()
    q=web.post("/api/v1/canonical/payments/quote",headers=auth(),json={"plan_key":"small"}).json()
    assert web.post("/api/v1/canonical/payments/"+q["id"]+"/admit",headers=auth(),json={"receipt_email":EMAIL}).json()["state"]=="unknown"
    with pytest.raises(RuntimeError):
        with store.engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):module.downgrade()
    with store.transaction() as s:assert s.get(Intent,q["id"]).state=="unknown"
