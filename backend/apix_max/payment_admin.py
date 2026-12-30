"""Separate role and audited, optimistic payment plan/merchant edits."""
import re
from contextlib import nullcontext
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,update
from sqlalchemy.exc import IntegrityError
from .db import CreditPlan,PaymentAdminRole,PaymentBinding,PaymentConfigChange,PaymentInvoice,User
from .payments import PROVIDER,PaymentConflict,PaymentDisabled,PaymentMissing,now,uuid_string


class PaymentDenied(ValueError):
    pass


class PaymentConfig(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_plan_revision:int=Field(strict=True,ge=1)
    expected_binding_revision:int=Field(strict=True,ge=0)
    credits_minor:int=Field(strict=True,ge=1,le=10**12)
    price_rub_minor:int=Field(strict=True,ge=1,le=10**12)
    offer_id:str=Field(min_length=36,max_length=36)
    product_name:str=Field(min_length=1,max_length=256)
    offer_name:str=Field(min_length=1,max_length=256)
    enabled:bool=Field(strict=True)


class PaymentAdmin:
    def __init__(self,store,*,enabled=False,merchant_ref=None,allow_activation=False,provider=PROVIDER):
        self.store=store
        self.provider=provider
        self.enabled=bool(enabled and merchant_ref and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",merchant_ref))
        self.merchant_ref=merchant_ref
        self.allow_activation=bool(self.enabled and allow_activation)

    def grant_local(self,max_user_id):
        if self.store.engine.dialect.name!="sqlite":raise PaymentDenied("Local role grant only")
        with self.store.transaction() as s:
            user=s.scalar(select(User).where(User.max_user_id==max_user_id))
            if not user or user.is_blocked:raise PaymentDenied("User unavailable")
            s.execute(self.store.insert(PaymentAdminRole).values(user_id=user.id).on_conflict_do_nothing(index_elements=[PaymentAdminRole.user_id]))

    def _require(self,s,actor_id):
        account=s.get(User,actor_id)
        if not self.enabled or not account or account.is_blocked or not s.get(PaymentAdminRole,actor_id):raise PaymentDenied("Доступ ограничен")

    def granted(self,actor_id):
        with self.store.transaction() as s:
            try:self._require(s,actor_id);return True
            except PaymentDenied:return False

    def _view(self,plan,binding):
        return {"plan_key":plan.key,"label":plan.label,"credits_minor":plan.credits_minor,"price_rub_minor":plan.price_rub_minor,
            "plan_revision":plan.revision,"plan_enabled":plan.enabled,"provider":self.provider,
            "binding_revision":binding.revision if binding else 0,"binding_enabled":binding.enabled if binding else False,
            "merchant_ref":binding.merchant_ref if binding else None,"offer_id":binding.offer_id if binding else None,
            "product_name":binding.product_name if binding else None,"offer_name":binding.offer_name if binding else None}

    def list(self,actor_id,*,session=None):
        with (self.store.transaction() if session is None else nullcontext(session)) as s:
            self._require(s,actor_id)
            rows=s.execute(select(CreditPlan,PaymentBinding).outerjoin(PaymentBinding,(PaymentBinding.plan_key==CreditPlan.key)&(PaymentBinding.provider==self.provider)).order_by(CreditPlan.position)).all()
            return {"merchant_ref":self.merchant_ref,"activation_allowed":self.allow_activation,"plans":[self._view(*row) for row in rows]}

    def change(self,actor_id,plan_key,data:PaymentConfig,*,session=None):
        if not uuid_string(data.offer_id) or any(not v.strip() or any(ord(c)<32 for c in v) for v in (data.product_name,data.offer_name)):
            raise ValueError("Некорректная привязка предложения")
        try:
            with (self.store.transaction() if session is None else nullcontext(session)) as s:
                self._require(s,actor_id)
                if data.enabled and not self.allow_activation:raise PaymentDisabled("Активация платежей закрыта до проверки мерчанта")
                plan=s.scalar(select(CreditPlan).where(CreditPlan.key==plan_key).with_for_update())
                if not plan:raise PaymentMissing("Пакет не найден")
                binding=s.scalar(select(PaymentBinding).where(PaymentBinding.plan_key==plan_key,PaymentBinding.provider==self.provider).with_for_update())
                before=self._view(plan,binding)
                if plan.revision!=data.expected_plan_revision or before["binding_revision"]!=data.expected_binding_revision:
                    raise PaymentConflict("Настройки изменились. Обновите данные")
                if binding and binding.merchant_ref!=self.merchant_ref and s.scalar(select(PaymentInvoice.id).where(
                    PaymentInvoice.merchant_ref==binding.merchant_ref,PaymentInvoice.provider==self.provider,PaymentInvoice.active.is_(True)).limit(1)):
                    raise PaymentConflict("Сначала завершите сверку счетов предыдущего мерчанта")
                next_plan_revision=plan.revision+1;next_binding_revision=before["binding_revision"]+1
                other_enabled=s.scalar(select(PaymentBinding.plan_key).where(PaymentBinding.plan_key==plan_key,
                    PaymentBinding.provider!=self.provider,PaymentBinding.enabled.is_(True)).limit(1)) is not None
                if self.provider=="tbank" and (len(data.product_name.strip())>128 or data.price_rub_minor<1000):
                    raise ValueError("Недопустимые параметры пакета Т-Банка")
                claimed=s.scalar(update(CreditPlan).where(CreditPlan.key==plan_key,CreditPlan.revision==data.expected_plan_revision)
                    .values(credits_minor=data.credits_minor,price_rub_minor=data.price_rub_minor,enabled=data.enabled or other_enabled,revision=next_plan_revision).returning(CreditPlan.key))
                if not claimed:raise PaymentConflict("Настройки изменились")
                values=dict(merchant_ref=self.merchant_ref,offer_id=data.offer_id,product_name=data.product_name.strip(),
                            offer_name=data.offer_name.strip(),enabled=data.enabled,revision=next_binding_revision)
                if binding:
                    claimed=s.scalar(update(PaymentBinding).where(PaymentBinding.plan_key==plan_key,PaymentBinding.provider==self.provider,
                        PaymentBinding.revision==data.expected_binding_revision).values(**values).returning(PaymentBinding.plan_key))
                    if not claimed:raise PaymentConflict("Настройки изменились")
                    s.refresh(binding)
                else:
                    binding=PaymentBinding(plan_key=plan_key,provider=self.provider,**values);s.add(binding);s.flush()
                s.refresh(plan)
                after=self._view(plan,binding)
                s.add(PaymentConfigChange(plan_key=plan_key,provider=self.provider,admin_user_id=actor_id,revision=next_binding_revision,before=before,after=after,created_at=now()))
                return after
        except IntegrityError:raise PaymentConflict("Настройки изменились") from None

    def audit(self,actor_id,plan_key):
        with self.store.transaction() as s:
            self._require(s,actor_id)
            rows=s.scalars(select(PaymentConfigChange).where(PaymentConfigChange.plan_key==plan_key,PaymentConfigChange.provider==self.provider).order_by(PaymentConfigChange.id.desc()).limit(100)).all()
            return [{"revision":row.revision,"admin_user_id":row.admin_user_id,"before":row.before,"after":row.after,"created_at":row.created_at.isoformat()} for row in rows]
