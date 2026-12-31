"""Feed writes require explicit owner pilot, real signed MAX + HMAC central transport."""
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
import httpx
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.canonical_client import Config,CanonicalClient
from apix_max.db import Store,BotReply,GenerationJob,PaymentInvoice,WalletEntry,User
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message,callback

KEY=b"offline-test-key-not-a-production-secret"
ORIGIN="https://canonical.example.test"
ACCOUNT="49cddbc0-cb17-4de6-b3ac-bd6acac31000"
STAMP="2026-12-30T00:00:00Z"

@pytest.fixture
def make(tmp_path,monkeypatch):
    def make_env(*,write=True,works=True,owner=123):
        monkeypatch.setenv("APIX_MAX_CANONICAL_FEED_WRITE_ENABLED","1" if write else "0")
        monkeypatch.setenv("APIX_MAX_CANONICAL_WORKS_READ_ENABLED","1" if works else "0")
        monkeypatch.delenv("MAX_DEDICATED_PREPROD",raising=False)
        store=Store("sqlite:///"+str(tmp_path/"canonical-feed.db"));store.initialize_local_schema()
        calls=[];nonces=set();state={"linked":True,"liked":True,"count":9,"published":True,"revision":3,"revoked":False,"down":False,"foreign":False,"malformed":False,"redirect":False}
        def remote(req):
            actor=req.headers["x-apix-actor"];nonce=req.headers["x-apix-nonce"];stamp=req.headers["x-apix-timestamp"]
            wire="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"key-test",actor,stamp,nonce,hashlib.sha256(req.content).hexdigest())).encode()
            assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,wire,hashlib.sha256).hexdigest())
            assert nonce not in nonces and len(nonce)==32 and abs(int(stamp)-int(time.time()))<=60
            assert req.headers.get("x-max-init-data") is None
            nonces.add(nonce);calls.append((req.method,req.url.path,req.content))
            if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":ACCOUNT,"credits":"125.123456","referral_balance_rub":"5.01"} if state["linked"] else {"linked":False})
            if state["down"]:return httpx.Response(503)
            if req.url.path=="/internal/v1/feed":
                return httpx.Response(200,json={"items":[{"id":"1234","kind":"image","model":"nano-banana","created_at":STAMP,"media":[{"url":ORIGIN+"/internal/v1/feed/1234/media/0","type":"image"}],"likes":state["count"],"shares":2,"repeat_count":3,"can_repeat":False}],"next_cursor":None})
            if req.url.path=="/internal/v1/feed/1234/like":
                if state["revoked"]:return httpx.Response(404)
                if req.method=="PUT":
                    assert req.headers["content-type"]=="application/json"
                    body=json.loads(req.content);assert set(body)=={"liked"} and type(body["liked"]) is bool
                    if body["liked"]!=state["liked"]:
                        state["count"]+=1 if body["liked"] else -1;state["liked"]=body["liked"]
                return httpx.Response(200,json={"id":"9999" if state["malformed"] else "1234","liked":state["liked"],"likes_count":state["count"],"private":"never expose"})
            if req.url.path=="/internal/v1/feed/1234/publication":
                if state["foreign"]:return httpx.Response(404)
                if req.method=="PUT":
                    body=json.loads(req.content);assert set(body)=={"published","expected_revision"} and type(body["published"]) is bool and type(body["expected_revision"]) is int
                    if body["expected_revision"]!=state["revision"]:return httpx.Response(409)
                    if state["published"]!=body["published"]:
                        state["published"]=body["published"];state["revision"]+=1
                return httpx.Response(200,json={"id":"1234","published":state["published"],"revision":state["revision"]})
            if req.url.path=="/internal/v1/works":
                return httpx.Response(200,json={"items":[{"work_id":"1234","kind":"image","model":"nano-banana","status":"done","created_at":STAMP,"finished_at":STAMP,"credits":"1.0","is_public":state["published"],"can_publish":True,"publication_revision":state["revision"],"media":[{"path":"/internal/v1/works/"+("999" if state["foreign"] else "1234")+"/media/0","type":"image"}],"private_prompt":"never expose"}],"next_cursor":"opaque"})
            if req.url.path in ("/internal/v1/works/1234/media/0","/internal/v1/feed/1234/media/0"):
                if state["revoked"] or (req.url.path.startswith("/internal/v1/feed/") and not state["published"]):return httpx.Response(404)
                if state["redirect"]:return httpx.Response(302,headers={"Location":"https://evil.example.test/private"})
                return httpx.Response(200,headers={"Content-Type":"image/png"},content=b"synthetic-image")
            return httpx.Response(404)
        canonical=CanonicalClient(Config(ORIGIN,"key-test",KEY),httpx.Client(transport=httpx.MockTransport(remote)))
        settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
        app=create_app(settings,store,generation_enabled=True,payments_enabled=True,publication_enabled=True,canonical_client=canonical,preprod_context=SimpleNamespace(owner_max_id=owner) if owner else None)
        return TestClient(app),store,state,calls
    return make_env

def test_flag_default_and_no_implicit_owner(make):
    c,store,_,calls=make(write=True,works=True,owner=None)
    with c:
        v=c.get("/api/v1/canonical/me",headers=auth()).json()
        assert v["feed_write_enabled"] is False and v["works_read_enabled"] is False
        for path in ("/feed/1234/like","/feed/1234/publication","/works"):
            assert c.get("/api/v1/canonical"+path,headers=auth()).status_code==404
        assert c.put("/api/v1/canonical/feed/1234/like",headers=auth(),json={"liked":True}).status_code==404
        assert all(m=="GET" for m,_,_ in calls)

def test_signed_desired_likes_actor_guard_and_uncertain_failure(make):
    c,store,state,calls=make()
    p="/api/v1/canonical/feed/1234/like"
    with c:
        assert c.get(p).status_code==401
        assert c.get(p,headers=auth(124)).status_code==403
        assert calls==[]
        assert c.get(p,headers=auth()).json()=={"id":"1234","liked":True,"likes_count":9}
        assert c.put(p,headers=auth(),json={"liked":False}).json()=={"id":"1234","liked":False,"likes_count":8}
        assert c.put(p,headers=auth(),json={"liked":False}).json()["likes_count"]==8
        assert c.put(p,headers=auth(),json={"liked":True,"user_id":124}).status_code==422
        assert c.put(p,headers=auth(),json={"liked":"false"}).status_code==422
        assert c.put(p,headers=auth(),content=b"x"*1025).status_code==413
        state["down"]=True
        assert c.put(p,headers=auth(),json={"liked":True}).status_code==503
        state["down"]=False;state["malformed"]=True
        assert c.get(p,headers=auth()).status_code==503
        state["malformed"]=False;state["linked"]=False
        assert c.get(p,headers=auth()).status_code==403
        assert c.put(p,headers=auth(),json={"liked":True}).status_code==403
        assert len([r for r in calls if r[0]=="PUT"])==3
        assert c.post("/api/v1/canonical/feed/1234/share",headers=auth()).status_code==404
        assert c.post("/api/v1/feed/1234/like",headers=auth()).status_code==404
        with store.transaction() as s:
            for cls in (PaymentInvoice,GenerationJob,WalletEntry):assert s.scalar(select(func.count(cls.id)))==0
            assert s.scalar(select(User).where(User.max_user_id==123)).credits_minor==0

def test_owner_work_projection_revision_and_separate_revocable_private_media(make):
    c,store,state,calls=make()
    works="/api/v1/canonical/works";pub="/api/v1/canonical/feed/1234/publication"
    with c:
        assert c.get(works,headers=auth(124)).status_code==403
        row=c.get(works,headers=auth()).json()["items"][0]
        assert row["publication_revision"]==3 and "private_prompt" not in row and row["can_publish"]
        handle=row["media"][0]["handle"]
        media=works+"/media"
        assert c.post(media,headers=auth(),json={"handle":handle}).content==b"synthetic-image"
        assert c.post(media,headers=auth(124),json={"handle":handle}).status_code==403
        assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":handle}).status_code==404
        public=c.get("/api/v1/canonical/feed",headers=auth()).json()["items"][0]["media"][0]["handle"]
        assert c.post(media,headers=auth(),json={"handle":public}).status_code==404
        assert c.get(pub,headers=auth()).json()=={"id":"1234","published":True,"revision":3}
        assert c.put(pub,headers=auth(),json={"published":False,"expected_revision":2}).status_code==409
        assert c.put(pub,headers=auth(),json={"published":False,"expected_revision":3}).json()=={"id":"1234","published":False,"revision":4}
        assert c.post("/api/v1/canonical/media",headers=auth(),json={"handle":public}).status_code==404
        assert c.post(media,headers=auth(),json={"handle":handle}).status_code==200
        state["foreign"]=True
        assert c.get(works,headers=auth()).status_code==503
        assert c.put(pub,headers=auth(),json={"published":True,"expected_revision":4}).status_code==404
        assert len([r for r in calls if r[0]=="PUT"])==1
        state["foreign"]=False;state["revoked"]=True
        assert c.post(media,headers=auth(),json={"handle":handle}).status_code==404
        state["revoked"]=False;state["redirect"]=True
        assert c.post(media,headers=auth(),json={"handle":handle}).status_code==503
        state["linked"]=False
        assert c.get(works,headers=auth()).status_code==403
        assert c.post(media,headers=auth(),json={"handle":handle}).status_code==403

def test_native_feed_callbacks_explicit_state_dedup_and_owner(make):
    c,store,state,calls=make();headers={"X-Max-Bot-Api-Secret":SECRET}
    with c:
        first=message("/feed",uid=123)
        assert c.post("/api/max/webhook",headers=headers,json=first).json()["queued"]
        with store.transaction() as s:assert "like-view:1234" in repr(s.scalar(select(BotReply)).payload)
        assert c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:like-view:1234",uid=123)).json()["queued"]
        event=callback("apix:canonical:like-set:1234:0",uid=123)
        assert c.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        assert not c.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        assert not state["liked"] and state["count"]==8
        assert not c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:like-set:1234:1",uid=124)).json()["queued"]
        assert c.post("/api/max/webhook",headers=headers,json=message("/works",uid=123)).json()["queued"]
        assert c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:pub-view:1234",uid=123)).json()["queued"]
        assert c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:pub-set:1234:0:3",uid=123)).json()["queued"]
        assert not state["published"]
        assert c.post("/api/max/webhook",headers=headers,json=callback("apix:canonical:pub-set:1234:1:3",uid=123)).json()["queued"]
        assert not state["published"]
        assert [x[1] for x in calls if x[0]=="PUT"]==["/internal/v1/feed/1234/like","/internal/v1/feed/1234/publication"]
