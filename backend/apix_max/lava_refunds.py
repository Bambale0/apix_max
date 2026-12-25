"""Lava.TOP v3 authentic refund evidence; intake never mutates money.

Only independent merchant GET + exact authenticated full refund may settle a
previously verified paid invoice. Partial/dispute events remain review holds.
"""
from datetime import timedelta
from decimal import Decimal, DecimalException
import hashlib
import hmac
import json
import re
from sqlalchemy import select, update, func
from .db import LavaRefundNotice, PaymentInvoice, ReferralCommission, User
from .payments import now, uuid_string, digest, email_address, PaymentError
from .refunds import RefundService, VerifiedCumulativeRefund, RefundError

MAX_BODY=128*1024
EVENT_TYPES={"refund.success","chargeback.initiated"}
OPEN_STATES={"pending","identity_unknown","partial_review","chargeback_review","prepaid_review","reconcile_error"}


class NoticeError(ValueError):pass


def unique_object(items):
    result={}
    for key,value in items:
        if key in result:raise NoticeError("Duplicate JSON field")
        result[key]=value
    return result


def authenticate(body,header,secret,stamp):
    if not isinstance(body,bytes) or not 1<=len(body)<=MAX_BODY or not isinstance(header,str) or len(header)>1200:
        raise NoticeError("Invalid signed request")
    if not isinstance(secret,str) or not secret.startswith("whsec_") or len(secret)<20:raise NoticeError("Webhook unavailable")
    fields=header.split(",")
    if not 2<=len(fields)<=9 or not re.fullmatch(r"t=[1-9][0-9]{0,11}",fields[0]) or any(not re.fullmatch(r"v1=[a-f0-9]{64}",v) for v in fields[1:]):
        raise NoticeError("Invalid signature")
    timestamp=fields[0][2:]
    if abs(int(timestamp)-int(stamp.timestamp()))>300:raise NoticeError("Expired signature")
    expected=hmac.new(secret.encode(),timestamp.encode()+b"."+body,hashlib.sha256).hexdigest()
    if not any([hmac.compare_digest(expected,v[3:]) for v in fields[1:]]):raise NoticeError("Invalid signature")
    try:
        value=json.loads(body,parse_float=Decimal,object_pairs_hook=unique_object,parse_constant=lambda _:(_ for _ in ()).throw(NoticeError("Invalid JSON number")))
    except (ValueError,TypeError,UnicodeError,RecursionError):raise NoticeError("Invalid JSON") from None
    if not isinstance(value,dict):raise NoticeError("Invalid envelope")
    return value


def minor_amount(amount):
    if not isinstance(amount,dict) or amount.get("currency")!="RUB":raise NoticeError("Unsupported refund currency")
    value=amount.get("total")
    if type(value) not in (int,Decimal):raise NoticeError("Invalid refund amount")
    try:
        cents=Decimal(value)*100
        if not cents.is_finite() or not 1<=cents<=10**12 or cents!=cents.to_integral_value():raise NoticeError("Invalid refund amount")
        return int(cents)
    except DecimalException:raise NoticeError("Invalid refund amount") from None


def extract(value,event_id,event_type,body):
    if type(value.get("version")) is not int or value["version"]!=3 or not uuid_string(event_id) or value.get("eventId")!=event_id or value.get("eventType")!=event_type:
        raise NoticeError("Invalid envelope identity")
    if event_type not in EVENT_TYPES:return None
    data=value.get("data")
    obj=data.get("object") if isinstance(data,dict) else None
    if not isinstance(obj,dict):raise NoticeError("Invalid refund event")
    external=uuid_string(obj.get("paymentIntentId"));object_id=uuid_string(obj.get("id"))
    buyer=obj.get("buyer");product=obj.get("product")
    offer=product.get("offer") if isinstance(product,dict) else None
    try:email_hash=digest(email_address(buyer.get("email"))) if isinstance(buyer,dict) else None
    except PaymentError:raise NoticeError("Invalid refund buyer") from None
    if not external or not object_id or not email_hash or not isinstance(offer,dict) or not uuid_string(offer.get("id")):
        raise NoticeError("Incomplete refund identity")
    kind=obj.get("type") if event_type=="refund.success" else "DISPUTE"
    if kind not in ("FULL","PARTIAL","DISPUTE") or (event_type=="refund.success" and kind=="DISPUTE"):
        raise NoticeError("Unknown refund type")
    amount=minor_amount(obj.get("amount"))
    evidence=[object_id,external,event_type,kind,amount,email_hash,offer["id"]]
    return dict(event_id=event_id,object_id=object_id,external_id=external,event_type=event_type,refund_type=kind,
        amount_minor=amount,email_hash=email_hash,offer_id=offer["id"],evidence_digest=digest(json.dumps(evidence)),
        body_digest=hashlib.sha256(body).hexdigest())


def lock_lava_identity(s,merchant_ref,external_id):
    # Serialize signed intake and paid confirmation even if the local invoice
    # has not yet adopted the provider ID. Never hold this during network I/O.
    if s.bind.dialect.name=="postgresql":
        raw=hashlib.sha256(("apix-max:lava-refund:"+merchant_ref+":"+external_id).encode()).digest()[:8]
        s.execute(select(func.pg_advisory_xact_lock(int.from_bytes(raw,"big",signed=True))))


def notice_matches(row,notice):
    return (row is not None and row.provider=="lava" and row.merchant_ref==notice.merchant_ref and row.external_id==notice.external_id
        and row.email_hash==notice.email_hash and row.offer_id==notice.offer_id and notice.amount_minor<=row.price_rub_minor)


def lock_recipients(s,row):
    ids=set(s.scalars(select(ReferralCommission.recipient_id).where(ReferralCommission.invoice_id==row.id,ReferralCommission.event=="accrual")))
    if ids:list(s.scalars(select(User.id).where(User.id.in_(ids)).order_by(User.id).with_for_update(key_share=True)))


def disputed_recipient(s,user_id):
    known_tbank=s.scalar(select(PaymentInvoice.id).join(ReferralCommission,ReferralCommission.invoice_id==PaymentInvoice.id).where(ReferralCommission.recipient_id==user_id,
        ReferralCommission.event=="accrual",PaymentInvoice.provider=="tbank",PaymentInvoice.status=="paid",
        PaymentInvoice.refund_review.in_(("partial_unknown","refund_pending"))).limit(1)) is not None
    if known_tbank:return True
    return s.scalar(select(LavaRefundNotice.id).join(ReferralCommission,ReferralCommission.invoice_id==LavaRefundNotice.invoice_id)
        .join(PaymentInvoice,PaymentInvoice.id==LavaRefundNotice.invoice_id).where(ReferralCommission.recipient_id==user_id,
            ReferralCommission.event=="accrual",LavaRefundNotice.status.in_(OPEN_STATES),PaymentInvoice.status!="refunded").limit(1)) is not None


def pending_payment_notice(s,row):
    return s.scalar(select(LavaRefundNotice.id).where(LavaRefundNotice.merchant_ref==row.merchant_ref,LavaRefundNotice.external_id==row.external_id,
        LavaRefundNotice.email_hash==row.email_hash,LavaRefundNotice.offer_id==row.offer_id,LavaRefundNotice.amount_minor<=row.price_rub_minor,
        LavaRefundNotice.status.in_(OPEN_STATES)).limit(1)) is not None


class LavaRefundInbox:
    def __init__(self,store,*,merchant_ref,secret,enabled=False):
        self.store=store;self.merchant_ref=merchant_ref;self.secret=secret
        self.enabled=bool(enabled and isinstance(merchant_ref,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",merchant_ref)
            and isinstance(secret,str) and secret.startswith("whsec_") and len(secret)>=20)

    def receive(self,body,signature,event_id,event_type,stamp=None):
        if not self.enabled:raise NoticeError("Webhook unavailable")
        stamp=stamp or now()
        value=authenticate(body,signature,self.secret,stamp)
        fields=extract(value,event_id,event_type,body)
        if fields is None:return "ignored"
        with self.store.transaction() as s:
            lock_lava_identity(s,self.merchant_ref,fields["external_id"])
            row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.provider=="lava",PaymentInvoice.merchant_ref==self.merchant_ref,
                PaymentInvoice.external_id==fields["external_id"]).with_for_update())
            # Lock recipient accounts before publishing the disputed-payment hold,
            # serializing it with withdrawal/exchange/review admissions.
            if row and row.email_hash==fields["email_hash"] and row.offer_id==fields["offer_id"] and fields["amount_minor"]<=row.price_rub_minor:
                lock_recipients(s,row);invoice_id=row.id
            else:invoice_id=None
            claim=self.store.insert(LavaRefundNotice).values(**fields,merchant_ref=self.merchant_ref,invoice_id=invoice_id,status="pending",
                received_at=stamp,next_at=stamp).on_conflict_do_nothing()
            inserted=s.scalar(claim.returning(LavaRefundNotice.id))
            if not inserted:
                old=s.scalar(select(LavaRefundNotice).where(LavaRefundNotice.merchant_ref==self.merchant_ref,LavaRefundNotice.event_id==event_id))
                if old and old.body_digest==fields["body_digest"]:return "duplicate"
                old=s.scalar(select(LavaRefundNotice).where(LavaRefundNotice.merchant_ref==self.merchant_ref,LavaRefundNotice.object_id==fields["object_id"]))
                if old and old.evidence_digest==fields["evidence_digest"] and old.event_id==event_id:return "duplicate"
                raise NoticeError("Conflicting refund identity")
            if invoice_id and row.status!="refunded":
                row.refund_review="lava_refund_pending"
                if row.active:row.checkout_url=None
            return "queued"


def exact_paid_intent(row,proof):
    if not isinstance(proof,dict) or (proof.get("id"),proof.get("type"),proof.get("status"),proof.get("source"))!=(row.external_id,"ONE_TIME","COMPLETED","API"):
        return False
    buyer=proof.get("buyer");product=proof.get("product");utm=proof.get("utm")
    if not all(isinstance(part,dict) for part in (buyer,product,utm)):return False
    offer=product.get("offer")
    try:
        if not isinstance(offer,dict) or digest(email_address(buyer.get("email")))!=row.email_hash or minor_amount(proof.get("amount"))!=row.price_rub_minor:return False
    except (PaymentError,NoticeError):return False
    return (offer.get("id"),product.get("name"),offer.get("name"),utm.get("source"),utm.get("campaign"),utm.get("content"))==(
        row.offer_id,row.product_name,row.offer_name,"apix_max",row.plan_key,row.id)


def reconcile_lava_once(store,adapter,*,enabled=False):
    if not enabled or not adapter.enabled or getattr(adapter,"provider","lava")!="lava":return "disabled"
    stamp=now()
    with store.transaction() as s:
        notice=s.scalar(select(LavaRefundNotice).where(LavaRefundNotice.merchant_ref==adapter.merchant_ref,
            LavaRefundNotice.status.in_(("pending","identity_unknown","reconcile_error")),LavaRefundNotice.next_at<=stamp)
            .order_by(LavaRefundNotice.next_at,LavaRefundNotice.id).limit(1))
        if not notice:return "idle"
        claim=s.scalar(update(LavaRefundNotice).where(LavaRefundNotice.id==notice.id,LavaRefundNotice.next_at<=stamp)
            .values(next_at=stamp+timedelta(minutes=10)).execution_options(synchronize_session=False).returning(LavaRefundNotice.id))
        if not claim:return "busy"
        row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.provider=="lava",PaymentInvoice.merchant_ref==notice.merchant_ref,
            PaymentInvoice.external_id==notice.external_id))
        if not notice_matches(row,notice):
            notice.status="identity_unknown";return "identity_unknown"
    # Network only after durable claim; no refund initiation or raw payload storage.
    proof=adapter.read_intent(row.external_id)
    if not exact_paid_intent(row,proof):
        with store.transaction() as s:s.execute(update(LavaRefundNotice).where(LavaRefundNotice.id==notice.id).values(status="identity_unknown"))
        return "identity_unknown"
    with store.transaction() as s:
        current=s.scalar(select(PaymentInvoice).where(PaymentInvoice.id==row.id).with_for_update())
        event=s.scalar(select(LavaRefundNotice).where(LavaRefundNotice.id==notice.id).with_for_update())
        if not notice_matches(current,event):return "identity_unknown"
        lock_recipients(s,current);event.invoice_id=current.id
        if current.status=="refunded":event.status="superseded";return "superseded"
        if not current.paid_at or current.active:
            event.status="prepaid_review";current.refund_review="lava_prepaid_review";current.checkout_url=None
            return event.status
        if event.refund_type!="FULL" or event.amount_minor!=current.price_rub_minor:
            event.status="chargeback_review" if event.event_type=="chargeback.initiated" else "partial_review"
            current.refund_review="lava_"+event.status
            return event.status
        receipt=VerifiedCumulativeRefund("lava",current.merchant_ref,current.external_id,current.id,current.price_rub_minor,
            current.price_rub_minor,"RUB","lava_v3_full",event.evidence_digest)
    # The receipt is cumulative/idempotent; if a process crashes here it can
    # safely repeat after the claim expires, without reversing funds twice.
    try:result=RefundService(store).apply(receipt)
    except RefundError:
        with store.transaction() as s:s.execute(update(LavaRefundNotice).where(LavaRefundNotice.id==notice.id).values(status="reconcile_error"))
        return "reconcile_error"
    with store.transaction() as s:s.execute(update(LavaRefundNotice).where(LavaRefundNotice.id==notice.id).values(status="applied"))
    return result
