"""Opt-in real TG #468 ASGI+PG and MAX repeat intent transport smoke."""
import asyncio
import hashlib
import importlib
import json
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func,select,text,update
from test_canonical_nb2_admission import pg
from test_internal_identity import SECRET

from api import internal_feed_repeat,internal_generation_read,internal_identity,internal_works,internal_catalog,public_files
from api.neironych_image_adapter import encode_task_id
from api.neironych_nano2 import SNAPSHOT_KEY,build_payload
from db.canonical_generation import settle_feed_payout_in
from db.canonical_generation_models import CanonicalAdmission,CanonicalSubmissionOutbox
from db.canonical_generation_worker import Outcome,run_once
from db.models import FeedRemixPayout,Generation,GenerationStatus,GenerationType,ImageSession,ModelCost,ProviderRoutingSetting,User
from db.session import get_session

from apix_max.auth import Identity
from apix_max.canonical_client import Config
from apix_max.canonical_pilot_client import CanonicalPilotClient,PilotError
from apix_max.canonical_pilot import CanonicalPilot
from apix_max.canonical_feed import FeedInteractions
from apix_max.canonical_catalog import CanonicalCatalogClient
from apix_max.db import Store,User as MaxUser,GenerationJob,WalletEntry,PaymentInvoice,CanonicalGenerationIntent

ORIGIN="https://test.example"

@pytest.fixture(autouse=True)
def require_ephemeral_db():
    import os
    dsn=os.environ.get("TEST_RECONCILIATION_POSTGRES_DSN")
    if not dsn:pytest.skip("Requires isolated PostgreSQL")
    parsed=urlsplit(dsn)
    if parsed.hostname not in {"127.0.0.1","localhost","::1"} or parsed.path not in {"/fixture","/apix_session_migration_test"}:
        pytest.fail("Repeat tests require dedicated loopback DB")

class RealAsgiSyncTransport(httpx.BaseTransport):
    def __init__(self,app,loop):self.app=app;self.loop=loop;self.calls=[];self.lose_next=False
    def handle_request(self,request):
        assert request.url.host=="test.example" and request.url.scheme=="https"
        self.calls.append((request.method,request.url.path))
        async def send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url=ORIGIN) as http:
                result=await http.request(request.method,request.url,headers=request.headers,content=request.read())
                return httpx.Response(result.status_code,headers=result.headers,content=result.content)
        answer=asyncio.run_coroutine_threadsafe(send(),self.loop).result(timeout=20)
        if self.lose_next and request.method=="POST" and request.url.path.endswith("/repeat/admit"):
            assert answer.status_code==202
            self.lose_next=False
            raise httpx.ReadTimeout("synthetic transport loss after actual TG acceptance")
        return answer

@pytest.mark.asyncio
async def test_real_max_repeat_lost_receipt_revocation_and_fixed_reward(pg,monkeypatch,tmp_path):
    settings=internal_identity.settings
    monkeypatch.setattr(settings,"APIX_INTERNAL_LINK_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_REPEAT_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_WORKER_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_MAX_SUBJECTS",[101,102,999])
    models=["nano-banana-2","nano-banana-2.1","nano-banana-3","nano-banana-pro"]
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_MODEL_KEYS",models)
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_MODEL_SUBJECTS",{model:[101,102] for model in models})
    monkeypatch.setattr(settings,"APIX_CANONICAL_CATALOG_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_CATALOG_MAX_SUBJECTS",[101,102,999])
    monkeypatch.setattr(settings,"APIX_CANONICAL_WORKS_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_WORKS_MAX_SUBJECTS",[101,102,999])
    monkeypatch.setattr(settings,"APIX_INTERNAL_MAX_KEYS",{"sandbox":SecretStr(SECRET.decode())})
    monkeypatch.setattr(settings,"WEB_PUBLIC_URL",ORIGIN)
    monkeypatch.setattr(settings,"STATIC_UPLOAD_PUBLIC_BASE_URL",ORIGIN)
    monkeypatch.setattr(settings,"FEED_REMIX_REWARD_RUB",5.0)
    monkeypatch.setattr(public_files,"UPLOAD_ROOT",tmp_path)
    monkeypatch.setattr(internal_identity,"UPLOAD_ROOT",tmp_path)
    Image.new("RGB",(4,4),"red").save(tmp_path/"source.png")
    Image.new("RGB",(4,4),"blue").save(tmp_path/"result.png")
    source_url=public_files.public_upload_url("source.png");result_url=public_files.public_upload_url("result.png")
    prompt="PRIVATE synthetic source prompt NEVER expose"
    payload=build_payload(prompt=prompt,image_urls=[],aspect_ratio="1:1",quality="1K")
    body_json=json.dumps(payload,sort_keys=True,separators=(",",":"));request_id=str(uuid4())
    saved={"version":1,"request_id":request_id,"model_key":"nano-banana-2","endpoint":"generations","body_json":body_json,"body_sha256":hashlib.sha256(body_json.encode()).hexdigest()}
    async with pg.begin() as s:
        conn=await s.connection()
        await conn.execute(text("DROP TABLE IF EXISTS canonical_feed_revisions"))
        migration=importlib.import_module("db.migrations.versions.067_canonical_feed")
        def migrate(sync):
            with Operations.context(MigrationContext.configure(sync)):migration.upgrade()
        await conn.run_sync(migrate)
        for model in models[1:]:
            s.add(ModelCost(model_key=model,display_name=model,gen_type=GenerationType.image,credits=1.5,is_active=True))
            s.add(ProviderRoutingSetting(model_key=model,primary_provider="neironych"))
        owner=await s.scalar(select(User).where(User.tg_id==1));reader=await s.scalar(select(User).where(User.tg_id==2))
        source=Generation(user_id=owner.id,model="nano-banana-2",gen_type=GenerationType.image,prompt=prompt,status=GenerationStatus.done,result_url=source_url,is_public_feed=True,task_id=encode_task_id(request_id),input_params=json.dumps({SNAPSHOT_KEY:saved,"reference_images":[]}))
        s.add(source);await s.flush()
        source_id=str(source.id);owner_id,reader_id=owner.id,reader.id
    tg=FastAPI()
    for module in (internal_identity,internal_feed_repeat,internal_generation_read,internal_works,internal_catalog):tg.include_router(module.router)
    async def get_test_session():
        async with pg() as s:yield s
    tg.dependency_overrides[get_session]=get_test_session
    transport=RealAsgiSyncTransport(tg,asyncio.get_running_loop())
    client=CanonicalPilotClient(Config(ORIGIN,"sandbox",SECRET),httpx.Client(transport=transport))
    store=Store("sqlite:///"+str(tmp_path/"max-local.db"));store.initialize_local_schema()
    with store.transaction() as s:
        local=store.get_or_create(s,Identity(102,"Reader","",None,"ru"));uid=local.id;local.credits_minor=999
    catalog=CanonicalCatalogClient(client,102,allow=True,expand=True)
    pilot=CanonicalPilot(store,client,102,catalog=catalog,repeat_enabled=True)
    async def sync(fn,*args):return await asyncio.to_thread(fn,*args)
    snapshot=await sync(catalog.read,102)
    assert {v.local.canonical_model for v in snapshot.variants}==set(models)
    nb3=next(v for v in snapshot.variants if v.local.canonical_model=="nano-banana-3")
    ordinary=await asyncio.to_thread(lambda:pilot.quote(uid,102,"Synthetic ordinary NB3",snapshot.revision,nb3.id,model_key="nano-banana-3"))
    assert ordinary["model"]=="nano-banana-3" and ordinary["source_id"] is None
    with pytest.raises(PilotError) as conflict:
        await sync(pilot.repeat_quote,uid,102,source_id,0)
    assert conflict.value.code=="active_intent"
    assert (await sync(pilot.cancel,uid,102,ordinary["id"]))["status"]=="cancelled"
    assert await sync(pilot.repeat_availability,uid,102,source_id)=={"can_repeat":True,"source_revision":0}
    stale=await sync(pilot.repeat_quote,uid,102,source_id,0)
    assert stale["source_id"]==source_id and stale["credits"]=="2.000" and "PRIVATE" not in repr(stale)
    async with pg.begin() as s:
        await s.execute(update(Generation).where(Generation.id==int(source_id)).values(is_public_feed=False))
    result=await sync(pilot.admit,uid,102,stale["id"])
    assert result["status"]=="rejected" and result["error_code"]=="feed_revision_conflict"
    assert not any(path.endswith("/repeat/admit") for _,path in transport.calls)
    async with pg.begin() as s:
        assert await s.scalar(select(User.credits).where(User.id==reader_id))==3.0
        assert await s.scalar(select(func.count()).select_from(CanonicalAdmission))==0
        await s.execute(update(Generation).where(Generation.id==int(source_id)).values(is_public_feed=True))
    assert await sync(pilot.repeat_availability,uid,102,source_id)=={"can_repeat":True,"source_revision":2}
    fresh=await sync(pilot.repeat_quote,uid,102,source_id,2)
    transport.lose_next=True
    unknown=await sync(pilot.admit,uid,102,fresh["id"])
    assert unknown["status"]=="unknown"
    # New process and disabled repeat admission still recover only existing receipt.
    recovered_pilot=CanonicalPilot(store,client,102,catalog=catalog,repeat_enabled=False)
    recovered=await sync(recovered_pilot.status,uid,102,fresh["id"])
    assert recovered["status"]=="processing" and recovered["job_id"]
    assert await sync(recovered_pilot.admit,uid,102,fresh["id"])==recovered
    assert len([p for m,p in transport.calls if m=="POST" and p.endswith("/repeat/admit")])==1
    assert not any(p=="/internal/v1/generations/admit" for _,p in transport.calls)
    async with pg.begin() as s:
        receipt=await s.get(CanonicalAdmission,recovered["job_id"])
        child=await s.get(Generation,receipt.generation_id);child_id=child.id
        assert child.source_feed_gen_id==int(source_id) and json.loads(child.input_params)["hidden_prompt"] is True
        image=await s.get(ImageSession,child.image_session_id);assert image.base_prompt is None
        await s.execute(update(Generation).where(Generation.id==int(source_id)).values(is_public_feed=False))
    class Fake:
        posts=0
        def prepare(self,payload,request_id):
            assert payload["prompt"]==prompt and "images" not in payload
            return {"request_id":request_id}
        async def submit(self,claim):
            self.posts+=1
            return Outcome("done",result_url)
        async def observe(self,claim):raise AssertionError("Unexpected reconciliation")
    fake=Fake()
    monkeypatch.setattr(settings,"FEED_REMIX_REWARD_RUB",9.0)
    assert await run_once(pg,fake,enabled=True)=="done"
    assert await run_once(pg,fake,enabled=True)=="idle"
    assert fake.posts==1
    ready=await sync(recovered_pilot.status,uid,102,fresh["id"])
    assert ready["status"]=="done"
    data,mime=await sync(recovered_pilot.media,uid,102,fresh["id"])
    assert data==(tmp_path/"result.png").read_bytes() and mime=="image/png"
    works=await sync(FeedInteractions(client,False,True).works,102)
    derived=next(x for x in works["items"] if x["work_id"]==str(child_id))
    assert not derived["can_publish"] and not derived["is_public"]
    assert await sync(pilot.repeat_availability,uid,102,source_id)=={"can_repeat":False,"source_revision":None}
    async with pg.begin() as s:
        assert await s.scalar(select(User.credits).where(User.id==reader_id))==1.0
        assert await s.scalar(select(User.referral_balance).where(User.id==owner_id))==5.0
        payout=await s.scalar(select(FeedRemixPayout));assert payout.source_generation_id==int(source_id) and payout.amount_rub==5.0
        assert await settle_feed_payout_in(s,generation_id=child_id)==0
        assert (await s.get(CanonicalSubmissionOutbox,recovered["job_id"])).state=="done"
    with store.transaction() as s:
        assert s.get(MaxUser,uid).credits_minor==999
        assert s.get(CanonicalGenerationIntent,fresh["id"]).job_id==recovered["job_id"]
        for cls in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(cls.id)))==0
    client.close();store.engine.dispose()
