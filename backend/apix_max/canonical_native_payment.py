"""Native canonical checkout. The Telegram account owns payment and ledger.

The legacy MAX state and payment workers are never invoked here. Only the
canonical signed quote/admit and status contracts are used, with existing
owner/mode/legacy guards. Checkout URLs are never stored in the reply queue.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import time
from sqlalchemy import select, update
from .db import BotFlowState, BotReply, CanonicalPaymentIntent as Intent, User
from .canonical_client import CanonicalError
from .canonical_payment_client import CheckoutError, email_address, plan_key
from .canonical_pilot_client import valid_uuid
from .canonical_checkout import CanonicalCheckout

DRAFT = "_canonical_native_payment"
NOTICE = "_canonical_payment_notice"
WAIT = "canonical_payment_wait"
READING = "canonical_pay_reading"
FINAL = ("paid", "refunded", "failed", "rejected", "expired", "cancelled")
BACKOFF = timedelta(seconds=30)
READ_LEASE = timedelta(seconds=45)


class NoticeHeld(RuntimeError):pass


def now():
    return datetime.now(timezone.utc)


def body(text, rows=()):
    result = {"text": text[:4000], "_canonical_reply": True}
    if rows:
        result["attachments"] = [{"type": "inline_keyboard", "payload": {"buttons": list(rows)}}]
    return result


def button(text, payload):
    return {"type": "callback", "text": text, "payload": "apix:canonical:" + payload}


def amount(value):
    minor=value["price_rub_minor"]
    return f'{value["credits"]} кр. · {minor//100}.{minor%100:02d} ₽'


def _marker(ident,kind,direct=False):
    return {"id":ident,"kind":kind,"direct":direct}


def marker_reply(ident,kind,*,direct=False):
    return {**body("Подготавливаем актуальный статус оплаты."), NOTICE:_marker(ident,kind,direct)}


def _row(store,s,user_id):
    stamp=now()
    s.execute(store.insert(BotFlowState).values(user_id=user_id,data={},updated_at=stamp)
        .on_conflict_do_nothing(index_elements=[BotFlowState.user_id]))
    return s.scalar(select(BotFlowState).where(BotFlowState.user_id==user_id).with_for_update())


def _change(s,row,value):
    data=dict(row.data or {})
    if value is None:data.pop(DRAFT,None)
    else:data[DRAFT]=value
    return s.scalar(update(BotFlowState).where(BotFlowState.user_id==row.user_id,BotFlowState.updated_at==row.updated_at)
        .values(data=data,updated_at=now()).returning(BotFlowState.user_id)) is not None


def scrub(store,limit=100):
    stamp=int(time.time())
    with store.transaction() as s:
        rows=s.scalars(select(BotFlowState).where(BotFlowState.data[DRAFT]["expires"].as_integer()<=stamp)
            .order_by(BotFlowState.updated_at).limit(limit).with_for_update(skip_locked=True)).all()
        return sum(_change(s,row,None) for row in rows)


def request_notices(store,s,user_id,actor,ident,kinds=("checkout","final")):
    row=s.get(Intent,ident)
    user=s.get(User,user_id)
    if not row or row.user_id!=user_id or not user or user.max_user_id!=actor or user.is_blocked:raise CheckoutError(403,"unavailable")
    for kind in kinds:
        event_key=hashlib.sha256(f"canonical-native-payment:{ident}:{kind}".encode()).hexdigest()
        s.execute(store.insert(BotReply).values(event_key=event_key,max_user_id=actor,callback_id=None,
            payload=marker_reply(ident,kind),status=WAIT,created_at=now()).on_conflict_do_nothing(index_elements=[BotReply.event_key]))


class NativeCheckout:
    def __init__(self,store,checkout):
        self.store=store;self.checkout=checkout

    def clear(self,user_id):
        with self.store.transaction() as s:
            row=s.get(BotFlowState,user_id)
            if row and DRAFT in (row.data or {}):_change(s,row,None)

    def draft(self,user_id):
        with self.store.transaction() as s:
            row=s.get(BotFlowState,user_id)
            if not row:return None
            value=(row.data or {}).get(DRAFT)
            if value and value.get("expires",0)<=int(time.time()):
                _change(s,row,None);return None
            return value

    def _active(self,who,value):
        user,actor=who[:2]
        if value["state"]=="quoted":
            return body("Есть актуальный расчёт. "+amount(value),[[button("Продолжить","payment-resume:"+value["id"])],
                [button("Назад","payment-back")]])
        if value["state"] in FINAL:
            return body("Состояние счёта обновлено. Откройте баланс.")
        with self.store.transaction() as s:
            request_notices(self.store,s,user,actor,value["id"],("final",) if value["checkout_url"] else ("checkout","final"))
        if value["checkout_url"]:
            return marker_reply(value["id"],"checkout",direct=True)
        return body("Счёт проверяется. Если появится ссылка, отправим её сюда. Не создавайте другой счёт.")

    def entry(self,who):
        user,actor=who[:2];self.clear(user)
        self.checkout.purchase_guard(user,actor)
        active=self.checkout.active(user,actor)
        if active:return self._active(who,active)
        plans=self.checkout.plans(user,actor)
        if not plans:return body("Пополнение пока недоступно.")
        return body("Выберите пакет, чтобы перейти к оплате.",[[button(amount(v),"payment-plan:"+v["plan_key"])] for v in plans[:20]]
            +[[button("Назад","payment-back")]])

    def arm(self,who,value,event_stamp):
        user,actor=who[:2];self.checkout.purchase_guard(user,actor)
        if value["state"]!="quoted":return self._active(who,value)
        until=min(value["expires_at_unix"],int(time.time())+600)
        if until<=int(time.time()):return body("Срок расчёта истёк. Выберите пакет заново.",[[button("Пополнить баланс","payment")]])
        with self.store.transaction() as s:
            intent=s.get(Intent,value["id"])
            if not intent or intent.user_id!=user or intent.state!="quoted" or intent.expires_at_unix!=value["expires_at_unix"]:
                raise CheckoutError(409,"active_invoice")
            row=_row(self.store,s,user)
            if not _change(s,row,{"id":intent.id,"nonce":secrets.token_hex(8),"expires":until,
                "phase":"email","stamp":event_stamp}):raise CheckoutError(409,"active_invoice")
        return body(amount(value)+"\nПришлите email для чека. Он не будет повторён.",[[button("Назад","payment-back")]])

    def email(self,who,value,event_stamp,raw):
        user,actor=who[:2];self.checkout.purchase_guard(user,actor)
        try:email=email_address(raw)
        except CheckoutError:return body("Укажите корректный email для чека.",[[button("Назад","payment-back")]])
        with self.store.transaction() as s:
            row=_row(self.store,s,user);current=(row.data or {}).get(DRAFT)
            if not current or current!=value or current["phase"]!="email" or current["expires"]<=int(time.time()) or event_stamp<current["stamp"]:
                raise CheckoutError(409,"active_invoice")
            intent=s.get(Intent,current["id"])
            if not intent or intent.user_id!=user or intent.state!="quoted":raise CheckoutError(409,"active_invoice")
            nonce=secrets.token_hex(8)
            if not _change(s,row,{**current,"nonce":nonce,"phase":"confirm","email":email,"stamp":event_stamp}):
                raise CheckoutError(409,"active_invoice")
            view=self.checkout.view(intent)
        return body(amount(view)+"\nEmail принят. Подтвердите сумму — пришлём сюда ссылку на защищённую оплату.",
            [[button("Перейти к оплате","payment-confirm:"+view["id"]+":"+nonce)],[button("Назад","payment-back")]])

    def confirm(self,who,ident,nonce,event_stamp):
        user,actor=who[:2];self.checkout.purchase_guard(user,actor)
        with self.store.transaction() as s:
            row=_row(self.store,s,user);draft=(row.data or {}).get(DRAFT)
            if not draft or draft.get("id")!=ident or draft.get("nonce")!=nonce or draft.get("phase")!="confirm" or draft.get("expires",0)<=int(time.time()) or event_stamp<draft.get("stamp",0):
                return body("Кнопка устарела. Откройте актуальный пакет.",[[button("Пополнить баланс","payment")]])
            intent=s.get(Intent,ident)
            if not intent or intent.user_id!=user or intent.state!="quoted":raise CheckoutError(409,"active_invoice")
            email=draft["email"]
            # Clear raw email and persist notification intent before the only
            # canonical admit call. If interrupted, a quoted intent can be
            # explicitly reopened; an admitted/unknown intent is status-only.
            if not _change(s,row,None):raise CheckoutError(409,"active_invoice")
            request_notices(self.store,s,user,actor,ident)
        value=self.checkout.admit(user,actor,ident,email)
        if value["state"] in FINAL:return body("Состояние счёта обновлено. Откройте баланс.")
        return body("Счёт проверяется. Ссылку на оплату отправим сюда, если она будет готова. Не создавайте другой счёт.")

    def handle(self,cmd,who,action,allowed):
        user,actor=who[:2]
        explicit=cmd.name=="/topup" or action=="payment" or action.startswith("payment-")
        draft=self.draft(user)
        if not allowed:
            if draft:self.clear(user)
            return body("Пополнение недоступно для этого аккаунта. Новый счёт не создаётся.") if explicit else None
        if not explicit and cmd.name!="text":
            if draft:self.clear(user)
            return None
        if not explicit and not draft:return None
        if cmd.name=="text" and draft:
            if draft["phase"]=="email":return self.email(who,draft,cmd.timestamp,cmd.value)
            return body("Подтвердите сумму предыдущей кнопкой или вернитесь к пополнению.",
                [[button("Пополнить баланс","payment")]])
        if action=="payment-back":
            self.clear(user);return body("Черновик оплаты закрыт. Уже созданный счёт сохраняется.",[[button("Баланс","me")]])
        if cmd.name=="/topup" or action=="payment":return self.entry(who)
        if action.startswith("payment-plan:"):
            key=plan_key(action.split(":",1)[1])
            return self.arm(who,self.checkout.quote(user,actor,key),cmd.timestamp)
        if action.startswith("payment-resume:"):
            ident=action.split(":",1)[1]
            if valid_uuid(ident):return self.arm(who,self.checkout.status(user,actor,ident),cmd.timestamp)
        if action.startswith("payment-confirm:"):
            parts=action.split(":")
            if len(parts)==3 and valid_uuid(parts[1]):return self.confirm(who,parts[1],parts[2],cmd.timestamp)
        return body("Кнопка устарела. Откройте актуальный пакет.",[[button("Пополнить баланс","payment")]])


def _owned(store,actor,ident):
    if not valid_uuid(ident):return None
    with store.transaction() as s:
        return s.execute(select(Intent.user_id,Intent.state,Intent.expires_at_unix,Intent.created_at).join(User,User.id==Intent.user_id)
            .where(Intent.id==ident,User.max_user_id==actor,User.is_blocked.is_(False))).first()


def prepare_waiting(store,checkout):
    """Bounded signed GET-only poll. Crashed read leases can safely be retried."""
    if checkout is None:return
    stamp=now()
    with store.transaction() as s:
        candidate=s.scalar(select(BotReply).where(BotReply.status.in_((WAIT,READING)),BotReply.created_at<=stamp,
            BotReply.max_user_id==checkout.owner, BotReply.payload["_canonical_reply"].as_boolean().is_(True))
            .order_by(BotReply.created_at,BotReply.id).limit(1))
        if not candidate:return
        prior=candidate.status;ident=candidate.payload[NOTICE]["id"];kind=candidate.payload[NOTICE]["kind"];actor=candidate.max_user_id
        if s.scalar(update(BotReply).where(BotReply.id==candidate.id,BotReply.status==prior,BotReply.created_at==candidate.created_at)
            .values(status=READING,created_at=stamp+READ_LEASE).returning(BotReply.id)) is None:return
        rid=candidate.id
    status=WAIT
    delay=BACKOFF
    owned=_owned(store,actor,ident)
    if owned is not None:
        born=owned.created_at if owned.created_at.tzinfo else owned.created_at.replace(tzinfo=timezone.utc)
        age=stamp-born
        if age>timedelta(days=1):delay=timedelta(hours=1)
        elif age>timedelta(minutes=30):delay=timedelta(minutes=5)
    if owned is None:status="cancelled"
    elif owned.state in FINAL and kind=="checkout":status="ignored"
    elif owned.state=="quoted" and owned.expires_at_unix<=int(time.time()):status="ignored"
    elif owned.state!="quoted":
        try:
            checkout.purchase_guard(owned.user_id,actor)
            value=checkout.status(owned.user_id,actor,ident)
            if kind=="checkout" and value["checkout_url"]:status="pending"
            elif kind=="checkout" and value["state"] in FINAL:status="ignored"
            elif kind=="final" and value["state"] in FINAL:status="pending"
        except CanonicalError:pass
    with store.transaction() as s:
        s.execute(update(BotReply).where(BotReply.id==rid,BotReply.status==READING,BotReply.created_at==stamp+READ_LEASE)
            .values(status=status,created_at=now()+(delay if status==WAIT else timedelta())))


def render_notice(store,checkout,actor,marker):
    """Fresh, signed owner status right before the MAX send; never store URL."""
    if checkout is None or not isinstance(marker,dict) or not valid_uuid(marker.get("id")):
        return None
    owned=_owned(store,actor,marker["id"])
    if owned is None:return None
    try:
        checkout.purchase_guard(owned.user_id,actor)
        value=checkout.status(owned.user_id,actor,marker["id"])
    except CanonicalError:
        if marker.get("direct") is True:return {"text":"Ссылка недоступна. Состояние оплаты проверяется."}
        raise NoticeHeld() from None
    if marker.get("kind")=="checkout" and value["checkout_url"]:
        return {"text":"Счёт готов. Нажмите «Оплатить», чтобы открыть защищённую форму.\n"+amount(value),
            "attachments":[{"type":"inline_keyboard","payload":{"buttons":[[{"type":"link","text":"Оплатить","url":value["checkout_url"]}]]}}]}
    if marker.get("kind")=="final" and value["state"] in FINAL:
        labels={"paid":"Оплата подтверждена. Пополнение общего баланса: "+value["credits"]+" кр.",
            "refunded":"Платёж возвращён.","failed":"Оплата не прошла.","rejected":"Запрос оплаты отклонён.",
            "expired":"Срок расчёта истёк.","cancelled":"Черновик оплаты закрыт."}
        return {"text":labels[value["state"]]}
    if marker.get("direct") is True:return {"text":"Ссылка недоступна. Состояние оплаты проверяется."}
    if marker.get("kind")=="checkout" and value["state"] in FINAL:return None
    raise NoticeHeld()


def demo_checkout(store,env):
    """Existing explicit DEMO status-only contract, not a new live flag."""
    from .canonical_payment_demo import demo_requested,DemoPaymentConfig
    if not demo_requested(env):return None
    raw_owner=env.get("MAX_PREPROD_OWNER_MAX_ID","")
    raw_mode=env.get("APIX_MAX_CANONICAL_ACCOUNT_MODE_OWNER_MAX_ID","")
    cfg=DemoPaymentConfig.from_env(env,int(raw_owner) if raw_owner.isdecimal() else None,
        int(raw_mode) if raw_mode.isdecimal() else None)
    if store.engine.dialect.name!="sqlite":raise ValueError("Dedicated DEMO SQLite required")
    return CanonicalCheckout(store,cfg.client(),cfg.owner,require_account_mode=True)
