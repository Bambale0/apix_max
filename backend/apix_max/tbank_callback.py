"""Authenticated T-Bank notification inbox. Only schedules canonical read reconciliation."""
import hmac
import json
import re
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select

from .db import PaymentInvoice, TbankCallbackNotice
from .tbank import make_token
from . import tbank_contract as tb

MAX_BODY = 32_768
REFUND_STATUSES = frozenset(('REFUNDED', 'PARTIAL_REFUNDED', 'REFUNDING'))
STATUSES = tb.PENDING | tb.FAILED | REFUND_STATUSES | {'CONFIRMED'}
ACTIVE_STATUSES = frozenset(('unknown_create', 'awaiting_payment', 'unknown_payment'))
# An Init POST may still be in flight while status is 'creating'; its regular
# claim timeout or create completion will schedule the read. Never shorten it.


class CallbackError(ValueError):
    pass


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise CallbackError('Duplicate field')
        result[key] = value
    return result


def authenticate(body, password, terminal_hash):
    if not body or len(body) > MAX_BODY:
        raise CallbackError('Malformed event')
    try:
        event = json.loads(body.decode('utf-8'), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise CallbackError('Malformed event') from None
    if not isinstance(event, dict) or 'Password' in event:
        raise CallbackError('Malformed event')
    signature = event.get('Token')
    if not isinstance(signature, str) or not re.fullmatch(r'[a-f0-9]{64}', signature):
        raise CallbackError('Unverified event')
    if any(type(value) not in (str, int, bool, list, dict) for value in event.values()):
        raise CallbackError('Malformed event')
    if tb.terminal_hash(event.get('TerminalKey')) != terminal_hash or not hmac.compare_digest(signature, make_token(event, password)):
        raise CallbackError('Unverified event')
    order = event.get('OrderId')
    external = tb.payment_id(event.get('PaymentId'))
    status = event.get('Status')
    amount = event.get('Amount')
    if isinstance(amount, str) and re.fullmatch(r'0|[1-9][0-9]{0,17}', amount):
        amount = int(amount)
    if (not isinstance(order, str) or not re.fullmatch(r'[a-f0-9]{32}', order) or not external
            or not isinstance(status, str) or status not in STATUSES or type(amount) is not int
            or not 0 <= amount < 10**18 or type(event.get('Success')) is not bool
            or type(event.get('ErrorCode')) not in (int, str)
            or event.get('Currency', 'RUB') not in ('RUB', '643', 643)):
        raise CallbackError('Malformed event')
    return str(UUID(hex=order)), external, status, amount


class TbankCallbackInbox:
    def __init__(self, store, *, runtime, password, enabled=False):
        self.store = store
        self.merchant_ref = runtime.merchant_ref
        self.terminal_hash = runtime.context.get('terminal_hash')
        self.password = password
        self.enabled = bool(enabled and runtime.worker_enabled and self.merchant_ref
                            and tb.context_valid(runtime.context) and password)

    def receive(self, body):
        if not self.enabled:
            raise CallbackError('Disabled')
        invoice_id, external, status, amount = authenticate(body, self.password, self.terminal_hash)
        stamp = datetime.now(timezone.utc)
        with self.store.transaction() as s:
            row = s.scalar(select(PaymentInvoice).where(PaymentInvoice.id == invoice_id,
                PaymentInvoice.provider == tb.TBANK, PaymentInvoice.merchant_ref == self.merchant_ref).with_for_update())
            if (not row or not tb.context_valid(row.provider_context)
                    or row.provider_context['terminal_hash'] != self.terminal_hash
                    or row.status == 'pending_create'
                    or (row.external_id is not None and row.external_id != external)
                    or (status not in REFUND_STATUSES and amount != row.price_rub_minor)
                    or (status in REFUND_STATUSES and amount > row.price_rub_minor)):
                raise CallbackError('Unverified invoice')
            # Never adopt PaymentId from a notification or credit from its status.
            # One wake per exact invoice/status; repeated bank deliveries cannot
            # continually reset a worker's backoff. No raw/card data are retained.
            stmt = self.store.insert(TbankCallbackNotice).values(invoice_id=invoice_id, status=status,
                received_at=stamp, evidence_digest=sha256(body).hexdigest()).on_conflict_do_nothing(
                    index_elements=[TbankCallbackNotice.invoice_id, TbankCallbackNotice.status])
            if not s.scalar(stmt.returning(TbankCallbackNotice.invoice_id)):
                return
            if row.active and row.status in ACTIVE_STATUSES:
                row.next_at = stamp
            elif row.status == 'paid' and status in REFUND_STATUSES and row.external_id == external:
                row.refund_next_at = stamp
