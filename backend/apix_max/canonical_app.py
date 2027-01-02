"""Isolated canonical read mode: no legacy mutation routes are mounted."""
import hmac
import os
import re
import json
from datetime import datetime,timezone
from pathlib import Path
from fastapi import Depends,FastAPI,Header,HTTPException,Query,Request
from fastapi.responses import StreamingResponse,Response
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select,update
from pydantic import BaseModel,Field,ConfigDict,StrictBool,StrictInt
from .auth import verify_launch,InvalidLaunch
from .bot import parse_command
from .db import User,BotReply
from .canonical_client import CanonicalError,UUID
from .canonical_feed import FeedInteractions,flags
from .canonical_trends import TrendReader,enabled as trends_enabled
from .canonical_photo_refs import CanonicalPhotoRefs,enabled as photo_refs_enabled
from .canonical_photo_media_client import PhotoMediaError

class MediaRead(BaseModel):
    handle:str=Field(min_length=1,max_length=4096)

class PhotoQuote(BaseModel):
    model_config=ConfigDict(extra='forbid')
    prompt:str=Field(min_length=1,max_length=40000)
    catalog_revision:str|None=Field(default=None,max_length=64)
    variant_id:str|None=Field(default=None,max_length=64)
    model_key:str=Field(default="nano-banana-2",max_length=64)

class EditQuote(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    prompt:str=Field(min_length=1,max_length=4000)
    transfer_ids:list[str]=Field(min_length=1,max_length=3)


class ReferenceSelect(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    source_id:str=Field(min_length=36,max_length=36)

class EmptyReferenceAction(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)

class RepeatQuote(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:StrictInt=Field(ge=0,lt=2**63)

class LikeIntent(BaseModel):
    model_config=ConfigDict(extra="forbid")
    liked:StrictBool

class PublicationIntent(BaseModel):
    model_config=ConfigDict(extra="forbid")
    published:StrictBool
    expected_revision:StrictInt=Field(ge=0,lt=2**63)

class VideoRefPrepare(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    model:str=Field(min_length=1,max_length=64)
    transfer_id:str=Field(min_length=36,max_length=36)

class VideoRefQuote(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    prompt:str=Field(min_length=1,max_length=40000)

class PaymentQuoteBody(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    plan_key:str=Field(min_length=1,max_length=64)

class PaymentAdmitBody(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    receipt_email:str=Field(min_length=3,max_length=64)

def create_read_app(settings,store,client,owner_max_id=None,pilot_owner=None,payment_client=None,payment_owner=None,photo_ingress_transport=None,registration_owner=None,account_mode_owner=None,av_ingress_transport=None,payment_demo=False):
    app=FastAPI(title="APIX MAX canonical read",docs_url=None,redoc_url=None,openapi_url=None)
    from .canonical_pilot import CanonicalPilot
    from .canonical_pilot_client import PilotError,valid_uuid,GPT_MODELS,gpt_image_limit
    from .canonical_catalog import CanonicalCatalogClient,enabled as catalog_enabled,expanded as catalog_expanded,video_enabled as catalog_video,seedance_enabled as catalog_seedance,extra_photos_enabled as catalog_extra_photos,gpt_photos_enabled as catalog_gpt_photos
    catalog=None
    if (catalog_expanded() or catalog_video() or catalog_seedance() or catalog_extra_photos() or catalog_gpt_photos()) and not catalog_enabled():raise ValueError("Canonical photo expansion requires catalog")
    if catalog_gpt_photos():gpt_image_limit()
    if catalog_enabled():
        if pilot_owner is None:raise ValueError("Canonical catalog requires owner pilot")
        catalog=CanonicalCatalogClient(client,pilot_owner,allow=True,expand=catalog_expanded(),video=catalog_video(),seedance=catalog_seedance(),extra_photos=catalog_extra_photos(),gpt_photos=catalog_gpt_photos())
    pilot=CanonicalPilot(store,client,pilot_owner,catalog=catalog,repeat_enabled=os.environ.get("APIX_MAX_CANONICAL_REPEAT_ENABLED")=="1") if pilot_owner is not None else None
    from .canonical_video_draft import VideoDrafts
    video_drafts=VideoDrafts(pilot) if pilot is not None else None

    refs=CanonicalPhotoRefs(store,client,pilot_owner) if pilot is not None and photo_refs_enabled() and store.engine.dialect.name=="sqlite" else None
    from .canonical_photo_edit_draft import EditDrafts,enabled as edit_enabled
    edit_drafts=None
    if edit_enabled():
        if refs is None:raise ValueError("Canonical NB2 edit requires photo reference transfer")
        pilot.refs=refs;pilot.edit_enabled=True;edit_drafts=EditDrafts(pilot)
    from .canonical_video_refs import VideoRefs,enabled as video_ref_enabled
    video_refs=None
    if video_ref_enabled():
        value=os.environ.get("APIX_MAX_CANONICAL_VIDEO_REF_OWNER_MAX_ID","")
        if not refs or not catalog or not catalog.any_video or not re.fullmatch(r"[1-9][0-9]{0,18}",value) or int(value)!=pilot_owner or owner_max_id is not None and owner_max_id!=pilot_owner:
            raise ValueError("Video photo-reference pilot requires explicit owner, original photo transfer and approved video catalog")
        video_refs=VideoRefs(pilot,refs);pilot.video_refs=video_refs
    from .canonical_photo_ingress import PhotoIngress,enabled as ingress_enabled,multipart
    ingress=None;ingress_http=None
    if ingress_enabled():
        if refs is None:raise ValueError("Photo ingress requires owner reference transfer")
        if photo_ingress_transport is None:
            import httpx
            from .preview_reference import download_hosts
            from .max_media import MaxMediaTransport
            ingress_http=httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False)
            photo_ingress_transport=MaxMediaTransport(ingress_http,settings.bot_token,download_hosts=download_hosts(),enabled=True)
        ingress=PhotoIngress(refs,photo_ingress_transport)
    from .canonical_av_refs import CanonicalAVRefs,kinds_enabled
    from .canonical_av_ingress import AVIngress
    from .canonical_av_media_client import MAX_AV_BYTES
    avrefs=None;avingress=None;avhttp=None;avkinds=kinds_enabled()
    if avkinds:
        if pilot is None or store.engine.dialect.name!="sqlite":raise ValueError("AV references require linked owner SQLite pilot")
        avrefs=CanonicalAVRefs(store,client,pilot_owner,avkinds)
        if av_ingress_transport is None:
            import httpx
            from .preview_reference import download_hosts
            from .max_media import MaxMediaTransport
            avhttp=httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False)
            av_ingress_transport=MaxMediaTransport(avhttp,settings.bot_token,download_hosts=download_hosts(),enabled=True,av_max_bytes=MAX_AV_BYTES)
        avingress=AVIngress(avrefs,av_ingress_transport)
    from .canonical_checkout import CanonicalCheckout
    from .canonical_payment_client import CheckoutError
    checkout=CanonicalCheckout(store,payment_client,payment_owner,require_account_mode=payment_demo) if payment_client is not None else None
    feed_write,works_read=flags(owner_max_id)
    interactions=FeedInteractions(client,feed_write,works_read)
    trend_read=trends_enabled()
    trends=TrendReader(client)
    def authorize(identity):
        if owner_max_id is not None and identity.max_user_id!=owner_max_id:raise HTTPException(403,"Доступ ограничен")
        with store.transaction() as s:
            user=store.get_or_create(s,identity,referral_enabled=False,referral_risk_enabled=False)
            if user.is_blocked:raise HTTPException(403,"Доступ ограничен")
            return user.id,user.max_user_id,user.credits_minor,user.credit_debt_minor
    def actor(x_max_init_data:str=Header(default="",alias="X-Max-Init-Data")):
        try:identity=verify_launch(x_max_init_data,settings.bot_token)
        except InvalidLaunch:raise HTTPException(401,"Откройте приложение через MAX") from None
        return authorize(identity)
    def safe_call(fn,*args):
        try:return fn(*args)
        except CanonicalError as err:raise HTTPException(err.status,"Общий сервис временно недоступен или действие недоступно.") from None
    def registration_for(actor_id):return registration_owner is not None and actor_id==registration_owner
    def mode_read_for(actor_id):return account_mode_owner is not None and actor_id==account_mode_owner
    def mode_for(actor_id):
        if not mode_read_for(actor_id):return None
        try:return client.account_mode(actor_id)["mode"]
        except CanonicalError:return None
    def payment_allowed(actor_id,mode=None):
        return bool(checkout and checkout.allowed(actor_id) and (not mode_read_for(actor_id) or mode=="telegram_linked"))
    @app.middleware("http")
    async def no_cache(request,call_next):
        result=await call_next(request)
        if request.url.path.startswith("/api/"):
            result.headers["Cache-Control"]="no-store"
            result.headers["Referrer-Policy"]="no-referrer"
        return result
    @app.on_event("shutdown")
    def shutdown():
        client.close()
        if ingress_http is not None:ingress_http.close()
        if avhttp is not None:avhttp.close()
        if payment_client is not None and payment_client is not client:payment_client.close()
    @app.get("/health")
    @app.get("/api/v1/health")
    def health():
        with store.engine.connect() as conn:conn.exec_driver_sql("SELECT 1")
        return {"status":"ok","platform":"max","stage":"canonical_read"}
    @app.get("/api/v1/auth/config")
    def config():return {"bot_username":settings.bot_username,"platform":"max","canonical_read":True}
    @app.get("/api/v1/theme/winter")
    def theme():return {"enabled":False}
    @app.get("/api/v1/canonical/me")
    def me(who=Depends(actor)):
        view=safe_call(client.me,who[1])
        mode=mode_for(who[1])
        return {**view,"mode":"canonical_read","legacy_max_credits_minor":who[2],"legacy_max_debt_minor":who[3],"feed_write_enabled":feed_write and view["linked"],"works_read_enabled":works_read and view["linked"],"trends_read_enabled":trend_read,**({"photo_pilot_enabled":bool(view.get("linked") and pilot.allowed(who[1])),"repeat_pilot_enabled":bool(view.get("linked") and pilot.allowed(who[1]) and pilot.repeat_enabled),"photo_refs_enabled":bool(refs and view.get("linked") and refs.allowed(who[1])),"photo_ingress_enabled":bool(ingress and view.get("linked") and refs.allowed(who[1])),"photo_edit_enabled":bool(edit_drafts and view.get("linked") and refs.allowed(who[1])),"video_ref_enabled":bool(video_refs and view.get("linked") and refs.allowed(who[1])),"av_ref_kinds":sorted(avkinds) if avrefs and view.get("linked") and avrefs.allowed(who[1]) else [],"catalog_read_enabled":bool(catalog and view.get("linked") and pilot.allowed(who[1]))} if pilot else {}),**({"payment_pilot_enabled":bool(view.get("linked") and payment_allowed(who[1],mode))} if checkout else {}),**({"registration_pilot_enabled":registration_for(who[1]),"account_mode_read_enabled":True,"registration_mode":mode} if mode_read_for(who[1]) else {})}
    @app.post("/api/v1/canonical/links/challenges")
    def begin(who=Depends(actor)):return safe_call(client.link,who[1])
    @app.get("/api/v1/canonical/links/challenges/{ident}")
    def status(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"status",ident)
    @app.post("/api/v1/canonical/links/challenges/{ident}/confirm")
    def confirm(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"confirm",ident)
    @app.post("/api/v1/canonical/links/challenges/{ident}/cancel")
    def cancel(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"cancel",ident)
    if catalog:
        @app.get("/api/v1/canonical/catalog")
        def read_catalog(who=Depends(actor)):return safe_call(catalog.read,who[1]).public()
    @app.get("/api/v1/canonical/feed")
    def feed(limit:int=Query(default=20,ge=1,le=50),cursor:str|None=Query(default=None,max_length=2048),who=Depends(actor)):
        return safe_call(client.feed,who[1],limit,cursor)
    async def small_body(request,model,max_bytes=1024,allow_empty=False):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>max_bytes:raise HTTPException(413,"Request too large")
        def pairs(values):
            result=dict(values)
            if len(result)!=len(values):raise ValueError("Duplicate")
            return result
        try:return model.model_validate({} if allow_empty and not raw else json.loads(raw,object_pairs_hook=pairs))
        except (ValueError,TypeError,RecursionError):raise HTTPException(422,"Некорректные данные") from None
    if account_mode_owner is not None:
        @app.get("/api/v1/canonical/accounts/registration/account")
        def registration_account(who=Depends(actor)):
            if not mode_read_for(who[1]):raise HTTPException(404,"Недоступно")
            return safe_call(client.account_mode,who[1])
    if registration_owner is not None:
        def registration_actor(who=Depends(actor)):
            if not registration_for(who[1]):raise HTTPException(404,"Недоступно")
            return who
        class RegistrationConfirm(BaseModel):
            model_config=ConfigDict(extra="forbid",strict=True)
            confirm:StrictBool
        @app.post("/api/v1/canonical/accounts/registration/challenges")
        async def registration_begin(request:Request,who=Depends(registration_actor)):
            await small_body(request,EmptyReferenceAction,allow_empty=True)
            return await run_in_threadpool(safe_call,client.registration,who[1])
        @app.get("/api/v1/canonical/accounts/registration/challenges/{ident}")
        def registration_status(ident:str,who=Depends(registration_actor)):return safe_call(client.registration,who[1],"status",ident)
        @app.post("/api/v1/canonical/accounts/registration/challenges/{ident}/cancel")
        async def registration_cancel(ident:str,request:Request,who=Depends(registration_actor)):
            await small_body(request,EmptyReferenceAction,allow_empty=True)
            return await run_in_threadpool(safe_call,client.registration,who[1],"cancel",ident)
        @app.post("/api/v1/canonical/accounts/registration/challenges/{ident}/confirm")
        async def registration_confirm(ident:str,request:Request,who=Depends(registration_actor)):
            body=await small_body(request,RegistrationConfirm)
            if body.confirm is not True:raise HTTPException(422,"Требуется подтверждение")
            return await run_in_threadpool(safe_call,client.registration,who[1],"confirm",ident)
    if feed_write:
        @app.get("/api/v1/canonical/feed/{work_id}/like")
        def get_like(work_id:str,who=Depends(actor)):
            return safe_call(interactions.like,who[1],work_id)
        @app.put("/api/v1/canonical/feed/{work_id}/like")
        async def put_like(work_id:str,request:Request,who=Depends(actor)):
            body=await small_body(request,LikeIntent)
            return await run_in_threadpool(safe_call,interactions.like,who[1],work_id,body.liked)
    if works_read:
        @app.get("/api/v1/canonical/works")
        def works(limit:int=Query(default=20,ge=1,le=50),cursor:str|None=Query(default=None,max_length=2048),who=Depends(actor)):
            return safe_call(interactions.works,who[1],limit,cursor)
    if feed_write and works_read:
        @app.get("/api/v1/canonical/feed/{work_id}/publication")
        def get_publication(work_id:str,who=Depends(actor)):
            return safe_call(interactions.publication,who[1],work_id)
        @app.put("/api/v1/canonical/feed/{work_id}/publication")
        async def put_publication(work_id:str,request:Request,who=Depends(actor)):
            body=await small_body(request,PublicationIntent)
            return await run_in_threadpool(safe_call,interactions.publication,who[1],work_id,body.published,body.expected_revision)
    if trend_read:
        @app.get("/api/v1/canonical/trends")
        def trend_page(limit:int=Query(default=20,ge=1,le=50),cursor:str|None=Query(default=None,max_length=2048),who=Depends(actor)):
            return safe_call(trends.page,who[1],limit,cursor)
        @app.get("/api/v1/canonical/trends/{prompt_id}")
        def trend_detail(prompt_id:str,who=Depends(actor)):
            return safe_call(trends.detail,who[1],prompt_id)
    async def serve_media(request:Request,who,private=False,trend=False):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>8192:raise HTTPException(413,"Request too large")
        try:body=MediaRead.model_validate_json(raw)
        except (ValueError,TypeError):raise HTTPException(400,"Invalid media request") from None
        if private:
            await run_in_threadpool(safe_call,interactions.linked,who[1],works_read)
            file,mime,size=await run_in_threadpool(safe_call,client.media,who[1],body.handle,True)
        elif trend:
            file,mime,size=await run_in_threadpool(safe_call,client.media,who[1],body.handle,False,True)
        else:
            file,mime,size=await run_in_threadpool(safe_call,client.media,who[1],body.handle)
        def chunks():
            while True:
                block=file.read(65536)
                if not block:break
                yield block
        return StreamingResponse(chunks(),media_type=mime,background=BackgroundTask(file.close),headers={"Content-Length":str(size),"X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"})
    @app.post("/api/v1/canonical/media")
    async def media(request:Request,who=Depends(actor)):
        return await serve_media(request,who)
    if works_read:
        @app.post("/api/v1/canonical/works/media")
        async def private_media(request:Request,who=Depends(actor)):
            return await serve_media(request,who,True)
    if trend_read:
        @app.post("/api/v1/canonical/trends/media")
        async def trend_media(request:Request,who=Depends(actor)):
            return await serve_media(request,who,trend=True)
    if refs:
        def ref_call(fn,*args):
            try:return fn(*args)
            except PhotoMediaError as exc:raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"canonical_media_unavailable"}) from None
        @app.get("/api/v1/canonical/photo-refs/sources")
        def ref_sources(who=Depends(actor)):return {"items":ref_call(refs.sources,who[0],who[1])}
        @app.get("/api/v1/canonical/photo-refs")
        def ref_selected(who=Depends(actor)):return {"items":ref_call(refs.selected,who[0],who[1])}
        @app.post("/api/v1/canonical/photo-refs/select")
        async def ref_select(request:Request,who=Depends(actor)):
            body=await small_body(request,ReferenceSelect)
            return await run_in_threadpool(ref_call,refs.select,who[0],who[1],body.source_id)
        @app.post("/api/v1/canonical/photo-refs/clear")
        async def ref_clear(request:Request,who=Depends(actor)):
            await small_body(request,EmptyReferenceAction)
            return await run_in_threadpool(ref_call,refs.clear,who[0],who[1])
        @app.post("/api/v1/canonical/photo-refs/{ident}/advance")
        async def ref_advance(ident:str,request:Request,who=Depends(actor)):
            await small_body(request,EmptyReferenceAction)
            return await run_in_threadpool(ref_call,refs.advance,who[0],who[1],ident)
        @app.get("/api/v1/canonical/photo-refs/{ident}/download")
        def ref_download(ident:str,who=Depends(actor)):
            file,mime,size=ref_call(refs.download,who[0],who[1],ident)
            def chunks():
                while True:
                    part=file.read(65536)
                    if not part:break
                    yield part
            return StreamingResponse(chunks(),media_type=mime,background=BackgroundTask(file.close),
                headers={"Content-Length":str(size),"X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"})
    if ingress:
        @app.post("/api/v1/canonical/photo-refs/upload",status_code=201)
        async def upload_photo_reference(request:Request,who=Depends(actor)):
            try:
                account=await run_in_threadpool(refs._who,who[0],who[1])
                return await multipart(request,lambda output:ingress.stage(who[0],who[1],account,output))
            except PhotoMediaError as exc:raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"canonical_media_unavailable"}) from None
    if avrefs:
        def av_call(fn,*args):
            try:return fn(*args)
            except PhotoMediaError as exc:raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"canonical_media_unavailable"}) from None
        @app.get("/api/v1/canonical/av-refs/sources")
        def av_sources(who=Depends(actor)):return {"items":av_call(avrefs.sources,who[0],who[1])}
        @app.get("/api/v1/canonical/av-refs")
        def av_selected(who=Depends(actor)):return {"items":av_call(avrefs.selected,who[0],who[1])}
        @app.post("/api/v1/canonical/av-refs/{kind}/upload",status_code=201)
        async def av_upload(kind:str,request:Request,who=Depends(actor)):
            if kind not in avkinds:raise HTTPException(404,{"code":"not_found"})
            account=await run_in_threadpool(av_call,avrefs._who,who[0],who[1])
            try:return await multipart(request,lambda output:avingress.stage(who[0],who[1],account,kind,output),max_bytes=MAX_AV_BYTES)
            except PhotoMediaError as exc:raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"canonical_media_unavailable"}) from None
        @app.post("/api/v1/canonical/av-refs/select")
        async def av_select(request:Request,who=Depends(actor)):
            q=await small_body(request,ReferenceSelect)
            return await run_in_threadpool(av_call,avrefs.select,who[0],who[1],q.source_id)
        @app.post("/api/v1/canonical/av-refs/clear")
        async def av_clear(request:Request,who=Depends(actor)):
            await small_body(request,EmptyReferenceAction)
            return await run_in_threadpool(av_call,avrefs.clear,who[0],who[1])
        @app.post("/api/v1/canonical/av-refs/{ident}/advance")
        async def av_advance(ident:str,request:Request,who=Depends(actor)):
            await small_body(request,EmptyReferenceAction)
            return await run_in_threadpool(av_call,avrefs.advance,who[0],who[1],ident)
        @app.get("/api/v1/canonical/av-refs/{ident}/download")
        def av_download(ident:str,who=Depends(actor)):
            file,mime,size=av_call(avrefs.download,who[0],who[1],ident)
            def chunks():
                while part:=file.read(65536):yield part
            return StreamingResponse(chunks(),media_type=mime,background=BackgroundTask(file.close),
                headers={"Content-Length":str(size),"X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"})
    if pilot:
        def pilot_call(fn,*args,**kwargs):
            try:return fn(*args,**kwargs)
            except PilotError as exc:
                raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"unavailable"}) from None
        if video_refs:
            @app.get("/api/v1/canonical/video-ref/active")
            def video_ref_active(who=Depends(actor)):return pilot_call(video_refs.active,who[0],who[1])
            @app.post("/api/v1/canonical/video-ref/preparations",status_code=202)
            async def video_ref_start(request:Request,who=Depends(actor)):
                q=await small_body(request,VideoRefPrepare)
                return await run_in_threadpool(pilot_call,video_refs.start,who[0],who[1],q.model,q.transfer_id)
            @app.get("/api/v1/canonical/video-ref/preparations/{ident}")
            def video_ref_status(ident:str,who=Depends(actor)):return pilot_call(video_refs.status,who[0],who[1],ident)
            @app.post("/api/v1/canonical/video-ref/preparations/{ident}/cancel")
            async def video_ref_cancel(ident:str,request:Request,who=Depends(actor)):
                await small_body(request,EmptyReferenceAction)
                return await run_in_threadpool(pilot_call,video_refs.cancel,who[0],who[1],ident)
            @app.post("/api/v1/canonical/video-ref/preparations/{ident}/quote",status_code=201)
            async def video_ref_quote(ident:str,request:Request,who=Depends(actor)):
                q=await small_body(request,VideoRefQuote,max_bytes=65536)
                return await run_in_threadpool(pilot_call,pilot.video_ref_quote,who[0],who[1],ident,q.prompt)
        if pilot.edit_enabled:
            @app.post("/api/v1/canonical/generations/photo-edit/quote",status_code=201)
            async def photo_edit_quote(request:Request,who=Depends(actor)):
                q=await small_body(request,EditQuote,max_bytes=65536)
                return await run_in_threadpool(pilot_call,pilot.edit_quote,who[0],who[1],q.prompt,q.transfer_ids)
        if pilot.repeat_enabled:
            @app.get("/api/v1/canonical/feed/{source_id}/repeat/availability")
            def repeat_availability(source_id:str,who=Depends(actor)):
                return pilot_call(pilot.repeat_availability,who[0],who[1],source_id)
            @app.post("/api/v1/canonical/feed/{source_id}/repeat/quote",status_code=201)
            async def repeat_quote(source_id:str,request:Request,who=Depends(actor)):
                q=await small_body(request,RepeatQuote)
                return await run_in_threadpool(pilot_call,pilot.repeat_quote,who[0],who[1],source_id,q.expected_revision)
        @app.get("/api/v1/canonical/generations/active")
        def photo_active(who=Depends(actor)):return pilot_call(pilot.active,who[0],who[1])
        @app.get("/api/v1/canonical/generations/history")
        def photo_history(who=Depends(actor)):return pilot_call(pilot.history,who[0],who[1])
        @app.post("/api/v1/canonical/generations/quote",status_code=201)
        async def photo_quote(request:Request,who=Depends(actor)):
            raw=bytearray()
            async for part in request.stream():
                raw.extend(part)
                if len(raw)>65536:raise HTTPException(413,{"code":"body_too_large"})
            try:q=PhotoQuote.model_validate_json(raw)
            except ValueError:raise HTTPException(422,{"code":"invalid_body"}) from None
            return await run_in_threadpool(pilot_call,pilot.quote,who[0],who[1],q.prompt,q.catalog_revision,q.variant_id,model_key=q.model_key)
        @app.post("/api/v1/canonical/generations/{ident}/admit",status_code=202)
        def photo_admit(ident:str,who=Depends(actor)):return pilot_call(pilot.admit,who[0],who[1],ident)
        @app.post("/api/v1/canonical/generations/{ident}/cancel")
        def photo_cancel(ident:str,who=Depends(actor)):return pilot_call(pilot.cancel,who[0],who[1],ident)
        @app.get("/api/v1/canonical/generations/{ident}")
        def photo_status(ident:str,who=Depends(actor)):return pilot_call(pilot.status,who[0],who[1],ident)
        @app.get("/api/v1/canonical/generations/{ident}/media")
        def photo_media(ident:str,who=Depends(actor)):
            raw,mime=pilot_call(pilot.media,who[0],who[1],ident)
            headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"}
            from .media import StreamedOutput
            if isinstance(raw,StreamedOutput):
                def chunks():
                    with raw.path.open("rb") as file:
                        while block:=file.read(65536):yield block
                return StreamingResponse(chunks(),media_type=mime,background=BackgroundTask(raw.close),headers={**headers,"Content-Length":str(raw.size_bytes)})
            return Response(raw,media_type=mime,headers=headers)
    if checkout:
        def payment_call(fn,*args):
            if mode_read_for(args[1]) and not payment_allowed(args[1],mode_for(args[1])):raise HTTPException(403,{"code":"payment_not_eligible"})
            try:return fn(*args)
            except CheckoutError as exc:raise HTTPException(exc.status,{"code":exc.code}) from None
            except CanonicalError as exc:raise HTTPException(exc.status,{"code":"unavailable"}) from None
        async def payment_body(request,model):
            raw=bytearray()
            async for part in request.stream():
                raw.extend(part)
                if len(raw)>1024:raise HTTPException(413,{"code":"invalid_body"})
            def pairs(values):
                result=dict(values)
                if len(result)!=len(values):raise ValueError("Duplicate")
                return result
            try:return model.model_validate(json.loads(raw,object_pairs_hook=pairs))
            except (ValueError,TypeError,RecursionError):raise HTTPException(422,{"code":"invalid_body"}) from None
        @app.get("/api/v1/canonical/payments/plans")
        def payment_plans(who=Depends(actor)):return {"items":payment_call(checkout.plans,who[0],who[1])}
        @app.get("/api/v1/canonical/payments/active")
        def payment_active(who=Depends(actor)):return payment_call(checkout.active,who[0],who[1])
        @app.get("/api/v1/canonical/payments/history")
        def payment_history(who=Depends(actor)):return payment_call(checkout.history,who[0],who[1])
        @app.post("/api/v1/canonical/payments/quote",status_code=201)
        async def payment_quote(request:Request,who=Depends(actor)):
            body=await payment_body(request,PaymentQuoteBody)
            return await run_in_threadpool(payment_call,checkout.quote,who[0],who[1],body.plan_key)
        @app.post("/api/v1/canonical/payments/{ident}/admit",status_code=202)
        async def payment_admit(ident:str,request:Request,who=Depends(actor)):
            body=await payment_body(request,PaymentAdmitBody)
            return await run_in_threadpool(payment_call,checkout.admit,who[0],who[1],ident,body.receipt_email)
        @app.get("/api/v1/canonical/payments/{ident}")
        def payment_status(ident:str,who=Depends(actor)):return payment_call(checkout.status,who[0],who[1],ident)
    def button(label,payload):return {"type":"callback","text":label,"payload":"apix:canonical:"+payload}
    def body(text,rows=(),pairing=False,photo=False,private_works=False,payment=False,registration_mode=None,registration_enabled=False):
        menu=[[button("Связать аккаунт","link"),button("Баланс","me")],[button("Лента","feed")],[{"type":"open_app","text":"Открыть приложение","web_app":settings.bot_username}]]
        if registration_mode=="none" and registration_enabled:menu[0]=[button("Создать аккаунт APIX","register"),button("Связать Telegram","link")]
        if registration_mode=="max_only":menu[0]=[button("Баланс","me")]
        if works_read and private_works:menu[1].append(button("Мои работы","works"))
        if trend_read:menu.append([button("Тренды","trends")])
        if photo:
            menu.insert(0,[button("Создать фото" if catalog else "Создать фото · Nano Banana 2","photo")])
            if catalog and catalog.any_video:menu[0].append(button("Создать видео","video"))
        if photo and refs:menu.insert(1,[button("Фото-рефы","ref-list")])
        if photo and video_refs:menu.insert(1,[button("Видео по фото","video-ref-list")])
        if photo and avrefs:menu.insert(1,[button("Видео/аудио-рефы","av-list")])
        if payment:menu.insert(0,[button("Пополнить баланс","payment")])
        return {"text":text[:4000],"attachments":[{"type":"inline_keyboard","payload":{"buttons":[*rows,*menu]}}],"_canonical_reply":True,**({"_canonical_pairing":True} if pairing else {})}
    def link_body(v):
        state=v["state"];ident=v["challenge_id"];code=v.get("code")
        labels={"pending_tg":"Подтвердите привязку в Telegram.","pending_max":"Telegram подтвердил запрос. Проверьте и подтвердите привязку в MAX.","linked":"Аккаунты связаны.","expired":"Срок привязки истёк.","cancelled":"Привязка отменена."}
        text=labels[state]
        if code:text+="\nВ личном чате с ботом APIX Telegram отправьте /link "+code+". Не передавайте код другим людям."
        elif state=="pending_tg":text+="\nЕсли код потерян, отмените запрос и начните заново."
        rows=[]
        if state in ("pending_tg","pending_max"):
            rows.append([button("Статус","status:"+ident)])
            if state=="pending_max":rows.append([button("Подтвердить привязку","confirm:"+ident)])
            rows.append([button("Отменить привязку","cancel:"+ident)])
        return body(text,rows,pairing=bool(code),private_works=state=="linked")
    photo_names={"nano-banana-2":"Nano Banana 2","nano-banana-2.1":"Nano Banana 2.1","nano-banana-3":"Nano Banana 3","nano-banana-pro":"Nano Banana Pro","muse-image-2":"Muse Image 2","seedream/5-pro-text-to-image":"Seedream 5 Pro","gpt-image-2-text-to-image":"GPT Image 2","gpt-image-2.5-sunburst":"GPT Image 2.5 Sunburst"}
    video_names={"happywan":"HappyWan","bytedance/seedance-2-5":"Seedance 2.5"}
    def photo_body(v):
        state=v["status"];ident=v["id"];video=v.get("kind")=="video"
        msgs={"quoted":photo_names.get(v["model"],"Фото")+" · "+("2K" if v["model"] in GPT_MODELS else "1K")+" · 1:1 · 1 фото. Кредиты по расчёту: "+v["credits"]+".",
              "admitting":"Запуск проверяется. Не отправляйте запрос повторно.","unknown":"Статус запуска уточняется. Повторный запуск заблокирован.",
              "processing":"Фото готовится. Статус можно проверить.","done":"Фото готово. Результат доступен в приложении.",
              "failed":"Генерация не выполнена. Статус и баланс сверяются в общем аккаунте.",
              "rejected":"Запуск отклонён. Новый запрос возможен после проверки условий.",
              "expired":"Срок расчёта истёк.","cancelled":"Черновик закрыт."}
        if video:
            msgs.update(quoted=video_names.get(v["model"],"Видео")+" · 480p · 4 сек · 9:16 · без звука. Резерв: "+v["credits"]+" кредитов.",processing="Видео готовится. Статус можно проверить.",done="Видео готово. Результат доступен в приложении. Списано: "+str(v["actual_credits"])+" кредитов.",failed="Видео не создано. Итоговое списание: "+str(v["actual_credits"])+" кредитов.")
        rows=[]
        if state=="quoted":
            if v.get("source_id"):
                msgs["quoted"]=f'Повтор работы #{v["source_id"]} · Nano Banana 2. Стоимость: {v["credits"]} кредитов.'
            if v.get("video_ref"):msgs["quoted"]+=" Одно исходное фото @Image 1."
            if v.get("edit"):msgs["quoted"]=f'Редактирование Nano Banana 2 · референсов: {v["edit_ref_count"]}. Стоимость: {v["credits"]} кредитов.'
            if v.get("admission_enabled",True):rows.append([button("Подтвердить запуск","photo_admit:"+ident)])
            else:msgs["quoted"]+=" Режим временно недоступен."
            rows.append([button("Отменить черновик","photo_cancel:"+ident)])
        elif state in ("admitting","unknown","processing"):rows=[[button("Проверить статус","photo_status:"+ident)]]
        return body(msgs.get(state,"Статус проверяется."),rows,photo=True)
    def ref_body(v):
        labels={"pending":"Готово к переносу","active":"Перенос продолжается","held":"Состояние уточняется; продолжите вручную","complete":"Фото перенесено","expired":"Срок загрузки истёк; выберите исходник снова","rejected":"Перенос отклонён"}
        text=labels[v["state"]]+(". Можно добавить фото в слоты редактирования." if edit_drafts and v["state"]=="complete" else ". Можно выбрать для видео @Image 1." if video_refs and v["state"]=="complete" else ". Генерация с референсами пока закрыта." if not edit_drafts and not video_refs else ".")
        if v["chunk_count"] is not None:text+=f'\nПередано частей: {v["received_count"]}/{v["chunk_count"]}.'
        rows=[]
        if v["state"] in ("pending","active","held"):rows.append([button("Продолжить перенос","ref-next:"+v["id"])])
        if edit_drafts and v["state"]=="complete":rows.append([button("Добавить в слот редактирования","edit-add:"+v["id"])])
        if video_refs and v["state"]=="complete":rows.append([button("Создать видео по фото","video-ref-models:"+v["id"])])
        rows.append([button("Список фото","ref-list"),button("Очистить выбор","ref-clear")])
        return body(text,rows,photo=True)
    def photo_handle(cmd,who,action):
        if not pilot or not pilot.allowed(who[1]):return None
        user,actor=who[:2]
        def video_draft_body(v,warning=""):
            video=v["model_key"] in video_names
            details=(video_names[v["model_key"]]+" · 480p · 4 сек · 9:16 · без звука.") if video else (photo_names[v["model_key"]]+" · 1K · 1:1 · 1 фото.")
            text=details+("\nОдно исходное фото. Укажите точный ярлык @Image 1; другие фото/видео/аудио-слоты недоступны." if v.get("video_ref_preparation_id") else "")+"\nПромпт: "+str(v["chars"])+"/"+str(v["max_prompt_chars"])+" символов, максимум "+str(v["max_prompt_bytes"])+" байт UTF-8. Отправляйте части текста по порядку, без вложений; части соединяются без изменений. Дождитесь подтверждения приёма каждой части."
            rows=[]
            if v["chars"] and not v["overflow"] and v["state"]=="collecting":rows.append([button("Готово · стоимость",f'video_done:{v["draft_id"]}:{v["revision"]}')])
            rows.append([button("Очистить промпт","video_reset:"+v["draft_id"]),button("Отмена","video_cancel:"+v["draft_id"])])
            if video and catalog and catalog.video and catalog.seedance:rows.append([button("Сменить модель","video_choose")])
            return body(text+("\n"+warning if warning else ""),rows,photo=True)

        def preparation_body(v):
            labels={"unknown":"Подготовка не подтверждена. Проверяйте существующий запрос, повторная отправка закрыта.",
                "pending":"Подготовка фото в очереди.","preparing":"Фото готовится.","held":"Состояние подготовки уточняется.",
                "prepared":"Фото подготовлено для @Image 1." if v["ready"] else "Готовность фото не подтверждена.",
                "failed":"Подготовка не удалась.","expired":"Срок подготовки истёк.","cancelled":"Подготовка отменена.","consumed":"Фото уже использовано в запуске."}
            rows=[]
            if v["ready"]:rows.append([button("Ввести промпт @Image 1","video-ref-prompt:"+v["id"])])
            if v["state"] not in ("failed","expired","cancelled","consumed"):rows.append([button("Проверить подготовку","video-ref-status:"+v["id"])])
            if v["can_cancel"]:rows.append([button("Отменить подготовку","video-ref-cancel:"+v["id"])])
            return body(video_names[v["model"]]+". "+labels[v["state"]]+" Фото сохранено; списания при подготовке нет.",rows,photo=True)
        if video_refs and action.startswith("video-ref-"):
            if ingress:ingress.clear_arm(user)
            if avingress:avingress.clear_arm(user)
            if action=="video-ref-list":
                existing=video_refs.active(user,actor)
                if existing and existing["state"] not in ("failed","expired","cancelled","consumed"):return preparation_body(existing)
                names={x["id"]:x["filename"] for x in refs.sources(user,actor)}
                rows=[[button("Выбрать "+names.get(v["source_id"],v["source_id"][:8])[:45],"video-ref-models:"+v["id"])] for v in refs.selected(user,actor) if v["state"]=="complete"]
                return body("Выберите одно ранее перенесённое оригинальное фото.",rows,photo=True)
            if action.startswith("video-ref-models:"):
                transfer=action.split(":",1)[1]
                if not valid_uuid(transfer) or not any(v["id"]==transfer and v["state"]=="complete" for v in refs.selected(user,actor)):raise PilotError(404,"not_found")
                choices=[v for v in pilot.catalog_choices(actor).variants if v.local.kind=="video"]
                return body("Выберите модель видео по одному фото.",[[button(video_names[v.local.canonical_model],"video-ref-start:"+transfer+":"+v.local.canonical_model)] for v in choices],photo=True)
            if action.startswith("video-ref-start:"):
                fields=action.split(":",2)
                if len(fields)!=3:raise PilotError(422,"invalid_body")
                pilot.draft(user,False);video_drafts.clear(user)
                if edit_drafts:edit_drafts.clear(user)
                return preparation_body(video_refs.start(user,actor,fields[2],fields[1]))
            if action.startswith("video-ref-status:"):return preparation_body(video_refs.status(user,actor,action.split(":",1)[1]))
            if action.startswith("video-ref-cancel:"):
                v=video_refs.cancel(user,actor,action.split(":",1)[1]);current=video_drafts.current(user,actor)
                if current and current.get("video_ref_preparation_id")==v["id"]:video_drafts.clear(user,current["draft_id"])
                return preparation_body(v)
            if action.startswith("video-ref-prompt:"):
                ident=action.split(":",1)[1]
                info=video_refs.status(user,actor,ident)
                if not info["ready"]:return preparation_body(info)
                active=pilot.active(user,actor)
                if active:return photo_body(active)
                current=video_drafts.current(user,actor)
                if current and current.get("video_ref_preparation_id")==ident:return video_draft_body(current)
                pilot.draft(user,False)
                if edit_drafts:edit_drafts.clear(user)
                return video_draft_body(video_drafts.begin(user,actor,cmd.timestamp,info["model"],ident))
        def av_body(v):
            labels={"pending":"Готово к переносу","active":"Перенос продолжается","held":"Продолжите перенос вручную","complete":"Оригинал перенесён","expired":"Срок загрузки истёк; выберите файл снова","rejected":"Файл или настройки не подтверждены"}
            text=labels[v["state"]]+". Генерация с видео/аудио-референсами пока недоступна."
            if v["chunk_count"] is not None:text+=f'\nПередано частей: {v["received_count"]}/{v["chunk_count"]}.'
            rows=[[button("Продолжить перенос","av-next:"+v["id"])]] if v["state"] in ("pending","active","held") else []
            rows.append([button("Список видео/аудио","av-list"),button("Очистить выбор","av-clear")])
            return body(text,rows,photo=True)
        if avingress:
            if cmd.name!="attachment" and not action.startswith("av-upload:"):avingress.clear_arm(user)
            if action.startswith("av-"):
                if ingress:ingress.clear_arm(user)
                if edit_drafts:edit_drafts.clear(user)
                pilot.draft(user,False);video_drafts.clear(user)
                try:
                    if action=="av-list":
                        rows=[]
                        if "video" in avkinds:rows.append([button("Загрузить видео","av-upload:video")])
                        if "audio" in avkinds:rows.append([button("Загрузить аудио","av-upload:audio")])
                        for value in avrefs.sources(user,actor,limit=6):rows.append([button("Выбрать "+value["filename"][:45],"av-select:"+value["id"])])
                        for value in avrefs.selected(user,actor):
                            if value["state"] in ("pending","active","held"):rows.append([button("Продолжить перенос","av-next:"+value["id"])])
                        rows.append([button("Очистить выбор","av-clear")])
                        return body("Загрузите или выберите оригинал видео/аудио (до 96 МиБ, до 120 минут). Только перенос, без генерации.",rows,photo=True)
                    if action.startswith("av-upload:"):
                        kind=action.split(":",1)[1];avingress.arm(user,actor,kind)
                        return body("Отправьте один файл "+("видео" if kind=="video" else "аудио")+". Оригинал сохранится для выбора; генерация не запустится.",photo=True)
                    if action.startswith("av-select:"):
                        value=avrefs.select(user,actor,action.split(":",1)[1])
                        return av_body(avrefs.advance(user,actor,value["id"]) if value["state"] in ("pending","active","held") else value)
                    if action.startswith("av-next:"):return av_body(avrefs.advance(user,actor,action.split(":",1)[1]))
                    if action=="av-clear":
                        avrefs.clear(user,actor);return body("Выбор очищен, оригиналы не удалены.",photo=True)
                except PhotoMediaError:return body("Видео/аудио-реф недоступен. Проверьте файл и продолжите вручную.",photo=True)
            if cmd.name=="attachment" and avingress.armed(user):
                try:
                    value=avingress.native(user,actor,cmd.attachments)
                    return body("Оригинал принят. Выберите его для переноса. Генерация не запущена.",[[button("Выбрать файл","av-select:"+value["source_id"])]],photo=True)
                except PhotoMediaError:return body("Файл видео/аудио не подтверждён. Проверьте формат (MP4/MOV/WebM, WAV/MP3/FLAC/M4A/Ogg-Opus), размер и длительность; откройте загрузку снова.",photo=True)
            if cmd.name=="attachment":
                # No implicit attachment import. Preserve any existing long prompt.
                from .max_media import attachment_source
                av_attachment=False
                for item in cmd.attachments:
                    try:av_attachment=av_attachment or attachment_source(item,av_max_bytes=MAX_AV_BYTES)["kind"] in ("audio","video")
                    except ValueError:pass
                if av_attachment:
                    current=video_drafts.current(user,actor) if catalog and catalog.any_long else None
                    if current:return video_draft_body(current,"В этом режиме доступны только текстовые промпты, вложение не добавлено.")
                    return body("Сначала откройте «Видео/аудио-рефы» → загрузить нужный тип файла.",photo=True)
        def edit_body(v):
            slots=v["slots"]
            rows=[[button("Ввести промпт редактирования","edit-prompt")]] if slots else []
            rows.append([button("Выбрать фото","ref-list"),button("Очистить слоты","edit-clear")])
            return body("Редактирование Nano Banana 2 · 1K · 1:1. Установлено слотов: "+str(len(slots))+"/3. Слоты сохраняют порядок; одно фото можно добавить повторно.",rows,photo=True)
        if edit_drafts:
            if ingress and action.startswith("edit-"):ingress.clear_arm(user)
            if cmd.name in ("/start","/menu","/cancel","/photo","/video") or action in ("photo","video","video_choose","ref-clear") or action.startswith(("photo_model:","video_model:","repeat-view:","repeat-quote:")):edit_drafts.clear(user)
            if action.startswith("ref-") and action!="ref-clear":edit_drafts.pause(user)
            if action=="edit-slots":return edit_body(edit_drafts.current(user,actor))
            if action=="edit-clear":edit_drafts.clear(user);return edit_body({"slots":[]})
            if action.startswith("edit-add:"):
                pilot.draft(user,False);video_drafts.clear(user)
                return edit_body(edit_drafts.add(user,actor,action.split(":",1)[1]))
            if action=="edit-prompt":
                active=pilot.active(user,actor)
                if active:return photo_body(active)
                pilot.draft(user,False);video_drafts.clear(user);edit_drafts.await_prompt(user,actor)
                return body("Введите промпт одним сообщением (до 4000 символов и 16000 байт). Сначала покажем цену.",photo=True)
            if cmd.name=="text":
                v=edit_drafts.consume(user,actor,cmd.raw_text or cmd.value)
                if v is not None:return photo_body(v)
        if ingress and cmd.name!="attachment" and action!="ref-upload":ingress.clear_arm(user)
        if ingress and action=="ref-upload":
            pilot.draft(user,False);video_drafts.clear(user);ingress.arm(user,actor)
            return body("Отправьте одно фото или изображение файлом. Оригинал будет доступен для выбора, генерация не запустится.",photo=True)
        if ingress and cmd.name=="attachment":
            current=video_drafts.current(user,actor) if catalog and catalog.any_long else None
            if current:return video_draft_body(current,"В этом режиме доступны только текстовые промпты, вложение не добавлено.")
            result=ingress.native(user,actor,cmd.attachments)
            return body("Фото принято. Выберите его для переноса в общий аккаунт. Генерация не запущена.",[[button("Выбрать фото","ref-select:"+result["source_id"])]],photo=True)
        if cmd.name in ("/start","/menu"):
            pilot.draft(user,False)
            video_drafts.clear(user)
            return None
        if refs and action=="ref-list":
            video_drafts.clear(user)
            pilot.draft(user,False)
            values=refs.sources(user,actor,limit=6);selected=refs.selected(user,actor)
            text="Фото-рефы: выберите ранее загруженное своё фото. "+("Готовый перенос можно выбрать для видео @Image 1.\n" if video_refs else "Генерация с референсами пока закрыта.\n") if not edit_drafts else "Фото-рефы: выберите оригинал и добавьте готовый перенос в слоты редактирования.\n"
            rows=[[button("Загрузить фото","ref-upload")]] if ingress else []
            for item in values:
                text+=f'\n{item["filename"]} · {item["size_bytes"]//1024} КБ'
                rows.append([button("Выбрать "+item["filename"][:45],"ref-select:"+item["id"])])
            for item in selected:
                if item["state"] in ("pending","active","held"):rows.append([button("Продолжить перенос","ref-next:"+item["id"])])
                if edit_drafts and item["state"]=="complete":
                    rows.append([button("Добавить в слот "+item["id"][:8],"edit-add:"+item["id"])])
            if video_refs:
                rows.extend([[button("Видео по фото "+item["id"][:8],"video-ref-models:"+item["id"])] for item in selected if item["state"]=="complete"])
            if edit_drafts:rows.append([button("Слоты редактирования","edit-slots")])
            if selected:rows.append([button("Очистить выбор","ref-clear")])
            return body(text,rows,photo=True)
        if refs and action.startswith("ref-select:"):
            value=refs.select(user,actor,action.split(":",1)[1])
            return ref_body(refs.advance(user,actor,value["id"]) if value["state"] in ("pending","active","held") else value)
        if refs and action.startswith("ref-next:"):
            return ref_body(refs.advance(user,actor,action.split(":",1)[1]))
        if refs and action=="ref-clear":
            refs.clear(user,actor)
            return body("Выбор очищен. Исходные и уже перенесённые фото не удалены.",photo=True)
        if pilot.repeat_enabled and action.startswith("repeat-view:"):
            video_drafts.clear(user)
            source=action.split(":",1)[1]
            pilot.draft(user,False)
            v=pilot.repeat_availability(user,actor,source)
            if not v["can_repeat"]:return body("Повтор этой работы недоступен.",photo=True)
            return body(f"Повтор работы #{source}: можно рассчитать стоимость.",[[button("Рассчитать стоимость",f'repeat-quote:{source}:{v["source_revision"]}')]],photo=True)
        if pilot.repeat_enabled and action.startswith("repeat-quote:"):
            match=re.fullmatch(r"repeat-quote:([1-9][0-9]{0,9}):([0-9]{1,19})",action)
            if not match:raise PilotError(422,"invalid_body")
            source,revision=match.groups()
            video_drafts.clear(user)
            pilot.draft(user,False)
            return photo_body(pilot.repeat_quote(user,actor,source,int(revision)))
        if cmd.name=="/photo" or action=="photo":
            video_drafts.clear(user)
            active=pilot.active(user,actor)
            if active:return photo_body(active)
            pilot.draft(user,False)
            if catalog and catalog.any_photo_expansion:
                snapshot=pilot.catalog_choices(actor)
                rows=[[button(photo_names[v.local.canonical_model],"photo_model:"+v.local.canonical_model)] for v in snapshot.variants if v.local.kind=="image"]
                return body("Выберите модель фото." if rows else "Модели фото пока недоступны.",rows,photo=True)
            if catalog:
                snapshot,v=pilot.catalog_variant(actor)
                pilot.draft(user,True,variant_id=v.id,catalog_revision=snapshot.revision)
            else:pilot.draft(user,True)
            return body("Nano Banana 2 · 1K · 1:1 · 1 фото. Пришлите текстовый промпт одним сообщением (до 4000 символов). Сначала покажем цену.",photo=True)
        if action.startswith("photo_model:"):
            if not catalog or not catalog.any_photo_expansion:return body("Модель недоступна.",photo=True)
            model=action.split(":",1)[1]
            if model not in photo_names:return body("Модель недоступна.",photo=True)
            active=pilot.active(user,actor)
            if active:return photo_body(active)
            if model=="seedream/5-pro-text-to-image":
                pilot.draft(user,False)
                current=video_drafts.current(user,actor)
                if current and current["model_key"]==model and not current.get("video_ref_preparation_id"):return video_draft_body(current)
                return video_draft_body(video_drafts.begin(user,actor,cmd.timestamp,model))
            video_drafts.clear(user)
            snapshot,v=pilot.catalog_variant(actor,model)
            pilot.draft(user,True,model_key=model,variant_id=v.id,catalog_revision=snapshot.revision)
            return body(photo_names[model]+" · "+("2K" if model in GPT_MODELS else "1K")+" · 1:1 · 1 фото. Пришлите текстовый промпт одним сообщением (до "+str(v.max_prompt_chars)+" символов). Сначала покажем цену.",photo=True)
        if cmd.name=="/cancel":
            video_drafts.clear(user)
            pilot.draft(user,False)
            active=pilot.active(user,actor)
            if active and active["status"]=="quoted":return photo_body(pilot.cancel(user,actor,active["id"]))
            if active:return photo_body(active)
            return body("Черновик закрыт.",photo=True)
        if catalog and catalog.any_long:
            if catalog.any_video and (cmd.name=="/video" or action in ("video","video_choose")):
                active=pilot.active(user,actor)
                if active:return photo_body(active)
                pilot.draft(user,False)
                current=video_drafts.current(user,actor)
                if current and current["model_key"] in video_names and action!="video_choose":return video_draft_body(current)
                choices=[v for v in pilot.catalog_choices(actor).variants if v.local.kind=="video"]
                if len(choices)==1 and not current:return video_draft_body(video_drafts.begin(user,actor,cmd.timestamp,choices[0].local.canonical_model))
                rows=[[button(video_names[v.local.canonical_model],"video_model:"+v.local.canonical_model)] for v in choices]
                return body(("Выберите модель видео. При выборе новой модели текущий промпт будет очищен." if current else "Выберите модель видео.") if rows else "Модели видео пока недоступны.",rows,photo=True)
            if catalog.any_video and action.startswith("video_model:"):
                model=action.split(":",1)[1]
                if model not in video_names:raise PilotError(422,"invalid_body")
                active=pilot.active(user,actor)
                if active:return photo_body(active)
                pilot.draft(user,False)
                current=video_drafts.current(user,actor)
                if current and current["model_key"]==model and not current.get("video_ref_preparation_id"):return video_draft_body(current)
                return video_draft_body(video_drafts.begin(user,actor,cmd.timestamp,model))
            if action.startswith(("video_cancel:","video_reset:")):
                current=video_drafts.current(user,actor)
                if current is None or action.split(":",1)[1]!=current["draft_id"]:raise PilotError(409,"draft_conflict")
                if not video_drafts.clear(user,current["draft_id"]):raise PilotError(409,"draft_conflict")
                if action.startswith("video_reset:"):return video_draft_body(video_drafts.begin(user,actor,cmd.timestamp,current["model_key"],current.get("video_ref_preparation_id")))
                return body("Видео-черновик закрыт." if current["model_key"] in video_names else "Черновик фото закрыт.",photo=True)
            if action.startswith("video_done:"):
                fields=action.split(":")
                if len(fields)!=3 or not re.fullmatch(r"[0-9]{1,10}",fields[2]):raise PilotError(422,"invalid_body")
                return photo_body(video_drafts.finish(user,actor,fields[1],int(fields[2])))
            current,binding=video_drafts.current(user,actor,with_account=True) if cmd.name in ("text","attachment") else (None,None)
            if current:
                if cmd.name=="attachment":return video_draft_body(current,"В этом режиме доступны только текстовые промпты, вложение не добавлено.")
                v,warning=video_drafts.append(user,actor,cmd,verified_account=binding)
                return video_draft_body(v,warning)
        if cmd.name=="text" and pilot.draft(user):
            selected=pilot.draft_selection(user)
            if selected is None:return body("Выберите модель снова.",photo=True)
            model,variant,revision=selected
            quote=pilot.quote(user,actor,cmd.raw_text or cmd.value,revision,variant,native=True,model_key=model)
            pilot.draft(user,False)
            return photo_body(quote)
        if action.startswith(("photo_admit:","photo_status:","photo_cancel:")):
            method,ident=action.split(":",1)
            if not valid_uuid(ident):return body("Запрос недоступен.",photo=True)
            fn={"photo_admit":pilot.admit,"photo_status":pilot.status,"photo_cancel":pilot.cancel}[method]
            return photo_body(fn(user,actor,ident))
        return None
    def payment_native(who):
        if payment_demo:checkout.purchase_guard(who[0],who[1])
        active=checkout.active(who[0],who[1])
        if active:
            if active["checkout_url"]:
                rows=[[{"type":"link","text":"Оплатить","url":active["checkout_url"]}]]
            else:
                rows=[[{"type":"open_app","text":"Продолжить оплату","web_app":settings.bot_username,"payload":"canonical_payment_"+active["id"]}]]
            return {"text":"Продолжите пополнение. Новый счёт автоматически не создаётся.","attachments":[{"type":"inline_keyboard","payload":{"buttons":rows}}],"_canonical_reply":True}
        plans=checkout.plans(who[0],who[1])
        if not plans:return body("Пополнение пока недоступно.",payment=True)
        rows=[[{"type":"open_app","text":f'{plan["credits"]} кр. · {plan["price_rub_minor"]//100}.{plan["price_rub_minor"]%100:02d} ₽',"web_app":settings.bot_username,"payload":"canonical_pay_"+plan["plan_key"]}] for plan in plans[:20]]
        return body("Выберите пакет, чтобы открыть форму оплаты.",rows)
    def handle(cmd,who):
        actor_id=who[1];name=cmd.name
        action=cmd.value.removeprefix("apix:canonical:") if name=="callback" and cmd.value.startswith("apix:canonical:") else ""
        registration_mode=mode_for(actor_id)
        payment_available=payment_allowed(actor_id,registration_mode)
        if registration_for(actor_id) and (action=="register" or action.startswith("register-")):
            if action=="register":v=client.registration(actor_id)
            else:
                match=re.fullmatch(r"register-(status|confirm|cancel):([0-9a-f-]{36})",action)
                if not match:return body("Недоступно.")
                v=client.registration(actor_id,match[1],match[2])
            ident=v["challenge_id"]
            if v["state"]=="confirmed":
                current=client.me(actor_id)
                if not current.get("linked") or current.get("account_id")!=v["account_id"] or client.account_mode(actor_id)["mode"]!="max_only":raise CanonicalError()
                return body(f'Аккаунт APIX подключён. Общий баланс: {current["credits"]} кредитов.',registration_mode="max_only")
            if v["state"]=="pending":
                return body("Создать отдельный аккаунт APIX с нулевым балансом? Старый MAX баланс и Telegram аккаунт не переносятся. Если у вас есть APIX в Telegram, отмените и выберите привязку.",[[button("Подтвердить создание","register-confirm:"+ident)],[button("Проверить статус","register-status:"+ident),button("Отменить","register-cancel:"+ident)]],registration_mode="none",registration_enabled=True)
            return body("Запрос создания отменён или истёк.",registration_mode=registration_mode)

        if (name=="/topup" or action=="payment") and checkout:
            if not payment_available:return body("Пополнение недоступно для этого аккаунта. Новый счёт не создаётся.")
            try:return payment_native(who)
            except CanonicalError as error:
                return body("Пополнение недоступно. "+("Старый счёт MAX ещё не сверён." if getattr(error,"code",None)=="legacy_invoice_unresolved" else "Новый счёт не создаётся."),payment=True)
        if pilot and pilot.allowed(actor_id):
            try:
                result=photo_handle(cmd,who,action)
                if result is not None:return result
            except PhotoMediaError as error:
                return body("Сначала откройте «Фото-рефы» → «Загрузить фото»." if error.code=="upload_not_armed" else "Фото-реф недоступен. Проверьте выбор и продолжите вручную.",photo=True)
            except PilotError as error:
                message={"unlinked":"Сначала свяжите аккаунт Telegram.","active_intent":"Есть активный запуск. Проверьте его статус.","invalid_body":"Промпт или настройки не подходят. Проверьте черновик и точный @Image 1 для режима видео по фото." if video_refs else "Промпт или настройки не подходят. Проверьте черновик.","body_too_large":"Промпт слишком длинный.","insufficient_funds":"Недостаточно кредитов в общем аккаунте.","feed_revision_conflict":"Исходная работа изменилась или снята с публикации. Проверьте ленту.","draft_conflict":"Черновик изменился. Откройте свежий черновик или сбросьте промпт.","rate_limited":"Слишком много запросов. Подождите минуту и проверьте существующий статус; повторный запуск не отправляется автоматически."}.get(error.code,"Запуск или общий сервис недоступен. Проверьте статус.")
                return body(message,photo=True)
        if name in ("/start","/menu","/help"):
            available=bool(pilot and pilot.allowed(actor_id))
            return body("APIX · общий аккаунт. Привязка, баланс и общая лента. "+(("Пилот фото доступен после привязки и проверки каталога." if catalog else "Пилот Nano Banana 2 доступен после привязки.") if available else "Генерация закрыта.")+(" Тестовое пополнение: проверить доступность." if payment_available else " Покупки закрыты.")+" Старые MAX работы и баланс не перенесены.",photo=available,private_works=works_read and client.me(actor_id).get("linked") is True,payment=payment_available,registration_mode=registration_mode,registration_enabled=registration_for(actor_id))
        if name=="/balance" or action=="me":
            v=client.me(actor_id)
            text="Общий аккаунт не связан." if not v["linked"] else f'Общий баланс: {v["credits"]} кредитов.\nРеферальный баланс: {v["referral_balance_rub"]} ₽.'
            return body(text+f"\nСтарый баланс MAX (отдельно, не перенесён): {who[2]//100}.{who[2]%100:02d} кредитов. Только просмотр.",private_works=v["linked"],payment=payment_available,registration_mode=registration_mode,registration_enabled=registration_for(actor_id))
        if name=="/linkmax" or action=="link":return link_body(client.link(actor_id))
        if action and ":" in action:
            method,ident=action.split(":",1)
            if method in ("status","confirm","cancel") and UUID.fullmatch(ident):return link_body(client.link(actor_id,method,ident))
        if trend_read and (name=="/trends" or action=="trends"):
            values=trends.page(actor_id,6)
            text="Тренды · только просмотр.\n";rows=[]
            for item in values["items"]:
                text+=f'\n#{item["id"]} · {item["title"]} · {item["category_title"]}'
                rows.append([button("Подробнее #"+item["id"],"trend-view:"+item["id"])])
            return body(text+"\nПревью и следующие страницы в приложении.",rows)
        if trend_read and action.startswith("trend-view:"):
            value=trends.detail(actor_id,action.split(":",1)[1])
            return body(f'{value["title"]}\n{value["category_title"]}\n{value["description"]}\n♥ {value["likes"]} · Использований: {value["uses_count"]}\nПревью в приложении. Запуск недоступен.')
        if feed_write and action.startswith("like-view:"):
            work_id=action.split(":",1)[1]
            v=interactions.like(actor_id,work_id)
            return body(f'Работа #{work_id} · ♥ {v["likes_count"]}',[[button("Убрать лайк" if v["liked"] else "Поставить лайк",f'like-set:{work_id}:{0 if v["liked"] else 1}')]])
        if feed_write and action.startswith("like-set:"):
            match=re.fullmatch(r"like-set:([1-9][0-9]{0,18}):([01])",action)
            if match:
                work_id,desired=match.groups()
                v=interactions.like(actor_id,work_id,desired=="1")
                return body(f'Работа #{work_id} · ♥ {v["likes_count"]}',[[button("Убрать лайк" if v["liked"] else "Поставить лайк",f'like-set:{work_id}:{0 if v["liked"] else 1}')]])
        if works_read and (name=="/works" or action=="works"):
            values=interactions.works(actor_id,6)
            text="Мои работы в общем аккаунте.\n";rows=[]
            for item in values["items"]:
                work_id=item["work_id"]
                text+=f'\n#{work_id} · {item["model"]} · '+{"pending":"В очереди","processing":"В работе","done":"Готово","failed":"Ошибка"}[item["status"]]
                if feed_write and (item["can_publish"] or item["is_public"]):
                    rows.append([button("Публикация #"+work_id,"pub-view:"+work_id)])
            return body(text+"\nМедиа и следующие страницы доступны в приложении.",rows,private_works=True)
        if feed_write and works_read and action.startswith("pub-view:"):
            work_id=action.split(":",1)[1]
            owned=next((x for x in interactions.works(actor_id,6)["items"] if x["work_id"]==work_id),None)
            if owned is None:return body("Откройте свежий список своих работ или приложение.",private_works=True)
            v=interactions.publication(actor_id,work_id)
            text=f'Работа #{work_id} '+("опубликована." if v["published"] else "не опубликована.")
            if not (v["published"] or owned["can_publish"]):return body(text+" Публикация недоступна.",private_works=True)
            return body(text,[[button("Убрать из ленты" if v["published"] else "Опубликовать",f'pub-set:{work_id}:{0 if v["published"] else 1}:{v["revision"]}')]])
        if feed_write and works_read and action.startswith("pub-set:"):
            match=re.fullmatch(r"pub-set:([1-9][0-9]{0,18}):([01]):([0-9]{1,19})",action)
            if match:
                work_id,desired,revision=match.groups()
                v=interactions.publication(actor_id,work_id,desired=="1",int(revision))
                return body(f'Работа #{work_id} '+("опубликована." if v["published"] else "убрана из ленты."),private_works=True)
        if name=="/feed" or action=="feed":
            values=client.feed(actor_id,10)
            can_repeat=bool(pilot and pilot.repeat_enabled and pilot.allowed(actor_id))
            text="Общая лента.\n" if feed_write or can_repeat else "Общая лента — только просмотр.\n"
            linked=(feed_write or works_read or can_repeat) and client.me(actor_id).get("linked") is True
            can_like=feed_write and linked
            rows=[]
            for item in values["items"]:
                text+=f'\n#{item["id"]} · {item["model"]} · {"Фото" if item["kind"]=="image" else "Видео"} · ♡ {item["likes"]}'
                if len(rows)<6 and linked:
                    buttons=[]
                    if can_like:buttons.append(button("Реакция #"+item["id"],"like-view:"+item["id"]))
                    if can_repeat and item["kind"]=="image" and item["model"]=="nano-banana-2":buttons.append(button("Проверить повтор #"+item["id"],"repeat-view:"+item["id"]))
                    if buttons:rows.append(buttons)
            return body(text+"\nМедиа и следующие страницы доступны в приложении.",rows,private_works=linked)
        return body("Действие недоступно в текущем режиме.")
    @app.post("/api/max/webhook")
    async def webhook(request:Request,x_max_bot_api_secret:str=Header(default="",alias="X-Max-Bot-Api-Secret")):
        if not hmac.compare_digest(x_max_bot_api_secret.encode(),settings.webhook_secret.encode()):raise HTTPException(401,"Invalid webhook secret")
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>256*1024:raise HTTPException(413,"Update too large")
        try:data=json.loads(raw)
        except ValueError:raise HTTPException(400,"Invalid update") from None
        if not isinstance(data,dict):raise HTTPException(400,"Invalid update")
        cmd=parse_command(data,native=True,canonical=True)
        if cmd is None:return {"ok":True,"queued":False}
        def dispatch():
            try:who=authorize(cmd.identity)
            except HTTPException:return {"ok":True,"queued":False}
            # Claim and commit before remote HTTP. An uncertain claim cannot replay
            # a link operation; user can open another explicit status/launch.
            with store.transaction() as s:
                claimed=s.scalar(store.insert(BotReply).values(event_key=cmd.event_key,max_user_id=who[1],payload={"_canonical_reply":True},status="canonical_claim",callback_id=cmd.callback_id,created_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=[BotReply.event_key]).returning(BotReply.id))
            if claimed is None:return {"ok":True,"queued":False}
            try:payload=handle(cmd,who)
            except CanonicalError as error:payload=body("Слишком много запросов. Подождите минуту и проверьте существующий статус." if error.status==429 else "Общий сервис временно недоступен. Проверьте статус или повторите действие вручную.")
            with store.transaction() as s:
                blocked=s.scalar(select(User.is_blocked).where(User.id==who[0]))
                s.execute(update(BotReply).where(BotReply.id==claimed,BotReply.status=="canonical_claim").values(payload=payload if blocked is False else {},status="pending" if blocked is False else "cancelled"))
            return {"ok":True,"queued":blocked is False}
        return await run_in_threadpool(dispatch)
    dist=Path(__file__).resolve().parents[2]/"artflow"/"webapp"/"dist"
    if dist.is_dir():app.mount("/app",StaticFiles(directory=dist,html=True),name="miniapp")
    return app
