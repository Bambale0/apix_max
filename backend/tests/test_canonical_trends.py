"""Public canonical trends remain signed, gateable, revocable and read-only."""
import hashlib
import hmac
import time
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.canonical_client import Config,CanonicalClient
from apix_max.db import Store,BotReply,GenerationJob,PaymentInvoice,WalletEntry
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message,callback

KEY=b"offline-test-key-not-a-production-secret"
ORIGIN="https://canonical.example.test"

@pytest.fixture
def make(tmp_path,monkeypatch):
    def make(enabled=True):
        monkeypatch.setenv("APIX_MAX_CANONICAL_TRENDS_READ_ENABLED","1" if enabled else "0")
        monkeypatch.delenv("MAX_DEDICATED_PREPROD",raising=False)
        store=Store("sqlite:///"+str(tmp_path/"canonical-trends.db"));store.initialize_local_schema()
        state={"blocked":False,"hidden":False,"foreign":False,"can_run":False,"redirect":False,"down":False};calls=[];nonces=set()
        def central(req):
            actor=req.headers["x-apix-actor"];nonce=req.headers["x-apix-nonce"];stamp=req.headers["x-apix-timestamp"]
            assert req.method=="GET" and not req.content and req.headers.get("x-max-init-data") is None
            wire="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"key-test",actor,stamp,nonce,hashlib.sha256(req.content).hexdigest())).encode()
            assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,wire,hashlib.sha256).hexdigest())
            assert nonce not in nonces and abs(int(stamp)-int(time.time()))<=60
            nonces.add(nonce);calls.append((actor,req.url.path))
            if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":False})
            if state["down"]:return httpx.Response(503)
            if state["blocked"]:return httpx.Response(403)
            row={"id":"3172","kind":"video","category":"holiday","category_title":"Новый год","title":"Зимний тренд","description":"Описание тренда","created_at":"2026-12-30T00:00:00+00:00","likes":2,"uses_count":3,"preview":{"path":"/internal/v1/trends/"+("9999" if state["foreign"] else "3172")+"/preview","type":"video"},"can_run":state["can_run"],"prompt_text":"never expose"}
            if req.url.path=="/internal/v1/trends":
                return httpx.Response(200,json={"items":[] if state["hidden"] else [row],"next_cursor":"signed_cursor" if not state["hidden"] else None})
            if state["hidden"]:return httpx.Response(404)
            if req.url.path=="/internal/v1/trends/3172":return httpx.Response(200,json=row)
            if req.url.path=="/internal/v1/trends/3172/preview":
                if state["redirect"]:return httpx.Response(302,headers={"Location":"https://evil.example.test/preview"})
                return httpx.Response(200,headers={"Content-Type":"video/mp4"},content=b"synthetic-video")
            return httpx.Response(404)
        remote=CanonicalClient(Config(ORIGIN,"key-test",KEY),httpx.Client(transport=httpx.MockTransport(central)))
        settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
        app=create_app(settings,store,generation_enabled=True,payments_enabled=True,trends_enabled=True,canonical_client=remote)
        return TestClient(app),store,state,calls
    return make

def test_flag_off_has_no_routes_or_remote_calls(make):
    c,store,_,calls=make(False)
    with c:
        assert c.get("/api/v1/canonical/me",headers=auth()).json()["trends_read_enabled"] is False
        for path in ("/trends","/trends/3172"):
            assert c.get("/api/v1/canonical"+path,headers=auth()).status_code==404
        assert c.post("/api/v1/canonical/trends/media",headers=auth(),json={"handle":"x"}).status_code==404
        assert calls==[("123","/internal/v1/me")]

def test_unlinked_signed_trend_list_details_preview_revocation_and_no_run(make):
    c,store,state,calls=make();root="/api/v1/canonical/trends"
    with c:
        assert c.get(root).status_code==401
        v=c.get("/api/v1/canonical/me",headers=auth()).json()
        assert v["linked"] is False and v["trends_read_enabled"] is True
        listing=c.get(root+"?limit=1",headers=auth()).json()
        row=listing["items"][0]
        assert row["id"]=="3172" and row["can_run"] is False and listing["next_cursor"]=="signed_cursor"
        assert "prompt_text" not in repr(row) and "preview_url" not in row
        assert c.get(root+"?cursor=signed_cursor",headers=auth()).status_code==200
        detail=c.get(root+"/3172",headers=auth()).json()
        handle=detail["preview"]["handle"]
        assert c.post(root+"/media",headers=auth(124),json={"handle":handle}).status_code==404
        assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":handle}).status_code==404
        answer=c.post(root+"/media",headers=auth(),json={"handle":handle})
        assert answer.content==b"synthetic-video" and answer.headers["cache-control"]=="no-store" and answer.headers["x-content-type-options"]=="nosniff"
        state["hidden"]=True
        assert c.get(root+"/3172",headers=auth()).status_code==404
        assert c.post(root+"/media",headers=auth(),json={"handle":handle}).status_code==404
        assert c.get(root,headers=auth()).json()["items"]==[]
        state["hidden"]=False;state["blocked"]=True
        assert c.get(root,headers=auth()).status_code==403
        assert c.post(root+"/media",headers=auth(),json={"handle":handle}).status_code==403
        state["blocked"]=False;state["foreign"]=True
        assert c.get(root,headers=auth()).status_code==503
        state["foreign"]=False;state["can_run"]=True
        assert c.get(root+"/3172",headers=auth()).status_code==503
        state["can_run"]=False;state["redirect"]=True
        assert c.post(root+"/media",headers=auth(),json={"handle":handle}).status_code==503
        for path in (root+"/3172/run",root+"/3172/like","/api/v1/trends/3172/native-run","/api/v1/generate/image"):
            assert c.post(path,headers=auth(),json={}).status_code==404
        with store.transaction() as s:
            for cls in (PaymentInvoice,GenerationJob,WalletEntry):assert s.scalar(select(func.count(cls.id)))==0

def test_native_trend_list_and_detail_no_launch(make):
    c,store,state,calls=make();h={"X-Max-Bot-Api-Secret":SECRET}
    with c:
        assert c.post("/api/max/webhook",headers=h,json=message("/trends",uid=123)).json()["queued"]
        with store.transaction() as s:
            reply=s.scalar(select(BotReply));assert "Зимний тренд" in reply.payload["text"] and "trend-view:3172" in repr(reply.payload)
        assert c.post("/api/max/webhook",headers=h,json=callback("apix:canonical:trend-view:3172",uid=123)).json()["queued"]
        with store.transaction() as s:
            reply=s.scalars(select(BotReply).order_by(BotReply.id.desc())).first();assert "Запуск недоступен." in reply.payload["text"] and "never expose" not in repr(reply.payload)
        before=len(calls)
        assert c.post("/api/max/webhook",headers=h,json=callback("apix:canonical:trend-run:3172",uid=123)).json()["queued"]
        assert len(calls)==before
