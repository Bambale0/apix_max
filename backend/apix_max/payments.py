"""Private MAX-only invoice admission and exact, atomic receipt settlement."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
import hashlib
import json
import re
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from .db import CreditPlan, PaymentBinding, PaymentInvoice, TbankCallbackNotice, User
from .wallet import Wallet, validate_key, validate_amount
from .payment_runtime import checkout_url,TBANK_CHECKOUT_HOSTS
from . import tbank_contract as tb
from .referrals import ReferralService

PROVIDER = "lava"
TTL = timedelta(minutes=30)
POLL = timedelta(seconds=15)
# Wait well beyond the 10s Init network timeout and 1m create claim,
# and never retire a row still in 'creating'. Only a signed exact absence
# result with no accepted payment evidence can clear the active slot.
TBANK_ORDER_ABSENCE_GRACE = timedelta(minutes=2)


class PaymentError(ValueError):
    pass


class PaymentConflict(PaymentError):
    pass


class PaymentDisabled(PaymentError):
    pass


class PaymentMissing(PaymentError):
    pass


def now():
    return datetime.now(timezone.utc)


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def email_address(value):
    if not isinstance(value, str):
        raise PaymentError("Укажите email")
    value = value.strip().lower()
    if len(value) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", value):
        raise PaymentError("Укажите корректный email")
    return value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def uuid_string(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            return None
        return value
    except ValueError:
        return None


class PaymentQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_key: str = Field(min_length=1,max_length=64)
    provider: str = Field(default=PROVIDER,max_length=24)


class PaymentSubmit(PaymentQuote):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254)
    request_key: str = Field(min_length=1,max_length=128)
    quote: str = Field(pattern=r"^[a-f0-9]{64}$")
    price_rub_minor: int = Field(strict=True,ge=1,le=10**12)
    credits_minor: int = Field(strict=True,ge=1,le=10**12)


class PaymentService:
    def __init__(self,store,*,enabled=False,merchant_ref=None,checkout_hosts=None,provider=PROVIDER,provider_context=None,referral_commissions_enabled=False):
        self.store=store
        self.wallet=Wallet(store)
        self.merchant_ref=merchant_ref
        self.checkout_hosts=checkout_hosts
        self.provider=provider
        self.provider_context=provider_context
        self.referrals=ReferralService(store,enabled=referral_commissions_enabled,commissions_enabled=referral_commissions_enabled)
        self.enabled=bool(enabled and merchant_ref and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",merchant_ref)
            and (provider==PROVIDER or provider==tb.TBANK and tb.context_valid(provider_context)))

    def _quote(self,plan,binding):
        if not self.enabled or not plan or not binding or not plan.enabled or not binding.enabled or binding.merchant_ref!=self.merchant_ref or binding.provider!=self.provider:
            raise PaymentDisabled("Пополнение пока недоступно")
        if not uuid_string(binding.offer_id) or not binding.product_name or not binding.offer_name:
            raise PaymentDisabled("Пополнение пока недоступно")
        if self.provider==tb.TBANK and (not tb.context_valid(self.provider_context) or len(binding.product_name)>128 or plan.price_rub_minor<1000):raise PaymentDisabled("Пополнение пока недоступно")
        validate_amount(plan.credits_minor);validate_amount(plan.price_rub_minor)
        values={"plan_key":plan.key,"provider":binding.provider,"label":plan.label,"credits_minor":plan.credits_minor,
                "price_rub_minor":plan.price_rub_minor,"currency":"RUB"}
        parts=[values,plan.revision,binding.revision,binding.merchant_ref,binding.offer_id,binding.product_name,binding.offer_name]
        if self.provider==tb.TBANK:parts.append(self.provider_context)
        signature=digest(json.dumps(parts,sort_keys=True,ensure_ascii=False))
        return {**values,"quote":signature}

    def plans(self):
        with self.store.transaction() as s:return self.plans_in(s)

    def plans_in(self,s):
        if not self.enabled:return []
        pairs=s.execute(select(CreditPlan,PaymentBinding).join(PaymentBinding,PaymentBinding.plan_key==CreditPlan.key)
            .where(PaymentBinding.provider==self.provider,CreditPlan.enabled.is_(True),PaymentBinding.enabled.is_(True))
            .order_by(CreditPlan.position)).all()
        result=[]
        for plan,binding in pairs:
            try:result.append(self._quote(plan,binding))
            except (PaymentDisabled,ValueError):continue
        return result

    def quote(self,data):
        with self.store.transaction() as s:return self.quote_in(s,data)

    def quote_in(self,s,data):
        if data.provider!=self.provider:raise PaymentDisabled("Пополнение пока недоступно")
        return self._quote(s.get(CreditPlan,data.plan_key),s.get(PaymentBinding,(data.plan_key,data.provider)))

    def view(self,row):
        return {"id":row.id,"plan_key":row.plan_key,"label":row.label,"provider":row.provider,
                "price_rub_minor":row.price_rub_minor,"credits_minor":row.credits_minor,"currency":"RUB",
                "status":row.status,"active":row.active,"refunded_minor":row.refunded_minor,"refunded_credits_minor":row.refunded_credits_minor,"refund_review":row.refund_review,"created_at":utc(row.created_at).isoformat(),"expires_at":utc(row.expires_at).isoformat(),
                "checkout_url":checkout_url(row.checkout_url,self.checkout_hosts) if row.provider==self.provider and row.merchant_ref==self.merchant_ref and row.status=="awaiting_payment" and row.active and utc(row.expires_at)>now() else None,
                "can_cancel":row.status=="pending_create"}

    def get(self,user_id,invoice_id):
        with self.store.transaction() as s:return self.get_in(s,user_id,invoice_id)

    def get_in(self,s,user_id,invoice_id):
        row=s.get(PaymentInvoice,invoice_id)
        if not row or row.user_id!=user_id:raise PaymentMissing("Счёт не найден")
        return self.view(row)

    def active(self,user_id):
        with self.store.transaction() as s:return self.active_in(s,user_id)

    def active_in(self,s,user_id):
        row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.user_id==user_id,PaymentInvoice.active.is_(True)))
        return self.view(row) if row else None

    def history(self,user_id,limit=100,offset=0):
        with self.store.transaction() as s:
            rows=s.scalars(select(PaymentInvoice).where(PaymentInvoice.user_id==user_id)
                .order_by(PaymentInvoice.created_at.desc(),PaymentInvoice.id.desc()).offset(offset).limit(limit)).all()
            return [{**self.view(row),"checkout_url":None} for row in rows]

    def by_request(self,user_id,key):
        validate_key(key)
        with self.store.transaction() as s:
            row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.user_id==user_id,PaymentInvoice.request_key==key))
            if not row:raise PaymentMissing("Счёт не найден")
            return self.view(row)

    def submit(self,user_id,data):
        with self.store.transaction() as s:return self.submit_in(s,user_id,data)

    def submit_in(self,s,user_id,data):
        validate_key(data.request_key)
        email=email_address(data.email)
        if data.provider==tb.TBANK and len(email)>64:raise PaymentError("Email для чека должен быть не длиннее 64 символов")
        email_hash=digest(email)
        fingerprint=digest(json.dumps([data.plan_key,data.provider,email_hash,data.quote,data.price_rub_minor,data.credits_minor]))
        prior=s.scalar(select(PaymentInvoice).where(PaymentInvoice.user_id==user_id,PaymentInvoice.request_key==data.request_key))
        if prior:
            if prior.fingerprint!=fingerprint:raise PaymentConflict("Счёт изменился")
            return self.view(prior)
        if data.provider!=self.provider:raise PaymentDisabled("Пополнение пока недоступно")
        account=s.get(User,user_id)
        if not account or account.is_blocked:raise PaymentDisabled("Пополнение пока недоступно")
        # Lock tariff and binding so each accepted quote snapshots one version.
        plan=s.scalar(select(CreditPlan).where(CreditPlan.key==data.plan_key).with_for_update())
        binding=s.scalar(select(PaymentBinding).where(PaymentBinding.plan_key==data.plan_key,PaymentBinding.provider==data.provider).with_for_update())
        quote=self._quote(plan,binding)
        if (data.quote,data.price_rub_minor,data.credits_minor)!=(quote["quote"],quote["price_rub_minor"],quote["credits_minor"]):
            raise PaymentConflict("Стоимость изменилась. Подтвердите заново")
        stamp=now();invoice_id=str(uuid4())
        claim=self.store.insert(PaymentInvoice).values(id=invoice_id,user_id=user_id,request_key=data.request_key,fingerprint=fingerprint,
            plan_key=plan.key,label=plan.label,credits_minor=plan.credits_minor,price_rub_minor=plan.price_rub_minor,provider=binding.provider,
            merchant_ref=binding.merchant_ref,provider_context=self.provider_context if self.provider==tb.TBANK else None,referral_snapshot=self.referrals.snapshot_in(s,user_id),offer_id=binding.offer_id,product_name=binding.product_name,offer_name=binding.offer_name,email=email,email_hash=email_hash,
            status="pending_create",active=True,created_at=stamp,expires_at=stamp+TTL,next_at=stamp).on_conflict_do_nothing()
        inserted=s.scalar(claim.returning(PaymentInvoice.id))
        if inserted:return self.view(s.get(PaymentInvoice,invoice_id))
        prior=s.scalar(select(PaymentInvoice).where(PaymentInvoice.user_id==user_id,PaymentInvoice.request_key==data.request_key))
        if prior and prior.fingerprint==fingerprint:return self.view(prior)
        raise PaymentConflict("У вас уже есть активный счёт")

    def cancel(self,user_id,invoice_id):
        with self.store.transaction() as s:return self.cancel_in(s,user_id,invoice_id)

    def cancel_in(self,s,user_id,invoice_id):
        row=s.get(PaymentInvoice,invoice_id)
        if not row or row.user_id!=user_id:raise PaymentMissing("Счёт не найден")
        changed=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==invoice_id,PaymentInvoice.user_id==user_id,
            PaymentInvoice.status=="pending_create",PaymentInvoice.external_id.is_(None)).values(status="cancelled",active=False,email=None).returning(PaymentInvoice.id))
        if not changed:raise PaymentConflict("Счёт уже передан на оплату")
        s.refresh(row)
        return self.view(row)

    def create_once(self,adapter):
        if not self.enabled or not adapter.enabled or adapter.merchant_ref!=self.merchant_ref or getattr(adapter,"provider",PROVIDER)!=self.provider:return "disabled"
        stamp=now()
        with self.store.transaction() as s:
            row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.status=="pending_create",PaymentInvoice.merchant_ref==self.merchant_ref,
                PaymentInvoice.provider==self.provider).order_by(PaymentInvoice.created_at).limit(1))
            if not row:return "idle"
            if self.provider==tb.TBANK and (not tb.context_valid(row.provider_context) or row.provider_context["terminal_hash"]!=self.provider_context["terminal_hash"]):return "binding_mismatch"
            account=s.get(User,row.user_id)
            expired=utc(row.expires_at)<=stamp or (self.provider==tb.TBANK and tb.redirect_deadline(row.expires_at)<stamp+timedelta(minutes=1))
            status="expired" if expired else "cancelled" if not account or account.is_blocked else "creating"
            changed=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.status=="pending_create")
                .values(status=status,active=status=="creating",email=row.email if status=="creating" else None,next_at=stamp+timedelta(minutes=1)).returning(PaymentInvoice.id))
            if not changed:return "busy"
            if status!="creating":return status
        # Commit before the non-idempotent upstream operation; never repeat POST.
        try:
            external_id,url=adapter.create(row)
        except tb.InitDeadlineExpired:
            if self.provider!=tb.TBANK:raise
            # Adapter proves this exception occurs before its only HTTP POST;
            # never retire an ambiguous network outcome on local expiry.
            with self.store.transaction() as s:
                changed=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.status=="creating",
                    PaymentInvoice.external_id.is_(None)).values(status="expired",active=False,email=None,checkout_url=None).returning(PaymentInvoice.id))
            return "expired" if changed else "busy"
        external_id=tb.payment_id(external_id) if self.provider==tb.TBANK else uuid_string(external_id)
        checkout_url_value=checkout_url(url,self.checkout_hosts) if external_id else None
        # Never expose an unapproved origin. Retain the original signed-Init
        # URL only if it is an exact reviewed bank origin, so a later explicit
        # configuration review can recover the same payment without another Init.
        retained_url=checkout_url_value or (checkout_url(url,TBANK_CHECKOUT_HOSTS) if external_id and self.provider==tb.TBANK else None)
        try:
            with self.store.transaction() as s:
                s.execute(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.status=="creating")
                    .values(status="awaiting_payment" if external_id and checkout_url_value else "unknown_payment" if external_id else "unknown_create",
                            external_id=external_id,checkout_url=retained_url,email=None if external_id else row.email,next_at=now()+POLL))
        except IntegrityError:
            # An upstream ID already belongs to another order. No reassignment.
            with self.store.transaction() as s:
                s.execute(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.status=="creating").values(status="unknown_create",next_at=now()+POLL))
            return "unknown_create"
        return "awaiting_payment" if external_id and checkout_url_value else "unknown_payment" if external_id else "unknown_create"

    def reconcile_once(self,adapter):
        if not self.enabled or not adapter.enabled or adapter.merchant_ref!=self.merchant_ref or getattr(adapter,"provider",PROVIDER)!=self.provider:return "disabled"
        stamp=now()
        with self.store.transaction() as s:
            row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.active.is_(True),PaymentInvoice.provider==self.provider,
                PaymentInvoice.merchant_ref==self.merchant_ref,PaymentInvoice.next_at<=stamp,
                PaymentInvoice.status.in_(("creating","unknown_create","awaiting_payment","unknown_payment"))).order_by(PaymentInvoice.next_at).limit(1))
            if not row:return "idle"
            if self.provider==tb.TBANK and (not tb.context_valid(row.provider_context) or row.provider_context["terminal_hash"]!=self.provider_context["terminal_hash"]):return "binding_mismatch"
            delay=POLL if utc(row.expires_at)>stamp else timedelta(minutes=5)
            if stamp-utc(row.created_at)>timedelta(days=1):delay=timedelta(hours=1)
            changed=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.next_at<=stamp,PaymentInvoice.active.is_(True))
                .values(next_at=stamp+delay).execution_options(synchronize_session=False).returning(PaymentInvoice.id))
            if not changed:return "busy"
        # Reads may safely retry; successful receipts only are applied.
        if not row.external_id:
            candidate=adapter.recover(row)
            if self.provider==tb.TBANK and isinstance(candidate,tb.OrderNotFound):
                if row.status!="unknown_create" or utc(row.created_at)>stamp-TBANK_ORDER_ABSENCE_GRACE:
                    return "unknown_create"
                with self.store.transaction() as s:
                    current=s.scalar(select(PaymentInvoice).where(PaymentInvoice.id==row.id).with_for_update())
                    if (not current or not current.active or current.status!="unknown_create"
                            or current.external_id is not None or current.checkout_url is not None
                            or current.provider!=tb.TBANK or current.merchant_ref!=self.merchant_ref
                            or not tb.context_valid(current.provider_context)
                            or current.provider_context["terminal_hash"]!=candidate.terminal_hash
                            or candidate.order_id!=tb.order_id(current)
                            or utc(current.created_at)>stamp-TBANK_ORDER_ABSENCE_GRACE):
                        return "unknown_create"
                    # Any authenticated callback implies bank-side transaction
                    # evidence. Lock with the callback receiver and fence the
                    # write against a concurrent callback or adopted identity.
                    notice=select(TbankCallbackNotice.invoice_id).where(TbankCallbackNotice.invoice_id==current.id)
                    changed=s.scalar(update(PaymentInvoice).where(
                        PaymentInvoice.id==current.id,PaymentInvoice.active.is_(True),
                        PaymentInvoice.status=="unknown_create",PaymentInvoice.external_id.is_(None),
                        PaymentInvoice.checkout_url.is_(None),~notice.exists()
                    ).values(status="failed",active=False,email=None).returning(PaymentInvoice.id))
                    return "order_not_found" if changed else "unknown_create"
            if not candidate:return "unknown_create"
            external_id=tb.payment_id(candidate.get("PaymentId")) if self.provider==tb.TBANK else uuid_string(candidate.get("id"))
            if not external_id or not self._identity(row,candidate,external_id):return "unknown_create"
            if self.provider==tb.TBANK and not tb.amount_matches(row,candidate):return "unknown_create"
            try:
                with self.store.transaction() as s:
                    s.execute(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.active.is_(True),
                        PaymentInvoice.external_id.is_(None),PaymentInvoice.status.in_(("creating","unknown_create")))
                        .values(external_id=external_id,status="unknown_payment",email=None,checkout_url=None))
            except IntegrityError:return "unknown_create"
            return "recovered"
        proof=adapter.read(row.external_id)
        with self.store.transaction() as s:
            # Lock + unique ledger claim; terminal transitions and credits commit together.
            if self.provider==PROVIDER:
                from .lava_refunds import lock_lava_identity
                lock_lava_identity(s,row.merchant_ref,row.external_id)
            current=s.scalar(select(PaymentInvoice).where(PaymentInvoice.id==row.id).with_for_update())
            if not current.active:return current.status
            if self.provider==PROVIDER:
                from .lava_refunds import pending_payment_notice
                if pending_payment_notice(s,current):
                    current.status="unknown_payment";current.checkout_url=None;current.refund_review="lava_prepaid_review"
                    return current.status
            if not proof or not self._identity(current,proof,current.external_id):
                current.status="unknown_payment"
                if self.provider!=tb.TBANK:current.checkout_url=None
                return current.status
            status=tb.status(proof) if self.provider==tb.TBANK else proof.get("status")
            exact=tb.amount_matches(current,proof) if self.provider==tb.TBANK else exact_amount(current,proof)
            # T-Bank reports Amount=0 after an authenticated cancellation of
            # an unused one-stage order. Exact terminal/order/payment identity
            # was checked above; accept only this terminal zero cancellation,
            # never a zero/mismatched amount for payment or another status.
            zero_cancel=(self.provider==tb.TBANK and proof.get("Status")=="CANCELED"
                and type(proof.get("Amount")) is int and proof["Amount"]==0
                and current.paid_at is None and current.refunded_minor==0
                and current.status in ("creating","unknown_create","unknown_payment","awaiting_payment"))
            valid_nonpaid=exact or zero_cancel or (self.provider==PROVIDER and proof.get("receipt") is None)
            if status=="COMPLETED" and exact:
                self.referrals.lock_in(s,current)
                self.wallet.credit_in(s,current.user_id,"payment:"+current.id,current.credits_minor)
                current.status="paid";current.paid_at=now();current.active=False;current.checkout_url=None;current.email=None
                # Accepted snapshot is settled with the exact receipt, even if future admissions are paused.
                self.referrals.settle_in(s,current)
            elif status=="FAILED" and valid_nonpaid:
                current.status="failed";current.active=False;current.checkout_url=None;current.email=None
            elif status in ("NEW","IN_PROGRESS") and valid_nonpaid:
                if self.provider==tb.TBANK:
                    # GetState is status/identity evidence, not a PaymentURL
                    # recovery endpoint. Re-expose only the actual retained
                    # Init link, on an exact unpaid form state and current
                    # merchant allowlist. AUTHORIZED/processing are not pay links.
                    usable=(proof.get("Status") in ("NEW","FORM_SHOWED") and utc(current.expires_at)>now()
                        and checkout_url(current.checkout_url,self.checkout_hosts))
                    current.status="awaiting_payment" if usable else "unknown_payment"
                else:current.status="awaiting_payment" if current.checkout_url else "unknown_payment"
            else:
                current.status="unknown_payment"
                if self.provider!=tb.TBANK:current.checkout_url=None
            return current.status


    def _identity(self,row,proof,external_id):
        return tb.identity(row,proof,external_id) if self.provider==tb.TBANK else receipt_identity(row,proof,external_id)


class PaymentHub(PaymentService):
    """Route admission by method; owner history and unique active slot remain shared."""
    def __init__(self,store,services):
        super().__init__(store)
        self.services={svc.provider:svc for svc in services}
        self.enabled=any(svc.enabled for svc in services)

    def plans_in(self,s):
        return [plan for service in self.services.values() for plan in service.plans_in(s)]

    def _service(self,provider):
        service=self.services.get(provider)
        if not service:raise PaymentDisabled("Пополнение пока недоступно")
        return service

    def quote_in(self,s,data):return self._service(data.provider).quote_in(s,data)

    def submit_in(self,s,user_id,data):return self._service(data.provider).submit_in(s,user_id,data)

    def view(self,row):
        service=self.services.get(row.provider)
        return service.view(row) if service else super().view(row)


def receipt_identity(row,proof,external_id):
    if not isinstance(proof,dict) or proof.get("id")!=external_id or proof.get("type")!="INVOICE":return False
    utm=proof.get("clientUtm");buyer=proof.get("buyer");product=proof.get("product")
    if not all(isinstance(part,dict) for part in (utm,buyer,product)):return False
    try:email_hash=digest(email_address(buyer.get("email")))
    except PaymentError:return False
    return (utm.get("utm_source"),utm.get("utm_campaign"),utm.get("utm_content"),email_hash,product.get("name"),product.get("offer"))==(
        "apix_max",row.plan_key,row.id,row.email_hash,row.product_name,row.offer_name)


def exact_amount(row,proof):
    receipt=proof.get("receipt")
    if not isinstance(receipt,dict) or receipt.get("currency")!="RUB":return False
    amount=receipt.get("amount")
    try:
        return type(amount) in (int,Decimal) and Decimal(amount).is_finite() and Decimal(amount)*100==row.price_rub_minor
    except DecimalException:return False
