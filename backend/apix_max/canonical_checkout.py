"""Canonical payment transport intent; no legacy debit/credit or bank API."""
import time
from datetime import datetime,timezone
from decimal import Decimal
from uuid import uuid4
from sqlalchemy import select,update,or_
from sqlalchemy.exc import IntegrityError
from .db import User,PaymentInvoice,CanonicalPaymentIntent as Intent
from .canonical_client import CanonicalError
from .canonical_payment_client import CheckoutError,email_address
from .canonical_pilot_client import valid_uuid

ACTIVE=("quoted","admitting","pending","creating","unknown","awaiting","review")
REMOTE=("pending","creating","unknown","awaiting","paid","refunded","failed","review")
CANONICAL_PAYMENT_LIVE_VERIFIED=False

def now():return datetime.now(timezone.utc)

class CanonicalCheckout:
    def __init__(self,store,client,owner_max_id,*,require_account_mode=False):
        self.store=store;self.client=client;self.owner=owner_max_id;self.require_account_mode=require_account_mode
    def allowed(self,actor):return type(actor) is int and actor==self.owner
    def _who(self,user_id,actor,purchase=False):
        if not self.allowed(actor):raise CheckoutError(403,"unavailable")
        with self.store.transaction() as s:
            user=s.get(User,user_id)
            if user is None or user.max_user_id!=actor or user.is_blocked:raise CheckoutError(403,"unavailable")
            # No replacement while a separate legacy MAX invoice is unresolved.
            if purchase and self._legacy_unresolved(s,user_id):
                raise CheckoutError(409,"legacy_invoice_unresolved")
        if self.require_account_mode:
            mode=self.client.account_mode(actor)
            if mode != {"mode":"telegram_linked","payment_eligible":True}:raise CheckoutError(403,"payment_not_eligible")
        account=self.client.me(actor)
        if account.get("linked") is not True:raise CheckoutError(403,"unlinked")
        return account["account_id"]
    @staticmethod
    def _legacy_unresolved(s,user_id):
        return s.scalar(select(PaymentInvoice.id).where(
            PaymentInvoice.user_id==user_id,or_(PaymentInvoice.active.is_(True),
            PaymentInvoice.status.not_in(("paid","failed","cancelled","expired")),
            PaymentInvoice.refund_review.is_not(None))).limit(1)) is not None
    def purchase_guard(self,user_id,actor):
        self._who(user_id,actor,True)
    @staticmethod
    def view(row,url=None):
        return {"id":row.id,"invoice_id":row.invoice_id,"state":row.state,"plan_key":row.plan_key,
            "price_rub_minor":row.price_rub_minor,"credits":row.credits,"refunded_rub_minor":row.refunded_rub_minor,
            "expires_at_unix":row.expires_at_unix,"error_code":row.error_code,
            "checkout_url":url if row.state=="awaiting" else None}
    def _owned(self,s,user_id,account,ident):
        if not valid_uuid(ident):raise CheckoutError(404,"not_found")
        row=s.scalar(select(Intent).where(Intent.id==ident,Intent.user_id==user_id,Intent.account_id==account))
        if row is None:raise CheckoutError(404,"not_found")
        return row
    def plans(self,user_id,actor):
        self._who(user_id,actor,True)
        return self.client.plans(actor)
    def active(self,user_id,actor):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=s.scalar(select(Intent).where(Intent.user_id==user_id,Intent.state.in_(ACTIVE)))
            if row is None:return None
            if row.account_id!=account:raise CheckoutError(409,"account_conflict")
            if self.require_account_mode and self._legacy_unresolved(s,user_id):return self.view(row)
            if row.state=="quoted":
                if row.expires_at_unix<=int(time.time()):
                    s.execute(update(Intent).where(Intent.id==row.id,Intent.state=="quoted").values(state="expired",quote_token=None,updated_at=now()))
                    return None
                return self.view(row)
            ident=row.id
        return self.status(user_id,actor,ident)
    def history(self,user_id,actor):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            return [self.view(row) for row in s.scalars(select(Intent).where(Intent.user_id==user_id,Intent.account_id==account).order_by(Intent.created_at.desc()).limit(30))]
    def quote(self,user_id,actor,key):
        account=self._who(user_id,actor,True)
        with self.store.transaction() as s:
            row=s.scalar(select(Intent).where(Intent.user_id==user_id,Intent.state.in_(ACTIVE)))
            if row:
                if row.account_id!=account:raise CheckoutError(409,"account_conflict")
                if row.state!="quoted":raise CheckoutError(409,"active_invoice")
                if row.plan_key==key and row.expires_at_unix>int(time.time()):return self.view(row)
                # The only replaceable state is a never-claimed local quote.
                changed=s.scalar(update(Intent).where(Intent.id==row.id,Intent.state=="quoted").values(state="cancelled",quote_token=None,updated_at=now()).returning(Intent.id))
                if changed is None:raise CheckoutError(409,"active_invoice")
        q=self.client.quote(actor,key)
        if self._who(user_id,actor,True)!=account:raise CheckoutError(409,"account_conflict")
        stamp=now()
        try:
            with self.store.transaction() as s:
                row=Intent(id=str(uuid4()),user_id=user_id,account_id=account,request_key=uuid4().hex,
                    plan_key=q["plan_key"],price_rub_minor=q["price_rub_minor"],credits=q["credits"],quote_token=q["quote_token"],
                    expires_at_unix=q["expires_at_unix"],state="quoted",refunded_rub_minor=0,created_at=stamp,updated_at=stamp)
                s.add(row);s.flush();return self.view(row)
        except IntegrityError:raise CheckoutError(409,"active_invoice") from None
    def _adopt(self,user_id,account,ident,receipt):
        try:
            with self.store.transaction() as s:
                row=self._owned(s,user_id,account,ident)
                if self.require_account_mode and self._legacy_unresolved(s,user_id):return self.view(row)
                if (row.invoice_id and row.invoice_id!=receipt["invoice_id"] or row.plan_key!=receipt["plan_key"] or
                    row.price_rub_minor!=receipt["price_rub_minor"] or Decimal(row.credits)!=Decimal(receipt["credits"])):raise CheckoutError()
                if receipt["refunded_rub_minor"]<row.refunded_rub_minor:return self.view(row)
                if row.state in ("refunded","failed") and row.state!=receipt["state"]:return self.view(row)
                if row.state=="paid" and receipt["state"] not in ("paid","refunded","review"):return self.view(row)
                if row.state not in ("admitting","unknown",*REMOTE):raise CheckoutError()
                old_state=row.state
                result=s.scalar(update(Intent).where(Intent.id==ident,Intent.state==old_state,Intent.refunded_rub_minor==row.refunded_rub_minor).values(
                    state=receipt["state"],invoice_id=receipt["invoice_id"],refunded_rub_minor=receipt["refunded_rub_minor"],quote_token=None,error_code=None,updated_at=now()).returning(Intent.id))
                s.refresh(row)
                return self.view(row,receipt["checkout_url"] if result is not None else None)
        except IntegrityError:raise CheckoutError() from None
    def admit(self,user_id,actor,ident,email):
        email=email_address(email)
        account=self._who(user_id,actor,True)
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if row.state=="quoted" and row.expires_at_unix<=int(time.time()):
                s.execute(update(Intent).where(Intent.id==ident,Intent.state=="quoted").values(state="expired",quote_token=None,updated_at=now()));s.refresh(row);return self.view(row)
            token,key=row.quote_token,row.request_key
            # Scrub the token at the irreversible local claim, before HTTP.
            claimed=s.scalar(update(Intent).where(Intent.id==ident,Intent.state=="quoted",Intent.quote_token.is_not(None)).values(state="admitting",quote_token=None,updated_at=now()).returning(Intent.id))
        if claimed is None:return self.status(user_id,actor,ident)
        try:
            if self._who(user_id,actor,True)!=account:raise CheckoutError(409,"account_conflict")
            receipt=self.client.admit(actor,token,key,email)
            if self._who(user_id,actor)!=account:raise CheckoutError(409,"account_conflict")
            return self._adopt(user_id,account,ident,receipt)
        except CanonicalError as exc:
            with self.store.transaction() as s:
                row=self._owned(s,user_id,account,ident)
                if row.state=="admitting":
                    definite=isinstance(exc,CheckoutError) and exc.definite
                    s.execute(update(Intent).where(Intent.id==ident,Intent.state=="admitting").values(
                        state="rejected" if definite else "unknown",error_code=exc.code if definite else None,updated_at=now()))
                    s.refresh(row)
                return self.view(row)
    def status(self,user_id,actor,ident):
        account=self._who(user_id,actor)
        with self.store.transaction() as s:
            row=self._owned(s,user_id,account,ident)
            if self.require_account_mode and self._legacy_unresolved(s,user_id):return self.view(row)
            if row.state not in ("admitting","unknown",*REMOTE):return self.view(row)
            key,invoice=row.request_key,row.invoice_id
        try:
            remote=self.client.status(actor,invoice_id=invoice,request_key=key)
            if self._who(user_id,actor)!=account:raise CheckoutError(409,"account_conflict")
            return self._adopt(user_id,account,ident,remote)
        except CanonicalError:
            with self.store.transaction() as s:
                # A stale checkout URL is never available from local storage.
                row=self._owned(s,user_id,account,ident);return self.view(row)
