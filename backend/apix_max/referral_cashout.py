"""Owner-bound referral exchange and withdrawal reservation, never a bank payout."""
import hashlib
import json
import re
from uuid import uuid4
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update,case
from .db import User,ReferralAccount,ReferralPolicy,ReferralCashout,ReferralCashoutEvent,ReferralPayoutReviewer
from .referrals import ReferralError,ReferralConflict,ReferralDenied,now,LIMIT
from .wallet import Wallet,validate_key


class CashoutQuote(BaseModel):
    model_config=ConfigDict(extra="forbid")
    kind:Literal["exchange","withdrawal"]
    amount_minor:int=Field(strict=True,ge=1,le=10**12)


class CashoutSubmit(CashoutQuote):
    model_config=ConfigDict(extra="forbid")
    request_key:str=Field(min_length=1,max_length=128)
    expected_revision:int=Field(strict=True,ge=1)
    quoted_credits_minor:int=Field(strict=True,ge=0,le=10**12)
    destination_method:Literal["sbp","bank"]|None=None
    destination_tail:str|None=Field(default=None,pattern=r"^[0-9]{4}$")


class CashoutReview(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:Literal["approve","reject"]
    expected_version:int=Field(strict=True,ge=1)


class CashoutService:
    def __init__(self,store,*,enabled=False,review_enabled=False):
        self.store=store;self.enabled=enabled;self.review_enabled=review_enabled

    def _account(self,s,user_id,lock=False,allow_blocked=False):
        statement=select(User).where(User.id==user_id)
        actor=s.scalar(statement.with_for_update(key_share=True) if lock else statement)
        if not actor or (actor.is_blocked and not allow_blocked):raise ReferralDenied("Доступ ограничен")
        account=s.get(ReferralAccount,user_id)
        if not account:raise ReferralDenied("Партнёрский баланс недоступен")
        return account

    def _quote_in(self,s,user_id,data,account=None,lock_policy=False):
        if not self.enabled:raise ReferralDenied("Вывод и обмен пока закрыты")
        account=account or self._account(s,user_id)
        statement=select(ReferralPolicy).where(ReferralPolicy.id==1)
        policy=s.scalar(statement.with_for_update() if lock_policy else statement)
        if not policy or not policy.enabled:raise ReferralDenied("Вывод и обмен пока закрыты")
        minimum=policy.exchange_min_minor if data.kind=="exchange" else policy.withdraw_min_minor
        credits=0
        if data.kind=="exchange":
            credits,remainder=divmod(data.amount_minor*100,policy.exchange_rate_minor)
            if remainder or credits<=0 or credits>10**12:raise ReferralError("Укажите сумму, которая конвертируется без округления")
        from .lava_refunds import disputed_recipient
        from .referral_risk import risk_hold
        available=account.balance_minor if account.debt_minor==0 and not disputed_recipient(s,user_id) and not risk_hold(s,user_id) else 0
        active=s.scalar(select(ReferralCashout.id).where(ReferralCashout.user_id==user_id,ReferralCashout.active.is_(True)).limit(1)) is not None
        return {"kind":data.kind,"amount_minor":data.amount_minor,"credits_minor":credits,"rate_minor":policy.exchange_rate_minor if data.kind=="exchange" else 0,
            "revision":policy.revision,"minimum_minor":minimum,"available_minor":available,
            "can_submit":minimum<=data.amount_minor<=available and (data.kind!="withdrawal" or not active)}

    def quote(self,user_id,data):
        with self.store.transaction() as s:return self._quote_in(s,user_id,data)

    @staticmethod
    def view(row):
        return {"id":row.id,"kind":row.kind,"status":row.status,"active":row.active,"version":row.version,
                "amount_minor":row.amount_minor,"credits_minor":row.credits_minor,"rate_minor":row.rate_minor,
                "destination_method":row.destination_method,"destination_tail":row.destination_tail,
                "created_at":row.created_at.isoformat(),"updated_at":row.updated_at.isoformat()}

    def _event(self,s,row,actor_id,action,account):
        s.add(ReferralCashoutEvent(cashout_id=row.id,actor_id=actor_id,action=action,status=row.status,amount_minor=row.amount_minor,
            balance_after_minor=account.balance_minor,held_after_minor=account.held_minor,debt_after_minor=account.debt_minor,created_at=now()))

    def submit(self,user_id,data:CashoutSubmit):
        with self.store.transaction() as s:return self.submit_in(s,user_id,data)

    def submit_in(self,s,user_id,data):
        validate_key(data.request_key)
        if data.kind=="withdrawal":
            if not data.destination_method or not data.destination_tail or not re.fullmatch(r"[0-9]{4}",data.destination_tail):raise ReferralError("Укажите способ и только последние четыре цифры")
        elif data.destination_method is not None or data.destination_tail is not None:raise ReferralError("Для обмена реквизиты не нужны")
        fingerprint=hashlib.sha256(json.dumps(data.model_dump(exclude={"request_key"}),sort_keys=True).encode()).hexdigest()
        account=self._account(s,user_id,lock=True)
        prior=s.scalar(select(ReferralCashout).where(ReferralCashout.user_id==user_id,ReferralCashout.request_key==data.request_key))
        if prior:
            if prior.fingerprint!=fingerprint:raise ReferralConflict("Параметры операции изменились")
            return self.view(prior)
        q=self._quote_in(s,user_id,data,account,lock_policy=True)
        if (data.expected_revision,data.quoted_credits_minor)!=(q["revision"],q["credits_minor"]):raise ReferralConflict("Условия изменились. Подтвердите заново")
        if not q["can_submit"]:raise ReferralConflict("Недостаточно доступных средств или уже есть активный вывод")
        stamp=now();id=str(uuid4());withdraw=data.kind=="withdrawal"
        claim=self.store.insert(ReferralCashout).values(id=id,user_id=user_id,request_key=data.request_key,fingerprint=fingerprint,
            kind=data.kind,status="requested" if withdraw else "exchanged",active=withdraw,version=1,policy_revision=q["revision"],amount_minor=q["amount_minor"],
            credits_minor=q["credits_minor"],rate_minor=q["rate_minor"],destination_method=data.destination_method,destination_tail=data.destination_tail,
            created_at=stamp,updated_at=stamp).on_conflict_do_nothing()
        if s.scalar(claim.returning(ReferralCashout.id)) is None:
            prior=s.scalar(select(ReferralCashout).where(ReferralCashout.user_id==user_id,ReferralCashout.request_key==data.request_key))
            if prior and prior.fingerprint==fingerprint:return self.view(prior)
            raise ReferralConflict("Уже есть активный вывод")
        debit=s.scalar(update(ReferralAccount).where(ReferralAccount.user_id==user_id,ReferralAccount.debt_minor==0,
            ReferralAccount.balance_minor>=q["amount_minor"],ReferralAccount.held_minor<=LIMIT-q["amount_minor"])
            .values(balance_minor=ReferralAccount.balance_minor-q["amount_minor"],
                    held_minor=ReferralAccount.held_minor+(q["amount_minor"] if withdraw else 0)).returning(ReferralAccount.user_id))
        if not debit:raise ReferralConflict("Доступный баланс изменился")
        if not withdraw:Wallet(self.store).credit_in(s,user_id,"referral:exchange:"+id,q["credits_minor"])
        s.refresh(account);row=s.get(ReferralCashout,id);self._event(s,row,user_id,"hold" if withdraw else "exchange",account)
        return self.view(row)

    def history(self,user_id):
        with self.store.transaction() as s:return self.history_in(s,user_id)

    def history_in(self,s,user_id):
        rows=s.scalars(select(ReferralCashout).where(ReferralCashout.user_id==user_id).order_by(ReferralCashout.created_at.desc()).limit(100)).all()
        return [self.view(row) for row in rows]

    def active(self,user_id):
        with self.store.transaction() as s:
            row=s.scalar(select(ReferralCashout).where(ReferralCashout.user_id==user_id,ReferralCashout.active.is_(True)))
            return self.view(row) if row else None

    def by_request(self,user_id,request_key):
        validate_key(request_key)
        with self.store.transaction() as s:
            row=s.scalar(select(ReferralCashout).where(ReferralCashout.user_id==user_id,ReferralCashout.request_key==request_key))
            return self.view(row) if row else None

    def get(self,user_id,id):
        with self.store.transaction() as s:
            row=s.get(ReferralCashout,id)
            return self.view(row) if row and row.user_id==user_id else None

    def _release(self,s,row,account):
        # If later refund accounting records a debt, released funds offset it first.
        net=case((ReferralAccount.debt_minor>=row.amount_minor,0),else_=row.amount_minor-ReferralAccount.debt_minor)
        debt=case((ReferralAccount.debt_minor>=row.amount_minor,ReferralAccount.debt_minor-row.amount_minor),else_=0)
        changed=s.scalar(update(ReferralAccount).where(ReferralAccount.user_id==row.user_id,ReferralAccount.held_minor>=row.amount_minor,
            ReferralAccount.balance_minor<=LIMIT-row.amount_minor).values(held_minor=ReferralAccount.held_minor-row.amount_minor,
            balance_minor=ReferralAccount.balance_minor+net,debt_minor=debt).execution_options(synchronize_session=False).returning(ReferralAccount.user_id))
        if not changed:raise ReferralConflict("Резерв вывода не подтверждён")
        s.refresh(account)

    def cancel(self,user_id,id):
        with self.store.transaction() as s:return self.cancel_in(s,user_id,id)

    def cancel_in(self,s,user_id,id):
        account=self._account(s,user_id,lock=True)
        row=s.scalar(select(ReferralCashout).where(ReferralCashout.id==id,ReferralCashout.user_id==user_id).with_for_update())
        if not row:raise ReferralDenied("Заявка не найдена")
        if row.status=="cancelled":return self.view(row)
        if row.status!="requested" or not row.active:raise ReferralConflict("Заявка уже рассмотрена")
        changed=s.scalar(update(ReferralCashout).where(ReferralCashout.id==id,ReferralCashout.status=="requested",ReferralCashout.active.is_(True))
            .values(status="cancelled",active=False,version=row.version+1,updated_at=now()).returning(ReferralCashout.id))
        if not changed:raise ReferralConflict("Заявка изменилась")
        s.refresh(row);self._release(s,row,account);self._event(s,row,user_id,"cancel",account)
        return self.view(row)

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!="sqlite":raise ReferralDenied("Local role grant only")
        with self.store.transaction() as s:
            actor=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not actor or actor.is_blocked:raise ReferralDenied("User unavailable")
            s.execute(self.store.insert(ReferralPayoutReviewer).values(user_id=actor.id).on_conflict_do_nothing(index_elements=[ReferralPayoutReviewer.user_id]))

    def _reviewer(self,s,actor_id):
        user=s.get(User,actor_id)
        if not self.review_enabled or not user or user.is_blocked or not s.get(ReferralPayoutReviewer,actor_id):raise ReferralDenied("Доступ ограничен")

    def granted(self,actor_id):
        with self.store.transaction() as s:
            try:self._reviewer(s,actor_id);return True
            except ReferralDenied:return False

    def queue(self,actor_id):
        with self.store.transaction() as s:
            self._reviewer(s,actor_id)
            rows=s.scalars(select(ReferralCashout).where(ReferralCashout.kind=="withdrawal").order_by(ReferralCashout.active.desc(),ReferralCashout.created_at.desc()).limit(100)).all()
            return [{**self.view(row),"user_id":row.user_id,"reviewer_id":row.reviewer_id} for row in rows]

    def review(self,actor_id,id,data:CashoutReview):
        with self.store.transaction() as s:
            self._reviewer(s,actor_id)
            found=s.get(ReferralCashout,id)
            if not found or found.kind!="withdrawal" or found.user_id==actor_id:raise ReferralDenied("Заявка недоступна для рассмотрения")
            account=self._account(s,found.user_id,lock=True,allow_blocked=data.action=="reject")
            row=s.scalar(select(ReferralCashout).where(ReferralCashout.id==id).with_for_update().execution_options(populate_existing=True))
            target="approved" if data.action=="approve" else "rejected"
            if row.status==target:return self.view(row)
            if row.version!=data.expected_version or not row.active or row.status not in ("requested","approved"):
                raise ReferralConflict("Заявка изменилась")
            from .lava_refunds import disputed_recipient
            from .referral_risk import risk_hold
            if data.action=="approve" and (row.status!="requested" or account.debt_minor or account.held_minor<row.amount_minor or disputed_recipient(s,row.user_id) or risk_hold(s,row.user_id)):
                raise ReferralConflict("Заявка или резерв требуют проверки")
            changed=s.scalar(update(ReferralCashout).where(ReferralCashout.id==id,ReferralCashout.version==data.expected_version,ReferralCashout.active.is_(True))
                .values(status=target,active=data.action=="approve",reviewer_id=actor_id,version=row.version+1,updated_at=now()).returning(ReferralCashout.id))
            if not changed:raise ReferralConflict("Заявка изменилась")
            s.refresh(row)
            if data.action=="reject":self._release(s,row,account)
            # Approval is a manual review outcome, NOT confirmation of a transfer.
            self._event(s,row,actor_id,data.action,account)
            return self.view(row)

    def audit(self,actor_id,id):
        with self.store.transaction() as s:
            self._reviewer(s,actor_id)
            rows=s.scalars(select(ReferralCashoutEvent).where(ReferralCashoutEvent.cashout_id==id).order_by(ReferralCashoutEvent.id)).all()
            return [{"action":r.action,"actor_id":r.actor_id,"status":r.status,"amount_minor":r.amount_minor,
                "balance_after_minor":r.balance_after_minor,"held_after_minor":r.held_after_minor,"debt_after_minor":r.debt_after_minor,
                "created_at":r.created_at.isoformat()} for r in rows]
