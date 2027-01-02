"""Mount only the reviewed owner read/link surface alongside independent MAX."""
import os
import re
from datetime import datetime,timezone
from sqlalchemy import select,update
from .db import User,BotReply
from .canonical_client import CanonicalError
from .bot_flow import app_button,body,home_button
from fastapi import APIRouter
from fastapi.routing import APIRoute
from .canonical_client import CanonicalClient, Config

ROUTES={
    ("/api/v1/canonical/me","GET"),
    ("/api/v1/canonical/feed","GET"),
    ("/api/v1/canonical/media","POST"),
    ("/api/v1/canonical/links/challenges","POST"),
    ("/api/v1/canonical/links/challenges/{ident}","GET"),
    ("/api/v1/canonical/links/challenges/{ident}/confirm","POST"),
    ("/api/v1/canonical/links/challenges/{ident}/cancel","POST"),
}


def preview_configuration(store,context,client,owner,env=os.environ,*,all_requested=False):
    if any(key.startswith("APIX_MAX_CANONICAL_") and key.endswith("_ENABLED")
           and key not in ("APIX_MAX_CANONICAL_PREVIEW_ENABLED","APIX_MAX_CANONICAL_PREVIEW_ALL_ENABLED") and value=="1" for key,value in env.items()):
        raise ValueError("Read preview cannot coexist with other canonical gates")
    all_enabled=all_requested or env.get("APIX_MAX_CANONICAL_PREVIEW_ALL_ENABLED")=="1"
    injected=client is not None or owner is not None or all_requested
    if injected:
        if env.get("APIX_MAX_CANONICAL_PREVIEW_ENABLED")=="1" or client is None or store.engine.dialect.name!="sqlite" or all_enabled!=all_requested:
            raise ValueError("Synthetic read preview requires explicit isolated client")
    else:
        raw=env.get("APIX_MAX_CANONICAL_PREVIEW_OWNER_MAX_ID","")
        if env.get("APIX_MAX_CANONICAL_PREVIEW_ENABLED")!="1" or context is None:
            raise ValueError("Read preview requires dedicated approved preprod context")
        if all_enabled:
            if raw:raise ValueError("General read and individual preview are mutually exclusive")
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,18}",raw):raise ValueError("Read preview requires explicit owner")
            owner=int(raw)
    if all_enabled:
        if owner is not None:raise ValueError("General read must not have a conflicting individual scope")
    elif type(owner) is not int or not 1<=owner<2**63 or context is not None and owner!=context.owner_max_id:
        raise ValueError("Invalid read preview owner scope")
    return owner,client if injected else CanonicalClient(Config.from_env(env))


def mount_owner_read_preview(app,settings,store,client,owner):
    from .canonical_app import create_read_app
    read=create_read_app(settings,store,client,owner_max_id=owner)
    router=APIRouter()
    found=set()
    for route in read.routes:
        if not isinstance(route,APIRoute):continue
        keys={(route.path,method) for method in route.methods}
        if keys and keys<=ROUTES:
            router.routes.append(route)
            found.update(keys)
    if found!=ROUTES:
        client.close()
        raise RuntimeError("Canonical read preview route inventory changed")
    app.include_router(router)
    app.add_event_handler("shutdown",client.close)


def shared_feed_command(command):
    return command.name=="/feed" or command.name=="callback" and (
        command.value=="apix:menu:feed" or command.value.startswith("apix:content:feed:"))


def shared_feed_reply(store,client,username,command):
    """Claim the authenticated native event before remote GET; no local debit or canonical write."""
    with store.transaction() as session:
        user=store.get_or_create(session,command.identity,referral_enabled=False,referral_risk_enabled=False)
        if user.is_blocked:return {"ok":True,"queued":False}
        user_id,actor_id=user.id,user.max_user_id
        claimed=session.scalar(store.insert(BotReply).values(event_key=command.event_key,max_user_id=actor_id,
            payload={},status="shared_feed_claim",callback_id=command.callback_id,created_at=datetime.now(timezone.utc))
            .on_conflict_do_nothing(index_elements=[BotReply.event_key]).returning(BotReply.id))
    if claimed is None:return {"ok":True,"queued":False}
    try:
        page=client.feed(actor_id,10)
        lines=["🌐 Общая лента"]
        for item in page["items"]:
            lines.append(f'#{item["id"]} · {item["model"]} · {"Фото" if item["kind"]=="image" else "Видео"} · ♡ {item["likes"]}')
        text="\n".join(lines)+"\nФото, видео и следующие страницы в приложении."
    except CanonicalError:
        text="Общая лента временно недоступна. Откройте её ещё раз."
    payload=body(text,[[app_button(username,"Открыть общую ленту","feed")],[home_button()]],username,append_app=False)
    with store.transaction() as session:
        blocked=session.scalar(select(User.is_blocked).where(User.id==user_id))
        session.execute(update(BotReply).where(BotReply.id==claimed,BotReply.status=="shared_feed_claim").values(
            payload=payload if blocked is False else {},status="pending" if blocked is False else "cancelled"))
    return {"ok":True,"queued":blocked is False}
