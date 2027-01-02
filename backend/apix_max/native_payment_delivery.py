"""Durable, owner-scoped chat delivery for user-requested payment updates.

No bank requests here. The payment worker publishes only its verified view;
the ordinary MAX reply worker still owns the one-shot external send claim.
Neither a crash nor an uncertain MAX send can create another bank invoice.
"""
import hashlib
import os
from sqlalchemy import and_, or_, select, update
from .db import BotReply, PaymentInvoice, User
from .payment_runtime import checkout_url,TbankRuntime
from .payments import now, utc, uuid_string

MARKER = "_native_payment_notice"
WAIT = "payment_wait"
FINAL = ("paid", "failed", "cancelled", "expired", "refunded")


def _marker(invoice_id, kind):
    return {"invoice_id": invoice_id, "kind": kind}


def request_notices(store, session, user, invoice):
    """Call in the same transaction as the native admission or active lookup."""
    if not invoice["active"]:
        return
    kinds = ("final",) if invoice.get("checkout_url") else ("checkout", "final")
    for kind in kinds:
        event_key = hashlib.sha256(
            f"native-payment:{invoice['id']}:{kind}".encode()
        ).hexdigest()
        session.execute(store.insert(BotReply).values(
            event_key=event_key, max_user_id=user.max_user_id, callback_id=None,
            payload={MARKER: _marker(invoice["id"], kind)}, status=WAIT,
            created_at=now(),
        ).on_conflict_do_nothing(index_elements=[BotReply.event_key]))


def checkout_payload(invoice, text=None, *, direct=False):
    """Only call with a server-view URL that passed the provider allowlist."""
    return {
        "text": text or (
            "Счёт готов. Нажмите «Оплатить», чтобы открыть защищённую форму.\n"
            f"{invoice['price_rub_minor']//100}.{invoice['price_rub_minor']%100:02d} ₽"
        ),
        "attachments": [{"type": "inline_keyboard", "payload": {"buttons": [[
            {"type": "link", "text": "Оплатить", "url": invoice["checkout_url"]}
        ]]}}],
        MARKER: {**_marker(invoice["id"], "checkout"), "direct": direct},
    }


def final_payload(invoice):
    status = invoice["status"]
    if status == "paid":
        credits = invoice["credits_minor"]
        text = f"Оплата подтверждена. Пополнение: {credits//100}.{credits%100:02d} кр."
    else:
        text = {
            "failed": "Оплата не прошла.",
            "cancelled": "Счёт отменён.",
            "expired": "Срок создания счёта истёк.",
            "refunded": "Платёж возвращён.",
        }[status]
    return {"text": text, MARKER: {**_marker(invoice["id"], "final"), "status": status}}


def publish_ready(store, service, *, limit=100):
    """Release waiting notices after the ordinary provider worker reconciles.

    A deterministic event key and WAIT CAS mean repeated runs, including a
    restart after provider commit, cannot enqueue another logical notice.
    Use a fresh queue timestamp at readiness, not the original click time.
    """
    if not service.enabled:
        return 0
    stamp = now()
    with store.transaction() as s:
        marker = BotReply.payload[MARKER]
        rows = s.execute(select(BotReply, PaymentInvoice, User)
            .join(PaymentInvoice, PaymentInvoice.id == marker["invoice_id"].as_string())
            .join(User, and_(User.id == PaymentInvoice.user_id, User.max_user_id == BotReply.max_user_id))
            .where(BotReply.status == WAIT, PaymentInvoice.provider == service.provider,
                PaymentInvoice.merchant_ref == service.merchant_ref,
                or_(User.is_blocked.is_(True),
                    and_(marker["kind"].as_string() == "checkout",
                        or_(and_(PaymentInvoice.status == "awaiting_payment", PaymentInvoice.checkout_url.is_not(None)),
                            PaymentInvoice.active.is_(False), PaymentInvoice.expires_at <= stamp)),
                    and_(marker["kind"].as_string() == "final", PaymentInvoice.active.is_(False))))
            .order_by(BotReply.id).limit(limit)).all()
        released = 0
        for reply, row, user in rows:
            kind = reply.payload[MARKER]["kind"]
            view = service.view(row)
            payload = None
            if not user.is_blocked:
                if kind == "checkout" and view["checkout_url"]:
                    payload = checkout_payload(view)
                elif kind == "final" and not view["active"] and view["status"] in FINAL:
                    payload = final_payload(view)
            if kind=="checkout" and payload is None and not user.is_blocked and row.active and utc(row.expires_at)>stamp:
                # Review/config can change while the original signed Init
                # candidate remains private. Wait for a verified current link.
                continue
            result = s.scalar(update(BotReply).where(BotReply.id == reply.id, BotReply.status == WAIT)
                .values(status="pending" if payload else "ignored",
                    payload=payload if payload else {}, created_at=stamp).returning(BotReply.id))
            if result and payload:
                released += 1
        return released


def current_message(session, uid, payload, *, tbank_runtime=None):
    """Strip internal metadata and reject stale/foreign queued payment links.

    The URL was allowlisted by the provider service at materialization;
    it must still be identical to its own active, unexpired invoice URL.
    The public payload never contains the internal invoice identifier.
    """
    marker = payload.get(MARKER)
    if marker is None:
        return payload
    if not isinstance(marker, dict) or not uuid_string(marker.get("invoice_id")):
        return None
    row = session.scalar(select(PaymentInvoice).join(User, User.id == PaymentInvoice.user_id)
        .where(PaymentInvoice.id == marker["invoice_id"], User.max_user_id == uid, User.is_blocked.is_(False)))
    if not row:
        return None
    if marker.get("kind") == "checkout":
        if row.provider=="tbank":
            config=tbank_runtime if tbank_runtime is not None else TbankRuntime.from_env(os.environ)
            url=checkout_url(row.checkout_url,config.checkout_hosts) if row.merchant_ref==config.merchant_ref else None
        else:url=checkout_url(row.checkout_url)
        if not (row.active and row.status == "awaiting_payment" and row.external_id and utc(row.expires_at) > now() and url):
            if marker.get("direct") is not True:
                return None
            if not row.active and row.status in FINAL:
                notice = final_payload({"id": row.id, "status": row.status, "credits_minor": row.credits_minor})
                return {key: value for key, value in notice.items() if key != MARKER}
            return {"text": "Ссылка на этот счёт больше недоступна. Состояние оплаты проверяется автоматически."}
        # The exact attachment generated by the server, not a URL in text.
        expected = [{"type": "inline_keyboard", "payload": {"buttons": [[{"type": "link", "text": "Оплатить", "url": url}]]}}]
        if payload.get("attachments") != expected:
            return None
    elif marker.get("kind") == "final":
        if row.active or row.status not in FINAL or row.status != marker.get("status"):
            return None
    else:
        return None
    return {key: value for key, value in payload.items() if key != MARKER}
