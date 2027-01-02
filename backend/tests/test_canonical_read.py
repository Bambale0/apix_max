import hashlib
import hmac
import time
import httpx
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.canonical_client import Config,CanonicalClient,signature
from apix_max.db import Store,BotReply,GenerationJob,PaymentInvoice,WalletEntry,User
from apix_max.worker import drain_once
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message,callback

KEY=b"offline-test-key-not-a-production-secret"
ORIGIN="https://canonical.example.test"
CHALLENGE="781d88b0-1e0a-4c12-9872-9ddaa51e5000"
CODE="abcdefghijklmnopqrstuv"
ACCOUNT="49cddbc0-cb17-4de6-b3ac-bd6acac31000"

def test_signing_bytes_and_guards():
    assert signature(b'test-secret-32-bytes-000000000000','GET','/internal/v1/feed?limit=20','max-test',123456,1760000000,'0123456789abcdef0123456789abcdef',b'')=='0e1eb34e5778489e931e8a98ded12aa4148431bf0edaad08fb994c940f0e6949'
    wire=b"apix-internal-v1\nGET\n/internal/v1/feed?limit=20&cursor=a%3Db\nkey-test\n123\n1700000000\n00000000000000000000000000000000\n"+hashlib.sha256(b"").hexdigest().encode()
    assert signature(KEY,"GET","/internal/v1/feed?limit=20&cursor=a%3Db","key-test",123,1700000000,"0"*32,b"")==hmac.new(KEY,wire,hashlib.sha256).hexdigest()
    with pytest.raises(ValueError):signature(KEY,"GET","/internal/v1/me\nxx","key-test",123,1700000000,"0"*32,b"")
    with pytest.raises(ValueError):Config("http://canonical.example.test","key-test",KEY)
    with pytest.raises(ValueError):Config(ORIGIN,"key-test",b"weak")

@pytest.fixture
def env(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"canonical.db"));store.initialize_local_schema()
    calls=[];nonces=set();state={"phase":"pending_tg","created":False,"linked":False,"revoked":False,"foreign":False,"down":False,"redirect":False}
    def remote(req):
        actor=req.headers["x-apix-actor"];nonce=req.headers["x-apix-nonce"];stamp=req.headers["x-apix-timestamp"]
        raw="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"key-test",actor,stamp,nonce,hashlib.sha256(req.content).hexdigest())).encode()
        assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,raw,hashlib.sha256).hexdigest())
        assert nonce not in nonces and len(nonce)==32 and abs(int(stamp)-int(time.time()))<=60
        nonces.add(nonce);calls.append((req.method,req.url.path,actor))
        assert req.headers.get("x-max-init-data") is None
        if state["down"]:return httpx.Response(503)
        if req.url.path=="/internal/v1/me":
            return httpx.Response(200,json={"linked":True,"account_id":ACCOUNT,"credits":"125.123456","referral_balance_rub":"5.01"} if state["linked"] and actor=="123" else {"linked":False})
        if req.url.path=="/internal/v1/feed":
            return httpx.Response(200,json={"items":[{"id":"1234","kind":"image","model":"nano-banana","created_at":"2026-12-30T00:00:00Z","media":[{"url":("https://evil.example.test" if state["foreign"] else ORIGIN)+"/internal/v1/feed/1234/media/0","type":"image"}],"likes":1,"shares":2,"repeat_count":3,"can_repeat":False,"hidden_prompt":"never expose"}],"next_cursor":"signed_cursor"})
        if req.url.path=="/internal/v1/feed/1234/media/0":
            if state["revoked"]:return httpx.Response(404)
            if state["redirect"]:return httpx.Response(302,headers={"Location":"https://evil.example.test/media"})
            return httpx.Response(200,headers={"Content-Type":"image/png"},content=b"synthetic-image-bytes")
        if actor!="123":return httpx.Response(404)
        if req.method=="POST":assert req.content==b"{}"
        value={"challenge_id":CHALLENGE,"state":state["phase"],"expires_at":"2026-12-31T12:00:00Z"}
        if req.url.path=="/internal/v1/links/challenges":
            if not state["created"]:value["code"]=CODE;state["created"]=True
        elif req.url.path.endswith("/confirm"):
            if state["phase"]!="pending_max":return httpx.Response(409)
            state["phase"]="linked";state["linked"]=True;value["state"]="linked"
        elif req.url.path.endswith("/cancel"):state["phase"]="cancelled";value["state"]="cancelled"
        return httpx.Response(200,json=value)
    transport=httpx.MockTransport(remote)
    canonical=CanonicalClient(Config(ORIGIN,"key-test",KEY),httpx.Client(transport=transport))
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,generation_enabled=True,payments_enabled=True,publication_enabled=True,canonical_client=canonical)) as client:
        yield store,client,state,calls
    store.engine.dispose()

def test_signed_entry_read_link_media_no_writes(env):
    store,c,state,calls=env
    assert c.get("/api/v1/canonical/me").status_code==401
    assert c.get("/api/v1/auth/config").json()["canonical_read"] is True
    assert c.get("/api/v1/canonical/me",headers=auth()).json()["linked"] is False
    f=c.get("/api/v1/canonical/feed?limit=1",headers=auth()).json()
    assert f["items"][0]["can_repeat"] is False and "hidden_prompt" not in repr(f)
    h=f["items"][0]["media"][0]["handle"]
    assert c.post("/api/v1/canonical/media",headers=auth(124),json={"handle":h}).status_code==404
    assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":h}).content==b"synthetic-image-bytes"
    state["revoked"]=True
    assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":h}).status_code==404
    state["revoked"]=False;state["redirect"]=True
    assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":h}).status_code==503
    state["foreign"]=True
    assert c.get("/api/v1/canonical/feed",headers=auth()).status_code==503
    path="/api/v1/canonical/links/challenges"
    assert c.post(path,headers=auth()).json()["code"]==CODE
    assert "code" not in c.post(path,headers=auth()).json()
    assert c.post(path+"/"+CHALLENGE+"/confirm",headers=auth()).status_code==409
    assert c.get(path+"/"+CHALLENGE,headers=auth(124)).status_code==404
    state["phase"]="pending_max"
    assert c.post(path+"/"+CHALLENGE+"/confirm",headers=auth()).json()["state"]=="linked"
    assert c.get("/api/v1/canonical/me",headers=auth()).json()["credits"]=="125.123456"
    for method,endpoint in [("POST","/api/v1/generate/image"),("POST","/api/v1/payments/invoices"),("POST","/api/v1/feed/123/like"),("POST","/api/web/feed/generations/123/publish"),("POST","/api/v1/feed/123/repeat"),("POST","/api/v1/trends/123/native-run"),("GET","/api/v1/max-admin/finance"),("GET","/api/v1/history"),("GET","/api/v1/wallet/ledger"),("POST","/api/v1/max-payments/tbank/events")]:
        assert c.request(method,endpoint,headers=auth()).status_code==404
    state["down"]=True
    assert c.get("/api/v1/canonical/me",headers=auth()).status_code==503
    with store.transaction() as s:
        for cls in (PaymentInvoice,GenerationJob,WalletEntry):assert s.scalar(select(func.count(cls.id)))==0
        user=s.scalar(select(User).where(User.max_user_id==123));assert user.credits_minor==0

def test_native_authenticated_link_claim_status_scrub_and_block(env):
    store,c,state,calls=env;headers={"X-Max-Bot-Api-Secret":SECRET}
    start=message("/linkmax",uid=123)
    assert c.post("/api/max/webhook",json=start).status_code==401
    assert c.post("/api/max/webhook",headers=headers,json=start).json()["queued"]
    assert not c.post("/api/max/webhook",headers=headers,json=start).json()["queued"]
    assert calls.count(("POST","/internal/v1/links/challenges","123"))==1
    with store.transaction() as s:
        reply=s.scalar(select(BotReply));assert CODE in reply.payload["text"]
        uid=reply.id
    def send(req):
        assert CODE in req.content.decode()
        assert "_canonical_pairing" not in req.content.decode()
        return httpx.Response(200,json={"message":{"body":{"mid":"synthetic"},"recipient":{"user_id":123,"chat_type":"dialog"}}})
    with httpx.Client(transport=httpx.MockTransport(send)) as out:assert drain_once(store,out,token=TOKEN,enabled=True,canonical_only=True)=="sent"
    with store.transaction() as s:assert CODE not in repr(s.get(BotReply,uid).payload)
    state["phase"]="pending_max"
    event=callback("apix:canonical:status:"+CHALLENGE,uid=123)
    assert c.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
    assert c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:confirm:"+CHALLENGE,uid=123)).json()["queued"]
    assert state["linked"]
    i=len(calls)
    assert c.post("/api/max/webhook",headers=headers,json=message("/photo",uid=123)).json()["queued"]
    assert len(calls)==i
    with store.transaction() as s:s.scalar(select(User).where(User.max_user_id==123)).is_blocked=True
    assert c.get("/api/v1/canonical/me",headers=auth()).status_code==403
    assert not c.post("/api/max/webhook",headers=headers,json=message("/balance",uid=123)).json()["queued"]


def test_legacy_worker_entrypoints_stop_before_store_or_provider(monkeypatch):
    from apix_max import preprod_worker,generation_worker,payment_worker,tbank_worker,refund_worker,feed_reward_worker,media_upload_worker,referral_risk_worker
    monkeypatch.setenv("APIX_MAX_CANONICAL_READ_ENABLED","1")
    def forbidden(*args,**kwargs):raise AssertionError("legacy store/provider accessed in canonical mode")
    for worker in (preprod_worker,generation_worker,payment_worker,tbank_worker,refund_worker,feed_reward_worker,media_upload_worker,referral_risk_worker):
        monkeypatch.setattr(worker,"Store",forbidden)
        worker.main()


def test_integrated_poller_preserves_canonical_queue_fence(env, tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from apix_max import worker
    from apix_max.db import BotDispatchGate
    from apix_max.native_payment_delivery import MARKER
    from apix_max.test_poller import TestPoller
    store, c, state, calls = env
    assert c.post("/api/max/webhook", headers={"X-Max-Bot-Api-Secret": SECRET},
                  json=message("/start", uid=123)).json()["queued"]
    now = datetime.now(timezone.utc)
    with store.transaction() as s:
        s.add(BotReply(event_key="a"*64, max_user_id=123, payload={"text":"legacy", MARKER:{}},
                       status="pending", created_at=now))
        s.add(BotReply(event_key="b"*64, max_user_id=123, payload={"text":"invalid", MARKER:{}, "_canonical_reply":True},
                       status="pending", created_at=now))
    def forbidden(*args, **kwargs):
        raise AssertionError("legacy payment context reached from canonical sender")
    monkeypatch.setattr(worker, "current_message", forbidden)
    sent = []
    def remote(req):
        sent.append(req.content)
        assert b"legacy" not in req.content and b"invalid" not in req.content
        return httpx.Response(200, json={"message":{"body":{"mid":"synthetic"},"recipient":{"user_id":123,"chat_type":"dialog"}}})
    with httpx.Client(transport=httpx.MockTransport(remote)) as out:
        settings = Settings(str(store.engine.url), TOKEN, "test_max_bot", SECRET)
        poller = TestPoller(settings, store, out, tmp_path/"cursor.json", preprod_results=True,
                            result_flow=object(), reference_worker=object(),
                            card_previews=True, canonical_only=True)
        assert poller.result_flow is None and poller.reference_worker is None
        assert poller.card_preview_transport is None and not poller.preprod_results
        assert drain_once(store,out,token=TOKEN,enabled=True,canonical_only=True)=="sent"
        with store.transaction() as s:
            for gate in s.scalars(select(BotDispatchGate)):
                gate.not_before=now-timedelta(seconds=1)
        assert drain_once(store,out,token=TOKEN,enabled=True,canonical_only=True)=="cancelled"
        assert drain_once(store,out,token=TOKEN,enabled=True,canonical_only=True)=="idle"
    with store.transaction() as s:
        assert s.scalar(select(BotReply).where(BotReply.event_key=="a"*64)).status=="pending"
        assert s.scalar(select(BotReply).where(BotReply.event_key=="b"*64)).status=="cancelled"
    assert len(sent)==1
