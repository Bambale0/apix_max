"""Synthetic original AV upload and HMAC transfer, strict fd-only decoder."""
import io
import subprocess
import wave
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select,func
from apix_max.canonical_av_probe import BoundedAVProbe
from apix_max.canonical_av_media_client import av_manifest,av_meta
from apix_max.canonical_photo_media_client import PhotoMediaError
from apix_max.media import MediaError
from apix_max.max_media import MaxMediaTransport
from apix_max.db import User,MediaObject,CanonicalAVIngress,CanonicalAVReferenceTransfer,GenerationJob,WalletEntry,PaymentInvoice,BotReply,BotMediaImport
from test_canonical_photo_refs import make,ACTOR,sha
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import callback,message

ROOT="/api/v1/canonical/av-refs"

def silent_wav():
    f=io.BytesIO()
    with wave.open(f,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(b"\x00\x00"*8000)
    return f.getvalue()

def synthetic_mp4(tmp_path):
    p=tmp_path/"fixture.mp4"
    subprocess.run(["/usr/bin/ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i","color=c=red:s=64x48:r=10:d=1","-an","-c:v","mpeg4","-threads","1",str(p)],check=True,timeout=10)
    return p.read_bytes()

def test_strict_fd_av_probe_malformed_and_v2_metadata(tmp_path):
    probe=BoundedAVProbe(10000,1000000,5)
    for data,kind,mime,w,h in ((synthetic_mp4(tmp_path),"video","video/mp4",64,48),(silent_wav(),"audio","audio/wav",None,None)):
        path=tmp_path/"original";path.write_bytes(data)
        with path.open("rb") as f:info=probe.inspect(f,kind=kind,declared_mime=mime)
        assert info.duration_ms==1000 and info.width==w and info.height==h and info.mime==mime and path.read_bytes()==data
        spec=av_manifest(uuid4().hex,kind,mime,len(data),sha(data))
        meta={"media_id":str(uuid4()),"kind":kind,"mime":mime,"size_bytes":len(data),"sha256":sha(data),"width":w,"height":h,"duration_ms":1000,"metadata_version":2}
        assert av_meta(meta,spec)==meta
        for bad in ({"metadata_version":1},{"duration_ms":True},{"kind":"image"},{"sha256":"a"*64},{"width":True}):
            with pytest.raises(PhotoMediaError):av_meta({**meta,**bad},spec)
    path=tmp_path/"bad"
    for payload in (b"#EXTM3U\nhttps://fixture.invalid/video.mp4",b"ffconcat version 1.0\nfile /etc/passwd"):
        path.write_bytes(payload)
        with path.open("rb") as f,pytest.raises(MediaError):probe.inspect(f,kind="video",declared_mime="video/mp4")

def test_av_native_multipart_resume_dedupe_and_scope(make,monkeypatch,tmp_path):
    monkeypatch.setenv("APIX_MAX_CANONICAL_AUDIO_REFS_ENABLED","1")
    monkeypatch.setenv("APIX_MAX_CANONICAL_VIDEO_REFS_ENABLED","1")
    a,v=silent_wav(),synthetic_mp4(tmp_path);cdn_calls=[]
    def cdn(req):
        cdn_calls.append(req);assert req.url.host=="i.oneme.ru" and "authorization" not in req.headers and "cookie" not in req.headers
        data,mime=(a,"audio/wav") if req.url.path=="/audio" else (v,"video/mp4")
        return httpx.Response(200,headers={"content-type":mime,"content-length":str(len(data))},content=data)
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(cdn),trust_env=False),TOKEN,download_hosts=("i.oneme.ru",),enabled=True,av_max_bytes=96*1024*1024)
    c,store,uid,ids,state,calls,uploads,objects=make(av_transport=tr);h={"X-Max-Bot-Api-Secret":SECRET}
    with c:
        assert c.get("/api/v1/canonical/me",headers=auth()).json()["av_ref_kinds"]==["audio","video"]
        assert c.post(ROOT+"/video/upload",files={"file":("a.mp4",v,"video/mp4")}).status_code==401
        assert c.post(ROOT+"/video/upload",headers=auth(124),files={"file":("a.mp4",v,"video/mp4")}).status_code==404
        assert c.post(ROOT+"/video/upload",headers=auth(),files={"file":("bad.mp4",b"#EXTM3U\nhttps://fixture.invalid/evil", "video/mp4")}).status_code==422
        assert c.post(ROOT+"/video/upload",headers=auth(),files={"file":("bad.mp4",a,"video/mp4")}).status_code==422
        assert c.post(ROOT+"/audio/upload",headers=auth(),files={"file":("bad.wav",v,"audio/wav")}).status_code==422
        r=c.post(ROOT+"/video/upload",headers=auth(),files={"file":("original.mp4",v,"video/mp4")});assert r.status_code==201,r.text
        vid=r.json()["source_id"]
        def send(event):
            r=c.post("/api/max/webhook",headers=h,json=event);assert r.status_code==200,r.text
            if not r.json()["queued"]:return None
            with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload
        send(callback("apix:canonical:av-upload:video",uid=ACTOR))
        event=message("",uid=ACTOR,attachments=[{"type":"video","payload":{"url":"https://i.oneme.ru/video"}}])
        reply=send(event);assert "av-select:"+vid in repr(reply) and "Оригинал принят" in reply["text"]
        assert send(event) is None
        send(callback("apix:canonical:av-upload:audio",uid=ACTOR))
        event=message("",uid=ACTOR,attachments=[{"type":"audio","payload":{"url":"https://i.oneme.ru/audio"}}])
        reply=send(event);assert "Оригинал принят" in reply["text"]
        sources=c.get(ROOT+"/sources",headers=auth()).json()["items"];aid=next(x["id"] for x in sources if x["kind"]=="audio")
        assert "av-select:"+aid in repr(reply)
        assert c.post(ROOT+"/audio/upload",headers=auth(),files={"file":("same.wav",a,"audio/x-wav")}).json()["source_id"]==aid
        assert len(cdn_calls)==2
        send(callback("apix:canonical:av-upload:video",uid=ACTOR));send(message("/start",uid=ACTOR));send(message("",uid=ACTOR,attachments=[{"type":"video","payload":{"url":"https://i.oneme.ru/video"}}]))
        assert len(cdn_calls)==2 and not uploads
        assert c.post(ROOT+"/select",headers=auth(),json={"source_id":ids[0]}).status_code==404
        for kind,sid,data,mime,w,h2 in (("video",vid,v,"video/mp4",64,48),("audio",aid,a,"audio/wav",None,None)):
            x=c.post(ROOT+"/select",headers=auth(),json={"source_id":sid}).json();assert x["kind"]==kind
            state["lose_chunk"]=True
            y=c.post(ROOT+"/"+x["id"]+"/advance",headers=auth(),json={}).json();assert y["state"]=="held"
            y=c.post(ROOT+"/"+x["id"]+"/advance",headers=auth(),json={}).json();assert y["state"]=="complete"
            m=y["media"];assert (m["duration_ms"],m["width"],m["height"],m["metadata_version"],m["sha256"])==(1000,w,h2,2,sha(data))
            res=c.get(ROOT+"/"+x["id"]+"/download",headers=auth());assert res.status_code==200 and res.content==data and res.headers["content-type"]==mime
            assert c.get(ROOT+"/"+x["id"]+"/download",headers=auth(124)).status_code==404
            assert c.post("/api/v1/canonical/generations/quote",headers=auth(),json={"prompt":"no","media_ids":[m["media_id"]]}).status_code==422
        assert c.post(ROOT+"/clear",headers=auth(),json={}).status_code==200
        state["account"]=str(uuid4());assert c.get(ROOT+"/sources",headers=auth()).json()=={"items":[]}
        with store.transaction() as s:
            assert s.get(MediaObject,vid).data==v and s.get(MediaObject,aid).data==a
            assert s.scalar(select(func.count(CanonicalAVIngress.source_id)))==2
            assert s.scalar(select(func.count(CanonicalAVReferenceTransfer.id)))==2
            assert s.scalar(select(func.count(BotMediaImport.id)))==0
            assert s.get(User,uid).credits_minor==999
            for cls in (PaymentInvoice,WalletEntry,GenerationJob):assert s.scalar(select(func.count(cls.id)))==0
