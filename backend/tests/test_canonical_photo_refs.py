"""Owner-only reference bridge, actual signed MAX launch and raw HMAC chunk transport."""
import hashlib
import hmac
import json
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,MediaObject,GenerationJob,WalletEntry,PaymentInvoice,CanonicalPhotoReferenceTransfer as Transfer
from apix_max.media import MediaStore,Output
from apix_max.canonical_client import Config
from apix_max.canonical_pilot_client import CanonicalPilotClient
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import callback

KEY=b"offline-synthetic-media-key-not-production"
ORIGIN="https://canonical.example.test"
ROOT="/api/v1/canonical/photo-refs"
ACTOR=123
BYTES=b"synthetic-original-photo-bytes"
def sha(value):return hashlib.sha256(value).hexdigest()

@pytest.fixture
def make(tmp_path,monkeypatch):
    def make(enabled=True):
        monkeypatch.setenv("APIX_MAX_CANONICAL_PHOTO_REFS_ENABLED","1" if enabled else "0")
        store=Store("sqlite:///"+str(tmp_path/"refs.db"));store.initialize_local_schema()
        with store.transaction() as s:
            owner=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));owner.credits_minor=999
            other=store.get_or_create(s,Identity(124,"Other","",None,"ru"))
            media=MediaStore(store);a=media.create_in(s,owner.id,"reference",Output(BYTES,"first.png","image/png"))
            b=media.create_in(s,owner.id,"reference",Output(b"another photo","second.png","image/png"))
            foreign=media.create_in(s,other.id,"reference",Output(BYTES,"other.png","image/png"))
            result=media.create_in(s,owner.id,"result",Output(BYTES,"result.png","image/png"))
            owner_id=owner.id;ids=[a.id,b.id,foreign.id,result.id]
        calls=[];nonces=set();uploads={};keys={};objects={};state={"account":str(uuid4()),"linked":True,"lose_start":False,"lose_chunk":False,"lose_commit":False,"bad_received":False,"bad_metadata":False,"bad_download":False}
        def receipt(u):
            if u["media_id"]:
                return {"upload_id":u["id"],"state":"complete","media":objects[u["media_id"]]["meta"]}
            return {"upload_id":u["id"],"state":"active","chunk_bytes":8,"size_bytes":u["spec"]["size_bytes"],"expires_at":u["expires"],
                    "received":[{"index":i,"sha256":"0"*64 if state["bad_received"] else sha(data)} for i,data in sorted(u["parts"].items())]}
        def remote(req):
            actor=req.headers["x-apix-actor"];nonce=req.headers["x-apix-nonce"];stamp=req.headers["x-apix-timestamp"]
            raw="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"media-test",actor,stamp,nonce,sha(req.content))).encode()
            assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,raw,hashlib.sha256).hexdigest())
            assert nonce not in nonces and req.headers.get("x-max-init-data") is None
            nonces.add(nonce);path=req.url.path;calls.append((req.method,path,req.content))
            if actor!=str(ACTOR):return httpx.Response(404,json={"detail":{"code":"not_found"}})
            if path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":state["account"],"credits":"125.0","referral_balance_rub":"0"} if state["linked"] else {"linked":False})
            account=state["account"]
            if path=="/internal/v1/media/uploads" and req.method=="POST":
                spec=json.loads(req.content);assert set(spec)=={"request_key","kind","mime","size_bytes","sha256"} and spec["kind"]=="image"
                key=(account,spec["request_key"]);ident=keys.get(key)
                if ident:
                    u=uploads[ident];assert u["spec"]==spec
                else:
                    ident=str(uuid4());keys[key]=ident
                    u={"id":ident,"account":account,"spec":spec,"parts":{},"media_id":None,"expires":(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()};uploads[ident]=u
                if state["lose_start"]:state["lose_start"]=False;raise httpx.ReadTimeout("synthetic start loss")
                return httpx.Response(201,json=receipt(u))
            prefix="/internal/v1/media/uploads/"
            if path.startswith(prefix):
                suffix=path[len(prefix):];ident,*rest=suffix.split("/");u=uploads.get(ident)
                if not u or u["account"]!=account:return httpx.Response(404,json={"detail":{"code":"not_found"}})
                if not rest:return httpx.Response(200,json=receipt(u))
                if rest[0]=="chunks":
                    index=int(rest[1]);part=req.content
                    assert req.method=="PUT" and req.headers["x-apix-body-sha256"]==sha(part) and req.headers["content-length"]==str(len(part))
                    assert req.headers.get("transfer-encoding") is None and req.headers.get("content-encoding") is None
                    assert len(part)==min(8,u["spec"]["size_bytes"]-index*8)
                    assert index not in u["parts"] or u["parts"][index]==part
                    u["parts"][index]=part
                    if state["lose_chunk"]:state["lose_chunk"]=False;raise httpx.ReadTimeout("synthetic chunk loss")
                    return httpx.Response(200,json={"index":index,"sha256":sha(part)})
                if rest[0]=="commit":
                    assert req.method=="POST" and json.loads(req.content)=={}
                    data=b"".join(u["parts"][i] for i in sorted(u["parts"]))
                    assert len(data)==u["spec"]["size_bytes"] and sha(data)==u["spec"]["sha256"]
                    if not u["media_id"]:
                        media_id=str(uuid4());u["media_id"]=media_id
                        objects[media_id]={"account":account,"data":data,"meta":{"media_id":media_id,"kind":"image","mime":"image/png","size_bytes":len(data),"sha256":sha(data),"width":20,"height":10}}
                    if state["lose_commit"]:state["lose_commit"]=False;raise httpx.ReadTimeout("synthetic commit loss")
                    return httpx.Response(200,json=receipt(u))
            if path.startswith("/internal/v1/media/"):
                ident,*rest=path.removeprefix("/internal/v1/media/").split("/");obj=objects.get(ident)
                if not obj or obj["account"]!=account:return httpx.Response(404,json={"detail":{"code":"not_found"}})
                if not rest:return httpx.Response(200,json={**obj["meta"],**({"sha256":"f"*64} if state["bad_metadata"] else {})})
                data=obj["data"] if not state["bad_download"] else b"x"*len(obj["data"])
                return httpx.Response(200,headers={"Content-Type":"image/png","Content-Length":str(len(data))},content=data)
            raise AssertionError("Unexpected remote path")
        central=CanonicalPilotClient(Config(ORIGIN,"media-test",KEY),httpx.Client(transport=httpx.MockTransport(remote)))
        settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
        app=create_app(settings,store,canonical_client=central,canonical_pilot_owner=ACTOR)
        return TestClient(app),store,owner_id,ids,state,calls,uploads,objects
    return make

def choose(c,source):
    response=c.post(ROOT+"/select",headers=auth(),json={"source_id":source})
    assert response.status_code==200,response.text
    return response.json()
def advance(c,ident):
    response=c.post(ROOT+"/"+ident+"/advance",headers=auth(),json={})
    assert response.status_code==200,response.text
    return response.json()

def test_flag_default_disabled_and_strict_owner_sources(make):
    c,store,uid,ids,state,calls,uploads,objects=make(False)
    with c:
        assert c.get("/api/v1/canonical/me",headers=auth()).json()["photo_refs_enabled"] is False
        assert c.get(ROOT+"/sources",headers=auth()).status_code==404
        assert c.post(ROOT+"/select",headers=auth(),json={"source_id":ids[0]}).status_code==404
        assert len(uploads)==0

def test_owner_only_resume_lost_start_chunk_commit_exact_download_clear(make):
    c,store,uid,ids,state,calls,uploads,objects=make()
    with c:
        assert c.get(ROOT+"/sources").status_code==401
        assert c.get(ROOT+"/sources",headers=auth(124)).status_code==404
        listing=c.get(ROOT+"/sources",headers=auth()).json()["items"]
        assert {x["id"] for x in listing}==set(ids[:2])
        for bad in ids[2:]:assert c.post(ROOT+"/select",headers=auth(),json={"source_id":bad}).status_code==404
        assert c.post(ROOT+"/select",headers=auth(),json={"source_id":ids[0],"url":"https://evil.example/"}).status_code==422
        value=choose(c,ids[0]);ident=value["id"];assert value["state"]=="pending"
        assert choose(c,ids[0])["id"]==ident
        assert c.post(ROOT+"/select",headers=auth(),json={"source_id":ids[1]}).status_code==409
        state["lose_start"]=True
        assert advance(c,ident)["state"]=="held"
        state["lose_chunk"]=True
        assert advance(c,ident)["state"]=="held"
        state["lose_commit"]=True
        assert advance(c,ident)["state"]=="held"
        assert len(uploads)==1 and len(objects)==1
        ready=advance(c,ident);assert ready["state"]=="complete" and ready["media"]["sha256"]==sha(BYTES)
        assert len([p for m,p,b in calls if m=="POST" and p.endswith("/uploads")])==2
        manifest_calls=[b for m,p,b in calls if m=="POST" and p.endswith("/uploads")]
        assert manifest_calls[0]==manifest_calls[1]
        chunk_paths=[p for m,p,b in calls if m=="PUT"]
        assert len(chunk_paths)==len(set(chunk_paths))==4
        assert len([p for m,p,b in calls if m=="POST" and p.endswith("/commit")])==1
        assert c.get(ROOT+"/"+ident+"/download",headers=auth(124)).status_code==404
        answer=c.get(ROOT+"/"+ident+"/download",headers=auth())
        assert answer.content==BYTES and answer.headers["Content-Type"]=="image/png" and answer.headers["cache-control"]=="no-store"
        state["bad_download"]=True
        assert c.get(ROOT+"/"+ident+"/download",headers=auth()).status_code==503
        state["bad_download"]=False
        assert c.post(ROOT+"/clear",headers=auth(),json={}).json()=={"selected":[]}
        assert c.get(ROOT+"/"+ident+"/download",headers=auth()).status_code==404
        assert c.get(ROOT,headers=auth()).json()=={"items":[]}
        assert choose(c,ids[0])["id"]==ident
        assert advance(c,ident)["state"]=="complete"
        assert c.get(ROOT+"/"+ident+"/download",headers=auth()).content==BYTES
        assert c.post("/api/v1/canonical/generations/quote",headers=auth(),json={"prompt":"test","media_ids":[ready["media"]["media_id"]]}).status_code==422
        with store.transaction() as s:
            assert s.get(MediaObject,ids[0]).data==BYTES and s.get(User,uid).credits_minor==999
            for cls in (PaymentInvoice,WalletEntry,GenerationJob):assert s.scalar(select(func.count(cls.id)))==0
            assert s.scalar(select(func.count(Transfer.id)))==1

def test_verified_received_conflict_clear_relink_and_alternate_source(make):
    c,store,uid,ids,state,calls,uploads,objects=make()
    with c:
        first=choose(c,ids[0]);ident=first["id"]
        state["lose_chunk"]=True
        assert advance(c,ident)["state"]=="held"
        before=len([x for x in calls if x[0]=="PUT"])
        state["bad_received"]=True
        assert advance(c,ident)["state"]=="rejected"
        assert len([x for x in calls if x[0]=="PUT"])==before
        state["bad_received"]=False
        assert c.post(ROOT+"/clear",headers=auth(),json={}).status_code==200
        other=choose(c,ids[1])
        assert other["id"]!=ident
        state["account"]=str(uuid4())
        assert c.get(ROOT,headers=auth()).json()=={"items":[]}
        assert c.post(ROOT+"/"+other["id"]+"/advance",headers=auth(),json={}).status_code==404
        relinked=choose(c,ids[0]);assert relinked["id"]!=ident
        done=advance(c,relinked["id"]);assert done["state"]=="complete"
        assert c.get(ROOT+"/"+ident+"/download",headers=auth()).status_code==404
        with store.transaction() as s:
            assert s.get(MediaObject,ids[0]).data==BYTES
            assert s.scalar(select(func.count(Transfer.id)))==3

def test_native_explicit_reference_select_no_legacy_import(make):
    c,store,uid,ids,state,calls,uploads,objects=make();h={"X-Max-Bot-Api-Secret":SECRET}
    with c:
        from apix_max.db import BotReply,BotMediaImport
        def send(action):
            event=callback("apix:canonical:"+action,uid=ACTOR)
            assert c.post("/api/max/webhook",headers=h,json=event).json()["queued"]
            with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
        menu=send("ref-list");assert "first.png" in menu["text"] and "ref-select:"+ids[0] in repr(menu)
        assert not uploads
        selected=send("ref-select:"+ids[0]);assert "Фото перенесено" in selected["text"]
        assert "Генерация с референсами пока закрыта" in selected["text"]
        assert "Выбор очищен" in send("ref-clear")["text"]
        with store.transaction() as s:
            assert s.get(MediaObject,ids[0]).data==BYTES
            assert s.scalar(select(func.count(BotMediaImport.id)))==0

def test_media_migration_preserves_existing_sources(tmp_path):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect,text
    store=Store("sqlite:///"+str(tmp_path/"media-migration.db"));store.initialize_local_schema()
    with store.transaction() as s:
        owner=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"))
        source=MediaStore(store).create_in(s,owner.id,"reference",Output(BYTES,"original.png","image/png"));sid=source.id
    module=importlib.import_module("migrations.versions.0040_max_canonical_photo_refs")
    with store.engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade();module.upgrade()
        assert conn.execute(text("select sha256 from max_media_objects where id=:id"),{"id":sid}).scalar_one()==sha(BYTES)
        assert "max_canonical_photo_reference_transfers" in inspect(conn).get_table_names()
