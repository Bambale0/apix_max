"""Fixed original-author royalty for an explicitly admitted paid feed repeat."""
from datetime import datetime,timezone
from pydantic import BaseModel,ConfigDict,Field
from .happywan_billing import captured_evidence
from sqlalchemy import select,update,func
from .db import (FeedRewardPolicy,FeedRewardPolicyChange,FeedRewardIntent,FeedRewardPayout,GenerationJob,
    WalletReservation,WalletEntry,User,ReferralAccount)
from .referrals import ReferralService,ReferralDenied,ReferralConflict,LIMIT

DEFAULT={"revision":1,"enabled":False,"reward_minor":500}


def now():return datetime.now(timezone.utc)


def policy_view(row):
    return {key:getattr(row,key) for key in DEFAULT} if row else dict(DEFAULT)


class RewardPolicyChange(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(strict=True,ge=1)
    enabled:bool=Field(strict=True)
    reward_minor:int=Field(strict=True,ge=0,le=10**9)


class FeedRewardService:
    def __init__(self,store,*,admission_enabled=False,admin_enabled=False):
        self.store=store;self.admission_enabled=admission_enabled
        self.referrals=ReferralService(store,admin_enabled=admin_enabled)

    def admin_view(self,actor):
        with self.store.transaction() as s:
            self.referrals._admin(s,actor)
            return {"activation_allowed":self.admission_enabled,"policy":policy_view(s.get(FeedRewardPolicy,1))}

    def change(self,actor,data):
        with self.store.transaction() as s:
            self.referrals._admin(s,actor)
            if data.enabled and (not self.admission_enabled or data.reward_minor<=0):
                raise ReferralDenied("Активация вознаграждений пока закрыта")
            s.execute(self.store.insert(FeedRewardPolicy).values(id=1,**DEFAULT).on_conflict_do_nothing(index_elements=[FeedRewardPolicy.id]))
            row=s.scalar(select(FeedRewardPolicy).where(FeedRewardPolicy.id==1).with_for_update())
            before=policy_view(row)
            if row.revision!=data.expected_revision:raise ReferralConflict("Условия изменились")
            revision=row.revision+1;after={"revision":revision,"enabled":data.enabled,"reward_minor":data.reward_minor}
            claim=s.scalar(update(FeedRewardPolicy).where(FeedRewardPolicy.id==1,FeedRewardPolicy.revision==data.expected_revision)
                .values(**after).returning(FeedRewardPolicy.id))
            if not claim:raise ReferralConflict("Условия изменились")
            s.add(FeedRewardPolicyChange(revision=revision,actor_id=actor,before=before,after=after,created_at=now()))
            return after

    def audit(self,actor):
        with self.store.transaction() as s:
            self.referrals._admin(s,actor)
            rows=s.scalars(select(FeedRewardPolicyChange).order_by(FeedRewardPolicyChange.revision.desc()).limit(100)).all()
            return [{"revision":r.revision,"actor_id":r.actor_id,"before":r.before,"after":r.after,"created_at":r.created_at.isoformat()} for r in rows]

    @staticmethod
    def _root(s,job,source):
        if not job or not source or job.kind not in ("image","video") or job.trend_source_id is not None or job.cost_minor<=0:
            return None
        root=s.get(GenerationJob,job.root_source_id) if job.root_source_id else None
        if not root or root.repeat_source_id is not None or root.trend_source_id is not None or root.root_source_id is not None:
            return None
        if source.status!="done" or root.status!="done" or root.kind!=job.kind or job.repeat_source_id!=source.id:
            return None
        if (source.root_source_id or source.id,source.root_author_id or source.user_id)!=(root.id,root.user_id) or job.root_author_id!=root.user_id:
            return None
        if job.user_id in (root.user_id,source.user_id):return None
        return root

    def stage_in(self,s,job,source,published):
        """Only RepeatService can call on a newly admitted public recipe."""
        if not self.admission_enabled:return False
        policy=s.scalar(select(FeedRewardPolicy).where(FeedRewardPolicy.id==1).with_for_update(read=True))
        if not policy or not policy.enabled or not 1<=policy.reward_minor<=10**9:return False
        root=self._root(s,job,source)
        if not root or not published or published.generation_id!=source.id:return False
        owner=s.get(User,root.user_id)
        if not owner or owner.is_blocked:return False
        claim=self.store.insert(FeedRewardIntent).values(generation_id=job.id,source_id=source.id,root_id=root.id,
            author_id=root.user_id,remixer_id=job.user_id,publication_key=published.public_key,policy_revision=policy.revision,
            amount_minor=policy.reward_minor,status="pending",created_at=now()).on_conflict_do_nothing(index_elements=[FeedRewardIntent.generation_id])
        return s.scalar(claim.returning(FeedRewardIntent.generation_id)) is not None

    def settle_once(self,*,enabled=False):
        """Local one-shot settlement. Never calls a provider, charges, or transfers."""
        if not enabled:return "disabled"
        with self.store.transaction() as s:
            intent=s.scalar(select(FeedRewardIntent).join(GenerationJob,GenerationJob.id==FeedRewardIntent.generation_id)
                .where(FeedRewardIntent.status=="pending",GenerationJob.status.in_(("done","failed")))
                .order_by(FeedRewardIntent.generation_id).limit(1).with_for_update(of=FeedRewardIntent,skip_locked=True))
            if not intent:return "idle"
            job=s.get(GenerationJob,intent.generation_id)
            source=s.get(GenerationJob,intent.source_id)
            root=self._root(s,job,source)
            stamp=now()
            if job.status=="failed":
                intent.status="skipped";intent.settled_at=stamp;return "skipped"
            reserve=s.scalar(select(WalletReservation).where(WalletReservation.user_id==job.user_id,
                WalletReservation.operation_key==f"generation:{job.id}"))
            debit=s.scalar(select(WalletEntry).where(WalletEntry.user_id==job.user_id,WalletEntry.operation_key==f"generation:{job.id}",WalletEntry.kind=="reserve"))
            refund=s.scalar(select(WalletEntry.amount_minor).where(WalletEntry.user_id==job.user_id,WalletEntry.operation_key==f"generation:{job.id}",WalletEntry.kind=="refund"))
            if (not root or not job.completed_at or not job.result or not job.result.get("media_ids") or
                (intent.root_id,intent.author_id,intent.remixer_id)!=(root.id,root.user_id,job.user_id) or
                not reserve or not debit or not captured_evidence(job.model_key,job.payload,job.cost_minor,reserve.amount_minor,reserve.status,debit.amount_minor,refund)):
                intent.status="review";intent.settled_at=stamp;return "review"
            owner=s.scalar(select(User).where(User.id==intent.author_id).with_for_update(key_share=True))
            if not owner or owner.is_blocked:
                intent.status="review";intent.settled_at=stamp;return "review"
            account=self.referrals.account_in(s,intent.author_id)
            # Same account lock used by commission/refund/cashout mutations.
            s.refresh(account)
            if account.balance_minor>LIMIT-intent.amount_minor:
                intent.status="review";intent.settled_at=stamp;return "review"
            claim=s.scalar(update(FeedRewardIntent).where(FeedRewardIntent.generation_id==intent.generation_id,FeedRewardIntent.status=="pending")
                .values(status="earned",settled_at=stamp).returning(FeedRewardIntent.generation_id))
            if not claim:return "busy"
            amount=intent.amount_minor
            repaid=min(account.debt_minor,amount)
            account.debt_minor-=repaid;account.balance_minor+=amount-repaid
            s.add(FeedRewardPayout(generation_id=intent.generation_id,amount_minor=amount,credits_spent_minor=job.cost_minor,
                balance_after_minor=account.balance_minor,debt_after_minor=account.debt_minor,created_at=stamp))
            return "earned"

    @staticmethod
    def owner_stats_in(s,user_id):
        rows=s.execute(select(FeedRewardPayout,FeedRewardIntent).join(FeedRewardIntent,FeedRewardIntent.generation_id==FeedRewardPayout.generation_id)
            .where(FeedRewardIntent.author_id==user_id).order_by(FeedRewardPayout.created_at.desc(),FeedRewardPayout.generation_id.desc()).limit(100)).all()
        total=s.scalar(select(func.coalesce(func.sum(FeedRewardPayout.amount_minor),0)).join(FeedRewardIntent,
            FeedRewardIntent.generation_id==FeedRewardPayout.generation_id).where(FeedRewardIntent.author_id==user_id)) or 0
        # Original work belongs to this user. Do not return remixer identity,
        # derived private generation IDs, input prompts, or reference IDs.
        return {"feed_earned_minor":total,"feed_reward_history":[{"root_id":i.root_id,"amount_minor":p.amount_minor,
            "created_at":p.created_at.isoformat()} for p,i in rows]}
