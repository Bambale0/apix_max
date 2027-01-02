"""Mount only the reviewed owner read/link surface alongside independent MAX."""
import os
import re
from datetime import datetime,timezone
from sqlalchemy import select,update
from .db import User,BotReply
from .canonical_client import CanonicalError
from .bot_flow import app_button,body,home_button,button
from .shared_feed_card import MARKER,marker_valid,page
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
        command.value=="apix:menu:feed" or command.value.startswith("apix:content:feed:") or
        command.value.startswith("apix:sharedfeed:"))


def shared_feed_reply(store,client,username,command):
    """Claim the authenticated native event before remote GET; read-only navigation."""
    cursor=None;previous_id=None;invalid=False
    with store.transaction() as session:
        user=store.get_or_create(session,command.identity,referral_enabled=False,referral_risk_enabled=False)
        if user.is_blocked:return {"ok":True,"queued":False}
        user_id,actor_id=user.id,user.max_user_id
        if command.name=="callback" and command.value.startswith("apix:sharedfeed:"):
            match=re.fullmatch(r"apix:sharedfeed:(next|prev):([1-9][0-9]{0,9})",command.value)
            if not match:invalid=True
            else:
                prior=session.scalar(select(BotReply).where(BotReply.id==int(match[2]),
                    BotReply.max_user_id==actor_id,BotReply.status=="sent"))
                state=prior.payload.get(MARKER) if prior else None
                if not marker_valid(state):invalid=True
                elif match[1]=="next":
                    cursor=state["next_cursor"]
                    previous_id=prior.id if cursor is not None else None
                elif state["previous_id"] is None:invalid=True
                else:
                    back=session.scalar(select(BotReply).where(BotReply.id==state["previous_id"],
                        BotReply.max_user_id==actor_id,BotReply.status=="sent"))
                    previous=back.payload.get(MARKER) if back else None
                    if not marker_valid(previous):invalid=True
                    else:cursor=previous["cursor"];previous_id=previous["previous_id"]
        claimed=session.scalar(store.insert(BotReply).values(event_key=command.event_key,max_user_id=actor_id,
            payload={},status="shared_feed_claim",callback_id=command.callback_id,created_at=datetime.now(timezone.utc))
            .on_conflict_do_nothing(index_elements=[BotReply.event_key]).returning(BotReply.id))
    if claimed is None:return {"ok":True,"queued":False}
    rows=[[button("🔥 Открыть ленту","apix:menu:feed")],
          [app_button(username,"Открыть в приложении","feed")],[home_button()]]
    marker=None
    if invalid:text="Эта кнопка устарела. Открой ленту заново."
    else:
        try:
            cursor,result=page(client,actor_id,cursor)
            if not result["items"] and cursor is not None:
                cursor,result=page(client,actor_id,None);previous_id=None
            if not result["items"]:text="🔥 Лента\n\nПока нет готовых публичных работ."
            else:
                item=result["items"][0]
                text=(f'🔥 Лента · #{item["id"]}\n🎨 {item["model"]}\n'
                      f'{"🖼 Фото" if item["kind"]=="image" else "🎬 Видео"}\n\n'
                      f'❤️ {item["likes"]}   📤 {item["shares"]}\n'
                      f'🔥 Повторов: {item["repeat_count"]}\n────────────\n'
                      'Если медиа недоступно в чате, открой ленту в приложении.')
                nav=[]
                if previous_id is not None:nav.append(button("⬅️",f"apix:sharedfeed:prev:{claimed}"))
                nav.append(button("➡️",f"apix:sharedfeed:next:{claimed}"))
                rows=[nav,[app_button(username,"Открыть в приложении","feed")],
                      [button("📚 Библиотека промптов","apix:menu:library"),home_button()]]
                slot=client.public_feed_slot(actor_id,item["id"],item["media"][0]["handle"],item["kind"])
                marker={"cursor":cursor,"next_cursor":result["next_cursor"],"previous_id":previous_id,"card_id":item["id"],"slot":slot,"kind":item["kind"]}
        except CanonicalError:
            text="Общая лента временно недоступна. Откройте её ещё раз."
            rows=[[button("🔥 Открыть ленту","apix:menu:feed")],[app_button(username,"Открыть в приложении","feed")],[home_button()]]
    payload=body(text,rows,username,append_app=False)
    if marker:payload[MARKER]=marker
    with store.transaction() as session:
        blocked=session.scalar(select(User.is_blocked).where(User.id==user_id))
        session.execute(update(BotReply).where(BotReply.id==claimed,BotReply.status=="shared_feed_claim").values(
            payload=payload if blocked is False else {},status="pending" if blocked is False else "cancelled"))
    return {"ok":True,"queued":blocked is False}
