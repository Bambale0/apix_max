"""Private, cumulative refund accounting. No public client mutation or refund initiation."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from sqlalchemy import select, update, func, or_
from .db import PaymentInvoice, PaymentRefundEvent, ReferralCommission, ReferralRefundEvent, ReferralAccount, User, WalletEntry
from .payments import now
from .wallet import Wallet, MAX_BALANCE
from . import tbank_contract as tb

class RefundError(ValueError):pass

@dataclass(frozen=True)
class VerifiedCumulativeRefund:
    """Internal adapter receipt; never deserialized from client data."""
    provider:str
    merchant_ref:str
    external_id:str
    invoice_id:str
    original_minor:int
    cumulative_minor:int
    currency:str
    proof_kind:str
    proof_digest:str


def proportional(amount,target,original):
    return int((Decimal(amount)*target/original).quantize(Decimal(1),rounding=ROUND_HALF_UP))


class RefundService:
    def __init__(self,store):
        self.store=store;self.wallet=Wallet(store)

    def apply(self,proof):
        if not isinstance(proof,VerifiedCumulativeRefund):raise RefundError("Verified adapter receipt required")
        with self.store.transaction() as s:
            row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.id==proof.invoice_id).with_for_update().execution_options(populate_existing=True))
            if not row or not row.paid_at or row.active or row.status not in {"paid","refunded"}:
                raise RefundError("No verified paid invoice")
            if (row.provider,row.merchant_ref,row.external_id,row.price_rub_minor)!=(proof.provider,proof.merchant_ref,proof.external_id,proof.original_minor) or proof.currency!="RUB":
                raise RefundError("Refund identity mismatch")
            if (type(proof.cumulative_minor) is not int or not 1<=proof.cumulative_minor<=row.price_rub_minor or
                len(proof.proof_digest)!=64 or any(c not in "0123456789abcdef" for c in proof.proof_digest) or len(proof.proof_kind)>32):
                raise RefundError("Invalid cumulative refund proof")
            target=proof.cumulative_minor;previous=row.refunded_minor
            if target<=previous:return "duplicate"
            # Verify original credited amount before touching money.
            original_entry=s.scalar(select(WalletEntry).where(WalletEntry.user_id==row.user_id,WalletEntry.kind=="credit",WalletEntry.operation_key=="payment:"+row.id))
            if not original_entry or original_entry.amount_minor!=row.credits_minor:raise RefundError("Missing original wallet ledger")
            goal=proportional(row.credits_minor,target,row.price_rub_minor)
            if row.refunded_credits_minor!=proportional(row.credits_minor,previous,row.price_rub_minor):
                raise RefundError("Stored refund totals differ")
            delta=goal-row.refunded_credits_minor
            # CAS also protects SQLite; PostgreSQL row lock serializes receipts.
            changed=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.refunded_minor==previous)
                .values(refunded_minor=target,refunded_credits_minor=goal,status="refunded" if target==row.price_rub_minor else "paid",
                    refund_review=None,checkout_url=None).returning(PaymentInvoice.id))
            if not changed:raise RefundError("Concurrent refund")
            accruals=s.scalars(select(ReferralCommission).where(ReferralCommission.invoice_id==row.id,ReferralCommission.event=="accrual")
                .order_by(ReferralCommission.recipient_id,ReferralCommission.id)).all()
            ids=sorted({row.user_id,*[a.recipient_id for a in accruals]})
            list(s.scalars(select(User.id).where(User.id.in_(ids)).order_by(User.id).with_for_update(key_share=True)))
            event=PaymentRefundEvent(invoice_id=row.id,cumulative_minor=target,refund_minor=target-previous,credits_minor=delta,
                proof_kind=proof.proof_kind,proof_digest=proof.proof_digest,created_at=now())
            s.add(event);s.flush()
            if delta:self.wallet.reverse_payment_in(s,row.user_id,f"payment-refund:{row.id}:{target}",delta)
            for accrual in accruals:
                if accrual.payer_id!=row.user_id or accrual.payment_minor!=row.price_rub_minor or accrual.amount_minor<=0:
                    raise RefundError("Original commission ledger mismatch")
                already=s.scalar(select(func.coalesce(func.sum(ReferralRefundEvent.amount_minor),0)).where(ReferralRefundEvent.accrual_id==accrual.id))
                expected=proportional(accrual.amount_minor,previous,row.price_rub_minor)
                if already!=expected:raise RefundError("Stored commission reversal differs")
                amount=proportional(accrual.amount_minor,target,row.price_rub_minor)-already
                if not amount:continue
                account=s.scalar(select(ReferralAccount).where(ReferralAccount.user_id==accrual.recipient_id).with_for_update())
                if not account:raise RefundError("Missing commission account")
                taken=min(account.balance_minor,amount);owed=amount-taken
                if account.debt_minor>MAX_BALANCE-owed:raise RefundError("Referral debt limit")
                account.balance_minor-=taken;account.debt_minor+=owed
                s.add(ReferralRefundEvent(refund_event_id=event.id,accrual_id=accrual.id,recipient_id=accrual.recipient_id,
                    amount_minor=amount,balance_after_minor=account.balance_minor,debt_after_minor=account.debt_minor,created_at=now()))
            # Source keeps the one-time bonus and unique award. Never grant another after refund.
            return "refunded" if target==row.price_rub_minor else "partial_refund"


def tbank_full_receipt(row,raw):
    """GetState REFUNDED is documented as full return. Never interpret partial Amount."""
    if not tb.identity(row,raw,row.external_id):return None,"unknown"
    status=raw.get("Status")
    if status=="CONFIRMED" and tb.amount_matches(row,raw):return None,"confirmed"
    if status=="REFUNDING":return None,"refund_pending"
    if status=="PARTIAL_REFUNDED":return None,"partial_unknown"
    # The original paid receipt proves the full amount. A nonzero reduced amount
    # contradicts the full status; require review rather than guessing its meaning.
    if status!="REFUNDED" or type(raw.get("Amount")) is not int or raw["Amount"] not in (0,row.price_rub_minor):
        return None,"unknown"
    evidence=[row.external_id,row.id,row.provider_context["terminal_hash"],status,raw["Amount"]]
    return VerifiedCumulativeRefund("tbank",row.merchant_ref,row.external_id,row.id,row.price_rub_minor,row.price_rub_minor,
        "RUB","tbank_getstate_full",hashlib.sha256(json.dumps(evidence).encode()).hexdigest()),"verified"


def reconcile_tbank_once(store,adapter,*,enabled=False):
    """Read-only bank status call; separate gate and bounded one-row poll."""
    if not enabled or not adapter.enabled or adapter.provider!="tbank":return "disabled"
    stamp=now()
    with store.transaction() as s:
        row=s.scalar(select(PaymentInvoice).where(PaymentInvoice.provider=="tbank",PaymentInvoice.merchant_ref==adapter.merchant_ref,
            PaymentInvoice.status=="paid",PaymentInvoice.paid_at.is_not(None),PaymentInvoice.external_id.is_not(None),
            or_(PaymentInvoice.refund_next_at.is_(None),PaymentInvoice.refund_next_at<=stamp))
            .order_by(PaymentInvoice.refund_next_at.asc().nullsfirst(),PaymentInvoice.paid_at).limit(1))
        if not row:return "idle"
        claim=s.scalar(update(PaymentInvoice).where(PaymentInvoice.id==row.id,PaymentInvoice.status=="paid",
            or_(PaymentInvoice.refund_next_at.is_(None),PaymentInvoice.refund_next_at<=stamp))
            .values(refund_next_at=stamp+timedelta(hours=1)).returning(PaymentInvoice.id))
        if not claim:return "busy"
        if not adapter._route(row):
            row.refund_review="binding_mismatch"
            return "binding_mismatch"
    raw=adapter.read(row.external_id)
    proof,reason=tbank_full_receipt(row,raw)
    if proof:return RefundService(store).apply(proof)
    with store.transaction() as s:
        current=s.scalar(select(PaymentInvoice).where(PaymentInvoice.id==row.id).with_for_update())
        if current and current.status=="paid" and current.refunded_minor==row.refunded_minor and reason!="confirmed":
            if reason in ("partial_unknown","refund_pending"):
                from .lava_refunds import lock_recipients
                lock_recipients(s,current)
            # Do not clear an already detected refund hold on transport failure.
            if current.refund_review not in ("partial_unknown","refund_pending") or reason in ("partial_unknown","refund_pending"):
                current.refund_review=reason
    return reason
