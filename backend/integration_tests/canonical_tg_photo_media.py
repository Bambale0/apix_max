"""Opt-in real TG #473 private media ASGI+PG+temporary storage and MAX original export."""
import asyncio
import hashlib
import importlib
import io
import os
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from PIL import Image,PngImagePlugin
from pydantic import SecretStr
from sqlalchemy import select,text,func
from test_canonical_nb2_admission import pg
from test_internal_identity import SECRET
from api import internal_identity,internal_media,public_files
from core.canonical_media_storage import PrivatePhotoStorage
from db.canonical_media import MediaRuntime
from db.canonical_media_models import CanonicalMediaObject,CanonicalMediaUpload
from db.models import User
from db.session import get_session

from apix_max.auth import Identity
from apix_max.canonical_client import Config,CanonicalClient
from apix_max.canonical_photo_refs import CanonicalPhotoRefs
from apix_max.canonical_photo_media_client import PhotoMediaError,manifest
from apix_max.db import Store,User as MaxUser,MediaObject,GenerationJob,WalletEntry,PaymentInvoice,CanonicalPhotoReferenceTransfer as Transfer
from apix_max.media import MediaStore,Output

ORIGIN="https://test.example"

@pytest.fixture(autouse=True)
def require_ephemeral_db():
    dsn=os.environ.get("TEST_RECONCILIATION_POSTGRES_DSN")
    if not dsn:pytest.skip("Requires isolated PostgreSQL")
    parsed=urlsplit(dsn)
    if parsed.hostname not in {"127.0.0.1","localhost","::1"} or parsed.path not in {"/fixture","/apix_session_migration_test"}:
        pytest.fail("Media tests require dedicated loopback DB")

class RealAsgiSyncTransport(httpx.BaseTransport):
    def __init__(self,app,loop):self.app=app;self.loop=loop;self.calls=[];self.lose={"start":True,"chunk":True,"commit":True}
    def handle_request(self,request):
        assert request.url.host=="test.example" and request.url.scheme=="https"
        self.calls.append((request.method,request.url.path,request.headers["x-apix-actor"]))
        if request.method=="PUT":
            assert request.headers.get("transfer-encoding") is None
            assert request.headers["content-length"]==str(len(request.content))
            assert request.headers["x-apix-body-sha256"]==hashlib.sha256(request.content).hexdigest()
        async def send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url=ORIGIN) as http:
                result=await http.request(request.method,request.url,headers=request.headers,content=request.read())
                return httpx.Response(result.status_code,headers=result.headers,content=result.content)
        answer=asyncio.run_coroutine_threadsafe(send(),self.loop).result(timeout=20)
        kind="start" if request.method=="POST" and request.url.path.endswith("/uploads") else "chunk" if request.method=="PUT" else "commit" if request.method=="POST" and request.url.path.endswith("/commit") else None
        if kind and self.lose[kind]:
            assert answer.status_code in (200,201),answer.text
            self.lose[kind]=False
            raise httpx.ReadTimeout("synthetic transport loss after real TG acceptance")
        return answer

@pytest.mark.asyncio
async def test_real_max_original_export_and_tg_resumable_media(pg,monkeypatch,tmp_path):
    async with pg.begin() as s:
        conn=await s.connection()
        for table in ("canonical_media_chunks","canonical_media_uploads","canonical_media_objects"):
            await conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
        migration=importlib.import_module("db.migrations.versions.071_canonical_private_media")
        def migrate(sync):
            with Operations.context(MigrationContext.configure(sync)):migration.upgrade()
        await conn.run_sync(migrate)
        owner=await s.scalar(select(User).where(User.tg_id==1));other=await s.scalar(select(User).where(User.tg_id==2))
        owner_id,other_id=owner.id,other.id
    settings=internal_identity.settings
    monkeypatch.setattr(settings,"APIX_INTERNAL_LINK_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_MEDIA_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_MEDIA_MAX_SUBJECTS",[101,102])
    monkeypatch.setattr(settings,"APIX_INTERNAL_MAX_KEYS",{"sandbox":SecretStr(SECRET.decode())})
    private=tmp_path/"private";private.mkdir(mode=0o700)
    public=tmp_path/"public";public.mkdir()
    monkeypatch.setattr(public_files,"UPLOAD_ROOT",public);monkeypatch.setattr(internal_media,"UPLOAD_ROOT",public)
    runtime=MediaRuntime(PrivatePhotoStorage(private,max_pixels=1000000,min_free_bytes=0),chunk_bytes=256,max_object_bytes=16384,max_active_owner=10,max_active_global=20,max_reserved_bytes=100000,max_owner_bytes=50000,ttl_seconds=900,chunk_timeout_seconds=30)
    app=FastAPI();app.include_router(internal_identity.router);app.include_router(internal_media.router)
    async def get_test_session():
        async with pg() as s:yield s
    app.dependency_overrides[get_session]=get_test_session
    app.dependency_overrides[internal_media.get_media_runtime]=lambda:runtime
    transport=RealAsgiSyncTransport(app,asyncio.get_running_loop())
    client=CanonicalClient(Config(ORIGIN,"sandbox",SECRET),httpx.Client(transport=transport))
    buf=io.BytesIO();pnginfo=PngImagePlugin.PngInfo();pnginfo.add_text("fixture","x"*512)
    Image.new("RGB",(20,20),"red").save(buf,format="PNG",pnginfo=pnginfo)
    original=buf.getvalue();digest=hashlib.sha256(original).hexdigest()
    store=Store("sqlite:///"+str(tmp_path/"max-local.db"));store.initialize_local_schema()
    with store.transaction() as s:
        own=store.get_or_create(s,Identity(101,"Owner","",None,"ru"));own.credits_minor=999
        other=store.get_or_create(s,Identity(102,"Other","",None,"ru"))
        uid,other_uid=own.id,other.id
        ms=MediaStore(store);first=ms.create_in(s,uid,"reference",Output(original,"first.png","image/png"))
        duplicate=ms.create_in(s,uid,"reference",Output(original,"second.png","image/png"))
        foreign=ms.create_in(s,other_uid,"reference",Output(original,"generic.bin","application/octet-stream"))
        a,b,c=first.id,duplicate.id,foreign.id
    one=CanonicalPhotoRefs(store,client,101);two=CanonicalPhotoRefs(store,client,102)
    async def sync(fn,*args):return await asyncio.to_thread(fn,*args)
    assert {x["id"] for x in await sync(one.sources,uid,101)}=={a,b}
    with pytest.raises(PhotoMediaError):await sync(one.select,uid,101,c)
    row=await sync(one.select,uid,101,a);ident=row["id"]
    with pytest.raises(PhotoMediaError) as active:await sync(one.select,uid,101,b)
    assert active.value.code=="active_transfer"
    for _ in range(3):
        value=await sync(one.advance,uid,101,ident)
        assert value["state"]=="held"
    value=await sync(one.advance,uid,101,ident)
    assert value["state"]=="complete" and value["media"]["sha256"]==digest and value["media"]["mime"]=="image/png"
    mid=value["media"]["media_id"]
    assert len([p for m,p,actor in transport.calls if m=="POST" and p.endswith("/uploads")])==2
    assert len([p for m,p,actor in transport.calls if m=="POST" and p.endswith("/commit")])==1
    chunks=[p for m,p,actor in transport.calls if m=="PUT"]
    assert len(chunks)==len(set(chunks))==(len(original)+255)//256
    file,mime,size=await sync(one.download,uid,101,ident)
    try:assert file.read()==original and mime=="image/png" and size==len(original)
    finally:file.close()
    await sync(one.clear,uid,101)
    with pytest.raises(PhotoMediaError):await sync(one.download,uid,101,ident)
    same=await sync(one.select,uid,101,b)
    while same["state"] in ("pending","active"):same=await sync(one.advance,uid,101,same["id"])
    assert same["state"]=="complete" and same["media"]["media_id"]==mid
    different=await sync(two.select,other_uid,102,c)
    while different["state"] in ("pending","active"):different=await sync(two.advance,other_uid,102,different["id"])
    assert different["state"]=="complete" and different["media"]["media_id"]!=mid and different["media"]["mime"]=="image/png"
    with pytest.raises(PhotoMediaError) as err:
        await sync(two.client.metadata,102,mid,manifest(uuid4().hex,"image/png",len(original),digest))
    assert err.value.status==404
    async with pg() as s:
        assert await s.scalar(select(func.count()).select_from(CanonicalMediaObject))==2
        assert {o.user_id for o in (await s.scalars(select(CanonicalMediaObject))).all()}=={owner_id,other_id}
        assert await s.scalar(select(func.count()).select_from(CanonicalMediaUpload))==3
    with store.transaction() as s:
        assert s.get(MediaObject,a).data==original and s.get(MaxUser,uid).credits_minor==999
        assert s.scalar(select(func.count(Transfer.id)))==3
        for cls in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(cls.id)))==0
    client.close();store.engine.dispose()
