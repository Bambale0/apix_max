"""Opt-in real TG #477 PG/ASGI private NB2 edit + MAX owner transport; fake provider only."""
import asyncio
import hashlib
import io
import json
from datetime import datetime,timezone
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import select,func,update
from test_canonical_nb2_admission import pg
from test_internal_identity import SECRET
from api import internal_identity,internal_media,internal_photo_edit,internal_generation_read,public_files
from core.canonical_media_storage import PrivatePhotoStorage
from db.canonical_media import MediaRuntime
from db.canonical_photo_edit import EditStorage
from db.canonical_photo_edit_worker import EditRuntime,run_edit_once
from db.canonical_generation_worker import Outcome,run_once
from db.canonical_generation_models import CanonicalSubmissionOutbox
from db.models import User,Generation,CreditLedgerEntry
from db.session import get_session

from canonical_tg_photo_media import require_ephemeral_db,RealAsgiSyncTransport,ORIGIN
from apix_max.auth import Identity
from apix_max.canonical_pilot import CanonicalPilot
from apix_max.canonical_pilot_client import CanonicalPilotClient,PilotError
from apix_max.canonical_client import Config
from apix_max.canonical_photo_refs import CanonicalPhotoRefs
from apix_max.db import Store,User as MaxUser,GenerationJob,WalletEntry,PaymentInvoice,CanonicalGenerationIntent,MediaObject
from apix_max.media import MediaStore,Output

class LostEditAdmission(RealAsgiSyncTransport):
    def __init__(self,app,loop):
        super().__init__(app,loop);self.lose={"start":False,"chunk":False,"commit":False};self.lost=False
    def handle_request(self,request):
        answer=super().handle_request(request)
        if request.method=="POST" and request.url.path.endswith("/photo-edit/admit") and not self.lost:
            assert answer.status_code==202,answer.text
            self.lost=True;raise httpx.ReadTimeout("synthetic response lost after canonical commit")
        return answer

@pytest.mark.asyncio
async def test_real_max_private_nb2_edit_ordered_against_tg_fake_runtime(pg,monkeypatch,tmp_path):
    settings=internal_identity.settings
    for flag in ("APIX_INTERNAL_LINK_ENABLED","APIX_CANONICAL_MEDIA_ENABLED","APIX_CANONICAL_GENERATION_ENABLED","APIX_CANONICAL_GENERATION_WORKER_ENABLED","APIX_CANONICAL_PHOTO_EDIT_ENABLED","APIX_CANONICAL_PHOTO_EDIT_WORKER_ENABLED"):monkeypatch.setattr(settings,flag,True)
    for k in ("APIX_CANONICAL_MEDIA_MAX_SUBJECTS","APIX_CANONICAL_GENERATION_MAX_SUBJECTS","APIX_CANONICAL_PHOTO_EDIT_MAX_SUBJECTS"):monkeypatch.setattr(settings,k,[101,102])
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_MODEL_KEYS",["nano-banana-2"])
    monkeypatch.setattr(settings,"APIX_CANONICAL_GENERATION_MODEL_SUBJECTS",{"nano-banana-2":[101,102]})
    monkeypatch.setattr(settings,"APIX_INTERNAL_MAX_KEYS",{"sandbox":SecretStr(SECRET.decode())})
    monkeypatch.setattr(settings,"WEB_PUBLIC_URL",ORIGIN)
    monkeypatch.setattr(settings,"STATIC_UPLOAD_PUBLIC_BASE_URL",ORIGIN)
    private=tmp_path/"private";private.mkdir(mode=0o700)
    public=tmp_path/"public";public.mkdir()
    for module in (internal_identity,internal_media,internal_photo_edit,public_files):monkeypatch.setattr(module,"UPLOAD_ROOT",public)
    result=public/"result.png";Image.new("RGB",(5,5),"green").save(result);result_url=public_files.public_upload_url("result.png")
    def png(color):
        b=io.BytesIO();Image.new("RGB",(20,20),color).save(b,format="PNG");return b.getvalue()
    a,b=png("red"),png("blue")
    media=MediaRuntime(PrivatePhotoStorage(private,max_pixels=1000000,min_free_bytes=0),chunk_bytes=1024,max_object_bytes=16384,max_active_owner=10,max_active_global=20,max_reserved_bytes=100000,max_owner_bytes=50000,ttl_seconds=900,chunk_timeout_seconds=30)
    class Fake:
        submits=0;observes=0
        async def submit(self,claim,files):
            self.submits+=1;self.claim=claim
            assert [x[0] for x in files]==["image[]"]*3
            assert [x[1][1].read() for x in files]==[a,b,a]
            raise TimeoutError("synthetic provider unknown")
        async def observe(self,claim):
            assert claim==self.claim;self.observes+=1
            return Outcome("done",result_url)
    fake=Fake();runtime=EditRuntime(EditStorage(media,max_total_ref_bytes=12000),fake)
    app=FastAPI()
    for router in (internal_identity.router,internal_media.router,internal_photo_edit.router,internal_generation_read.router):app.include_router(router)
    async def get_test_session():
        async with pg() as s:yield s
    app.dependency_overrides[get_session]=get_test_session
    app.dependency_overrides[internal_media.get_media_runtime]=lambda:media
    app.dependency_overrides[internal_photo_edit.get_edit_runtime]=lambda:runtime
    transport=LostEditAdmission(app,asyncio.get_running_loop())
    client=CanonicalPilotClient(Config(ORIGIN,"sandbox",SECRET),httpx.Client(transport=transport))
    store=Store("sqlite:///"+str(tmp_path/"max.db"));store.initialize_local_schema()
    with store.transaction() as s:
        owner=store.get_or_create(s,Identity(101,"Owner","",None,"ru"));owner.credits_minor=999
        uid=owner.id;ms=MediaStore(store)
        sid=[ms.create_in(s,uid,"reference",Output(data,name,"image/png")).id for data,name in ((a,"a.png"),(b,"b.png"))]
    refs=CanonicalPhotoRefs(store,client,101);pilot=CanonicalPilot(store,client,101,refs=refs,edit_enabled=True)
    async def sync(fn,*args,**kwargs):return await asyncio.to_thread(fn,*args,**kwargs)
    complete=[]
    for source in sid:
        current=await sync(refs.select,uid,101,source)
        while current["state"] in ("pending","active"):current=await sync(refs.advance,uid,101,current["id"])
        assert current["state"]=="complete";complete.append(current)
    slots=[complete[0]["id"],complete[1]["id"],complete[0]["id"]]
    wire=[complete[0]["media"]["media_id"],complete[1]["media"]["media_id"],complete[0]["media"]["media_id"]]
    # New independent synthetic HMAC key for edit stage preserves actual 60/minute limit.
    edit_secret=b"synthetic-edit-fixture-service-key-32bytes"
    monkeypatch.setattr(settings,"APIX_INTERNAL_MAX_KEYS",{"sandbox":SecretStr(SECRET.decode()),"sandbox-edit":SecretStr(edit_secret.decode())})
    edit_client=CanonicalPilotClient(Config(ORIGIN,"sandbox-edit",edit_secret),httpx.Client(transport=transport))
    refs=CanonicalPhotoRefs(store,edit_client,101);pilot=CanonicalPilot(store,edit_client,101,refs=refs,edit_enabled=True)
    with pytest.raises(PilotError) as foreign_quote:await sync(edit_client.photo_edit_quote,102,"Foreign edit",wire)
    assert foreign_quote.value.status==404
    quoted=await sync(pilot.edit_quote,uid,101,"Exact private edit",slots)
    assert quoted["status"]=="quoted" and quoted["edit_ref_count"]==3 and fake.submits==0
    with pytest.raises(PilotError):await sync(pilot.quote,uid,101,"Other prompt")
    with store.transaction() as s:
        row=s.get(CanonicalGenerationIntent,quoted["id"]);qid,key=row.quote_id,row.request_key
        assert row.edit_media_ids==wire and row.edit_transfer_ids==slots
    with pytest.raises(PilotError):await sync(edit_client.photo_admit,101,qid,key)
    async with pg() as s:assert await s.scalar(select(func.count()).select_from(CreditLedgerEntry))==0
    unresolved=await sync(pilot.admit,uid,101,quoted["id"]);assert unresolved["status"]=="unknown"
    recovered=await sync(pilot.admit,uid,101,quoted["id"]);assert recovered["status"]=="processing"
    assert len([p for m,p,actor in transport.calls if m=="POST" and p.endswith("/photo-edit/admit")])==1
    await sync(refs.clear,uid,101) # cannot cancel an already accepted central generation
    async with pg() as s:
        assert await s.scalar(select(func.count()).select_from(CreditLedgerEntry))==1
        assert await s.scalar(select(User.credits).where(User.tg_id==1))==1
        gen=await s.scalar(select(Generation))
        assert [x["media_id"] for x in json.loads(gen.input_params)["canonical_private_refs"]]==wire
    assert await run_once(pg,None,enabled=True)=="idle"
    assert await run_edit_once(pg,runtime,enabled=True)=="unknown"
    assert await run_edit_once(pg,runtime,enabled=True)=="idle"
    async with pg.begin() as s:await s.execute(update(CanonicalSubmissionOutbox).values(next_reconcile_at=datetime.now(timezone.utc)))
    assert await run_edit_once(pg,runtime,enabled=True,reconcile=True)=="done"
    # Gate disabled after admitted: same durable status/media can still recover.
    closed=CanonicalPilot(store,edit_client,101)
    done=await sync(closed.status,uid,101,quoted["id"]);assert done["status"]=="done"
    data,mime=await sync(closed.media,uid,101,quoted["id"])
    assert data==result.read_bytes() and mime=="image/png" and fake.submits==fake.observes==1
    with pytest.raises(PilotError) as foreign_status:await sync(edit_client.photo_status,102,job_id=done["job_id"])
    assert foreign_status.value.status==404
    with pytest.raises(PilotError) as foreign_media:await sync(edit_client.photo_media,102,done["job_id"])
    assert foreign_media.value.status==404
    async with pg() as s:assert await s.scalar(select(func.count()).select_from(CreditLedgerEntry))==1
    with store.transaction() as s:
        assert s.get(MaxUser,uid).credits_minor==999
        assert s.get(MediaObject,sid[0]).data==a and s.get(MediaObject,sid[1]).data==b
        for cls in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(cls.id)))==0
    client.close();edit_client.close();store.engine.dispose()
