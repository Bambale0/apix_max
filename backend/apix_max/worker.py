"""Explicit one-shot drain of user-requested MAX replies.

Never started by the ASGI app. External sends are disabled by default.
An uncertain send is never retried automatically.
"""
from datetime import datetime, timedelta, timezone
import os
import httpx
from sqlalchemy import select, update
from .app import Settings
from .db import BotReply, Store

MAX_API = "https://platform-api2.max.ru"
REPLY_TTL = timedelta(minutes=5)


def drain_once(store: Store, client: httpx.Client, *, token: str, enabled: bool = False) -> str:
    if not enabled:
        return "disabled"
    with store.transaction() as session:
        candidate = session.scalar(select(BotReply).where(BotReply.status == "pending")
                                   .order_by(BotReply.id).limit(1))
        if candidate is None:
            return "idle"
        created = candidate.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        state = "expired" if datetime.now(timezone.utc) - created > REPLY_TTL else "sending"
        result = session.scalar(update(BotReply).where(
            BotReply.id == candidate.id, BotReply.status == "pending"
        ).values(status=state).returning(BotReply.id))
        if result is None:
            return "busy"
        reply_id, uid, payload = candidate.id, candidate.max_user_id, candidate.payload
    if state == "expired":
        return state
    # The claim commits before the network call. Crash/timeout = sending/unknown,
    # never silently requeue: MAX doesn't document a send idempotency key.
    final_state = "unknown"
    try:
        response = client.post(MAX_API + "/messages", params={"user_id": uid},
                               headers={"Authorization": token}, json=payload)
        if response.is_success:
            data = response.json()
            message = data.get("message", {}) if isinstance(data, dict) else {}
            body = message.get("body", {}) if isinstance(message, dict) else {}
            if isinstance(body, dict) and isinstance(body.get("mid"), str) and body["mid"]:
                final_state = "sent"
        elif 400 <= response.status_code < 500 and response.status_code not in (408, 429):
            final_state = "rejected"
    except (httpx.HTTPError, ValueError):
        pass
    with store.transaction() as session:
        session.execute(update(BotReply).where(
            BotReply.id == reply_id, BotReply.status == "sending"
        ).values(status=final_state))
    return final_state


def main():
    if os.environ.get("MAX_ENABLE_BOT_SENDS") != "1":
        print("MAX sending disabled")
        return
    settings = Settings.from_env()
    store = Store(settings.database_url)
    with httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0), follow_redirects=False) as client:
        print(drain_once(store, client, token=settings.bot_token, enabled=True))


if __name__ == "__main__":
    main()
