"""Immutable MAX-only referral lineage and verified-payment accounting."""
from datetime import datetime,timezone
from decimal import Decimal,ROUND_HALF_EVEN
import re
import secrets
from sqlalchemy import select,update,func,case
from pydantic import BaseModel,ConfigDict,Field
from .db import (User,ReferralAccount,ReferralLineage,ReferralPolicy,ReferralCommission,ReferralFirstReward,
                 ReferralAdminRole,ReferralPolicyChange,PaymentInvoice,ReferralRefundEvent,PaymentRefundEvent)
from .wallet import Wallet

DEFAULT_POLICY={"revision":1,"enabled":False,"l1_bps":4000,"l2_bps":700,"l3_bps":300,"first_bonus_minor":300,
    "withdraw_min_minor":100000,"exchange_min_minor":10000,"exchange_rate_minor":1000}
LIMIT=10**14


def now():return datetime.now(timezone.utc)


class ReferralError(ValueError):pass
class ReferralDenied(ReferralError):pass
class ReferralConflict(ReferralError):pass


class PolicyChange(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(strict=True,ge=1)
    enabled:bool=Field(strict=True)
    l1_bps:int=Field(strict=True,ge=0,le=10000)
    l2_bps:int=Field(strict=True,ge=0,le=10000)
    l3_bps:int=Field(strict=True,ge=0,le=10000)
    first_bonus_minor:int=Field(strict=True,ge=0,le=10**9)
    withdraw_min_minor:int=Field(strict=True,ge=1,le=10**12)
    exchange_min_minor:int=Field(strict=True,ge=1,le=10**12)
    exchange_rate_minor:int=Field(strict=True,ge=1,le=10**9)


def policy_view(row):
    return {key:getattr(row,key) for key in DEFAULT_POLICY} if row else dict(DEFAULT_POLICY)


def lineage_ids(row):
    return [row.l1_id,row.l2_id,row.l3_id] if row else [None,None,None]


def commission_minor(amount,rate):
    return int((Decimal(amount)*Decimal(rate)/Decimal(10000)).quantize(Decimal(1),rounding=ROUND_HALF_EVEN))


class ReferralService:
    def __init__(self,store,*,enabled=False,commissions_enabled=False,admin_enabled=False,username="",risk_enabled=False):
        self.store=store;self.enabled=enabled;self.commissions_enabled=bool(enabled and commissions_enabled)
        self.admin_enabled=admin_enabled;self.username=username;self.risk_enabled=risk_enabled

    def account_in(self,s,user_id):
        row=s.get(ReferralAccount,user_id)
        if row:return row
        for _ in range(3):
            s.execute(self.store.insert(ReferralAccount).values(user_id=user_id,code=secrets.token_urlsafe(12),balance_minor=0,created_at=now())
                .on_conflict_do_nothing())
            row=s.get(ReferralAccount,user_id)
            if row:return row
        raise ReferralError("Не удалось создать код приглашения")

    def attribute_in(self,s,user_id,payload):
        # Called only by Store.get_or_create on the INSERT winner. No later bind route.
        if not self.enabled:return
        self.account_in(s,user_id)
        match=re.fullmatch(r"ref_([A-Za-z0-9_-]{16})",payload or "")
        if not match:return
        parent=s.scalar(select(ReferralAccount).where(ReferralAccount.code==match[1]))
        if not parent or parent.user_id==user_id:return
        account=s.scalar(select(User).where(User.id==parent.user_id).with_for_update(key_share=True))
        if not account or account.is_blocked:return
        from .referral_risk import ReferralRiskService,risk_hold
        risk=ReferralRiskService(self.store,detector_enabled=self.risk_enabled)
        if risk_hold(s,parent.user_id) or risk.evaluate_locked_in(s,parent.user_id):return
        ancestor=s.get(ReferralLineage,parent.user_id)
        ids=[parent.user_id,ancestor.l1_id if ancestor else None,ancestor.l2_id if ancestor else None]
        actual=[i for i in ids if i is not None]
        if user_id in actual or len(actual)!=len(set(actual)):return
        s.execute(self.store.insert(ReferralLineage).values(user_id=user_id,l1_id=ids[0],l2_id=ids[1],l3_id=ids[2],created_at=now())
            .on_conflict_do_nothing(index_elements=[ReferralLineage.user_id]))
        # Check the completed first-touch count at threshold, before releasing parent lock.
        risk.evaluate_locked_in(s,parent.user_id)

    def snapshot_in(self,s,payer_id):
        if not self.commissions_enabled:return None
        policy=s.get(ReferralPolicy,1)
        lineage=s.get(ReferralLineage,payer_id)
        if not policy or not policy.enabled or not lineage:return None
        ids=lineage_ids(lineage);rates=[policy.l1_bps,policy.l2_bps,policy.l3_bps]
        # Never pass a missing upstream share to another level.
        return {"revision":policy.revision,"recipients":ids,"rates_bps":rates,"first_bonus_minor":policy.first_bonus_minor}

    def _snapshot(self,s,invoice):
        snap=invoice.referral_snapshot
        if snap is None:return None
        if not isinstance(snap,dict) or set(snap)!={"revision","recipients","rates_bps","first_bonus_minor"}:
            raise ReferralConflict("Invalid referral snapshot")
        ids=snap["recipients"];rates=snap["rates_bps"];bonus=snap["first_bonus_minor"]
        if (not isinstance(ids,list) or ids!=lineage_ids(s.get(ReferralLineage,invoice.user_id)) or len(ids)!=3 or not ids[0] or
            invoice.user_id in ids or len({i for i in ids if i is not None})!=len([i for i in ids if i is not None]) or
            not isinstance(rates,list) or len(rates)!=3 or any(type(r)is not int or not 0<=r<=10000 for r in rates) or sum(rates)>10000
            or type(bonus)is not int or not 0<=bonus<=10**9 or type(snap["revision"])is not int or snap["revision"]<1):
            raise ReferralConflict("Invalid referral lineage or policy snapshot")
        return snap

    def lock_in(self,s,invoice):
        snap=self._snapshot(s,invoice)
        if snap:
            ids=sorted({invoice.user_id,*[i for i in snap["recipients"] if i is not None]})
            list(s.scalars(select(User.id).where(User.id.in_(ids)).order_by(User.id).with_for_update(key_share=True)))

    def settle_in(self,s,invoice):
        if invoice.status!="paid" or not invoice.paid_at:raise ReferralConflict("Payment not verified")
        snap=self._snapshot(s,invoice)
        if not snap:return
        ids=snap["recipients"];rates=snap["rates_bps"]
        # Ordered wallet updates with a database unique claim per invoice and level.
        items=sorted([(i,level,rate) for level,(i,rate) in enumerate(zip(ids,rates),1) if i is not None and rate>0])
        for recipient,level,rate in items:
            amount=commission_minor(invoice.price_rub_minor,rate)
            if amount<=0:continue
            account=self.account_in(s,recipient)
            claim=self.store.insert(ReferralCommission).values(invoice_id=invoice.id,payer_id=invoice.user_id,recipient_id=recipient,
                level=level,rate_bps=rate,payment_minor=invoice.price_rub_minor,amount_minor=amount,balance_after_minor=0,event="accrual",created_at=now()
                ).on_conflict_do_nothing(index_elements=[ReferralCommission.invoice_id,ReferralCommission.level,ReferralCommission.recipient_id,ReferralCommission.event])
            entry=s.scalar(claim.returning(ReferralCommission.id))
            if entry is None:continue
            net=case((ReferralAccount.debt_minor>=amount,0),else_=amount-ReferralAccount.debt_minor)
            debt=case((ReferralAccount.debt_minor>=amount,ReferralAccount.debt_minor-amount),else_=0)
            balance=s.scalar(update(ReferralAccount).where(ReferralAccount.user_id==recipient,ReferralAccount.balance_minor<=LIMIT-amount)
                .values(balance_minor=ReferralAccount.balance_minor+net,debt_minor=debt).execution_options(synchronize_session=False).returning(ReferralAccount.balance_minor))
            if balance is None:raise ReferralConflict("Referral account balance limit")
            s.get(ReferralCommission,entry).balance_after_minor=balance
        bonus=snap["first_bonus_minor"]
        if not bonus:return
        previous=s.scalar(select(PaymentInvoice.id).where(PaymentInvoice.user_id==invoice.user_id,PaymentInvoice.paid_at.is_not(None),PaymentInvoice.id!=invoice.id).limit(1))
        if previous:return
        claim=self.store.insert(ReferralFirstReward).values(payer_id=invoice.user_id,invoice_id=invoice.id,recipient_id=ids[0],credits_minor=bonus,created_at=now()
            ).on_conflict_do_nothing(index_elements=[ReferralFirstReward.payer_id])
        if s.scalar(claim.returning(ReferralFirstReward.payer_id)) is not None:
            Wallet(self.store).credit_in(s,ids[0],"referral:first:"+str(invoice.user_id),bonus)

    def stats_in(self,s,user_id):
        if not self.enabled:raise ReferralDenied("Партнёрская программа пока недоступна")
        account=self.account_in(s,user_id);policy=policy_view(s.get(ReferralPolicy,1))
        active=bool(self.commissions_enabled and policy["enabled"])
        counts={f"l{i}":s.scalar(select(func.count()).select_from(ReferralLineage).where(column==user_id)) for i,column in enumerate((ReferralLineage.l1_id,ReferralLineage.l2_id,ReferralLineage.l3_id),1)}
        rows=s.scalars(select(ReferralCommission).where(ReferralCommission.recipient_id==user_id).order_by(ReferralCommission.id.desc()).limit(100)).all()
        total=s.scalar(select(func.coalesce(func.sum(ReferralCommission.amount_minor),0)).where(ReferralCommission.recipient_id==user_id)) or 0
        reversals=s.execute(select(ReferralRefundEvent,ReferralCommission,PaymentRefundEvent).join(ReferralCommission,ReferralCommission.id==ReferralRefundEvent.accrual_id)
            .join(PaymentRefundEvent,PaymentRefundEvent.id==ReferralRefundEvent.refund_event_id)
            .where(ReferralRefundEvent.recipient_id==user_id).order_by(ReferralRefundEvent.id.desc()).limit(100)).all()
        total-=s.scalar(select(func.coalesce(func.sum(ReferralRefundEvent.amount_minor),0)).where(ReferralRefundEvent.recipient_id==user_id)) or 0
        ledger=[{"id":r.id,"invoice_id":r.invoice_id,"level":r.level,"rate_bps":r.rate_bps,"payment_minor":r.payment_minor,
                "amount_minor":r.amount_minor,"event":r.event,"created_at":r.created_at.isoformat()} for r in rows]
        ledger.extend({"id":-r.id,"invoice_id":a.invoice_id,"level":a.level,"rate_bps":a.rate_bps,"payment_minor":p.refund_minor,
            "amount_minor":-r.amount_minor,"event":"reversal","created_at":r.created_at.isoformat()} for r,a,p in reversals)
        ledger.sort(key=lambda r:r["created_at"],reverse=True)
        base="https://max.ru/"+self.username if re.fullmatch(r"[A-Za-z0-9_]{3,64}",self.username or "") else ""
        from .lava_refunds import disputed_recipient
        dispute=disputed_recipient(s,user_id)
        from .referral_risk import risk_hold
        antifraud=risk_hold(s,user_id)
        from .feed_rewards import FeedRewardService
        rewards=FeedRewardService.owner_stats_in(s,user_id)
        return {"enabled":True,"commissions_enabled":active,"code":account.code,"bot_link":base+"?start=ref_"+account.code if base else None,
            "miniapp_link":base+"?startapp=ref_"+account.code if base else None,"counts":counts,
            "policy":policy if active else None,"balance_minor":account.balance_minor,"available_minor":account.balance_minor if account.debt_minor==0 and not dispute and not antifraud else 0,"refund_review_hold":dispute,"antifraud_review_hold":antifraud,"held_minor":account.held_minor,"debt_minor":account.debt_minor,"earned_minor":total+rewards["feed_earned_minor"],"commission_earned_minor":total,**rewards,
            "ledger":ledger[:100]}

    def stats(self,user_id):
        with self.store.transaction() as s:return self.stats_in(s,user_id)

    def seed_local(self):
        if self.store.engine.dialect.name!="sqlite":raise ReferralDenied("Local seed only")
        with self.store.transaction() as s:
            s.execute(self.store.insert(ReferralPolicy).values(id=1,**DEFAULT_POLICY).on_conflict_do_nothing(index_elements=[ReferralPolicy.id]))

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!="sqlite":raise ReferralDenied("Local role grant only")
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise ReferralDenied("User unavailable")
            s.execute(self.store.insert(ReferralAdminRole).values(user_id=user.id).on_conflict_do_nothing(index_elements=[ReferralAdminRole.user_id]))

    def _admin(self,s,user_id):
        actor=s.get(User,user_id)
        if not self.admin_enabled or not actor or actor.is_blocked or not s.get(ReferralAdminRole,user_id):raise ReferralDenied("Доступ ограничен")

    def granted(self,user_id):
        with self.store.transaction() as s:
            try:self._admin(s,user_id);return True
            except ReferralDenied:return False

    def admin_view(self,user_id):
        with self.store.transaction() as s:
            self._admin(s,user_id)
            return {"activation_allowed":self.commissions_enabled,"policy":policy_view(s.get(ReferralPolicy,1))}

    def change(self,user_id,data:PolicyChange):
        with self.store.transaction() as s:
            self._admin(s,user_id)
            if data.enabled and not self.commissions_enabled:raise ReferralDenied("Начисления закрыты до проверки условий")
            if data.l1_bps+data.l2_bps+data.l3_bps>10000:raise ReferralError("Сумма ставок превышает 100%")
            s.execute(self.store.insert(ReferralPolicy).values(id=1,**DEFAULT_POLICY).on_conflict_do_nothing(index_elements=[ReferralPolicy.id]))
            row=s.scalar(select(ReferralPolicy).where(ReferralPolicy.id==1).with_for_update())
            before=policy_view(row)
            if row.revision!=data.expected_revision:raise ReferralConflict("Настройки изменились")
            values=data.model_dump(exclude={"expected_revision"});revision=row.revision+1
            if s.scalar(update(ReferralPolicy).where(ReferralPolicy.id==1,ReferralPolicy.revision==data.expected_revision)
                .values(revision=revision,**values).returning(ReferralPolicy.id)) is None:raise ReferralConflict("Настройки изменились")
            after={"revision":revision,**values}
            s.add(ReferralPolicyChange(revision=revision,admin_user_id=user_id,before=before,after=after,created_at=now()))
            return after

    def audit(self,user_id):
        with self.store.transaction() as s:
            self._admin(s,user_id)
            rows=s.scalars(select(ReferralPolicyChange).order_by(ReferralPolicyChange.revision.desc()).limit(100)).all()
            return [{"revision":r.revision,"admin_user_id":r.admin_user_id,"before":r.before,"after":r.after,"created_at":r.created_at.isoformat()} for r in rows]
