"""Separate MAX account-directory and explicit audited access control.

Read-only page-local aggregates; no payment credentials, prompts, media,
chat IDs, wallet mutation, message send, source account or role changes.
"""
from contextlib import nullcontext
from datetime import datetime,timezone
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update,func,or_
from .db import (User,UserAdminRole,OperationsAdminRole,FinanceAdminRole,ManualCreditAdminRole,UserAccessEvent,CatalogAdmin,PaymentAdminRole,ReferralAdminRole,
    ReferralPayoutReviewer,ReferralRiskReviewer,TrendManager,PromptModerator,GenerationJob,WalletReservation,PaymentInvoice)


class UserAdminDenied(ValueError):pass
class UserAdminMissing(ValueError):pass
class UserAdminConflict(ValueError):pass


class AccessChange(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision:int=Field(ge=1,le=2**31-2,strict=True)
    blocked:bool=Field(strict=True)
    reason:Literal['abuse','security','policy','manual_review','resolved']


PROTECTED=(UserAdminRole,OperationsAdminRole,FinanceAdminRole,ManualCreditAdminRole,CatalogAdmin,PaymentAdminRole,ReferralAdminRole,ReferralPayoutReviewer,ReferralRiskReviewer,TrendManager,PromptModerator)


class UserAdmin:
    def __init__(self,store,*,enabled=False):self.store=store;self.enabled=enabled

    def _require(self,s,actor):
        account=s.get(User,actor)
        if not self.enabled or not account or account.is_blocked or s.get(UserAdminRole,actor) is None:raise UserAdminDenied('Доступ ограничен')

    def granted(self,actor):
        with self.store.transaction() as s:
            try:self._require(s,actor);return True
            except UserAdminDenied:return False

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!='sqlite':raise UserAdminDenied('Local role grant only')
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise UserAdminDenied('User unavailable')
            s.execute(self.store.insert(UserAdminRole).values(user_id=user.id).on_conflict_do_nothing())

    @staticmethod
    def _protected(s,ids):
        return {uid for table in PROTECTED for uid in s.scalars(select(table.user_id).where(table.user_id.in_(ids))).all()}

    @staticmethod
    def _card(user,protected,stats,held,paid):
        return {'id':user.id,'max_user_id':str(user.max_user_id),'username':user.username,
            'name':' '.join(filter(None,(user.first_name,user.last_name))),
            'blocked':user.is_blocked,'access_revision':user.access_revision,'protected':user.id in protected,
            'registered_at':user.registered_at.isoformat() if user.registered_at else None,
            'credits_minor':user.credits_minor,'credit_debt_minor':user.credit_debt_minor,
            'generation_counts':stats.get(user.id,{}),'held_minor':held.get(user.id,0),'net_paid_rub_minor':paid.get(user.id,0)}

    def listing(self,actor,q='',before=None,limit=30):
        if type(limit) is not int or not 1<=limit<=100 or not isinstance(q,str) or len(q)>128 or (before is not None and (type(before) is not int or not 1<=before<=2**31-1)):raise UserAdminConflict('Недопустимый фильтр')
        with self.store.transaction() as s:
            self._require(s,actor)
            filters=[]
            if q.strip():
                query=q.strip().lstrip('@')
                if not query:raise UserAdminConflict('Введите запрос')
                # Escape wildcard characters; no arbitrary SQL/regex.
                needle=query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
                parts=[User.username.ilike(needle,escape='\\'),User.first_name.ilike(needle,escape='\\'),User.last_name.ilike(needle,escape='\\')]
                if query.isascii() and query.isdigit() and len(query)<=19 and int(query)<2**63:
                    parts.append(User.max_user_id==int(query))
                    if int(query)<2**31:parts.append(User.id==int(query))
                filters.append(or_(*parts))
            if before is not None:filters.append(User.id<before)
            rows=s.scalars(select(User).where(*filters).order_by(User.id.desc()).limit(limit+1)).all()
            more=len(rows)>limit;rows=rows[:limit];ids=[u.id for u in rows]
            if not ids:return {'items':[],'next_before':None}
            protected=self._protected(s,ids)
            stats={}
            for uid,status,count in s.execute(select(GenerationJob.user_id,GenerationJob.status,func.count()).where(GenerationJob.user_id.in_(ids)).group_by(GenerationJob.user_id,GenerationJob.status)):
                stats.setdefault(uid,{})[status]=count
            held=dict(s.execute(select(WalletReservation.user_id,func.coalesce(func.sum(WalletReservation.amount_minor),0)).where(WalletReservation.user_id.in_(ids),WalletReservation.status=='held').group_by(WalletReservation.user_id)).all())
            # Paid timestamps are set only by verified receipt capture; net
            # amounts use monotonic confirmed refunds, not unverified invoices.
            paid=dict(s.execute(select(PaymentInvoice.user_id,func.coalesce(func.sum(PaymentInvoice.price_rub_minor-PaymentInvoice.refunded_minor),0))
                .where(PaymentInvoice.user_id.in_(ids),PaymentInvoice.paid_at.is_not(None),PaymentInvoice.status.in_(['paid','refunded'])).group_by(PaymentInvoice.user_id)).all())
            return {'items':[self._card(u,protected,stats,held,paid) for u in rows],'next_before':rows[-1].id if more else None}

    def change(self,actor,target,body:AccessChange,*,session=None):
        if type(target) is not int or not 1<=target<2**31:raise UserAdminMissing("Пользователь не найден")
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._require(s,actor)
            if actor==target or target in self._protected(s,[target]):raise UserAdminDenied('Служебную учётную запись нельзя ограничить здесь')
            row=s.get(User,target)
            if row is None:raise UserAdminMissing('Пользователь не найден')
            if row.access_revision!=body.expected_revision:raise UserAdminConflict('Статус изменился. Обновите список.')
            if row.is_blocked==body.blocked:raise UserAdminConflict('Статус уже установлен')
            if (body.reason=='resolved')==body.blocked:raise UserAdminConflict('Причина не соответствует действию')
            before=row.is_blocked;revision=body.expected_revision+1
            changed=s.scalar(update(User).where(User.id==target,User.access_revision==body.expected_revision,User.is_blocked==before)
                .values(is_blocked=body.blocked,access_revision=revision).returning(User.id))
            if changed is None:raise UserAdminConflict('Статус изменился. Обновите список.')
            s.add(UserAccessEvent(user_id=target,actor_id=actor,revision=revision,before_blocked=before,after_blocked=body.blocked,reason=body.reason,created_at=datetime.now(timezone.utc)))
            return {'id':target,'blocked':body.blocked,'access_revision':revision}

    def audit(self,actor,target,limit=50):
        if type(target) is not int or not 1<=target<2**31:raise UserAdminMissing("Пользователь не найден")
        if type(limit) is not int or not 1<=limit<=100:raise UserAdminConflict('Недопустимый лимит')
        with self.store.transaction() as s:
            self._require(s,actor)
            if not s.get(User,target):raise UserAdminMissing('Пользователь не найден')
            rows=s.scalars(select(UserAccessEvent).where(UserAccessEvent.user_id==target).order_by(UserAccessEvent.revision.desc()).limit(limit)).all()
            return [{'revision':r.revision,'actor_id':r.actor_id,'before_blocked':r.before_blocked,'after_blocked':r.after_blocked,'reason':r.reason,'created_at':r.created_at.isoformat()} for r in rows]
