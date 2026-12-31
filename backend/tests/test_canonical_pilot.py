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
VIDEO=b"\x00\x00\x00\x18ftypisom"+b"synthetic-video"
@pytest.fixture
def env(tmp_path):
    store=Store("sqlite:///"+str(tmp_path/"pilot.db"));store.initialize_local_schema()
    with store.transaction() as s:
        user=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));uid=user.id
        user.credits_minor=1000
    calls=[];state={"linked":True,"admit":"lost","status":"processing","account":ACCOUNT,"recover":False,"catalog_available":True,"expanded":False,"video":False,"seedance":False,"extra_photos":False,"gpt":False,"image_bytes":IMAGE,"image_mime":"image/jpeg","actual":"0.645060","model":"nano-banana-2","receipt_model":None}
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
            from test_canonical_catalog import registry,expanded_registry,video_registry,seedance_registry,extra_photo_registry,gpt_registry
            return httpx.Response(200,json=(gpt_registry() if state["gpt"] else extra_photo_registry() if state["extra_photos"] else seedance_registry() if state["seedance"] else video_registry() if state["video"] else expanded_registry() if state["expanded"] else registry()) if state["catalog_available"] else registry([]))
        if req.url.path.endswith("/quote"):
            body=json.loads(req.content)
            if body.get("model") in ("happywan","bytedance/seedance-2-5"):assert body=={"model":body["model"],"prompt":body["prompt"],"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
            else:assert set(body)=={"model","prompt","quality","aspect_ratio","count"} and body["model"] in ("nano-banana-2","nano-banana-2.1","nano-banana-3","nano-banana-pro","muse-image-2","seedream/5-pro-text-to-image","gpt-image-2-text-to-image","gpt-image-2.5-sunburst") and body["quality"]==("basic" if body["model"]=="seedream/5-pro-text-to-image" else "2K" if body["model"] in ("gpt-image-2-text-to-image","gpt-image-2.5-sunburst") else "1K") and body["aspect_ratio"]=="1:1" and body["count"]==1
            state["model"]=body["model"];q=str(uuid4());return httpx.Response(201,json={"quote_id":q,"model":body["model"],"credits":"0.938268" if state["model"]=="happywan" else "16.000000" if state["model"]=="bytedance/seedance-2-5" else "8.50","expires_at":(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()})
        receipt={"job_id":JOB,"status":state["status"],"model":state["receipt_model"] or state["model"],"credits":"0.938268" if state["model"]=="happywan" else "16.000000" if state["model"]=="bytedance/seedance-2-5" else "8.50","media_path":"/internal/v1/generations/"+JOB+"/media" if state["status"]=="done" else None,"recovery_required":state["recover"]}
        if state["model"] in ("happywan","bytedance/seedance-2-5"):receipt["actual_credits"]=None if state["status"]=="processing" else state["actual"]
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
        if req.url.path.endswith("/media"):return httpx.Response(200,headers={"Content-Type":"video/mp4" if state["model"] in ("happywan","bytedance/seedance-2-5") else state["image_mime"]},content=VIDEO if state["model"] in ("happywan","bytedance/seedance-2-5") else state["image_bytes"])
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


@pytest.fixture
def video_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_VIDEO_PILOT_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

def test_video_exact_quote_receipt_and_private_stream(video_env):
    store,uid,web,central,state,calls=video_env;state["video"]=True;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert {x["model_key"] for x in data["items"]}=={"nano-banana-2","happywan"}
    v=next(x["variants"][0] for x in data["items"] if x["model_key"]=="happywan")
    body={"model_key":"happywan","prompt":"Я"*20000,"catalog_revision":data["revision"],"variant_id":v["variant_id"]}
    def quote(value):return web.post(base+"/quote",headers={**auth(),"Content-Type":"application/json"},content=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode())
    assert quote({**body,"prompt":"Я"*20001}).status_code==422
    q=quote(body).json()
    assert q["status"]=="quoted" and q["kind"]=="video" and q["credits"]=="0.938268" and q["actual_credits"] is None
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":"happywan","prompt":body["prompt"],"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}]
    path=base+"/"+q["id"];assert web.post(path+"/admit",headers=auth()).json()["status"]=="unknown"
    state["catalog_available"]=False
    assert web.get(path,headers=auth()).json()["status"]=="processing"
    state["status"]="done";state["actual"]="0.938269"
    assert web.get(path,headers=auth()).json()["status"]=="processing"
    state["actual"]="0.645060"
    done=web.get(path,headers=auth()).json();assert done["status"]=="done" and done["actual_credits"]=="0.645060"
    mp4=web.get(path+"/media",headers=auth());assert mp4.content==VIDEO and mp4.headers["content-type"]=="video/mp4" and "no-store" in mp4.headers["cache-control"]
    assert web.get(path+"/media",headers=auth(124)).status_code==403
    sends=[]
    class Transport:
        video_result_max_bytes=200*1024*1024
        def upload(self,kind,output):assert kind=="video" and output.path.read_bytes()==VIDEO;return {"type":"video","payload":{"token":"synthetic"}}
        def deliver(self,actor,text,attachment):sends.append(actor);return "sent","synthetic"
    pilot=CanonicalPilot(store,central,ACTOR)
    assert pilot.deliver_once(Transport())=="sent" and pilot.deliver_once(Transport())=="idle" and sends==[ACTOR]
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        row=s.get(Intent,q["id"]);assert row.actual_credits=="0.645060" and row.model_key=="happywan"
        assert s.get(User,uid).credits_minor==1000
        for table in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count()).select_from(table))==0

def test_video_native_exact_chunks_no_auto_admit_and_stale_done(video_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,_,state,calls=video_env;state["video"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    def button(reply,name):return next(b["payload"] for row in reply["attachments"][0]["payload"]["buttons"] for b in row if b["text"]==name)
    assert "HappyWan" in send(message("/video",uid=ACTOR))["text"]
    parts=["Я"*3999+str(n) for n in range(5)]
    first=message(parts[0],uid=ACTOR);reply=send(first);stale=button(reply,"Готово · стоимость")
    assert not web.post("/api/max/webhook",headers=headers,json=first).json()["queued"]
    for part in parts[1:]:reply=send(message(part,uid=ACTOR))
    assert "20000/20000" in reply["text"]
    assert "Черновик изменился" in send(callback(stale,uid=ACTOR))["text"]
    assert not any(path.endswith("/quote") for _,path,_ in calls)
    quote=send(callback(button(reply,"Готово · стоимость"),uid=ACTOR))
    assert "0.938268" in quote["text"] and "HappyWan" in quote["text"]
    assert [v["prompt"] for _,p,v in calls if p.endswith("/quote")]==["".join(parts)]
    assert not any(path.endswith("/admit") for _,path,_ in calls)
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None

def test_video_native_overflow_reset_and_start_scrubs(video_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,_,state,calls=video_env;state["video"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    send(message("/video",uid=ACTOR))
    for n in range(5):send(message("Я"*3999+str(n),uid=ACTOR))
    reply=send(message("overflow",uid=ACTOR));assert "Лимит промпта превышен" in reply["text"]
    buttons=[b for row in reply["attachments"][0]["payload"]["buttons"] for b in row]
    assert not any(b["text"]=="Готово · стоимость" for b in buttons)
    reset=next(b["payload"] for b in buttons if b["text"]=="Очистить промпт")
    assert "0/20000" in send(callback(reset,uid=ACTOR))["text"]
    send(message("private draft",uid=ACTOR));send(message("/start",uid=ACTOR))
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None
    assert not any(path.endswith("/quote") for _,path,_ in calls)


def test_video_out_of_order_bound_and_expiry(video_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,central,state,calls=video_env;state["video"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    send(message("/video",uid=ACTOR))
    first=message("first part",uid=ACTOR);send(first)
    late=message("out of order",uid=ACTOR);late["timestamp"]=first["timestamp"]-1
    reply=send(late);assert "Части пришли не по порядку" in reply["text"]
    assert not any(b["text"]=="Готово · стоимость" for row in reply["attachments"][0]["payload"]["buttons"] for b in row)
    with store.transaction() as s:
        row=s.get(CanonicalVideoDraft,uid);assert row.prompt=="first part" and row.overflow
        row.updated_at=datetime.now(timezone.utc)-timedelta(minutes=31)
    assert CanonicalPilot(store,central,ACTOR).poll_once()=="idle"
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None
    assert not any(path.endswith("/quote") for _,path,_ in calls)


@pytest.fixture
def seedance_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_VIDEO_PILOT_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_SEEDANCE25_PILOT_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

@pytest.mark.parametrize("prompt",["a"*40000,"Я"*20000],ids=["ascii40k","cyrillic20k"])
def test_seedance_full_prompt_and_exact_success_cost(seedance_env,prompt):
    store,uid,web,central,state,calls=seedance_env;state["seedance"]=True;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert {x["model_key"] for x in data["items"]}=={"nano-banana-2","happywan","bytedance/seedance-2-5"}
    v=next(x["variants"][0] for x in data["items"] if x["model_key"]=="bytedance/seedance-2-5")
    body={"model_key":"bytedance/seedance-2-5","prompt":prompt,"catalog_revision":data["revision"],"variant_id":v["variant_id"]}
    def quote(value):return web.post(base+"/quote",headers={**auth(),"Content-Type":"application/json"},content=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode())
    assert quote({**body,"prompt":prompt+"a"}).status_code in (413,422)
    q=quote(body).json();assert q["status"]=="quoted" and q["model"]=="bytedance/seedance-2-5" and q["credits"]=="16.000000"
    assert [v["prompt"] for _,p,v in calls if p.endswith("/quote")]==[prompt]
    path=base+"/"+q["id"];assert web.post(path+"/admit",headers=auth()).json()["status"]=="unknown"
    state["status"]="done";state["actual"]="15.999999"
    assert web.get(path,headers=auth()).json()["status"]=="unknown"
    state["actual"]="16.000000"
    done=web.get(path,headers=auth()).json();assert done["status"]=="done" and done["actual_credits"]=="16.000000"
    assert web.get(path+"/media",headers=auth()).content==VIDEO
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        assert s.get(User,uid).credits_minor==1000
        assert s.get(Intent,q["id"]).actual_credits=="16.000000"

def test_seedance_native_ten_chunks_exact_selected_model(seedance_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,_,state,calls=seedance_env;state["seedance"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    def button(reply,name):return next(b["payload"] for row in reply["attachments"][0]["payload"]["buttons"] for b in row if b["text"]==name)
    menu=send(message("/video",uid=ACTOR));assert "Выберите модель" in menu["text"]
    assert "Seedance 2.5" in send(callback(button(menu,"Seedance 2.5"),uid=ACTOR))["text"]
    parts=[str(n)+"x"*3999 for n in range(10)]
    for part in parts:reply=send(message(part,uid=ACTOR))
    assert "40000/40000" in reply["text"]
    q=send(callback(button(reply,"Готово · стоимость"),uid=ACTOR));assert "Seedance 2.5" in q["text"] and "16.000000" in q["text"]
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":"bytedance/seedance-2-5","prompt":"".join(parts),"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}]
    assert not any(path.endswith("/admit") for _,path,_ in calls)
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None


@pytest.fixture
def extra_photo_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_EXTRA_PHOTO_PILOT_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

@pytest.mark.parametrize("model,quality,count",[("muse-image-2","1K",4000),("seedream/5-pro-text-to-image","basic",5000)],ids=["muse4k","seedream5k"])
def test_extra_photos_exact_quote_and_receipt(extra_photo_env,model,quality,count):
    store,uid,web,central,state,calls=extra_photo_env;state["extra_photos"]=True;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert {x["model_key"] for x in data["items"]}=={"nano-banana-2","muse-image-2","seedream/5-pro-text-to-image"}
    v=next(x["variants"][0] for x in data["items"] if x["model_key"]==model)
    body={"model_key":model,"prompt":"😀"*count,"catalog_revision":data["revision"],"variant_id":v["variant_id"]}
    def quote(value):return web.post(base+"/quote",headers={**auth(),"Content-Type":"application/json"},content=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode())
    assert quote({**body,"model_key":"seedream-5.0-pro"}).status_code==422
    assert quote({**body,"prompt":body["prompt"]+"😀"}).status_code==422
    q=quote(body).json();assert q["status"]=="quoted" and q["model"]==model
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":model,"prompt":body["prompt"],"quality":quality,"aspect_ratio":"1:1","count":1}]
    path=base+"/"+q["id"];assert web.post(path+"/admit",headers=auth()).json()["status"]=="unknown"
    state["catalog_available"]=False;state["status"]="done"
    assert web.get(path,headers=auth()).json()["status"]=="done"
    assert web.get(path+"/media",headers=auth()).content==IMAGE
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        assert s.get(User,uid).credits_minor==1000
        assert s.get(Intent,q["id"]).model_key==model

def test_seedream_native_reuses_long_draft_and_preserves_5k(extra_photo_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,_,state,calls=extra_photo_env;state["extra_photos"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    def button(reply,name):return next(b["payload"] for row in reply["attachments"][0]["payload"]["buttons"] for b in row if b["text"]==name)
    menu=send(message("/photo",uid=ACTOR));assert "Выберите модель" in menu["text"]
    action=button(menu,"Seedream 5 Pro")
    assert "Seedream 5 Pro" in send(callback(action,uid=ACTOR))["text"]
    first="a"*4000;second="b"*1000
    reply=send(message(first,uid=ACTOR));old=button(reply,"Готово · стоимость")
    reply=send(message(second,uid=ACTOR));assert "5000/5000" in reply["text"]
    assert "Черновик изменился" in send(callback(old,uid=ACTOR))["text"]
    assert not any(path.endswith("/quote") for _,path,_ in calls)
    quote=send(callback(button(reply,"Готово · стоимость"),uid=ACTOR))
    assert "Seedream 5 Pro" in quote["text"] and "8.50" in quote["text"]
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":"seedream/5-pro-text-to-image","prompt":first+second,"quality":"basic","aspect_ratio":"1:1","count":1}]
    assert not any(path.endswith("/admit") for _,path,_ in calls)
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None

def test_muse_native_single_prompt_and_seedream_start_reset(extra_photo_env):
    from apix_max.db import CanonicalVideoDraft
    store,uid,web,_,state,calls=extra_photo_env;state["extra_photos"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    def button(reply,name):return next(b["payload"] for row in reply["attachments"][0]["payload"]["buttons"] for b in row if b["text"]==name)
    menu=send(message("/photo",uid=ACTOR));send(callback(button(menu,"Seedream 5 Pro"),uid=ACTOR))
    send(message("private long draft",uid=ACTOR));send(message("/start",uid=ACTOR))
    with store.transaction() as s:assert s.get(CanonicalVideoDraft,uid) is None
    menu=send(message("/photo",uid=ACTOR));assert "Пришлите" in send(callback(button(menu,"Muse Image 2"),uid=ACTOR))["text"]
    q=send(message("synthetic image",uid=ACTOR));assert "Muse Image 2" in q["text"]
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":"muse-image-2","prompt":"synthetic image","quality":"1K","aspect_ratio":"1:1","count":1}]
    assert not any(path.endswith("/admit") for _,path,_ in calls)


@pytest.fixture
def gpt_env(tmp_path,monkeypatch):
    monkeypatch.setenv("APIX_MAX_CANONICAL_CATALOG_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_GPT_PHOTO_PILOT_ENABLED","1")
    yield from env.__wrapped__(tmp_path)

@pytest.mark.parametrize("model",["gpt-image-2-text-to-image","gpt-image-2.5-sunburst"])
def test_gpt_2k_quote_and_held_private_media(gpt_env,model):
    store,uid,web,central,state,calls=gpt_env;state["gpt"]=True;base="/api/v1/canonical/generations"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    assert {x["model_key"] for x in data["items"]}=={"nano-banana-2","gpt-image-2-text-to-image","gpt-image-2.5-sunburst"}
    v=next(x["variants"][0] for x in data["items"] if x["model_key"]==model)
    body={"model_key":model,"prompt":"😀"*4000,"catalog_revision":data["revision"],"variant_id":v["variant_id"]}
    def quote(value):return web.post(base+"/quote",headers={**auth(),"Content-Type":"application/json"},content=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode())
    assert quote({**body,"prompt":body["prompt"]+"😀"}).status_code==422
    q=quote(body).json();assert q["status"]=="quoted" and q["model"]==model
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":model,"prompt":body["prompt"],"quality":"2K","aspect_ratio":"1:1","count":1}]
    path=base+"/"+q["id"];assert web.post(path+"/admit",headers=auth()).json()["status"]=="unknown"
    assert web.get(path+"/media",headers=auth()).status_code==404
    assert web.get(path,headers=auth()).json()["status"]=="processing"
    assert web.get(path+"/media",headers=auth()).status_code==404
    state["status"]="done"
    assert web.get(path,headers=auth()).json()["status"]=="done"
    assert web.get(path+"/media",headers=auth()).content==IMAGE
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1
    with store.transaction() as s:
        assert s.get(User,uid).credits_minor==1000
        assert s.get(Intent,q["id"]).model_key==model

@pytest.mark.parametrize("native_cap",[20*1024*1024,32*1024*1024],ids=["app-only","native-original"])
def test_gpt_large_original_stream_no_size_rerender(gpt_env,native_cap):
    from apix_max.media import StreamedOutput
    from apix_max.canonical_pilot_client import gpt_image_limit
    from PIL import Image
    from io import BytesIO
    store,uid,web,central,state,calls=gpt_env;state["gpt"]=True;base="/api/v1/canonical/generations"
    buf=BytesIO();Image.new("RGB",(2048,2048),"red").save(buf,format="PNG")
    header=buf.getvalue();original=header+b"x"*(32*1024*1024-len(header))
    assert len(original)==32*1024*1024
    state["image_bytes"]=original;state["image_mime"]="image/png"
    data=web.get("/api/v1/canonical/catalog",headers=auth()).json()
    model="gpt-image-2-text-to-image";v=next(x["variants"][0] for x in data["items"] if x["model_key"]==model)
    q=web.post(base+"/quote",headers=auth(),json={"model_key":model,"prompt":"test","catalog_revision":data["revision"],"variant_id":v["variant_id"]}).json()
    path=base+"/"+q["id"];web.post(path+"/admit",headers=auth());state["status"]="done";assert web.get(path,headers=auth()).json()["status"]=="done"
    assert gpt_image_limit()==32*1024*1024
    with pytest.raises(ValueError):gpt_image_limit({"APIX_MAX_CANONICAL_GPT_IMAGE_MAX_BYTES":"1"})
    with pytest.raises(ValueError):gpt_image_limit({"APIX_MAX_CANONICAL_GPT_IMAGE_MAX_BYTES":"999999999"})
    media=web.get(path+"/media",headers=auth());assert media.content==original and media.headers["content-type"]=="image/png"
    assert web.get(path+"/media",headers=auth(124)).status_code==403
    sends=[];paths=[]
    class Transport:
        image_result_max_bytes=native_cap
        def upload(self,kind,output):
            assert kind=="image" and isinstance(output,StreamedOutput) and output.path.read_bytes()==original
            assert output.sha256==hashlib.sha256(original).hexdigest();paths.append(output.path)
            return {"type":"image","payload":{"token":"synthetic"}}
        def deliver(self,actor,text,attachment):sends.append(actor);return "sent","synthetic"
    pilot=CanonicalPilot(store,central,ACTOR)
    expected="sent" if native_cap>20*1024*1024 else "app_only"
    assert pilot.deliver_once(Transport())==expected and pilot.deliver_once(Transport())=="idle"
    assert sends==([ACTOR] if expected=="sent" else []) and all(not p.exists() for p in paths)
    assert web.get(path,headers=auth()).json()["delivery"]==expected
    assert web.get(path+"/media",headers=auth()).content==original
    assert sum(path.endswith("/admit") for _,path,_ in calls)==1


def test_gpt_native_selected_exact_2k_model(gpt_env):
    store,uid,web,_,state,calls=gpt_env;state["gpt"]=True
    headers={"X-Max-Bot-Api-Secret":SECRET}
    def send(event):
        assert web.post("/api/max/webhook",headers=headers,json=event).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    menu=send(message("/photo",uid=ACTOR));buttons=[b for row in menu["attachments"][0]["payload"]["buttons"] for b in row]
    action=next(b["payload"] for b in buttons if b["text"]=="GPT Image 2.5 Sunburst")
    assert "2K · 1:1" in send(callback(action,uid=ACTOR))["text"]
    quote=send(message("synthetic GPT photo",uid=ACTOR));assert "GPT Image 2.5 Sunburst · 2K · 1:1" in quote["text"]
    assert [v for _,p,v in calls if p.endswith("/quote")]==[{"model":"gpt-image-2.5-sunburst","prompt":"synthetic GPT photo","quality":"2K","aspect_ratio":"1:1","count":1}]
    assert not any(path.endswith("/admit") for _,path,_ in calls)
