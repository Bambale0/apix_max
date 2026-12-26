"""Conservative first-touch burst review; never ban, debit, or notify externally."""
from datetime import datetime,timedelta,timezone
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update,func,case,exists
from .db import (User,ReferralLineage,GenerationJob,PaymentInvoice,ReferralRiskPolicy,ReferralRiskPolicyChange,
    ReferralRiskCase,ReferralRiskEvent,ReferralRiskReviewer)
from .referrals import ReferralService,ReferralDenied,ReferralConflict

DEFAULT={"revision":1,"enabled":False,"window_minutes":60,"min_l1":25,"inactive_bps":9500}


def now():return datetime.now(timezone.utc)
def utc(value):return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
def policy_view(row):return {key:getattr(row,key) for key in DEFAULT} if row else dict(DEFAULT)


class RiskPolicyChange(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(strict=True,ge=1)
    enabled:bool=Field(strict=True)
    window_minutes:int=Field(strict=True,ge=1,le=1440)
    min_l1:int=Field(strict=True,ge=2,le=10000)
    inactive_bps:int=Field(strict=True,ge=1,le=10000)


class RiskReview(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version:int=Field(strict=True,ge=1)
    action:Literal["release","keep"]
    reason:Literal["legitimate_activity","insufficient_evidence","suspicious_activity","manual_review"]


def open_case(s,user_id):
    return s.scalar(select(ReferralRiskCase).where(ReferralRiskCase.referrer_id==user_id,ReferralRiskCase.status=="open"))


def risk_hold(s,user_id):return open_case(s,user_id) is not None


def snapshot(s,referrer,start,end):
    recent=select(ReferralLineage.user_id.label("uid")).where(ReferralLineage.l1_id==referrer,
        ReferralLineage.created_at>=start,ReferralLineage.created_at<=end).subquery()
    generated=exists(select(GenerationJob.id).where(GenerationJob.user_id==recent.c.uid))
    paid=exists(select(PaymentInvoice.id).where(PaymentInvoice.user_id==recent.c.uid,PaymentInvoice.status=="paid",
        PaymentInvoice.paid_at.is_not(None),PaymentInvoice.price_rub_minor>PaymentInvoice.refunded_minor,PaymentInvoice.credits_minor>0))
    total,gen,pay=s.execute(select(func.count(recent.c.uid),func.count(case((generated,1))),
        func.count(case((paid,1)))).select_from(recent)).one()
    return int(total or 0),int(gen or 0),int(pay or 0)


def should_flag(total,gen,paid,minimum,bps):
    return total>=minimum and paid==0 and (total-max(gen,paid))*10000>=bps*total


class ReferralRiskService:
    def __init__(self,store,*,detector_enabled=False,admin_enabled=False,review_enabled=False):
        self.store=store;self.detector_enabled=detector_enabled;self.review_enabled=review_enabled
        self.admin=ReferralService(store,admin_enabled=admin_enabled)

    def evaluate_locked_in(self,s,referrer_id,stamp=None):
        """Caller holds NO KEY UPDATE on referrer; also cashout/review lock."""
        prior=open_case(s,referrer_id)
        if prior:return prior
        if not self.detector_enabled:return None
        policy=s.scalar(select(ReferralRiskPolicy).where(ReferralRiskPolicy.id==1).with_for_update(read=True))
        if not policy or not policy.enabled:return None
        stamp=stamp or now();start=stamp-timedelta(minutes=policy.window_minutes)
        # A reviewed release resets only that observation window, not all future
        # detection. The exact immutable lineage is never removed or re-bound.
        released=s.scalar(select(func.max(ReferralRiskCase.released_at)).where(ReferralRiskCase.referrer_id==referrer_id,
            ReferralRiskCase.status=="released"))
        if released:start=max(start,utc(released))
        total,gen,paid=snapshot(s,referrer_id,start,stamp)
        if not should_flag(total,gen,paid,policy.min_l1,policy.inactive_bps):return None
        cid=str(uuid4());ratio=(total-max(gen,paid))*10000//total
        claim=self.store.insert(ReferralRiskCase).values(id=cid,referrer_id=referrer_id,status="open",version=1,
            policy_revision=policy.revision,window_started_at=start,observed_at=stamp,total_refs=total,generation_refs=gen,paid_refs=paid,
            inactive_bps=ratio).on_conflict_do_nothing()
        inserted=s.scalar(claim.returning(ReferralRiskCase.id))
        if not inserted:return open_case(s,referrer_id)
        s.add(ReferralRiskEvent(case_id=cid,version=1,actor_id=None,action="opened",reason="referral_burst",created_at=stamp))
        return s.get(ReferralRiskCase,cid)

    def evaluate(self,referrer_id,stamp=None):
        with self.store.transaction() as s:
            parent=s.scalar(select(User).where(User.id==referrer_id).with_for_update(key_share=True))
            if not parent:return None
            row=self.evaluate_locked_in(s,referrer_id,stamp)
            return self.view(row) if row else None

    def scan_page(self,*,after_id=0,limit=100,stamp=None):
        """Bounded local catch-up of recent bursts; caller advances cursor."""
        if not self.detector_enabled:return {"status":"disabled","checked":0,"opened":0,"next_cursor":None}
        if type(after_id)is not int or after_id<0 or type(limit)is not int or not 1<=limit<=100:
            raise ValueError("Invalid scan cursor")
        stamp=stamp or now()
        with self.store.transaction() as s:
            policy=s.get(ReferralRiskPolicy,1)
            if not policy or not policy.enabled:return {"status":"disabled","checked":0,"opened":0,"next_cursor":None}
            start=stamp-timedelta(minutes=policy.window_minutes)
            ids=list(s.scalars(select(ReferralLineage.l1_id).where(ReferralLineage.l1_id>after_id,
                ReferralLineage.created_at>=start,ReferralLineage.created_at<=stamp).group_by(ReferralLineage.l1_id)
                .having(func.count(ReferralLineage.user_id)>=policy.min_l1).order_by(ReferralLineage.l1_id).limit(limit+1)))
        checked=ids[:limit];opened=0
        for uid in checked:
            with self.store.transaction() as s:
                parent=s.scalar(select(User).where(User.id==uid).with_for_update(key_share=True))
                if not parent or open_case(s,uid):continue
                if self.evaluate_locked_in(s,uid,stamp):opened+=1
        return {"status":"checked","checked":len(checked),"opened":opened,"next_cursor":checked[-1] if len(ids)>limit else None}

    def admin_view(self,actor):
        with self.store.transaction() as s:
            self.admin._admin(s,actor)
            return {"activation_allowed":self.detector_enabled,"policy":policy_view(s.get(ReferralRiskPolicy,1))}

    def change(self,actor,data):
        with self.store.transaction() as s:
            self.admin._admin(s,actor)
            if data.enabled and not self.detector_enabled:raise ReferralDenied("Активация контроля пока закрыта")
            s.execute(self.store.insert(ReferralRiskPolicy).values(id=1,**DEFAULT).on_conflict_do_nothing(index_elements=[ReferralRiskPolicy.id]))
            row=s.scalar(select(ReferralRiskPolicy).where(ReferralRiskPolicy.id==1).with_for_update())
            before=policy_view(row)
            if row.revision!=data.expected_revision:raise ReferralConflict("Условия изменились")
            revision=row.revision+1;after={"revision":revision,**data.model_dump(exclude={"expected_revision"})}
            if not s.scalar(update(ReferralRiskPolicy).where(ReferralRiskPolicy.id==1,ReferralRiskPolicy.revision==data.expected_revision)
                .values(**after).returning(ReferralRiskPolicy.id)):raise ReferralConflict("Условия изменились")
            s.add(ReferralRiskPolicyChange(revision=revision,actor_id=actor,before=before,after=after,created_at=now()))
            return after

    def policy_audit(self,actor):
        with self.store.transaction() as s:
            self.admin._admin(s,actor)
            rows=s.scalars(select(ReferralRiskPolicyChange).order_by(ReferralRiskPolicyChange.revision.desc()).limit(100)).all()
            return [{"revision":r.revision,"actor_id":r.actor_id,"before":r.before,"after":r.after,"created_at":r.created_at.isoformat()} for r in rows]

    def _reviewer(self,s,actor):
        user=s.get(User,actor)
        if not self.review_enabled or not user or user.is_blocked or not s.get(ReferralRiskReviewer,actor):
            raise ReferralDenied("Доступ ограничен")

    def granted(self,actor):
        with self.store.transaction() as s:
            try:self._reviewer(s,actor);return True
            except ReferralDenied:return False

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!="sqlite":raise ReferralDenied("Local role grant only")
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise ReferralDenied("User unavailable")
            s.execute(self.store.insert(ReferralRiskReviewer).values(user_id=user.id).on_conflict_do_nothing())

    @staticmethod
    def view(row):
        return {"id":row.id,"referrer_id":row.referrer_id,"status":row.status,"version":row.version,"policy_revision":row.policy_revision,
            "window_started_at":row.window_started_at.isoformat(),"observed_at":row.observed_at.isoformat(),"total_refs":row.total_refs,
            "generation_refs":row.generation_refs,"paid_refs":row.paid_refs,"inactive_bps":row.inactive_bps,
            "released_at":row.released_at.isoformat() if row.released_at else None}

    def queue(self,actor):
        with self.store.transaction() as s:
            self._reviewer(s,actor)
            rows=s.scalars(select(ReferralRiskCase).order_by((ReferralRiskCase.status=="open").desc(),ReferralRiskCase.observed_at.desc()).limit(100)).all()
            return [self.view(row) for row in rows]

    def audit(self,actor,cid):
        with self.store.transaction() as s:
            self._reviewer(s,actor)
            if not s.get(ReferralRiskCase,cid):raise ReferralDenied("Проверка недоступна")
            rows=s.scalars(select(ReferralRiskEvent).where(ReferralRiskEvent.case_id==cid).order_by(ReferralRiskEvent.version)).all()
            return [{"version":r.version,"actor_id":r.actor_id,"action":r.action,"reason":r.reason,"created_at":r.created_at.isoformat()} for r in rows]

    def review(self,actor,cid,data):
        if ((data.action=="release" and data.reason not in ("legitimate_activity","insufficient_evidence")) or
            (data.action=="keep" and data.reason not in ("suspicious_activity","manual_review"))):
            raise ReferralConflict("Выберите основание решения")
        with self.store.transaction() as s:
            self._reviewer(s,actor)
            found=s.get(ReferralRiskCase,cid)
            if not found or found.referrer_id==actor:raise ReferralDenied("Проверка недоступна")
            s.scalar(select(User).where(User.id==found.referrer_id).with_for_update(key_share=True))
            row=s.scalar(select(ReferralRiskCase).where(ReferralRiskCase.id==cid).with_for_update().execution_options(populate_existing=True))
            if row.status!="open" or row.version!=data.expected_version:raise ReferralConflict("Проверка изменилась")
            version=row.version+1;stamp=now()
            if not s.scalar(update(ReferralRiskCase).where(ReferralRiskCase.id==cid,ReferralRiskCase.version==row.version,ReferralRiskCase.status=="open")
                .values(version=version,status="released" if data.action=="release" else "open",
                    released_at=stamp if data.action=="release" else None).returning(ReferralRiskCase.id)):
                raise ReferralConflict("Проверка изменилась")
            s.add(ReferralRiskEvent(case_id=cid,version=version,actor_id=actor,action=data.action,reason=data.reason,created_at=stamp))
            s.refresh(row)
            return self.view(row)
