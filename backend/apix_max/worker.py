"""Explicit one-shot drain of user-requested MAX replies.

Never started by the ASGI app. External sends are disabled by default.
An uncertain send is never retried automatically.
"""
from datetime import datetime, timedelta, timezone
import os
import time
import httpx
from sqlalchemy import select, update
from .app import Settings
from .db import BotReply, BotDispatchGate, Store, User
from .card_preview import prepare, revalidate, unavailable
from .canonical_native_payment import NOTICE, WAIT, BACKOFF, NoticeHeld, prepare_waiting, render_notice, demo_checkout, scrub

MAX_API = "https://platform-api2.max.ru"
REPLY_TTL = timedelta(minutes=5)

class ExpiredReply(RuntimeError):pass
class CancelledReply(RuntimeError):pass


def drain_once(store: Store, client: httpx.Client, *, token: str, enabled: bool = False, preview_transport=None, canonical_only=False, canonical_checkout=None) -> str:
    if not enabled:
        return "disabled"
    if canonical_only and canonical_checkout is not None:
        # Do not make a signed status read delay an ordinary user-requested
        # reply (particularly the immediate payment/email acknowledgement).
        with store.transaction() as s:
            pending=s.scalar(select(BotReply.id).where(BotReply.status=="pending",BotReply.payload["_canonical_reply"].as_boolean().is_(True)).limit(1))
        if pending is None:prepare_waiting(store,canonical_checkout)
    with store.transaction() as session:
        query=select(BotReply).where(BotReply.status == "pending")
        if canonical_only:query=query.where(BotReply.payload["_canonical_reply"].as_boolean().is_(True))
        else:query=query.where(BotReply.payload["_canonical_reply"].as_boolean().is_not(True))
        candidate = session.scalar(query
                                   .order_by(BotReply.id).limit(1))
        if candidate is None:
            return "idle"
        created = candidate.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        now=datetime.now(timezone.utc)
        state = "expired" if now - created > REPLY_TTL else "sending"
        if state=="sending":
            user=session.scalar(select(User).where(User.max_user_id==candidate.max_user_id))
            if user is None or user.is_blocked:state="cancelled"
            else:
                session.execute(store.insert(BotDispatchGate).values(max_user_id=candidate.max_user_id,not_before=now).on_conflict_do_nothing(index_elements=[BotDispatchGate.max_user_id]))
                gate=session.scalar(update(BotDispatchGate).where(BotDispatchGate.max_user_id==candidate.max_user_id,
                    BotDispatchGate.not_before<=now).values(not_before=now+timedelta(milliseconds=510)).returning(BotDispatchGate.max_user_id))
                if gate is None:return "rate_limited"
        result = session.scalar(update(BotReply).where(
            BotReply.id == candidate.id, BotReply.status == "pending"
        ).values(status=state).returning(BotReply.id))
        if result is None:
            return "busy"
        reply_id, uid, payload, callback_id = candidate.id, candidate.max_user_id, dict(candidate.payload), candidate.callback_id
        # A visible short-lived link code is scrubbed from durable storage at claim,
        # even if the send is subsequently ambiguous or expires.
        pairing=payload.pop("_canonical_pairing",False);payload.pop("_canonical_reply",None)
        payment_notice=payload.pop(NOTICE,None)
        if pairing:session.execute(update(BotReply).where(BotReply.id==reply_id).values(payload={"redacted":True,"_canonical_reply":True}))
    if state != "sending":
        return state
    # The claim commits before the network call. Crash/timeout = sending/unknown,
    # never silently requeue: MAX doesn't document a send idempotency key.
    final_state = "unknown"
    # The internal claim is always stripped, even with native transport off.
    # A card may be withdrawn between webhook admission and upload/send.
    expires=created+REPLY_TTL
    fallback,claim=prepare(store,uid,payload,preview_transport,expires=expires)
    media=claim[2] if claim else ()
    def post(out):
        if datetime.now(timezone.utc)>expires:raise ExpiredReply()
        with store.transaction() as s:
            if s.scalar(select(User.id).where(User.max_user_id==uid,User.is_blocked.is_(False))) is None:raise CancelledReply()
        if payment_notice is not None:
            if not canonical_only:raise CancelledReply()
            out=render_notice(store,canonical_checkout,uid,payment_notice)
            if out is None:raise CancelledReply()
        if callback_id:
            return client.post(MAX_API+"/answers",params={"callback_id":callback_id},headers={"Authorization":token},json={"message":out},follow_redirects=False)
        return client.post(MAX_API+"/messages",params={"user_id":uid},headers={"Authorization":token},json=out,follow_redirects=False)
    try:
        if datetime.now(timezone.utc)>expires:
            final_state="expired"
        else:
            # Newly uploaded media needs processing time on MAX. The paused
            # attempt stays within the claimed reply TTL and is checked again.
            if media:time.sleep(2)
            if not revalidate(store,uid,claim,expires=expires):
                fallback=unavailable();media=()
            delivered={**fallback,"attachments":[*media,*fallback.get("attachments",[])]} if media else fallback
            if media:
                delivered["text"]=delivered["text"].replace("Превью работы откроется в приложении.","Работу также можно открыть в приложении.")
            response=post(delivered)
            # Only documented explicit non-delivery allows retry/fallback.
            # A timeout, 5xx or malformed acknowledgement is never retried.
            def known_media_error(r):
                if r.status_code==415:return "unsupported"
                if r.status_code!=400:return None
                try:
                    err=r.json()
                    if isinstance(err,dict) and err.get("code")=="attachment.not.ready" and err.get("message")=="Key: errors.process.attachment.file.not.processed":return "not_ready"
                except ValueError:pass
                return None
            if media and known_media_error(response)=="not_ready" and datetime.now(timezone.utc)+timedelta(seconds=3)<=expires:
                time.sleep(3)
                if revalidate(store,uid,claim,expires=expires):
                    response=post(delivered) # exact same tokens; never upload again
                else:
                    response=post(unavailable());media=()
            if media and known_media_error(response) and datetime.now(timezone.utc)<=expires:
                if not revalidate(store,uid,claim,expires=expires):fallback=unavailable()
                response=post(fallback)
            if response.is_success:
                data=response.json()
                if callback_id:
                    if isinstance(data,dict) and data.get("success") is True:final_state="sent"
                else:
                    message=data.get("message",{}) if isinstance(data,dict) else {}
                    body=message.get("body",{}) if isinstance(message,dict) else {}
                    recipient=message.get("recipient",{}) if isinstance(message,dict) else {}
                    if (isinstance(body,dict) and isinstance(body.get("mid"),str) and body["mid"] and
                        isinstance(recipient,dict) and recipient.get("user_id") in (None,uid) and recipient.get("chat_type") in (None,"dialog")):
                        final_state="sent"
            elif 400<=response.status_code<500 and response.status_code not in (408,429):
                final_state="rejected"
    except NoticeHeld:final_state=WAIT
    except ExpiredReply:final_state="expired"
    except CancelledReply:final_state="cancelled"
    except (httpx.HTTPError,ValueError):
        pass
    with store.transaction() as session:
        session.execute(update(BotReply).where(
            BotReply.id == reply_id, BotReply.status == "sending"
        ).values(**({"status":WAIT,"created_at":datetime.now(timezone.utc)+BACKOFF} if final_state==WAIT else {"status":final_state})))
    return final_state


def main():
    if os.environ.get("MAX_ENABLE_BOT_SENDS") != "1":
        print("MAX sending disabled")
        return
    settings = Settings.from_env()
    store = Store(settings.database_url)
    with httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0), follow_redirects=False) as client:
        from .canonical_client import enabled
        canonical=enabled();checkout=demo_checkout(store,os.environ) if canonical else None
        try:
            if checkout is not None:scrub(store)
            print(drain_once(store, client, token=settings.bot_token, enabled=True,canonical_only=canonical,canonical_checkout=checkout))
        finally:
            if checkout is not None:checkout.client.close()


if __name__ == "__main__":
    main()
