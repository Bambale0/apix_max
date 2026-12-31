"""Protected canonical repeat shares the same durable one-active intent and receipt recovery."""
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,GenerationJob,WalletEntry,PaymentInvoice,CanonicalGenerationIntent as Intent,BotReply
from apix_max.canonical_client import Config
from apix_max.canonical_pilot_client import CanonicalPilotClient
from apix_max.canonical_pilot import CanonicalPilot
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import message,callback

ACTOR=123
KEY=b"offline-test-repeat-key-32-bytes-minimum"
ORIGIN="https://canonical.example.test"
ACCOUNT=str(uuid4());JOB=str(uuid4())
ROOT="/api/v1/canonical/feed/1234/repeat"
GEN="/api/v1/canonical/generations"

@pytest.fixture
def make(tmp_path,monkeypatch):
    def make(enabled=True):
        monkeypatch.setenv("APIX_MAX_CANONICAL_REPEAT_ENABLED","1" if enabled else "0")
        store=Store("sqlite:///"+str(tmp_path/"repeat.db"));store.initialize_local_schema()
        with store.transaction() as s:
            owner=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));uid=owner.id;owner.credits_minor=999
        calls=[];state={"available":True,"revision":3,"admit":"lost","accepted":False,"status":"processing","linked":True,"bad":False,"catalog":True,"expanded":False,"receipt_model":"nano-banana-2"}
        def handler(req):
            actor=req.headers["x-apix-actor"]
            wire="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"repeat-test",actor,req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
            assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,wire,hashlib.sha256).hexdigest())
            assert req.headers.get("x-max-init-data") is None
            body=json.loads(req.content) if req.content else None
            calls.append((req.method,req.url.path,body))
            if actor!=str(ACTOR):return httpx.Response(404,json={"detail":{"code":"not_found"}})
            if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":ACCOUNT,"credits":"125.123456","referral_balance_rub":"0"} if state["linked"] else {"linked":False})
            if req.url.path=="/internal/v1/catalog":
                from test_canonical_catalog import registry,expanded_registry
                return httpx.Response(200,json=(expanded_registry() if state["expanded"] else registry()) if state["catalog"] else registry([]))
            if req.url.path=="/internal/v1/feed":
                return httpx.Response(200,json={"items":[{"id":"1234","kind":"image","model":"nano-banana-2","created_at":"2026-12-30T00:00:00Z","media":[{"url":ORIGIN+"/internal/v1/feed/1234/media/0","type":"image"}],"likes":1,"shares":0,"repeat_count":0,"can_repeat":False}],"next_cursor":None})
            if req.url.path.endswith("/repeat/availability"):
                return httpx.Response(200,json={"can_repeat":state["available"],"source_revision":state["revision"] if state["available"] else None})
            if req.url.path.endswith("/repeat/quote"):
                assert body=={"expected_revision":state["revision"]}
                return httpx.Response(201,json={"quote_id":str(uuid4()),"model":"nano-banana-2","credits":"8.50","expires_at":(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),"source_id":9999 if state["bad"] else 1234,"source_revision":state["revision"]})
            receipt={"job_id":JOB,"work_id":None,"status":state["status"],"model":state["receipt_model"],"credits":"8.50","media_path":None,"recovery_required":False}
            if req.url.path.endswith("/repeat/admit"):
                assert set(body)=={"quote_id","request_key"}
                with store.transaction() as s:
                    row=s.scalar(select(Intent).where(Intent.request_key==body["request_key"]));assert row.state=="admitting" and row.quote_id==body["quote_id"] and row.source_id==1234
                if state["admit"]=="revoked":return httpx.Response(409,json={"detail":{"code":"feed_revision_conflict"}})
                state["accepted"]=True
                if state["admit"]=="lost":raise httpx.ReadTimeout("synthetic response lost")
                return httpx.Response(202,json=receipt)
            if "/by-request/" in req.url.path or req.url.path.endswith(JOB):
                return httpx.Response(200,json=receipt) if state["accepted"] else httpx.Response(404,json={"detail":{"code":"not_found"}})
            if req.url.path.endswith("/generations/quote"):return httpx.Response(201,json={"quote_id":str(uuid4()),"model":body["model"],"credits":"8.50","expires_at":(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()})
            raise AssertionError("Unexpected remote route: "+req.url.path)
        central=CanonicalPilotClient(Config(ORIGIN,"repeat-test",KEY),httpx.Client(transport=httpx.MockTransport(handler)))
        settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
        app=create_app(settings,store,canonical_client=central,canonical_pilot_owner=ACTOR)
        return TestClient(app),store,uid,central,state,calls
    return make

def test_repeat_flag_and_owner_guard(make):
    c,store,uid,central,state,calls=make(False)
    with c:
        assert c.get("/api/v1/canonical/me",headers=auth()).json()["repeat_pilot_enabled"] is False
        assert c.get(ROOT+"/availability",headers=auth()).status_code==404
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).status_code==404
        assert all("/repeat/" not in path for _,path,_ in calls)

def test_repeat_exact_quote_durable_claim_unknown_recovery_no_second_post(make):
    c,store,uid,central,state,calls=make()
    with c:
        assert c.get(ROOT+"/availability").status_code==401
        assert c.get(ROOT+"/availability",headers=auth(124)).status_code==403
        assert c.get(ROOT+"/availability",headers=auth()).json()=={"can_repeat":True,"source_revision":3}
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3,"prompt":"forbidden"}).status_code==422
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":True}).status_code==422
        v=c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).json()
        assert v["source_id"]=="1234" and v["source_revision"]==3 and v["status"]=="quoted"
        ident=v["id"]
        assert c.post(GEN+"/quote",headers=auth(),json={"prompt":"standalone"}).status_code==409
        with ThreadPoolExecutor(2) as pool:
            result=list(pool.map(lambda _:c.post(GEN+"/"+ident+"/admit",headers=auth()).json(),range(2)))
        assert all(x["status"] in ("unknown","processing","admitting") for x in result)
        assert [x[1] for x in calls if x[1].endswith("/admit")]==["/internal/v1/feed/1234/repeat/admit"]
        with store.transaction() as s:
            row=s.get(Intent,ident);assert row.source_id==1234 and row.source_revision==3
            assert s.get(User,uid).credits_minor==999
            for cls in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(cls.id)))==0
        # A fresh worker with repeat gate OFF recovers accepted original receipt.
        state["available"]=False
        p=CanonicalPilot(store,central,ACTOR,repeat_enabled=False)
        assert p.status(uid,ACTOR,ident)["job_id"]==JOB
        assert len([x for x in calls if x[1].endswith("/admit")])==1

def test_repeat_revocation_preflight_and_revision_race_never_repost(make):
    c,store,uid,central,state,calls=make()
    with c:
        q=c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).json()
        state["available"]=False
        assert c.post(GEN+"/"+q["id"]+"/admit",headers=auth()).json()["error_code"]=="feed_revision_conflict"
        assert not any(path.endswith("/admit") for _,path,_ in calls)
        state["available"]=True;state["revision"]=4
        q=c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":4}).json()
        state["admit"]="revoked"
        result=c.post(GEN+"/"+q["id"]+"/admit",headers=auth()).json()
        assert result["status"]=="rejected" and result["error_code"]=="feed_revision_conflict"
        assert c.post(GEN+"/"+q["id"]+"/admit",headers=auth()).json()["status"]=="rejected"
        assert len([x for x in calls if x[1].endswith("/admit")])==1
        state["bad"]=True
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":4}).status_code==503

def test_native_repeat_detail_quote_and_explicit_confirmation(make):
    c,store,uid,central,state,calls=make();h={"X-Max-Bot-Api-Secret":SECRET}
    with c:
        state["admit"]="ok"
        def send(event):
            assert c.post("/api/max/webhook",headers=h,json=event).json()["queued"]
            with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
        assert "repeat-view:1234" in repr(send(message("/feed",uid=ACTOR)))
        assert "repeat-quote:1234:3" in repr(send(callback("apix:canonical:repeat-view:1234",uid=ACTOR)))
        reply=send(callback("apix:canonical:repeat-quote:1234:3",uid=ACTOR))
        assert "Повтор работы #1234" in reply["text"] and not any(x[1].endswith("/admit") for x in calls)
        confirm=next(b["payload"] for row in reply["attachments"][0]["payload"]["buttons"] for b in row if b["text"]=="Подтвердить запуск")
        event=callback(confirm,uid=ACTOR)
        assert "Фото готовится" in send(event)["text"]
        assert not c.post("/api/max/webhook",headers=h,json=event).json()["queued"]
        assert len([x for x in calls if x[1].endswith("/admit")])==1

def test_additive_repeat_migration_keeps_previous_transport_intent(tmp_path):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect,text
    store=Store("sqlite:///"+str(tmp_path/"repeat-migration.db"));store.initialize_local_schema()
    with store.transaction() as s:
        owner=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"))
        stamp=datetime.now(timezone.utc)
        s.add(Intent(id=str(uuid4()),user_id=owner.id,account_id=ACCOUNT,quote_id=str(uuid4()),request_key=uuid4().hex,credits="1",expires_at=stamp,state="done",delivery="none",created_at=stamp,updated_at=stamp))
    module=importlib.import_module("migrations.versions.0037_max_canonical_repeat")
    with store.engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade();module.upgrade()
        assert conn.execute(text("select credits,source_id,source_revision from max_canonical_generation_intents")).one()==("1",None,None)
        assert {"source_id","source_revision"}.issubset({col["name"] for col in inspect(conn).get_columns("max_canonical_generation_intents")})

def test_repeat_respects_integrated_catalog_gate(make,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    c,store,uid,central,state,calls=make()
    with c:
        assert c.get(ROOT+"/availability",headers=auth()).json()["can_repeat"] is True
        q=c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).json()
        assert q["status"]=="quoted"
        state["catalog"]=False
        assert c.post(GEN+"/"+q["id"]+"/admit",headers=auth()).status_code==404
        assert not any(path.endswith("/admit") for _,path,_ in calls)
        assert c.post(GEN+"/"+q["id"]+"/cancel",headers=auth()).json()["status"]=="cancelled"
        assert c.get(ROOT+"/availability",headers=auth()).status_code==404
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).status_code==404

def test_expanded_model_and_repeat_share_one_active_slot_and_exact_receipt_model(make,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_PHOTO_EXPANSION_ENABLED","1")
    c,store,uid,central,state,calls=make()
    with c:
        state["expanded"]=True
        catalog=c.get("/api/v1/canonical/catalog",headers=auth()).json()
        nb3=next(x for x in catalog["items"] if x["model_key"]=="nano-banana-3")["variants"][0]
        nb2=next(x for x in catalog["items"] if x["model_key"]=="nano-banana-2")["variants"][0]
        body={"prompt":"synthetic NB3","model_key":"nano-banana-3","catalog_revision":catalog["revision"],"variant_id":nb3["variant_id"]}
        ordinary=c.post(GEN+"/quote",headers=auth(),json=body).json()
        assert ordinary["model"]=="nano-banana-3" and ordinary["source_id"] is None
        assert c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).status_code==409
        assert c.post(GEN+"/"+ordinary["id"]+"/cancel",headers=auth()).json()["status"]=="cancelled"
        repeat=c.post(ROOT+"/quote",headers=auth(),json={"expected_revision":3}).json()
        assert repeat["model"]=="nano-banana-2" and repeat["source_id"]=="1234"
        assert c.post(GEN+"/quote",headers=auth(),json=body).status_code==409
        with store.transaction() as s:
            row=s.get(Intent,repeat["id"]);assert row.model_key=="nano-banana-2" and row.variant_id==nb2["variant_id"] and row.source_id==1234 and row.source_revision==3
        state["admit"]="ok";state["receipt_model"]="nano-banana-3"
        assert c.post(GEN+"/"+repeat["id"]+"/admit",headers=auth()).json()["status"]=="unknown"
        assert c.get(GEN+"/"+repeat["id"],headers=auth()).json()["status"]=="unknown"
        state["receipt_model"]="nano-banana-2"
        recovered=c.get(GEN+"/"+repeat["id"],headers=auth()).json()
        assert recovered["status"]=="processing" and recovered["model"]=="nano-banana-2" and recovered["source_id"]=="1234"
        assert [x[1] for x in calls if x[1].endswith("/admit")]==["/internal/v1/feed/1234/repeat/admit"]
        with store.engine.begin() as conn:
            import importlib
            from alembic.migration import MigrationContext
            from alembic.operations import Operations
            module=importlib.import_module("migrations.versions.0037_max_canonical_repeat")
            with Operations.context(MigrationContext.configure(conn)):
                with pytest.raises(RuntimeError,match="repeat receipts must be preserved"):module.downgrade()
