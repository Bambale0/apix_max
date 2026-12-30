"""Forward-only conservative funding observation; no payout or balance mutation."""
from datetime import datetime,timezone
import hashlib
import json
from .happywan_billing import reserved_cost
from sqlalchemy import select
from .db import FeedFundingClaim,GenerationJob,WalletEntry
from .funding_audit import FundingAudit,MAX_LEDGER
from .feed_rewards import FeedRewardService


def _prefix(s,uid,*,cutoff=None):
    q=select(WalletEntry.id,WalletEntry.kind,WalletEntry.operation_key,WalletEntry.amount_minor,WalletEntry.balance_after).where(WalletEntry.user_id==uid)
    if cutoff is not None:q=q.where(WalletEntry.id<=cutoff)
    rows=s.execute(q.order_by(WalletEntry.id).limit(MAX_LEDGER+1)).all()
    if not rows or len(rows)>MAX_LEDGER:return None,None
    digest=hashlib.sha256(json.dumps([list(r) for r in rows],separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    return rows[-1],digest


class ForwardFunding:
    def __init__(self,store):self.store=store;self.audit=FundingAudit(store)

    def stage_in(self,s,job,source,published):
        # Only the on_admitted callback for a newly inserted paid repeat may
        # call this: wallet reservation flushed under the remixer account lock.
        root=FeedRewardService._root(s,job,source)
        if not root or not published or published.generation_id!=source.id or job.status!='pending':return False
        evidence=self.audit.audit_in(s,job.id)
        if evidence['reason']!='capture_not_verified' or evidence['minimum_cash_funded_minor']!=job.cost_minor:return False
        debit,digest=_prefix(s,job.user_id)
        if not debit or (debit.kind,debit.operation_key,debit.amount_minor)!=('reserve',f'generation:{job.id}',-job.cost_minor):return False
        # No ON CONFLICT rewrite: exactly one observation, with last ledger ID
        # as cutoff. The entire claim commits or rolls back with admission.
        claim=self.store.insert(FeedFundingClaim).values(generation_id=job.id,source_id=source.id,root_id=root.id,
            author_id=root.user_id,remixer_id=job.user_id,debit_id=debit.id,cost_minor=job.cost_minor,
            ledger_digest=digest,evidence_version=1,created_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=[FeedFundingClaim.generation_id])
        return s.scalar(claim.returning(FeedFundingClaim.generation_id)) is not None

    def check_in(self,s,job_id,evidence):
        """Consistent read snapshot: only evidence/review, not an actual reward guard."""
        claim=s.get(FeedFundingClaim,job_id)
        if not claim:return 'no_admission_evidence'
        job=s.get(GenerationJob,job_id);source=s.get(GenerationJob,claim.source_id)
        root=FeedRewardService._root(s,job,source)
        reserved=reserved_cost(job.model_key,job.payload,job.cost_minor,job.status=='done') if job else None
        if not root or reserved is None or claim.evidence_version!=1 or (claim.root_id,claim.author_id,claim.remixer_id,claim.cost_minor)!=(root.id,root.user_id,job.user_id,reserved):return 'review'
        debit,digest=_prefix(s,job.user_id,cutoff=claim.debit_id)
        if not debit or digest!=claim.ledger_digest or (debit.id,debit.kind,debit.operation_key,debit.amount_minor)!=(claim.debit_id,'reserve',f'generation:{job.id}',-reserved):return 'review'
        if evidence['minimum_cash_funded_minor']!=job.cost_minor:return 'review'
        if evidence['capture_verified'] and evidence['state']=='fully_cash_lower_bound':return 'captured_candidate_only'
        if evidence['reason']=='capture_not_verified':return 'capture_pending'
        return 'review'
