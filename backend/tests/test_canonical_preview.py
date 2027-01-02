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


def test_shared_feed_native_card_and_next_edit_in_chat(tmp_path,monkeypatch):
    from apix_max.worker import drain_once
    from test_bot_flow import callback
    from io import BytesIO
    from PIL import Image
    image=BytesIO()
    Image.new("RGB",(8,8),(20,30,40)).save(image,format="PNG")
    png=image.getvalue()
    store=Store("sqlite:///"+str(tmp_path/"carousel.db"));store.initialize_local_schema()
    reads=[];uploads=[];sends=[]
    def upstream(req):
        actor=req.headers["x-apix-actor"]
        reads.append((req.method,req.url.path,actor))
        if req.url.path=="/internal/v1/feed":
            cursor=req.url.params.get("cursor")
            ident="502" if cursor else "501"
            return httpx.Response(200,json={"items":[{"id":ident,"kind":"image","model":"nano-banana-pro","created_at":"2026-12-30T00:00:00Z","media":[{"url":ORIGIN+"/internal/v1/feed/"+ident+"/media/0","type":"image"}],"likes":1,"shares":2,"repeat_count":3,"can_repeat":False}],"next_cursor":None if cursor else "next501"})
        if req.url.path in ("/internal/v1/feed/501/media/0","/internal/v1/feed/502/media/0"):
            return httpx.Response(200,headers={"Content-Type":"image/png"},content=png)
        raise AssertionError("Unexpected upstream route")
    c=CanonicalClient(Config(ORIGIN,"preview",KEY),httpx.Client(transport=httpx.MockTransport(upstream)))
    class Uploader:
        enabled=True
        upload_hosts={"image":("iu.oneme.ru",),"video":("omub.okcdn.ru",)}
        video_result_max_bytes=100*1024*1024
        def upload(self,kind,output):
            assert kind=="image" and output.data==png
            uploads.append(kind)
            return {"type":"image","payload":{"token":"synthetic-image-token"}}
    def max_api(req):
        import json
        body=json.loads(req.content)
        sends.append((req.url.path,body))
        if req.url.path=="/answers":return httpx.Response(200,json={"success":True})
        return httpx.Response(200,json={"message":{"body":{"mid":"synthetic-mid"},"recipient":{"user_id":123,"chat_type":"dialog"}}})
    from time import sleep
    monkeypatch.setattr("apix_max.worker.time.sleep",lambda _:None)
    hdr={"X-Max-Bot-Api-Secret":SECRET}
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,publication_enabled=True,bot_flows_enabled=True,canonical_preview_client=c,canonical_preview_all=True)) as web, httpx.Client(transport=httpx.MockTransport(max_api)) as send:
        event=message("/feed",uid=123)
        assert web.post("/api/max/webhook",headers=hdr,json=event).json()["queued"]
        assert not web.post("/api/max/webhook",headers=hdr,json=event).json()["queued"]
        def drain():
            return drain_once(store,send,token=TOKEN,enabled=True,preview_transport=Uploader(),shared_feed_client=c,shared_feed_transport=Uploader())
        assert drain()=="sent"
        msg=sends[-1][1]
        assert "#501" in msg["text"] and "502" not in msg["text"]
        assert msg["attachments"][0]["type"]=="image"
        buttons=msg["attachments"][1]["payload"]["buttons"]
        next_payload=next(b["payload"] for row in buttons for b in row if b["text"]=="➡️")
        # A foreign callback cannot read the original actor's private navigation state.
        before=len(reads)
        assert web.post("/api/max/webhook",headers=hdr,json=callback(next_payload,uid=124)).status_code==200
        assert len(reads)==before
        with store.transaction() as s:
            # Remove the synthetic rejected-actor notice from this test queue only.
            foreign=s.scalar(select(BotReply).where(BotReply.max_user_id==124))
            if foreign is not None:foreign.status="cancelled"
        assert web.post("/api/max/webhook",headers=hdr,json=callback(next_payload,uid=123)).json()["queued"]
        sleep(.53)
        assert drain()=="sent"
        assert sends[-1][0]=="/answers"
        msg=sends[-1][1]["message"]
        assert "#502" in msg["text"] and msg["attachments"][0]["type"]=="image"
        previous_payload=next(b["payload"] for row in msg["attachments"][1]["payload"]["buttons"] for b in row if b["text"]=="⬅️")
        assert web.post("/api/max/webhook",headers=hdr,json=callback(previous_payload,uid=123)).json()["queued"]
        sleep(.53)
        assert drain()=="sent"
        assert "#501" in sends[-1][1]["message"]["text"]
        next_payload=next(b["payload"] for row in sends[-1][1]["message"]["attachments"][1]["payload"]["buttons"] for b in row if b["text"]=="➡️")
        assert web.post("/api/max/webhook",headers=hdr,json=callback(next_payload,uid=123)).json()["queued"]
        sleep(.53)
        assert drain()=="sent"
        msg=sends[-1][1]["message"]
        assert "#502" in msg["text"]
        next_payload=next(b["payload"] for row in msg["attachments"][1]["payload"]["buttons"] for b in row if b["text"]=="➡️")
        assert web.post("/api/max/webhook",headers=hdr,json=callback(next_payload,uid=123)).json()["queued"]
        sleep(.53)
        assert drain()=="sent"
        assert "#501" in sends[-1][1]["message"]["text"]
        assert len(uploads)==5
        assert all("_shared_feed" not in str(body) for _,body in sends)
        assert all(method=="GET" for method,_,_ in reads)
        with store.transaction() as s:
            assert not s.scalars(select(WalletEntry)).all()
            assert not s.scalars(select(GenerationJob)).all()
            assert not s.scalars(select(PaymentInvoice)).all()


@pytest.mark.parametrize("withdraw",[False,True])
def test_shared_feed_native_video_and_live_withdrawal(tmp_path,monkeypatch,withdraw):
    import json,shutil,subprocess
    from apix_max.worker import drain_once
    from apix_max.max_results import MaxResultTransport
    from apix_max.card_preview import UPLOAD_HOSTS
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):pytest.skip("FFmpeg required")
    clip=tmp_path/"silent.mp4"
    subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i","color=c=black:s=64x64:r=10:d=1","-c:v","mpeg4","-an","-y",str(clip)],check=True,timeout=10)
    mp4=clip.read_bytes()
    store=Store("sqlite:///"+str(tmp_path/"video.db"));store.initialize_local_schema()
    withdrawn=False;uploads=[];sends=[]
    def upstream(req):
        if req.url.path=="/internal/v1/feed":
            assert not uploads, "must revalidate exact media rather than re-read shifting page"
            return httpx.Response(200,json={"items":[] if withdrawn else [{"id":"501","kind":"video","model":"happywan","created_at":"2026-12-30T00:00:00Z","media":[{"url":ORIGIN+"/internal/v1/feed/501/media/0","type":"video"}],"likes":1,"shares":0,"repeat_count":3,"can_repeat":False}],"next_cursor":None})
        if req.url.path=="/internal/v1/feed/501/media/0":
            if withdrawn:return httpx.Response(404)
            if req.headers.get("Range")=="bytes=0-0":return httpx.Response(206,headers={"Content-Type":"video/mp4","Content-Range":f"bytes 0-0/{len(mp4)}"},content=mp4[:1])
            return httpx.Response(200,headers={"Content-Type":"video/mp4"},content=mp4)
        raise AssertionError("Unexpected upstream route")
    c=CanonicalClient(Config(ORIGIN,"preview",KEY),httpx.Client(transport=httpx.MockTransport(upstream)))
    def max_api(req):
        nonlocal withdrawn
        if req.url.path=="/uploads":
            assert req.url.params["type"]=="video" and req.headers["Authorization"]==TOKEN
            return httpx.Response(200,json={"url":"https://omub.okcdn.ru/synthetic-video-upload","token":"synthetic-video-token"})
        if req.url.host=="omub.okcdn.ru":
            assert "Authorization" not in req.headers and mp4 in req.content
            uploads.append(req.url.path)
            withdrawn=withdraw
            return httpx.Response(200,content=b"<retval>1</retval>")
        assert req.url.path=="/messages"
        sends.append(json.loads(req.content))
        return httpx.Response(200,json={"message":{"body":{"mid":"synthetic-mid"},"recipient":{"user_id":123,"chat_type":"dialog"}}})
    monkeypatch.setattr("apix_max.worker.time.sleep",lambda _:None)
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,publication_enabled=True,bot_flows_enabled=True,canonical_preview_client=c,canonical_preview_all=True)) as web, httpx.Client(transport=httpx.MockTransport(max_api)) as send:
        assert web.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":SECRET},json=message("/feed",uid=123)).json()["queued"]
        transport=MaxResultTransport(send,TOKEN,enabled=True,upload_hosts=UPLOAD_HOSTS,video_result_max_bytes=100*1024*1024)
        assert drain_once(store,send,token=TOKEN,enabled=True,shared_feed_client=c,shared_feed_transport=transport)=="sent"
        assert len(uploads)==len(sends)==1 and "_shared_feed" not in str(sends[0])
        if withdraw:
            assert sends[0]["text"].startswith("Работа больше недоступна")
            assert sends[0]["attachments"][0]["type"]=="inline_keyboard"
            assert "synthetic-video-token" not in str(sends[0])
        else:
            assert sends[0]["attachments"][0]=={"type":"video","payload":{"token":"synthetic-video-token"}}
        assert drain_once(store,send,token=TOKEN,enabled=True,shared_feed_client=c,shared_feed_transport=transport)=="idle"
