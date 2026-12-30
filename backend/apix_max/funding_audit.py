"""Conservative read-only shadow funding evidence, never payout authorization.

Historical wallet credits are fungible, so no claimed FIFO lot allocation.
Before the target debit, every earlier debit is assumed to consume cash
first (worst case). At the target, available noncash is assumed spent first.
This computes a guaranteed lower bound, not a reconstruction of user intent.
All refund/debt/dispute history and incomplete snapshots fail closed.
"""
from .happywan_billing import captured_evidence, evidence_columns, evidence_payload, reserved_cost
from sqlalchemy import select,and_,or_
from .db import User,GenerationJob,WalletEntry,WalletDebtEntry,WalletReservation,PaymentInvoice,PaymentRefundEvent,LavaRefundNotice
from .operations_admin import OperationsAdmin,OperationsConflict

MAX_LEDGER=2000
MAX_INVOICES=1000


class FundingAudit:
    def __init__(self,store,*,enabled=False):self.store=store;self.ops=OperationsAdmin(store,enabled=enabled)

    @staticmethod
    def _result(job_id,*,state='review',reason='incomplete',lower=None,cost=None,rows=0,capture=False):
        return {'job_id':job_id,'state':state,'reason':reason,'minimum_cash_funded_minor':lower,'cost_minor':cost,
            'ledger_rows_checked':rows,'capture_verified':capture,'payout_authorized':False}

    def audit(self,actor,job_id):
        if type(job_id) is not int or not 1<=job_id<2**31:raise OperationsConflict('Недопустимый номер задачи')
        with self.store.transaction() as s:
            # One transaction-consistent snapshot, no write locks, no changes.
            conn=s.connection()
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if self.store.engine.dialect.name=='postgresql' else "BEGIN")
            self.ops._require(s,actor)
            result=self.audit_in(s,job_id)
            from .feed_funding import ForwardFunding
            result["forward_evidence"]=ForwardFunding(self.store).check_in(s,job_id,result)
            return result

    def audit_in(self,s,job_id):
        """Caller must provide a consistent read-only snapshot for an audit."""
        j=s.execute(select(GenerationJob.id,GenerationJob.user_id,GenerationJob.cost_minor,GenerationJob.kind,GenerationJob.status,
            GenerationJob.completed_at,GenerationJob.model_key,*evidence_columns(GenerationJob)).where(GenerationJob.id==job_id)).one_or_none()
        result=lambda **kw:self._result(job_id,cost=j.cost_minor if j else None,**kw)
        if j is None:return result(reason='job_missing')
        if j.cost_minor==0:return result(state='not_applicable',reason='sponsored_zero',lower=0)
        if j.cost_minor<0:return result(reason='invalid_cost')
        snapshot=evidence_payload(j); reserved=reserved_cost(j.model_key,snapshot,j.cost_minor,j.status=='done')
        if reserved is None:return result(reason='reserve_evidence_mismatch')
        uid=j.user_id;operation=f'generation:{job_id}'
        account=s.execute(select(User.credits_minor,User.credit_debt_minor).where(User.id==uid)).one_or_none()
        if not account:return result(reason='account_missing')
        # Separate debt-entry sequence cannot be safely interleaved into the
        # historical wallet order in every case. Do not invent timing or lots.
        if account.credit_debt_minor or s.scalar(select(WalletDebtEntry.id).where(WalletDebtEntry.user_id==uid).limit(1)) is not None:
            return result(reason='debt_history_requires_review')
        entries=s.execute(select(WalletEntry.id,WalletEntry.kind,WalletEntry.operation_key,WalletEntry.amount_minor,WalletEntry.balance_after)
            .where(WalletEntry.user_id==uid).order_by(WalletEntry.id).limit(MAX_LEDGER+1)).all()
        if len(entries)>MAX_LEDGER:return result(reason='ledger_bound_exceeded',rows=MAX_LEDGER)
        rows=len(entries)
        invoices=s.execute(select(PaymentInvoice.id,PaymentInvoice.status,PaymentInvoice.active,PaymentInvoice.provider,
            PaymentInvoice.external_id,PaymentInvoice.merchant_ref,PaymentInvoice.price_rub_minor,PaymentInvoice.credits_minor,
            PaymentInvoice.paid_at,PaymentInvoice.refunded_minor,PaymentInvoice.refunded_credits_minor,PaymentInvoice.refund_review)
            .where(PaymentInvoice.user_id==uid,or_(PaymentInvoice.paid_at.is_not(None),PaymentInvoice.status.in_(['paid','refunded'])))
            .order_by(PaymentInvoice.id).limit(MAX_INVOICES+1)).all()
        if len(invoices)>MAX_INVOICES:return result(reason='invoice_bound_exceeded',rows=rows)
        inv={i.id:i for i in invoices}
        if any(i.status=='refunded' or i.refunded_minor or i.refunded_credits_minor or i.refund_review for i in invoices):
            return result(reason='refund_or_dispute_requires_review',rows=rows)
        if inv and s.scalar(select(PaymentRefundEvent.id).where(PaymentRefundEvent.invoice_id.in_(inv)).limit(1)) is not None:
            return result(reason='refund_or_dispute_requires_review',rows=rows)
        # Even an unresolved authentic linked notice must prevent a funding
        # assertion. Check by exact payment identity as well as local linkage.
        if s.scalar(select(LavaRefundNotice.id).join(PaymentInvoice,or_(LavaRefundNotice.invoice_id==PaymentInvoice.id,
            and_(PaymentInvoice.provider=='lava',LavaRefundNotice.merchant_ref==PaymentInvoice.merchant_ref,
                LavaRefundNotice.external_id==PaymentInvoice.external_id,LavaRefundNotice.email_hash==PaymentInvoice.email_hash,
                LavaRefundNotice.offer_id==PaymentInvoice.offer_id))).where(PaymentInvoice.user_id==uid,PaymentInvoice.paid_at.is_not(None)).limit(1)) is not None:
            return result(reason='refund_or_dispute_requires_review',rows=rows)
        if any(e.kind=='payment_reversal' for e in entries):return result(reason='refund_or_dispute_requires_review',rows=rows)
        # Positive wallet amount plus a paid invoice is insufficient by itself:
        # exact key, same user, amount, paid_at, known provider and external
        # merchant identity are all required. Unmatched payment credit fails
        # closed; other credit categories are treated as noncash.
        cash_keys=set()
        pay_entries={e.operation_key:e for e in entries if e.kind=='credit' and e.operation_key.startswith('payment:')}
        for i in invoices:
            key='payment:'+i.id;e=pay_entries.get(key)
            if (i.status!='paid' or i.active or i.provider not in ('lava','tbank') or not i.paid_at or not i.external_id or not i.merchant_ref
                or i.price_rub_minor<=0 or i.credits_minor<=0 or e is None or e.amount_minor!=i.credits_minor):
                return result(reason='payment_credit_unverified',rows=rows)
            cash_keys.add(key)
        if set(pay_entries)!=cash_keys:return result(reason='payment_credit_unverified',rows=rows)

        running=0;cash_floor=0;lower=None
        for e in entries:
            delta=e.amount_minor
            if type(delta) is not int or not delta or running+delta<0 or running+delta!=e.balance_after:
                return result(reason='ledger_balance_mismatch',rows=rows)
            if e.kind=='reserve' and e.operation_key==operation:
                if delta!=-reserved or lower is not None:return result(reason='reserve_evidence_mismatch',rows=rows)
                # Proven minimum, even if all earlier debits consumed cash.
                lower=max(0,reserved-(running-cash_floor))
            if delta<0:cash_floor=max(0,cash_floor+delta)
            elif e.kind=='credit' and e.operation_key in cash_keys:cash_floor+=delta
            # All other inflows, including reservation releases and all
            # manual/bonus/exchange credits, can only add noncash here.
            running+=delta
            if not 0<=cash_floor<=running:return result(reason='ledger_balance_mismatch',rows=rows)
        if running!=account.credits_minor:return result(reason='ledger_balance_mismatch',rows=rows)
        if lower is None:return result(reason='reserve_evidence_missing',rows=rows)
        reservation=s.execute(select(WalletReservation.status,WalletReservation.amount_minor).where(
            WalletReservation.user_id==uid,WalletReservation.operation_key==operation)).one_or_none()
        refunds=[e for e in entries if e.operation_key==operation and e.kind=='refund']
        if not reservation or reservation.amount_minor!=reserved:return result(reason='reserve_evidence_mismatch',rows=rows)
        if reservation.status=='refunded' and j.status=='failed' and len(refunds)==1 and refunds[0].amount_minor==reserved:
            return result(state='not_applicable',reason='reservation_released',lower=0,rows=rows)
        if j.status=='done':
            if len(refunds)>1 or not captured_evidence(j.model_key,snapshot,j.cost_minor,reservation.amount_minor,reservation.status,-reserved,refunds[0].amount_minor if refunds else None):
                return result(reason='reserve_evidence_mismatch',rows=rows)
            lower=max(0,lower-(reserved-j.cost_minor))
        elif refunds:return result(reason='reserve_evidence_mismatch',rows=rows)
        if j.status!='done' or reservation.status!='captured' or not j.completed_at:
            return result(reason='capture_not_verified',lower=lower if reservation.status=='held' else None,rows=rows)
        category='fully_cash_lower_bound' if lower==j.cost_minor else 'partial_cash_lower_bound' if lower else 'cash_not_proven'
        return result(state=category,reason='conservative_shadow',lower=lower,rows=rows,capture=True)
