"""Synthetic/manual credit adjustment preview and immutable applied accounting.

No environment or production app factory setting activates actual admission.
Explicit local/CI injection only. Admin corrections are not cash funding.
"""
from datetime import datetime,timedelta,timezone
from contextlib import nullcontext
from typing import Literal
from uuid import UUID,uuid4
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update,func
from .db import User,ManualCreditAdminRole,ManualCreditIntent as Intent,ManualCreditApplied as Applied,WalletEntry,WalletDebtEntry
from .user_admin import UserAdmin
from .wallet import Wallet,WalletConflict,MAX_AMOUNT,MAX_BALANCE

TTL=timedelta(minutes=5)


class ManualDenied(ValueError):pass
class ManualConflict(ValueError):pass
class ManualMissing(ValueError):pass


class ManualPreview(BaseModel):
    model_config=ConfigDict(extra='forbid')
    target_max_id:str=Field(pattern=r'^[1-9][0-9]{0,18}$')
    delta_minor:int=Field(ge=-MAX_AMOUNT,le=MAX_AMOUNT,strict=True)
    reason:Literal['correction','support','promotional','reversal']
    request_key:str=Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class ManualConfirm(BaseModel):
    model_config=ConfigDict(extra='forbid')
    confirmed:bool=Field(strict=True)


def utc(value):return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


class ManualCredit:
    def __init__(self,store,*,enabled=False,preprod_owner_id=None):
        if enabled and store.engine.dialect.name=='postgresql':
            url=store.engine.url
            if url.host not in ('127.0.0.1','localhost') or url.database!='apix_max_test':raise ValueError('Manual credit admission is disposable CI only')
        if preprod_owner_id is not None and (not enabled or store.engine.dialect.name!="sqlite" or type(preprod_owner_id) is not int or preprod_owner_id<1):raise ValueError("Invalid preproduction funding scope")
        self.preprod_owner_id=preprod_owner_id
        self.store=store;self.enabled=enabled;self.wallet=Wallet(store)

    def _require(self,s,actor):
        user=s.get(User,actor)
        if not self.enabled or not user or user.is_blocked or not s.get(ManualCreditAdminRole,actor):raise ManualDenied('Доступ ограничен')

    def granted(self,actor):
        with self.store.transaction() as s:
            try:self._require(s,actor);return True
            except ManualDenied:return False

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!='sqlite':raise ManualDenied('Local role grant only')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise ManualDenied('User unavailable')
            s.execute(self.store.insert(ManualCreditAdminRole).values(user_id=user.id).on_conflict_do_nothing())

    def _lock(self,s,uid):
        if self.store.engine.dialect.name=='sqlite':
            s.execute(update(User).where(User.id==uid).values(credits_minor=User.credits_minor))
        return s.scalar(select(User).where(User.id==uid).with_for_update(key_share=True).execution_options(populate_existing=True))

    def _eligible(self,s,actor,target):
        if not target:raise ManualMissing('Пользователь не найден')
        if self.preprod_owner_id is not None and actor==target.id==self.preprod_owner_id and not target.is_blocked:return
        if target.is_blocked or target.id==actor or target.id in UserAdmin._protected(s,[target.id]):raise ManualDenied('Корректировка этой учётной записи недоступна')

    @staticmethod
    def _seq(s,uid):
        return tuple(s.scalar(select(func.coalesce(func.max(table.id),0)).where(table.user_id==uid)) for table in (WalletEntry,WalletDebtEntry))

    @staticmethod
    def _expected(balance,debt,delta):
        if delta==0:raise ManualConflict('Сумма не может быть нулевой')
        if delta<0 and (debt or balance<abs(delta)):raise ManualConflict('Недостаточно доступных кредитов или есть долг')
        repaid=min(delta,debt) if delta>0 else 0
        after_balance=balance+delta-repaid;after_debt=debt-repaid
        if after_balance>MAX_BALANCE:raise ManualConflict('Превышен лимит баланса')
        return after_balance,after_debt

    def _view(self,s,intent,stamp,*,locked=False):
        applied=s.get(Applied,intent.id);target=s.get(User,intent.target_id)
        bal,debt=self._expected(intent.before_balance,intent.before_debt,intent.delta_minor)
        status='applied' if applied else 'expired' if utc(intent.expires_at)<=stamp else 'prepared'
        if locked and status=='prepared' and (target.credits_minor,target.credit_debt_minor,target.access_revision,*self._seq(s,target.id))!=(intent.before_balance,intent.before_debt,intent.access_revision,intent.wallet_seq,intent.debt_seq):status='stale'
        return {'id':intent.id,'request_key':intent.request_key,'target_max_id':str(target.max_user_id),'target_id':target.id,
            'target_name':' '.join(filter(None,(target.first_name,target.last_name))),
            'delta_minor':intent.delta_minor,'reason':intent.reason,'funding':'manual_non_cash',
            'before_balance':intent.before_balance,'before_debt':intent.before_debt,'after_balance':applied.after_balance if applied else bal,
            'after_debt':applied.after_debt if applied else debt,
            'status':status,
            'expires_at':utc(intent.expires_at).isoformat(),'applied_at':utc(applied.created_at).isoformat() if applied else None}

    def preview(self,actor,body:ManualPreview,now=None,*,session=None):
        stamp=now or datetime.now(timezone.utc)
        try:
            if str(UUID(body.request_key))!=body.request_key or not 1<=int(body.target_max_id)<2**63:raise ValueError
        except ValueError:raise ManualConflict('Недопустимый идентификатор') from None
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._require(s,actor)
            target=s.scalar(select(User).where(User.max_user_id==int(body.target_max_id)))
            if target is None:raise ManualMissing('Пользователь не найден')
            # Serialize exact quote creation with wallet writes; no monetary mutation.
            target=self._lock(s,target.id);self._eligible(s,actor,target)
            prior=s.scalar(select(Intent).where(Intent.actor_id==actor,Intent.request_key==body.request_key))
            if prior:
                if (prior.target_id,prior.delta_minor,prior.reason)!=(target.id,body.delta_minor,body.reason):raise ManualConflict('Ключ уже использован для другой корректировки')
                return self._view(s,prior,stamp,locked=True)
            self._expected(target.credits_minor,target.credit_debt_minor,body.delta_minor)
            wallet_seq,debt_seq=self._seq(s,target.id)
            iid=str(uuid4())
            claim=self.store.insert(Intent).values(id=iid,actor_id=actor,target_id=target.id,request_key=body.request_key,
                delta_minor=body.delta_minor,reason=body.reason,before_balance=target.credits_minor,before_debt=target.credit_debt_minor,
                wallet_seq=wallet_seq,debt_seq=debt_seq,access_revision=target.access_revision,created_at=stamp,expires_at=stamp+TTL).on_conflict_do_nothing(index_elements=[Intent.actor_id,Intent.request_key])
            s.execute(claim)
            row=s.scalar(select(Intent).where(Intent.actor_id==actor,Intent.request_key==body.request_key))
            if not row or (row.target_id,row.delta_minor,row.reason)!=(target.id,body.delta_minor,body.reason):raise ManualConflict('Ключ уже использован для другой корректировки')
            return self._view(s,row,stamp)

    def _own(self,s,actor,iid):
        try:
            if str(UUID(iid))!=iid:raise ValueError
        except (ValueError,TypeError,AttributeError):raise ManualMissing('Корректировка не найдена') from None
        row=s.scalar(select(Intent).where(Intent.id==iid,Intent.actor_id==actor))
        if not row:raise ManualMissing('Корректировка не найдена')
        return row

    def status(self,actor,iid,now=None):
        with self.store.transaction() as s:
            self._require(s,actor);row=self._own(s,actor,iid);self._lock(s,row.target_id);return self._view(s,row,now or datetime.now(timezone.utc),locked=True)

    def by_request(self,actor,key,now=None):
        with self.store.transaction() as s:
            self._require(s,actor)
            row=s.scalar(select(Intent).where(Intent.actor_id==actor,Intent.request_key==key))
            if not row:raise ManualMissing('Корректировка не найдена')
            self._lock(s,row.target_id)
            return self._view(s,row,now or datetime.now(timezone.utc),locked=True)

    def apply(self,actor,iid,body:ManualConfirm,now=None,*,session=None):
        if body.confirmed is not True:raise ManualDenied('Требуется подтверждение')
        stamp=now or datetime.now(timezone.utc)
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._require(s,actor);row=self._own(s,actor,iid)
            target=self._lock(s,row.target_id)
            stamp=now or datetime.now(timezone.utc)
            if s.get(Applied,iid):return self._view(s,row,stamp)
            self._eligible(s,actor,target)
            if utc(row.expires_at)<=stamp:raise ManualConflict('Подтверждение истекло')
            if (target.credits_minor,target.credit_debt_minor,target.access_revision,*self._seq(s,target.id))!=(row.before_balance,row.before_debt,row.access_revision,row.wallet_seq,row.debt_seq):raise ManualConflict('Баланс или доступ изменились. Создайте новый расчёт.')
            after_balance,after_debt=self._expected(target.credits_minor,target.credit_debt_minor,row.delta_minor)
            key='admin-adjustment:'+iid
            if s.scalar(select(WalletEntry.id).where(WalletEntry.user_id==target.id,WalletEntry.kind=='admin_adjustment',WalletEntry.operation_key==key)) is not None:raise ManualConflict('Запись учёта уже существует без подтверждения')
            try:actual=self.wallet.adjust_in(s,target.id,key,row.delta_minor)
            except WalletConflict as exc:raise ManualConflict('Баланс изменился') from exc
            entry=s.scalar(select(WalletEntry).where(WalletEntry.user_id==target.id,WalletEntry.kind=='admin_adjustment',WalletEntry.operation_key==key))
            latest=s.scalar(select(User).where(User.id==target.id).execution_options(populate_existing=True))
            if not entry or actual!=after_balance or latest.credit_debt_minor!=after_debt:raise ManualConflict('Расхождение учёта')
            s.add(Applied(intent_id=iid,wallet_entry_id=entry.id,after_balance=after_balance,after_debt=after_debt,created_at=stamp));s.flush()
            return self._view(s,row,stamp)

    def history(self,actor,limit=50):
        if type(limit) is not int or not 1<=limit<=100:raise ManualConflict('Недопустимый лимит')
        stamp=datetime.now(timezone.utc)
        with self.store.transaction() as s:
            self._require(s,actor)
            rows=s.scalars(select(Intent).where(Intent.actor_id==actor).order_by(Intent.created_at.desc(),Intent.id.desc()).limit(limit)).all()
            return [self._view(s,r,stamp) for r in rows]
