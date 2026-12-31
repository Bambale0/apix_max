import json
import hmac
import hashlib
import threading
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
KEY=b"offline-test-pilot-key-32-bytes-minimum"
ORIGIN="https://canonical.example.test"
ACCOUNT=str(uuid4())
JOB=str(uuid4())
IMAGE=b"\xff\xd8\xffsynthetic-original"
@pytest.fixture
def env(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"pilot.db"));store.initialize_local_schema()
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));uid=user.id
        user.credits_minor=1000
    calls=[];state={"linked":True,"admit":"lost","status":"processing","account":ACCOUNT,"recover":False,"catalog_available":True,"expanded":False,"model":"nano-banana-2","receipt_model":None}
    admitted=threading.Event()
    def handler(req):
        actor=req.headers["x-apix-actor"]
        raw="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"pilot-test",actor,req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
        assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,raw,hashlib.sha256).hexdigest())
        assert req.headers.get("x-max-init-data") is None
        calls.append((req.method,req.url.path,json.loads(req.content) if req.content else None))
        if actor!=str(ACTOR):return httpx.Response(404,json={"detail":{"code":"not_found"}})
        if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":state["account"],"credits":"125.123456","referral_balance_rub":"5.01"} if state["linked"] else {"linked":False})
        if req.url.path=="/internal/v1/catalog":
            from test_canonical_catalog import registry,expanded_registry
            return httpx.Response(200,json=(expanded_registry() if state["expanded"] else registry()) if state["catalog_available"] else registry([]))
        if req.url.path.endswith("/quote"):
            body=json.loads(req.content);assert set(body)=={"model","prompt","quality","aspect_ratio","count"} and body["model"] in ("nano-banana-2","nano-banana-2.1","nano-banana-3","nano-banana-pro") and body["quality"]=="1K" and body["aspect_ratio"]=="1:1" and body["count"]==1
            state["model"]=body["model"];q=str(uuid4());return httpx.Response(201,json={"quote_id":q,"model":body["model"],"credits":"8.50","expires_at":(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()})
        receipt={"job_id":JOB,"status":state["status"],"model":state["receipt_model"] or state["model"],"credits":"8.50","media_path":"/internal/v1/generations/"+JOB+"/media" if state["status"]=="done" else None,"recovery_required":state["recover"]}
        if req.url.path.endswith("/admit"):
            body=json.loads(req.content);assert set(body)=={"quote_id","request_key"}
            if state["admit"]=="insufficient":return httpx.Response(402,json={"detail":{"code":"insufficient_funds"}})
            if state["admit"]=="conflict":return httpx.Response(409,json={"detail":{"code":"quote_or_request_conflict"}})
            # Verify local commit precedes remote POST (no transaction held).
            with store.transaction() as s:
                row=s.scalar(select(Intent).where(Intent.request_key==body["request_key"]));assert row.state=="admitting" and row.quote_id==body["quote_id"]
            admitted.set()
            if state["admit"]=="lost":raise httpx.ReadTimeout("synthetic response lost")
            return httpx.Response(202,json=receipt)
        if "/by-request/" in req.url.path or req.url.path.endswith(JOB):
            if not admitted.is_set():return httpx.Response(404,json={"detail":{"code":"not_found"}})
            return httpx.Response(200,json=receipt)
        if req.url.path.endswith("/media"):return httpx.Response(200,headers={"Content-Type":"image/jpeg"},content=IMAGE)
        raise AssertionError("Unexpected remote route")
    central=CanonicalPilotClient(Config(ORIGIN,"pilot-test",KEY),httpx.Client(transport=httpx.MockTransport(handler)))
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,canonical_client=central,canonical_pilot_owner=ACTOR)) as web:
        yield store,uid,web,central,state,calls
    store.engine.dispose()

def test_owner_pilot_unknown_receipt_no_duplicate_and_delivery(env):
    store,uid,web,central,state,calls=env
    base="/api/v1/canonical/generations"
    assert web.get("/api/v1/canonical/me",headers=auth()).json()["photo_pilot_enabled"]
    assert web.post(base+"/quote",headers=auth(124),json={"prompt":"other"}).status_code==403
    assert web.post(base+"/quote",headers=auth(),json={"prompt":"test","refs":["private"]}).status_code==422
    q=web.post(base+"/quote",headers=auth(),json={"prompt":"synthetic cat"}).json()
    ident=q["id"];assert q["status"]=="quoted"
    route=base+"/"+ident+"/admit"
    # Both entry surfaces may race the same explicit confirmation.
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:web.post(route,headers=auth()).json(),range(2)))
    assert all(v["status"] in ("unknown","processing","admitting") for v in results)
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    assert web.post(base+"/quote",headers=auth(),json={"prompt":"second"}).status_code==409
    recovered=web.get(base+"/"+ident,headers=auth()).json();assert recovered["status"]=="processing" and recovered["job_id"]==JOB
    assert any("/by-request/" in path for _,path,_ in calls)
    state["status"]="done"
    result=web.get(base+"/"+ident,headers=auth()).json();assert result["status"]=="done" and result["media_available"]
    assert web.get(base+"/"+ident+"/media",headers=auth()).content==IMAGE
    assert web.get(base+"/"+ident+"/media",headers=auth(124)).status_code==403
    pilot=CanonicalPilot(store,central,ACTOR)
    sent=[]
    class Transport:
        def upload(self,kind,output):assert kind=="image" and output.data==IMAGE;return {"type":"image","payload":{"token":"synthetic"}}
        def deliver(self,actor,text,attachment):sent.append(actor);return "unknown",None
    assert pilot.deliver_once(Transport())=="unknown"
    assert pilot.deliver_once(Transport())=="idle" and sent==[ACTOR]
    assert web.get(base+"/"+ident,headers=auth()).json()["delivery"]=="unknown"
    state["account"]=str(uuid4())
    assert web.get(base+"/"+ident,headers=auth()).status_code==404
    with store.transaction() as s:
        assert s.get(User,uid).credits_minor==1000
        for model in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(model.id)))==0
        row=s.get(Intent,ident);assert row.delivery=="unknown" and row.job_id==JOB

def test_native_photo_entry_explicit_confirm_only(env):
    store,uid,web,_,state,calls=env;state["admit"]="insufficient"
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    assert "Пришлите" in send(message("/photo",uid=ACTOR))["text"]
    draft=send(message("synthetic photo prompt",uid=ACTOR))
    assert "8.50" in draft["text"] and not any(path.endswith("/admit") for _,path,_ in calls)
    action=next(b["payload"] for row in draft["attachments"][0]["payload"]["buttons"] for b in row if b["text"]=="Подтвердить запуск")
    event=callback(action,uid=ACTOR)
    assert "отклонён" in send(event)["text"]
    assert not web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        intent=s.scalar(select(Intent));assert intent.state=="rejected" and intent.error_code=="insufficient_funds"
        assert s.get(User,uid).credits_minor==1000
        assert s.scalar(select(func.count(GenerationJob.id)))==0

def test_conflict_held_no_retry(env):
    _,_,web,_,state,calls=env;state["admit"]="conflict"
    base="/api/v1/canonical/generations"
    v=web.post(base+"/quote",headers=auth(),json={"prompt":"test"}).json()
    path=base+"/"+v["id"]+"/admit"
    assert web.post(path,headers=auth()).json()["status"]=="unknown"
    assert web.post(path,headers=auth()).json()["status"]=="unknown"
    assert sum(endpoint.endswith("/admit") for _,endpoint,_ in calls)==1
    assert web.post(base+"/quote",headers=auth(),json={"prompt":"new"}).status_code==409


def test_additive_migration_keeps_legacy_data(tmp_path):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect,text
    store=Store("sqlite:///"+str(tmp_path/"pilot-migration.db"));store.initialize_local_schema()
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));user.credits_minor=1000
    module=importlib.import_module("migrations.versions.0035_max_canonical_generation")
    with store.engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade()
            module.upgrade()
        assert conn.execute(text("select credits_minor from max_users")).scalar_one()==1000
        assert {"max_canonical_generation_intents","max_canonical_photo_drafts"}.issubset(inspect(conn).get_table_names())
        with Operations.context(MigrationContext.configure(conn)):module.downgrade()
        assert conn.execute(text("select credits_minor from max_users")).scalar_one()==1000
    store.engine.dispose()

@pytest.fixture
def catalog_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

def test_catalog_gate_authoritative_new_quote_and_existing_status(catalog_env):
    _,_,web,_,state,calls=catalog_env;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert len(data["items"])==1 and "provider_model" not in repr(data)
    assert web.get("/api/v1/canonical/catalog",headers=auth(124)).status_code==403
    variant=data["items"][0]["variants"][0]
    assert web.post(base+"/quote",headers=auth(),json={"prompt":"test"}).status_code==422
    body={"prompt":"🍌"*4000,"catalog_revision":data["revision"],"variant_id":variant["variant_id"]}
    assert web.post(base+"/quote",headers=auth(),json={**body,"catalog_revision":"a"*64}).status_code==409
    assert web.post(base+"/quote",headers=auth(),json={**body,"prompt":"🍌"*4001}).status_code==422
    q=web.post(base+"/quote",headers=auth(),json=body).json()
    assert q["status"]=="quoted"
    posted=next(data for method,path,data in calls if path.endswith("/quote"))
    assert posted["prompt"]=="🍌"*4000 and "catalog_revision" not in posted
    state["catalog_available"]=False
    assert web.get("/api/v1/canonical/catalog",headers=auth()).json()["items"]==[]
    path=base+"/"+q["id"]+"/admit"
    assert web.post(path,headers=auth()).status_code==404
    assert not any(path.endswith("/admit") for _,path,_ in calls)
    state["catalog_available"]=True
    assert web.post(path,headers=auth()).json()["status"]=="unknown"
    state["catalog_available"]=False
    assert web.get(base+"/"+q["id"],headers=auth()).json()["status"]=="processing"
    state["status"]="done"
    assert web.get(base+"/"+q["id"],headers=auth()).json()["status"]=="done"
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1


@pytest.fixture
def expanded_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_PHOTO_EXPANSION_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

@pytest.mark.parametrize("model",["nano-banana-2.1","nano-banana-3","nano-banana-pro"])
def test_expanded_quote_model_fenced_and_recovered(expanded_env,model):
    store,uid,web,central,state,calls=expanded_env;state["expanded"]=True;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert len(data["items"])==4
    variant=next(row["variants"][0] for row in data["items"] if row["model_key"]==model)
    body={"prompt":"🍌"*4000,"model_key":model,"catalog_revision":data["revision"],"variant_id":variant["variant_id"]}
    assert web.post(base+"/quote",headers=auth(),json={**body,"model_key":"unknown"}).status_code==422
    q=web.post(base+"/quote",headers=auth(),json=body).json()
    assert q["status"]=="quoted" and q["model"]==model
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":model,"prompt":body["prompt"],"quality":"1K","aspect_ratio":"1:1","count":1}]
    path=base+"/"+q["id"]+"/admit";assert web.post(path,headers=auth()).json()["status"]=="unknown"
    state["catalog_available"]=False;state["receipt_model"]="nano-banana-2"
    assert web.get(base+"/"+q["id"],headers=auth()).json()["status"]=="unknown"
    state["receipt_model"]=None;state["status"]="done"
    assert web.get(base+"/"+q["id"],headers=auth()).json()["status"]=="done"
    assert web.get(base+"/"+q["id"]+"/media",headers=auth()).content==IMAGE
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        row=s.get(Intent,q["id"]);assert row.model_key==model and row.variant_id==variant["variant_id"] and row.contract_revision
        assert s.get(User,uid).credits_minor==1000
        for table in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count()).select_from(table))==0

def test_expanded_native_explicit_model_selection_reset(expanded_env):
    store,uid,web,_,state,calls=expanded_env;state["expanded"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    menu=send(message("/photo",uid=ACTOR));buttons=[b for row in menu["attachments"][0]["payload"]["buttons"] for b in row]
    action=next(b["payload"] for b in buttons if b["text"]=="Nano Banana 3")
    assert "Пришлите" in send(callback(action,uid=ACTOR))["text"]
    send(message("/start",uid=ACTOR));send(message("not a photo prompt",uid=ACTOR))
    assert not any(path.endswith("/quote") for _,path,_ in calls)
    send(message("/photo",uid=ACTOR));send(callback(action,uid=ACTOR))
    quote=send(message("synthetic native NB3",uid=ACTOR))
    assert "Nano Banana 3" in quote["text"] and "8.50" in quote["text"]
    assert sum(path.endswith("/quote") for _,path,_ in calls)==1
    assert not any(path.endswith("/admit") for _,path,_ in calls)

def test_expansion_migration_keeps_legacy_and_refuses_receipt_downgrade(tmp_path):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect,text
    store=Store("sqlite:///"+str(tmp_path/"expansion.db"));store.initialize_local_schema()
    module=importlib.import_module("migrations.versions.0038_max_canonical_photo_models")
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));user.credits_minor=1000
    with store.engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade();module.upgrade()
        assert conn.execute(text("select credits_minor from max_users")).scalar_one()==1000
        cols={x["name"] for x in inspect(conn).get_columns("max_canonical_generation_intents")}
        assert {"model_key","variant_id","contract_revision"}<=cols
    store.engine.dispose()
