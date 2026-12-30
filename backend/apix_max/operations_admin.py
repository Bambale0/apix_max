"""Read-only, bounded native MAX generation operations view.

No payload, user identity, provider IDs, URL, text, secrets, or actions.
A single joined statement supplies job and exact local reservation/ledger
evidence from the same statement snapshot; no fabricated upstream receipt.
"""
from datetime import datetime,timedelta,timezone
from .happywan_billing import captured_evidence, evidence_columns, evidence_payload, reserved_cost
from sqlalchemy import select,func,cast,String,literal,and_
from sqlalchemy.orm import aliased
from .db import User,OperationsAdminRole,GenerationJob as Job,WalletReservation,WalletEntry

STATES=('pending','submitting','processing','unknown','done','failed')
KINDS=('image','video','music','analysis','assistant')
ERRORS={'invalid_result','not_accepted','billing_mismatch','terminal_unverified','outcome_unknown','submission_interrupted','provider_task_conflict'}
SAMPLE=1000


class OperationsDenied(ValueError):pass
class OperationsConflict(ValueError):pass


def utc(value):return (value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)) if value else None


class OperationsAdmin:
    def __init__(self,store,*,enabled=False):self.store=store;self.enabled=enabled

    def _require(self,s,actor):
        user=s.get(User,actor)
        if not self.enabled or not user or user.is_blocked or not s.get(OperationsAdminRole,actor):raise OperationsDenied('Доступ ограничен')

    def granted(self,actor):
        with self.store.transaction() as s:
            try:self._require(s,actor);return True
            except OperationsDenied:return False

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!='sqlite':raise OperationsDenied('Local role grant only')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise OperationsDenied('User unavailable')
            s.execute(self.store.insert(OperationsAdminRole).values(user_id=user.id).on_conflict_do_nothing())

    @staticmethod
    def _query(filters,limit):
        # Only the required scalar columns are read, never private payload/result.
        page=select(Job.id,Job.user_id,Job.model_key,Job.kind,Job.status,Job.cost_minor,Job.catalog_revision,
            *evidence_columns(Job),Job.created_at,Job.claimed_at,Job.completed_at,Job.poll_after,Job.error_code,
            Job.provider_task_id.is_not(None).label('has_provider_task'),Job.provider_client_id.is_not(None).label('has_operation')
            ).where(*filters).order_by(Job.id.desc()).limit(limit).subquery()
        r=aliased(WalletReservation);debit=aliased(WalletEntry);refund=aliased(WalletEntry)
        key=literal('generation:')+cast(page.c.id,String)
        return select(page,r.status.label('reservation_status'),r.amount_minor.label('reservation_minor'),
            debit.amount_minor.label('debit_minor'),refund.amount_minor.label('refund_minor')).select_from(page).outerjoin(r,and_(r.user_id==page.c.user_id,r.operation_key==key)
            ).outerjoin(debit,and_(debit.user_id==page.c.user_id,debit.operation_key==key,debit.kind=='reserve')
            ).outerjoin(refund,and_(refund.user_id==page.c.user_id,refund.operation_key==key,refund.kind=='refund')).order_by(page.c.id.desc())

    @staticmethod
    def _card(row,now):
        cost=row.cost_minor;state=row.status
        expected='captured' if state=='done' else 'refunded' if state=='failed' else 'held'
        if cost==0:
            evidence='not_applicable' if row.kind in ('analysis','assistant') and all(v is None for v in (row.reservation_status,row.reservation_minor,row.debit_minor,row.refund_minor)) else 'mismatch'
        elif row.reservation_status is None:evidence='missing'
        elif state=='done':evidence='matched' if captured_evidence(row.model_key,evidence_payload(row),cost,row.reservation_minor,row.reservation_status,row.debit_minor,row.refund_minor) else 'mismatch'
        elif reserved_cost(row.model_key,evidence_payload(row),cost,False)!=cost or row.reservation_status!=expected or row.reservation_minor!=cost or row.debit_minor!=-cost or (row.refund_minor!=cost if expected=='refunded' else row.refund_minor is not None):evidence='mismatch'
        else:evidence='matched'
        flag=None
        if state=='unknown':flag='reconciliation_required'
        elif state=='submitting' and (not row.claimed_at or utc(row.claimed_at)<=now-timedelta(hours=2)):flag='submission_overdue'
        elif state=='pending' and utc(row.created_at)<=now-timedelta(minutes=5):flag='queued_over_5m'
        elif state=='processing' and (not row.has_provider_task or not row.poll_after or utc(row.poll_after)<=now-timedelta(minutes=2)):flag='poll_overdue'
        return {'id':row.id,'model':row.model_key,'kind':row.kind,'status':state,'catalog_revision':row.catalog_revision,
            'created_at':utc(row.created_at).isoformat(),'claimed_at':utc(row.claimed_at).isoformat() if row.claimed_at else None,
            'completed_at':utc(row.completed_at).isoformat() if row.completed_at else None,'poll_after':utc(row.poll_after).isoformat() if row.poll_after else None,
            'error_code':row.error_code if row.error_code in ERRORS else 'unclassified' if row.error_code else None,
            'has_provider_task':bool(row.has_provider_task),'has_operation':bool(row.has_operation),
            'cost_minor':cost,'reservation_status':row.reservation_status,'reservation_minor':row.reservation_minor,
            'debit_minor':row.debit_minor,'refund_minor':row.refund_minor,'ledger_evidence':evidence,
            'attention':flag,'review_required':bool(flag or evidence in ('missing','mismatch'))}

    def listing(self,actor,*,status=None,kind=None,model=None,job_id=None,before=None,limit=30,now=None):
        if status is not None and status not in STATES:raise OperationsConflict('Неизвестный статус')
        if kind is not None and kind not in KINDS:raise OperationsConflict('Неизвестный тип')
        if model is not None and (not isinstance(model,str) or not 1<=len(model)<=128):raise OperationsConflict('Недопустимая модель')
        if type(limit) is not int or not 1<=limit<=100 or any(v is not None and (type(v) is not int or not 1<=v<2**31) for v in (job_id,before)):raise OperationsConflict('Недопустимый фильтр')
        filters=[]
        for value,column in ((status,Job.status),(kind,Job.kind),(model,Job.model_key),(job_id,Job.id)):
            if value is not None:filters.append(column==value)
        if before is not None:filters.append(Job.id<before)
        stamp=now or datetime.now(timezone.utc)
        with self.store.transaction() as s:
            self._require(s,actor)
            rows=s.execute(self._query(filters,limit+1)).all()
            return {'items':[self._card(r,stamp) for r in rows[:limit]],'next_before':rows[limit-1].id if len(rows)>limit else None,'as_of':stamp.isoformat()}

    def overview(self,actor,now=None):
        stamp=now or datetime.now(timezone.utc)
        with self.store.transaction() as s:
            self._require(s,actor)
            rows=s.execute(self._query([],SAMPLE)).all()
            cards=[self._card(r,stamp) for r in rows]
            counts={state:0 for state in STATES};review=0;ledger=0;held=0
            for card in cards:
                counts[card['status']]+=1;review+=card['review_required'];ledger+=card['ledger_evidence'] in ('missing','mismatch')
                if card['ledger_evidence']=='matched' and card['reservation_status']=='held':held+=card['reservation_minor']
            return {'scope':'recent_jobs','sample_limit':SAMPLE,'sample_count':len(cards),'status_counts':counts,
                'review_count':review,'ledger_issue_count':ledger,'matched_held_minor':held,'as_of':stamp.isoformat()}
