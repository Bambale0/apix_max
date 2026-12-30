"""Read-only MAX cash receipts and local credit usage, never procurement profit."""
from datetime import datetime,time,timedelta,timezone
from zoneinfo import ZoneInfo
from .happywan_billing import captured_evidence, evidence_columns, evidence_payload
from sqlalchemy import select,and_,or_,func,cast,String
from sqlalchemy.orm import aliased
from .db import User,FinanceAdminRole,PaymentInvoice as Invoice,PaymentRefundEvent as Refund,WalletEntry,WalletReservation,GenerationJob as Job,LavaRefundNotice

MAX_ROWS=20000
MOSCOW=ZoneInfo('Europe/Moscow')
PROVIDERS=('lava','tbank')


class FinanceDenied(ValueError):pass
class FinanceConflict(ValueError):pass


def utc(t):return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _money(n):return str(int(n))  # exact decimal minor-unit string, even beyond JS safe integers


def _bounded(s,q):
    rows=s.execute(q.limit(MAX_ROWS+1)).all()
    if len(rows)>MAX_ROWS:raise FinanceConflict('Слишком много записей. Выберите более короткий период.')
    return rows


def _paid(row):
    return (row.provider in PROVIDERS and row.status in ('paid','refunded') and not row.active and row.paid_at is not None
        and bool(row.merchant_ref) and bool(row.external_id) and row.price_rub_minor>0 and row.credits_minor>0
        and row.original_credit==row.credits_minor)


class FinanceAdmin:
    def __init__(self,store,*,enabled=False):self.store=store;self.enabled=enabled

    def _require(self,s,actor):
        u=s.get(User,actor)
        if not self.enabled or not u or u.is_blocked or not s.get(FinanceAdminRole,actor):raise FinanceDenied('Доступ ограничен')

    def granted(self,actor):
        with self.store.transaction() as s:
            try:self._require(s,actor);return True
            except FinanceDenied:return False

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!='sqlite':raise FinanceDenied('Local role grant only')
        with self.store.transaction() as s:
            u=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not u or u.is_blocked:raise FinanceDenied('User unavailable')
            s.execute(self.store.insert(FinanceAdminRole).values(user_id=u.id).on_conflict_do_nothing())

    def report(self,actor,days=1,*,stamp=None):
        if type(days) is not int or days not in (1,7,30):raise FinanceConflict('Выберите 1, 7 или 30 дней')
        end=utc(stamp or datetime.now(timezone.utc));today=end.astimezone(MOSCOW).date()
        start=datetime.combine(today-timedelta(days=days-1),time.min,MOSCOW).astimezone(timezone.utc)
        with self.store.transaction() as s:
            conn=s.connection();conn.exec_driver_sql('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY' if self.store.engine.dialect.name=='postgresql' else 'BEGIN')
            self._require(s,actor)
            return self._report_in(s,start,end,days)

    @staticmethod
    def _report_in(s,start,end,days):
        # Only exact paid invoice plus original owner-scoped credit can be cash.
        credit=aliased(WalletEntry)
        binding=and_(credit.user_id==Invoice.user_id,credit.kind=='credit',credit.operation_key=='payment:'+Invoice.id)
        fields=(Invoice.provider,Invoice.status,Invoice.active,Invoice.paid_at,Invoice.price_rub_minor,Invoice.credits_minor,
            Invoice.merchant_ref,Invoice.external_id,credit.amount_minor.label('original_credit'))
        other=aliased(Refund)
        summed=select(func.coalesce(func.sum(other.refund_minor),0)).where(other.invoice_id==Invoice.id).correlate(Invoice).scalar_subquery()
        payment_rows=_bounded(s,select(*fields,Invoice.refunded_minor,summed.label('refund_total')).select_from(Invoice).outerjoin(credit,binding).where(or_(
            and_(Invoice.paid_at>=start,Invoice.paid_at<end),
            and_(Invoice.paid_at.is_(None),Invoice.status.in_(['paid','refunded']),Invoice.created_at>=start,Invoice.created_at<end))))
        by={p:{'gross_minor':0,'refund_minor':0,'paid_count':0,'refund_count':0} for p in PROVIDERS}
        invalid_payments=0;invalid_refunds=0;refund_ledger_mismatches=0
        for row in payment_rows:
            if not _paid(row):invalid_payments+=1;continue
            bucket=by[row.provider];bucket['gross_minor']+=row.price_rub_minor;bucket['paid_count']+=1
            if row.refund_total!=row.refunded_minor or not 0<=row.refunded_minor<=row.price_rub_minor or (row.status=='refunded')!=(row.refunded_minor==row.price_rub_minor):refund_ledger_mismatches+=1
        # Refund deltas are recognized on their local verified receipt date,
        # not subtracted retroactively on original payment date. A payout can
        # therefore be negative within the selected period.
        refund_rows=_bounded(s,select(*fields,Invoice.refunded_minor,Refund.cumulative_minor,Refund.refund_minor,Refund.proof_kind,
            Refund.proof_digest,Refund.created_at.label("refund_at"),summed.label('refund_total')).select_from(Refund).join(Invoice,Invoice.id==Refund.invoice_id).outerjoin(credit,binding)
            .where(Refund.created_at>=start,Refund.created_at<end))
        for row in refund_rows:
            kind={'lava':'lava_v3_full','tbank':'tbank_getstate_full'}.get(row.provider)
            if (not _paid(row) or row.proof_kind!=kind or len(row.proof_digest)!=64 or any(c not in '0123456789abcdef' for c in row.proof_digest)
                or utc(row.refund_at)<utc(row.paid_at) or not 0<row.refund_minor<=row.cumulative_minor<=row.refunded_minor<=row.price_rub_minor or row.refund_total!=row.refunded_minor):
                invalid_refunds+=1;continue
            bucket=by[row.provider];bucket['refund_minor']+=row.refund_minor;bucket['refund_count']+=1
        # Pending/unknown is a current snapshot of invoices created during the
        # period, never booked as cash. Disputes count separately, not as refunds.
        pending_rows=s.execute(select(Invoice.status,func.count()).where(Invoice.created_at>=start,Invoice.created_at<end,
            Invoice.active.is_(True)).group_by(Invoice.status)).all()
        pending=sum(n for status,n in pending_rows if status in ('pending_create','awaiting_payment','creating'))
        unknown=sum(n for status,n in pending_rows if status not in ('pending_create','awaiting_payment','creating'))
        disputes=s.scalar(select(func.count()).select_from(Invoice).where(Invoice.created_at>=start,Invoice.created_at<end,Invoice.refund_review.is_not(None))) or 0
        notices=s.scalar(select(func.count()).select_from(LavaRefundNotice).where(LavaRefundNotice.received_at>=start,LavaRefundNotice.received_at<end,
            LavaRefundNotice.status.not_in(('applied','superseded')))) or 0
        # Captured local credits are not rubles and do not imply supplier cost.
        reserve=aliased(WalletReservation);debit=aliased(WalletEntry);release=aliased(WalletEntry)
        op='generation:'+cast(Job.id,String)
        completed=_bounded(s,select(Job.cost_minor,Job.model_key,*evidence_columns(Job),reserve.amount_minor.label('held'),reserve.status.label('reservation_status'),
            debit.amount_minor.label('debit'),release.amount_minor.label('release')).select_from(Job)
            .outerjoin(reserve,and_(reserve.user_id==Job.user_id,reserve.operation_key==op))
            .outerjoin(debit,and_(debit.user_id==Job.user_id,debit.operation_key==op,debit.kind=='reserve'))
            .outerjoin(release,and_(release.user_id==Job.user_id,release.operation_key==op,release.kind=='refund'))
            .where(Job.status=='done',Job.completed_at>=start,Job.completed_at<end))
        captured=0;spent=0;sponsored=0;invalid_jobs=0
        for row in completed:
            if row.cost_minor==0 and row.held is None and row.debit is None and row.release is None:sponsored+=1
            elif captured_evidence(row.model_key,evidence_payload(row),row.cost_minor,row.held,row.reservation_status,row.debit,row.release):
                captured+=1;spent+=row.cost_minor
            else:invalid_jobs+=1
        def public(b):return {**b,'gross_minor':_money(b['gross_minor']),'refund_minor':_money(b['refund_minor']),'net_minor':_money(b['gross_minor']-b['refund_minor'])}
        total={k:sum(b[k] for b in by.values()) for k in next(iter(by.values()))}
        return {'days':days,'timezone':'Europe/Moscow','start_utc':start.isoformat(),'end_utc':end.isoformat(),
            'totals':public(total),'methods':[{'method':p,**public(by[p])} for p in PROVIDERS],
            'payment_review':{'unverified_paid_count':invalid_payments,'unverified_refund_count':invalid_refunds,'refund_ledger_mismatch_count':refund_ledger_mismatches,'pending_created_count':pending,
                'unknown_created_count':unknown,'invoice_review_created_count':disputes,'unresolved_notice_received_count':notices},
            'usage':{'captured_count':captured,'captured_credits_minor':_money(spent),'sponsored_count':sponsored,'unverified_completed_count':invalid_jobs},
            'profit_available':False}
