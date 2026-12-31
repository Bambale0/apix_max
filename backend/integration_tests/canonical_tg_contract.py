import asyncio
import base64

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select,update

from api import internal_identity,internal_feed_write,internal_works,internal_trends_read,public_files
from db.models import Generation,TrendCategory,UserPrompt,PromptCategory,PromptStatus
from db.session import get_session
from test_canonical_feed import sessions  # TG exact fixture, real isolated PG + migration 067

from apix_max.canonical_client import CanonicalClient,Config,CanonicalError
from apix_max.canonical_feed import FeedInteractions
from apix_max.canonical_trends import TrendReader

SECRET=b"fixture-cross-repo-signing-key-only-not-production"
ORIGIN="https://fixture.example"
MEDIA=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0yQAAAAASUVORK5CYII=")

class RealAsgiSyncTransport(httpx.BaseTransport):
    def __init__(self,app,loop):self.app=app;self.loop=loop;self.calls=[]
    def handle_request(self,request):
        assert request.url.host=="fixture.example" and request.url.scheme=="https"
        self.calls.append((request.method,request.url.path,request.headers.get("x-apix-actor")))
        async def send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url=ORIGIN) as http:
                result=await http.request(request.method,request.url,headers=request.headers,content=request.read())
                # ASGI has already consumed and closed its canonical endpoint response;
                # no mocked body/headers, no external traffic.
                return httpx.Response(result.status_code,headers=result.headers,content=result.content)
        return asyncio.run_coroutine_threadsafe(send(),self.loop).result(timeout=20)

@pytest.mark.asyncio
async def test_real_max_client_against_exact_tg_asgi_and_pg(sessions,monkeypatch,tmp_path):
    settings=internal_identity.settings
    monkeypatch.setattr(settings,"APIX_INTERNAL_LINK_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_INTERNAL_MAX_KEYS",{"fixture":SecretStr(SECRET.decode())})
    monkeypatch.setattr(settings,"APIX_CANONICAL_FEED_WRITE_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_WORKS_ENABLED",True)
    monkeypatch.setattr(settings,"APIX_CANONICAL_WORKS_MAX_SUBJECTS",[10001,10002,10003,10004])
    monkeypatch.setattr(settings,"APIX_CANONICAL_TRENDS_READ_ENABLED",True)
    for k in ("WEB_PUBLIC_URL","STATIC_UPLOAD_PUBLIC_BASE_URL"):monkeypatch.setattr(settings,k,ORIGIN)
    for k in ("STATIC_UPLOAD_URL_PATH","STATIC_UPLOAD_PUBLIC_URL_PATH"):monkeypatch.setattr(settings,k,"/static/upload")
    monkeypatch.setattr(public_files,"UPLOAD_ROOT",tmp_path)
    monkeypatch.setattr(internal_identity,"UPLOAD_ROOT",tmp_path)
    (tmp_path/"own.png").write_bytes(MEDIA);(tmp_path/"trend.png").write_bytes(MEDIA)
    async with sessions.begin() as s:
        await s.execute(update(Generation).where(Generation.id==10).values(result_url=ORIGIN+"/static/upload/own.png"))
        s.add_all([TrendCategory(id=1,key="visible",title="Visible",sort_order=1,is_visible=True),TrendCategory(id=2,key="hidden",title="Hidden",sort_order=2,is_visible=False)])
        await s.flush()
        common=dict(author_id=1,title="Public title",description="Public description",category=PromptCategory.other,prompt_text="PRIVATE PROMPT AND REFERENCE",model="private-provider",tags=["trend"],status=PromptStatus.approved,is_public=True)
        s.add_all([UserPrompt(id=100,**common,trend_category_id=1,preview_url=ORIGIN+"/static/upload/trend.png"),UserPrompt(id=101,**common,trend_category_id=2,preview_url=ORIGIN+"/static/upload/trend.png")])
    tg=FastAPI()
    for module in (internal_identity,internal_feed_write,internal_works,internal_trends_read):tg.include_router(module.router)
    async def get_test_session():
        async with sessions() as session:yield session
    tg.dependency_overrides[get_session]=get_test_session
    transport=RealAsgiSyncTransport(tg,asyncio.get_running_loop())
    client=CanonicalClient(Config(ORIGIN,"fixture",SECRET),httpx.Client(transport=transport))
    interactions=FeedInteractions(client,True,True)
    trends=TrendReader(client)
    def denied(fn,*args,status=404):
        with pytest.raises(CanonicalError) as err:fn(*args)
        assert err.value.status==status
    def read_bytes(actor,handle,private=False,trend=False):
        file,mime,size=client.media(actor,handle,private,trend)
        try:
            assert mime=="image/png" and size==len(MEDIA)
            assert file.read()==MEDIA
        finally:file.close()
    def before_revocation():
        assert client.me(10001)["linked"] and client.me(10004)=={"linked":False}
        owner=interactions.works(10001)
        own=next(i for i in owner["items"] if i["work_id"]=="10")
        assert own["can_publish"] and own["publication_revision"]==0 and not own["is_public"]
        assert "PRIVATE" not in repr(owner)
        read_bytes(10001,own["media"][0]["handle"],private=True)
        denied(client.media,10002,own["media"][0]["handle"],True)
        forged=client.media_handle(10002,"/internal/v1/works/10/media/0","image",private=True)
        denied(client.media,10002,forged,True)
        assert not any(i["work_id"]=="10" for i in interactions.works(10002)["items"])
        denied(interactions.publication,10002,"10")
        assert interactions.publication(10001,"10")=={"id":"10","published":False,"revision":0}
        assert interactions.publication(10001,"10",True,0)=={"id":"10","published":True,"revision":1}
        assert interactions.like(10002,"10")=={"id":"10","liked":False,"likes_count":7}
        assert interactions.like(10002,"10",True)=={"id":"10","liked":True,"likes_count":8}
        assert interactions.like(10002,"10",True)=={"id":"10","liked":True,"likes_count":8}
        assert interactions.like(10002,"10",False)=={"id":"10","liked":False,"likes_count":7}
        assert interactions.like(10002,"10",False)=={"id":"10","liked":False,"likes_count":7}
        card=next(i for i in client.feed(10002)["items"] if i["id"]=="10")
        read_bytes(10002,card["media"][0]["handle"])
        assert interactions.publication(10001,"10",False,1)=={"id":"10","published":False,"revision":2}
        denied(client.media,10002,card["media"][0]["handle"])
        assert not any(i["id"]=="10" for i in client.feed(10002)["items"])
        denied(interactions.like,10002,"10")
        read_bytes(10001,own["media"][0]["handle"],private=True)
        assert [x["id"] for x in trends.page(10004)["items"]]==["100"]
        denied(trends.page,10003,status=403)
        denied(trends.detail,10004,"101")
        detail=trends.detail(10004,"100")
        assert detail["can_run"] is False and "PRIVATE" not in repr(detail)
        read_bytes(10004,detail["preview"]["handle"],trend=True)
        return detail["preview"]["handle"]
    trend_handle=await asyncio.to_thread(before_revocation)
    async with sessions.begin() as s:
        await s.execute(update(TrendCategory).where(TrendCategory.id==1).values(is_visible=False))
    def after_revocation():
        denied(client.media,10004,trend_handle,False,True)
        denied(trends.detail,10004,"100")
        assert trends.page(10004)["items"]==[]
    await asyncio.to_thread(after_revocation)
    async with sessions() as s:
        row=await s.get(Generation,10)
        assert row.likes_count==7 and not row.is_public_feed
    client.close()
    assert all("/generation" not in path and "/payment" not in path for _,path,_ in transport.calls)
