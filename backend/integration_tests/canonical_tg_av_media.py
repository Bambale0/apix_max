"""Opt-in real TG #481 private AV PG/ASGI and MAX original upload/transfer; synthetic files only."""
import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select,func
from test_canonical_nb2_admission import pg
from test_canonical_av_probe import silent_wav,synthetic_mp4
from test_internal_identity import SECRET
from api import internal_identity,internal_media,public_files
from core.canonical_av_probe import BoundedAVProbe
from core.canonical_media_storage import PrivatePhotoStorage
from db.canonical_media import MediaRuntime
from db.canonical_media_models import CanonicalMediaObject
from db.session import get_session

from canonical_tg_photo_media import require_ephemeral_db,RealAsgiSyncTransport,ORIGIN
from apix_max.app import Settings
from apix_max.auth import Identity
from apix_max.canonical_app import create_read_app
from apix_max.canonical_client import CanonicalClient,Config
from apix_max.canonical_av_media_client import CanonicalAVMediaClient,av_manifest
from apix_max.canonical_photo_media_client import PhotoMediaError
from apix_max.db import Store,User,MediaObject,CanonicalAVIngress,CanonicalAVReferenceTransfer,GenerationJob,WalletEntry,PaymentInvoice,BotReply,BotMediaImport
from apix_max.max_media import MaxMediaTransport
from uuid import uuid4

@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["video","audio"])
async def test_real_max_av_ingress_resume_and_private_original(pg,monkeypatch,tmp_path,kind):
    data=synthetic_mp4(tmp_path) if kind=="video" else silent_wav()
    mime="video/mp4" if kind=="video" else "audio/wav";name="fixture.mp4" if kind=="video" else "fixture.wav"
    digest=hashlib.sha256(data).hexdigest();other="audio" if kind=="video" else "video"
    cfg=internal_identity.settings
    monkeypatch.setattr(cfg,"APIX_INTERNAL_LINK_ENABLED",True)
    monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_ENABLED",True)
    monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_"+kind.upper()+"_ENABLED",True)
    monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_"+other.upper()+"_ENABLED",False)
    monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_MAX_SUBJECTS",[101,102])
    monkeypatch.setattr(cfg,"APIX_INTERNAL_MAX_KEYS",{"sandbox":SecretStr(SECRET.decode())})
    private=tmp_path/"private";private.mkdir(mode=0o700);public=tmp_path/"public";public.mkdir()
    monkeypatch.setattr(public_files,"UPLOAD_ROOT",public);monkeypatch.setattr(internal_media,"UPLOAD_ROOT",public)
    runtime=MediaRuntime(PrivatePhotoStorage(private,max_pixels=1_000_000,min_free_bytes=0,av_probe=BoundedAVProbe(10000,1_000_000,5)),
                         chunk_bytes=8192,max_object_bytes=32768,max_active_owner=10,max_active_global=20,max_reserved_bytes=100000,max_owner_bytes=50000,ttl_seconds=900,chunk_timeout_seconds=30)
    app=FastAPI();app.include_router(internal_identity.router);app.include_router(internal_media.router)
    async def get_test_session():
        async with pg() as s:yield s
    app.dependency_overrides[get_session]=get_test_session
    app.dependency_overrides[internal_media.get_media_runtime]=lambda:runtime
    transport=RealAsgiSyncTransport(app,asyncio.get_running_loop())
    central=CanonicalClient(Config(ORIGIN,"sandbox",SECRET),httpx.Client(transport=transport))
    store=Store("sqlite:///"+str(tmp_path/"max.db"));store.initialize_local_schema()
    with store.transaction() as s:
        owner=store.get_or_create(s,Identity(101,"Owner","",None,"ru"));owner.credits_minor=999
        uid=owner.id
    token="fixture-max-bot-token";hook="fixture-max-webhook-secret"
    fields={"auth_date":str(int(time.time())),"user":json.dumps({"id":101,"first_name":"Owner"}),"query_id":"fixture-av-ingress"}
    check="\n".join(f"{k}={v}" for k,v in sorted(fields.items()))
    fields["hash"]=hmac.new(hmac.new(b"WebAppData",token.encode(),hashlib.sha256).digest(),check.encode(),hashlib.sha256).hexdigest()
    launch={"X-Max-Init-Data":urlencode(fields)}
    monkeypatch.setenv("APIX_MAX_CANONICAL_"+kind.upper()+"_REFS_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_"+other.upper()+"_REFS_ENABLED","0")
    cdn_calls=[]
    def cdn(req):
        assert req.url.host=="i.oneme.ru" and req.method=="GET" and "authorization" not in req.headers and "cookie" not in req.headers
        cdn_calls.append(req);return httpx.Response(200,headers={"content-type":mime,"content-length":str(len(data))},content=data)
    native_client=httpx.Client(transport=httpx.MockTransport(cdn),trust_env=False)
    native=MaxMediaTransport(native_client,token,download_hosts=("i.oneme.ru",),enabled=True,av_max_bytes=96*1024*1024)
    max_app=create_read_app(Settings(str(store.engine.url),token,"fixture_max_bot",hook),store,central,pilot_owner=101,av_ingress_transport=native)
    root="/api/v1/canonical/av-refs"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=max_app),base_url="https://max.example.test") as http:
        assert (await http.get("/api/v1/canonical/me",headers=launch)).json()["av_ref_kinds"]==[kind]
        assert (await http.post(root+"/"+other+"/upload",headers=launch,files={"file":(name,data,mime)})).status_code==404
        upload=await http.post(root+"/"+kind+"/upload",headers=launch,files={"file":(name,data,mime)})
        assert upload.status_code==201,upload.text;sid=upload.json()["source_id"]
        stamp=int(time.time()*1000)
        arm={"update_type":"message_callback","timestamp":stamp,"callback":{"callback_id":"fixture-arm","payload":"apix:canonical:av-upload:"+kind,"user":{"user_id":101,"is_bot":False}},"message":{"sender":{"user_id":333,"is_bot":True},"recipient":{"chat_id":101,"chat_type":"dialog","user_id":101},"body":{"mid":"bot-fixture"}}}
        assert (await http.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":hook},json=arm)).json()["queued"]
        attachment={"update_type":"message_created","timestamp":stamp,"message":{"sender":{"user_id":101,"is_bot":False},"recipient":{"chat_id":101,"chat_type":"dialog"},"body":{"mid":"fixture-attachment","text":"","attachments":[{"type":kind,"payload":{"url":"https://i.oneme.ru/fixture"}}]}}}
        assert (await http.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":hook},json=attachment)).json()["queued"]
        assert not (await http.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":hook},json=attachment)).json()["queued"]
        with store.transaction() as s:assert "av-select:"+sid in repr(s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload)
        assert len(cdn_calls)==1
        chosen=await http.post(root+"/select",headers=launch,json={"source_id":sid});assert chosen.status_code==200,chosen.text
        x=chosen.json()
        for _ in range(3):
            y=await http.post(root+"/"+x["id"]+"/advance",headers=launch,json={});assert y.status_code==200,y.text
            assert y.json()["state"]=="held"
        done=await http.post(root+"/"+x["id"]+"/advance",headers=launch,json={})
        assert done.status_code==200,done.text;value=done.json();assert value["state"]=="complete",value
        meta=value["media"];expected_dims=(64,48) if kind=="video" else (None,None)
        assert (meta["kind"],meta["mime"],meta["sha256"],meta["size_bytes"],meta["duration_ms"],meta["metadata_version"],meta["width"],meta["height"])==(kind,mime,digest,len(data),1000,2,*expected_dims)
        original=await http.get(root+"/"+x["id"]+"/download",headers=launch);assert original.status_code==200 and original.content==data and original.headers["content-type"]==mime
        foreign=CanonicalAVMediaClient(central)
        with pytest.raises(PhotoMediaError) as err:await asyncio.to_thread(foreign.metadata,102,meta["media_id"],av_manifest(uuid4().hex,kind,mime,len(data),digest))
        assert err.value.status==404
        monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_"+kind.upper()+"_ENABLED",False)
        denied=await http.get(root+"/"+x["id"]+"/download",headers=launch);assert denied.status_code==404
        monkeypatch.setattr(cfg,"APIX_CANONICAL_MEDIA_"+kind.upper()+"_ENABLED",True)
        assert (await http.post(root+"/clear",headers=launch,json={})).status_code==200
        assert (await http.get(root+"/"+x["id"]+"/download",headers=launch)).status_code==404
    assert len([p for m,p,actor in transport.calls if m=="POST" and p.endswith("/uploads")])==2
    assert len([p for m,p,actor in transport.calls if m=="POST" and p.endswith("/commit")])==1
    chunks=[p for m,p,actor in transport.calls if m=="PUT"]
    assert len(chunks)==len(set(chunks))==(len(data)+8191)//8192
    async with pg() as s:assert await s.scalar(select(func.count()).select_from(CanonicalMediaObject))==1
    with store.transaction() as s:
        assert s.get(MediaObject,sid).data==data and s.get(User,uid).credits_minor==999
        assert s.scalar(select(func.count(CanonicalAVIngress.source_id)))==1
        assert s.scalar(select(func.count(CanonicalAVReferenceTransfer.id)))==1
        assert s.scalar(select(func.count(BotMediaImport.id)))==0
        for cls in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(cls.id)))==0
    native_client.close();central.close();store.engine.dispose()
