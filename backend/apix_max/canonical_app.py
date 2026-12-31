"""Isolated canonical read mode: no legacy mutation routes are mounted."""
import hmac
import json
from datetime import datetime,timezone
from pathlib import Path
from fastapi import Depends,FastAPI,Header,HTTPException,Query,Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select,update
from pydantic import BaseModel,Field
from .auth import verify_launch,InvalidLaunch
from .bot import parse_command
from .db import User,BotReply
from .canonical_client import CanonicalError,UUID

class MediaRead(BaseModel):
    handle:str=Field(min_length=1,max_length=4096)

def create_read_app(settings,store,client,owner_max_id=None):
    app=FastAPI(title="APIX MAX canonical read",docs_url=None,redoc_url=None,openapi_url=None)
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
    @app.middleware("http")
    async def no_cache(request,call_next):
        result=await call_next(request)
        if request.url.path.startswith("/api/"):
            result.headers["Cache-Control"]="no-store"
            result.headers["Referrer-Policy"]="no-referrer"
        return result
    @app.on_event("shutdown")
    def shutdown():client.close()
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
        return {**view,"mode":"canonical_read","legacy_max_credits_minor":who[2],"legacy_max_debt_minor":who[3]}
    @app.post("/api/v1/canonical/links/challenges")
    def begin(who=Depends(actor)):return safe_call(client.link,who[1])
    @app.get("/api/v1/canonical/links/challenges/{ident}")
    def status(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"status",ident)
    @app.post("/api/v1/canonical/links/challenges/{ident}/confirm")
    def confirm(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"confirm",ident)
    @app.post("/api/v1/canonical/links/challenges/{ident}/cancel")
    def cancel(ident:str,who=Depends(actor)):return safe_call(client.link,who[1],"cancel",ident)
    @app.get("/api/v1/canonical/feed")
    def feed(limit:int=Query(default=20,ge=1,le=50),cursor:str|None=Query(default=None,max_length=2048),who=Depends(actor)):
        return safe_call(client.feed,who[1],limit,cursor)
    @app.post("/api/v1/canonical/media")
    async def media(request:Request,who=Depends(actor)):
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>8192:raise HTTPException(413,"Request too large")
        try:body=MediaRead.model_validate_json(raw)
        except (ValueError,TypeError):raise HTTPException(400,"Invalid media request") from None
        file,mime,size=await run_in_threadpool(safe_call,client.media,who[1],body.handle)
        def chunks():
            while True:
                block=file.read(65536)
                if not block:break
                yield block
        return StreamingResponse(chunks(),media_type=mime,background=BackgroundTask(file.close),headers={"Content-Length":str(size),"X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox"})
    def button(label,payload):return {"type":"callback","text":label,"payload":"apix:canonical:"+payload}
    def body(text,rows=(),pairing=False):
        menu=[[button("Связать аккаунт","link"),button("Баланс","me")],[button("Лента","feed")],[{"type":"open_app","text":"Открыть приложение","web_app":settings.bot_username}]]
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
        return body(text,rows,pairing=bool(code))
    def handle(cmd,who):
        actor_id=who[1];name=cmd.name
        action=cmd.value.removeprefix("apix:canonical:") if name=="callback" and cmd.value.startswith("apix:canonical:") else ""
        if name in ("/start","/menu","/help"):return body("APIX · общий аккаунт. Пока только привязка, баланс и просмотр общей ленты. Покупки и генерация закрыты. Старые MAX работы и баланс не перенесены.")
        if name=="/balance" or action=="me":
            v=client.me(actor_id)
            text="Общий аккаунт не связан." if not v["linked"] else f'Общий баланс: {v["credits"]} кредитов.\nРеферальный баланс: {v["referral_balance_rub"]} ₽.'
            return body(text+f"\nСтарый баланс MAX (отдельно, не перенесён): {who[2]//100}.{who[2]%100:02d} кредитов. Только просмотр.")
        if name=="/linkmax" or action=="link":return link_body(client.link(actor_id))
        if action and ":" in action:
            method,ident=action.split(":",1)
            if method in ("status","confirm","cancel") and UUID.fullmatch(ident):return link_body(client.link(actor_id,method,ident))
        if name=="/feed" or action=="feed":
            values=client.feed(actor_id,10)
            text="Общая лента — только просмотр.\n"
            for item in values["items"]:text+=f'\n#{item["id"]} · {item["model"]} · {"Фото" if item["kind"]=="image" else "Видео"} · ♡ {item["likes"]}'
            return body(text+"\nМедиа и следующие страницы доступны в приложении.")
        return body("Действие недоступно в режиме просмотра. Покупки, генерации, публикации, реакции, повторы и админка закрыты.")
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
            except CanonicalError:payload=body("Общий сервис временно недоступен. Проверьте статус или повторите действие вручную.")
            with store.transaction() as s:
                blocked=s.scalar(select(User.is_blocked).where(User.id==who[0]))
                s.execute(update(BotReply).where(BotReply.id==claimed,BotReply.status=="canonical_claim").values(payload=payload if blocked is False else {},status="pending" if blocked is False else "cancelled"))
            return {"ok":True,"queued":blocked is False}
        return await run_in_threadpool(dispatch)
    dist=Path(__file__).resolve().parents[2]/"artflow"/"webapp"/"dist"
    if dist.is_dir():app.mount("/app",StaticFiles(directory=dist,html=True),name="miniapp")
    return app
