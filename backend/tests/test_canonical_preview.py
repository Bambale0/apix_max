import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from apix_max.app import Settings,create_app
from apix_max.canonical_client import Config,CanonicalClient
from apix_max.canonical_preview import preview_configuration
from apix_max.db import Store,BotReply,WalletEntry,GenerationJob,PaymentInvoice
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message

ORIGIN="https://canonical.example.test"
KEY=b"offline-synthetic-preview-key-123456"


def test_preview_is_owner_only_coexists_with_legacy_native_and_wallet(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"preview.db"));store.initialize_local_schema()
    calls=[]
    def upstream(req):
        calls.append((req.method,req.url.path,req.headers["x-apix-actor"]))
        if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":False})
        if req.url.path=="/internal/v1/feed":return httpx.Response(200,json={"items":[],"next_cursor":None})
        raise AssertionError("Unexpected upstream route")
    c=CanonicalClient(Config(ORIGIN,"preview",KEY),httpx.Client(transport=httpx.MockTransport(upstream)))
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,publication_enabled=True,bot_flows_enabled=True,
                               canonical_preview_client=c,canonical_preview_owner=123)) as web:
        assert not web.get("/api/v1/auth/config").json().get("canonical_read")
        own=web.get("/api/v1/me",headers=auth()).json()
        other=web.get("/api/v1/me",headers=auth(124)).json()
        assert own["canonical_feed_preview"] is True and not other.get("canonical_feed_preview")
        Wallet(store).credit(own["id"],"synthetic-preview-balance",1000)
        assert web.get("/api/v1/canonical/feed").status_code==401
        assert web.get("/api/v1/canonical/feed",headers=auth(124)).status_code==403
        assert calls==[]
        assert web.get("/api/v1/canonical/feed",headers=auth()).json()=={"items":[],"next_cursor":None}
        m=web.get("/api/v1/canonical/me",headers=auth()).json()
        assert m["legacy_max_credits_minor"]==1000 and not m["linked"]
        assert web.get("/api/v1/me",headers=auth()).json()["credits"]==10
        assert web.get("/api/v1/feed",headers=auth()).status_code==200
        assert web.get("/api/v1/payment-options",headers=auth()).status_code==200
        for path,method in [("/api/v1/canonical/payments/plans","GET"),("/api/v1/canonical/generations/quote","POST"),("/api/v1/canonical/feed/1/like","PUT"),("/api/v1/canonical/catalog","GET"),("/api/v1/canonical/works","GET")]:
            assert web.request(method,path,headers=auth(),json={} if method!="GET" else None).status_code==404
        for actor in (123,124):
            r=web.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":SECRET},json=message("/feed",uid=actor))
            assert r.status_code==200 and r.json()["queued"]
        with store.transaction() as s:
            for actor in (123,124):
                reply=s.scalar(select(BotReply).where(BotReply.max_user_id==actor))
                assert reply is not None
                buttons=[b for row in reply.payload["attachments"][0]["payload"]["buttons"] for b in row]
                assert any(b.get("payload")=="section_commonfeed" and b["type"]=="open_app" for b in buttons)==(actor==123)
                assert not reply.payload.get("_canonical_reply")
            assert not s.scalars(select(GenerationJob)).all()
            assert not s.scalars(select(PaymentInvoice)).all()
            assert len(s.scalars(select(WalletEntry)).all())==1
        assert {actor for method,path,actor in calls}=={"123"}


def test_preview_live_requires_explicit_dedicated_owner_and_no_canonical_flags(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"preview.db"))
    for env in (
        {"APIX_MAX_CANONICAL_PREVIEW_ENABLED":"1","APIX_MAX_CANONICAL_PREVIEW_OWNER_MAX_ID":"123"},
        {"APIX_MAX_CANONICAL_PREVIEW_ENABLED":"1","APIX_MAX_CANONICAL_READ_ENABLED":"1"},
        {"APIX_MAX_CANONICAL_PREVIEW_ENABLED":"1","APIX_MAX_CANONICAL_NB2_PILOT_ENABLED":"1"},
    ):
        with pytest.raises(ValueError):preview_configuration(store,None,None,None,env)



def test_general_shared_feed_for_two_users_keeps_independent_routes_and_dedupes_native(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"shared.db"));store.initialize_local_schema()
    calls=[]
    def upstream(req):
        calls.append((req.method,req.url.path,req.headers["x-apix-actor"]))
        if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":False})
        if req.url.path=="/internal/v1/feed":
            return httpx.Response(200,json={"items":[{"id":"501","kind":"image","model":"nano-banana-pro","created_at":"2026-12-30T00:00:00Z","media":[{"url":ORIGIN+"/internal/v1/feed/501/media/0","type":"image"}],"likes":1,"shares":0,"repeat_count":0,"can_repeat":False}],"next_cursor":None})
        raise AssertionError("Unexpected upstream route")
    c=CanonicalClient(Config(ORIGIN,"preview",KEY),httpx.Client(transport=httpx.MockTransport(upstream)))
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,publication_enabled=True,bot_flows_enabled=True,
                               canonical_preview_client=c,canonical_preview_all=True)) as web:
        assert not web.get("/api/v1/auth/config").json().get("canonical_read")
        for actor in (123,124):
            m=web.get("/api/v1/me",headers=auth(actor)).json()
            assert m["canonical_feed_shared"] is True and not m.get("canonical_feed_preview")
            r=web.get("/api/v1/canonical/feed",headers=auth(actor))
            assert r.status_code==200 and r.json()["items"][0]["id"]=="501"
            ev=message("/feed",uid=actor)
            hdr={"X-Max-Bot-Api-Secret":SECRET}
            assert web.post("/api/max/webhook",headers=hdr,json=ev).json()["queued"]
            assert not web.post("/api/max/webhook",headers=hdr,json=ev).json()["queued"]
        assert calls==[("GET","/internal/v1/feed","123"),("GET","/internal/v1/feed","123"),
                       ("GET","/internal/v1/feed","124"),("GET","/internal/v1/feed","124")]
        assert web.get("/api/v1/payment-options",headers=auth()).status_code==200
        assert web.post("/api/v1/canonical/generations/quote",headers=auth(),json={}).status_code==404
        assert web.get("/api/v1/canonical/payments/plans",headers=auth()).status_code==404
        with store.transaction() as s:
            rows=s.scalars(select(BotReply)).all()
            assert len(rows)==2 and all(r.status=="pending" and "#501" in r.payload["text"] and not r.payload.get("_canonical_reply") for r in rows)
            assert all(any(b.get("payload")=="section_feed" for row in r.payload["attachments"][0]["payload"]["buttons"] for b in row) for r in rows)
            assert not s.scalars(select(WalletEntry)).all()
            assert not s.scalars(select(PaymentInvoice)).all()
            assert not s.scalars(select(GenerationJob)).all()
