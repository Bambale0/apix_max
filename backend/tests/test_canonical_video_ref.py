"""Native and signed Mini App one-image video preparation; no provider/network."""
import hashlib,hmac,json
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.canonical_client import Config
from apix_max.canonical_pilot_client import CanonicalPilotClient
from apix_max.db import Store,User,CanonicalPhotoReferenceTransfer as Transfer,CanonicalVideoReferencePreparation as Prep,CanonicalGenerationIntent as Intent,GenerationJob,WalletEntry,PaymentInvoice,BotReply
from apix_max.media import MediaStore,Output
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import callback,message
from test_canonical_catalog import seedance_registry
ACTOR=123;KEY=b"offline-synthetic-video-ref-key-32bytes";ORIGIN="https://canonical.example.test"
MEDIA=str(uuid4());ACCOUNT=str(uuid4());REMOTE=str(uuid4());JOB=str(uuid4());PHOTO=b"synthetic-original-photo"
SHA=hashlib.sha256(PHOTO).hexdigest();BASE="/api/v1/canonical/video-ref";GEN="/api/v1/canonical/generations";REMOTE_BASE="/internal/v1/generations/video-ref"
def stamp(hours=3):return (datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat()

@pytest.fixture
def make(tmp_path,monkeypatch):
    def make(enabled=True):
        for k in ("PHOTO_REFS_ENABLED","CATALOG_ENABLED","VIDEO_PILOT_ENABLED","SEEDANCE25_PILOT_ENABLED"):
            monkeypatch.setenv("APIX_MAX_CANONICAL_"+k,"1")
        monkeypatch.setenv("APIX_MAX_CANONICAL_VIDEO_REF_PILOT_ENABLED","1" if enabled else "0")
        monkeypatch.setenv("APIX_MAX_CANONICAL_VIDEO_REF_OWNER_MAX_ID",str(ACTOR))
        store=Store("sqlite:///"+str(tmp_path/"vref.db"));store.initialize_local_schema()
        with store.transaction() as s:
            owner=store.get_or_create(s,Identity(ACTOR,"Owner","",None,"ru"));owner.credits_minor=1000;uid=owner.id
            src=MediaStore(store).create_in(s,uid,"reference",Output(PHOTO,"original.png","image/png"))
            ident=str(uuid4());now=datetime.now(timezone.utc)
            s.add(Transfer(id=ident,user_id=uid,account_id=ACCOUNT,source_id=src.id,sha256=SHA,mime="image/png",size_bytes=len(PHOTO),request_key=uuid4().hex,
                media_id=MEDIA,media_mime="image/png",width=20,height=10,received_count=1,state="complete",selected=True,created_at=now,updated_at=now))
        state={"prep":"pending","expires":stamp(),"lose_prep":True,"lose_admit":True,"status":"processing","available":True};calls=[]
        def remote(req):
            actor=req.headers["x-apix-actor"];path=req.url.path
            signing="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"test",actor,req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
            assert hmac.compare_digest(req.headers["x-apix-signature"],hmac.new(KEY,signing,hashlib.sha256).hexdigest())
            calls.append((req.method,path,json.loads(req.content) if req.content else None))
            if actor!=str(ACTOR):return httpx.Response(404,json={"detail":{"code":"not_found"}})
            if path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":ACCOUNT,"credits":"3","referral_balance_rub":"0"})
            if path=="/internal/v1/catalog":return httpx.Response(200,json=seedance_registry())
            if path=="/internal/v1/media/"+MEDIA:return httpx.Response(200,json={"media_id":MEDIA,"kind":"image","mime":"image/png","size_bytes":len(PHOTO),"sha256":SHA,"width":20,"height":10})
            if path==REMOTE_BASE+"/preparations" and req.method=="POST":
                body=json.loads(req.content);assert set(body)=={"model","media_id","request_key"} and body["media_id"]==MEDIA
                with store.transaction() as s:
                    row=s.scalar(select(Prep).where(Prep.request_key==body["request_key"]));assert row.state=="unknown" and row.media_sha256==SHA
                state.update(model=body["model"],key=body["request_key"])
                if state["lose_prep"]:state["lose_prep"]=False;raise httpx.ReadTimeout("lost prep")
            if path.startswith(REMOTE_BASE+"/preparations"):
                if not state["available"]:return httpx.Response(503)
                if "/by-request/" in path:assert path.endswith(state["key"])
                if path.endswith("/cancel"):state["prep"]="cancelled"
                return httpx.Response(202 if path==REMOTE_BASE+"/preparations" else 200,json={"preparation_id":REMOTE,"model":state["model"],"media_id":MEDIA,"state":state["prep"],"expires_at":state["expires"],"media_sha256":"0"*64 if state.get("bad_sha") else SHA,"error_code":None,"recovery_required":state["prep"] in ("held","preparing")})
            if path==REMOTE_BASE+"/quote":
                body=json.loads(req.content);state["prompt"]=body["prompt"];state["quote"]=str(uuid4())
                assert body=={"model":state["model"],"media_id":MEDIA,"preparation_id":REMOTE,"prompt":body["prompt"],"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
                return httpx.Response(201,json={"quote_id":state["quote"],"model":state["model"],"credits":"0.938268","expires_at":stamp(.05),"preparation_id":REMOTE,"media_id":MEDIA})
            if path==REMOTE_BASE+"/admit":
                body=json.loads(req.content);assert body["quote_id"]==state["quote"]
                with store.transaction() as s:
                    row=s.scalar(select(Intent).where(Intent.request_key==body["request_key"]));assert row.video_ref_preparation_id and row.state=="admitting"
                state["jobkey"]=body["request_key"]
                if state["lose_admit"]:state["lose_admit"]=False;raise httpx.ReadTimeout("lost admit")
            if path==REMOTE_BASE+"/admit" or "/generations/by-request/" in path or path=="/internal/v1/generations/"+JOB:
                return httpx.Response(202 if path==REMOTE_BASE+"/admit" else 200,json={"job_id":JOB,"model":state["model"],"credits":"0.938268","actual_credits":None if state["status"]=="processing" else "0.938268","status":state["status"],"media_path":None if state["status"]=="processing" else "/internal/v1/generations/"+JOB+"/media","recovery_required":False})
            raise AssertionError(path)
        central=CanonicalPilotClient(Config(ORIGIN,"test",KEY),httpx.Client(transport=httpx.MockTransport(remote)))
        settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
        return TestClient(create_app(settings,store,canonical_client=central,canonical_pilot_owner=ACTOR)),store,uid,ident,state,calls
    return make

@pytest.mark.parametrize("model",["happywan","bytedance/seedance-2-5"])
def test_miniapp_unknown_preparation_and_paid_response_recovery(make,model):
    web,store,uid,transfer,state,calls=make()
    with web:
        assert web.get(BASE+"/active",headers=auth(124)).status_code==403
        assert web.post(BASE+"/preparations",headers=auth(),json={"model":model,"transfer_id":transfer,"url":"https://evil.example"}).status_code==422
        p=web.post(BASE+"/preparations",headers=auth(),json={"model":model,"transfer_id":transfer}).json();assert p["state"]=="unknown"
        ident=p["id"]
        assert web.post(BASE+"/preparations",headers=auth(),json={"model":model,"transfer_id":transfer}).json()["state"]=="pending"
        assert sum(m=="POST" and path==REMOTE_BASE+"/preparations" for m,path,_ in calls)==1
        assert web.post(BASE+"/preparations/"+ident+"/quote",headers=auth(),json={"prompt":"Move @Image 1"}).status_code==409
        state["prep"]="prepared"
        assert web.get(BASE+"/preparations/"+ident,headers=auth()).json()["ready"]
        for prompt in ("Move","Move @Image 2","Move @Image 1 @Audio 1","Move @Image 1 Image2"):
            assert web.post(BASE+"/preparations/"+ident+"/quote",headers=auth(),json={"prompt":prompt}).status_code==422
        prompt="Move @Image 1 "+"Я"*(19986 if model=="happywan" else 19993)
        answer=web.post(BASE+"/preparations/"+ident+"/quote",headers={**auth(),"Content-Type":"application/json"},content=json.dumps({"prompt":prompt},ensure_ascii=False).encode());assert answer.status_code==201,answer.text;q=answer.json()
        assert q["video_ref"] and q["status"]=="quoted" and state["prompt"]==prompt
        assert web.post(BASE+"/preparations/"+ident+"/cancel",headers=auth(),json={}).status_code==409
        r=web.post(GEN+"/"+q["id"]+"/admit",headers=auth()).json();assert r["status"]=="unknown"
        assert web.post(GEN+"/"+q["id"]+"/admit",headers=auth()).json()["status"]=="processing"
        assert sum(m=="POST" and p==REMOTE_BASE+"/admit" for m,p,_ in calls)==1
        state["status"]="done"
        done=web.get(GEN+"/"+q["id"],headers=auth()).json();assert done["status"]=="done" and done["actual_credits"]=="0.938268"
        assert web.get(BASE+"/active",headers=auth()).json() is None
        with store.transaction() as s:
            assert s.get(Prep,ident).state=="consumed" and s.get(User,uid).credits_minor==1000
            assert s.get(Transfer,transfer).selected
            for t in (GenerationJob,WalletEntry,PaymentInvoice):assert s.scalar(select(func.count(t.id)))==0

def test_native_exact_reference_prompt_and_stale_selection(make):
    web,store,uid,transfer,state,calls=make()
    def event(value):
        assert web.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":SECRET},json=value).json()["queued"]
        with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
    def button(v,text):return next(b["payload"] for row in v["attachments"][0]["payload"]["buttons"] for b in row if b.get("text")==text)
    with web:
        state["lose_prep"]=False
        p=event(callback("apix:canonical:video-ref-start:"+transfer+":happywan",uid=ACTOR))
        status=button(p,"Проверить подготовку")
        state["prep"]="prepared";p=event(callback(status,uid=ACTOR))
        start=button(p,"Ввести промпт @Image 1")
        p=event(callback(start,uid=ACTOR));assert "@Image 1" in p["text"]
        p=event(message("Move @Image 1",uid=ACTOR));p=event(callback(button(p,"Готово · стоимость"),uid=ACTOR))
        assert "Одно исходное фото @Image 1" in p["text"] and not any(path.endswith("/admit") for _,path,_ in calls)
        with store.transaction() as s:s.get(Transfer,transfer).selected=False
        result=event(callback(button(p,"Подтвердить запуск"),uid=ACTOR))
        assert "отклонён" in result["text"] and not any(path.endswith("/admit") for _,path,_ in calls)

def test_feature_off_and_unconfirmed_central_preparation(make):
    web,store,uid,transfer,state,calls=make(False)
    with web:
        assert web.get(BASE+"/active",headers=auth()).status_code==404
        assert not web.get("/api/v1/canonical/me",headers=auth()).json()["video_ref_enabled"]
        assert web.post(BASE+"/preparations",headers=auth(),json={"model":"happywan","transfer_id":transfer}).status_code==404

def test_cancel_preparation_keeps_original_and_never_resubmits_unknown(make):
    web,store,uid,transfer,state,calls=make()
    with web:
        p=web.post(BASE+"/preparations",headers=auth(),json={"model":"happywan","transfer_id":transfer}).json()
        ident=p["id"];assert p["state"]=="unknown"
        state["available"]=False
        assert web.get(BASE+"/preparations/"+ident,headers=auth()).json()["recovery_required"]
        assert web.post(BASE+"/preparations",headers=auth(),json={"model":"happywan","transfer_id":transfer}).json()["state"]=="unknown"
        assert sum(m=="POST" and path==REMOTE_BASE+"/preparations" for m,path,_ in calls)==1
        assert web.post(BASE+"/preparations/"+ident+"/cancel",headers=auth(),json={}).status_code==409
        state["available"]=True
        p=web.get(BASE+"/preparations/"+ident,headers=auth()).json();assert p["can_cancel"]
        p=web.post(BASE+"/preparations/"+ident+"/cancel",headers=auth(),json={}).json();assert p["state"]=="cancelled"
        assert web.get(BASE+"/active",headers=auth()).json() is None
        with store.transaction() as s:
            assert s.get(Transfer,transfer).selected and s.get(Prep,ident).state=="cancelled"
            assert s.scalar(select(func.count(Intent.id)))==0

def test_wrong_preparation_digest_never_exposes_ready(make):
    web,store,uid,transfer,state,calls=make()
    with web:
        state["lose_prep"]=False
        p=web.post(BASE+"/preparations",headers=auth(),json={"model":"happywan","transfer_id":transfer}).json()
        ident=p["id"];state["prep"]="prepared";state["bad_sha"]=True
        p=web.get(BASE+"/preparations/"+ident,headers=auth()).json()
        assert p["ready"] is False and p["recovery_required"] is True
        assert web.post(BASE+"/preparations/"+ident+"/quote",headers=auth(),json={"prompt":"Move @Image 1"}).status_code==409
        assert not any(path.endswith("/quote") for _,path,_ in calls)
