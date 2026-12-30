"""Integer-credit wallet. Every mutation is transactional and idempotent.

This service is internal. No caller-supplied credit/reserve endpoint exists.
Only a future verified payment or generation controller may invoke it.
"""
from dataclasses import dataclass
import re
from datetime import datetime, timezone
from sqlalchemy import select, update
from .db import Store, User, WalletEntry, WalletReservation, WalletDebtEntry

MAX_AMOUNT = 10**12
MAX_BALANCE = 10**14

class WalletConflict(ValueError):
    pass

class InsufficientCredits(WalletConflict):
    pass

@dataclass(frozen=True)
class Reservation:
    operation_key: str
    amount_minor: int
    status: str


def validate_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
        raise ValueError("Invalid operation key")


def validate_amount(amount):
    if type(amount) is not int or not 1 <= amount <= MAX_AMOUNT:
        raise ValueError("Invalid credit minor units")


class Wallet:
    def __init__(self, store: Store):
        self.store = store

    def balance(self, user_id: int) -> int:
        with self.store.transaction() as s:
            value = s.scalar(select(User.credits_minor).where(User.id == user_id))
            if value is None:
                raise WalletConflict("Account not found")
            return value

    def entries(self, user_id: int, limit: int = 100) -> list[dict]:
        if not 1 <= limit <= 100:
            raise ValueError("Invalid limit")
        with self.store.transaction() as s:
            rows = s.scalars(select(WalletEntry).where(WalletEntry.user_id == user_id)
                             .order_by(WalletEntry.id.desc()).limit(limit)).all()
            return [{"id":r.id,"kind":r.kind,"amount_minor":r.amount_minor,
                     "balance_after":r.balance_after,"created_at":r.created_at.isoformat()} for r in rows]

    def debt_entries(self,user_id,limit=100):
        if not 1<=limit<=100:raise ValueError("Invalid limit")
        with self.store.transaction() as s:
            rows=s.scalars(select(WalletDebtEntry).where(WalletDebtEntry.user_id==user_id).order_by(WalletDebtEntry.id.desc()).limit(limit)).all()
            return [{"id":r.id,"kind":r.kind,"amount_minor":r.amount_minor,"debt_after":r.debt_after,"created_at":r.created_at.isoformat()} for r in rows]

    def _apply(self, s, user_id, kind, key, delta):
        # FOR NO KEY UPDATE serializes monetary writes without conflicting with
        # the KEY SHARE locks taken by concurrent reservation/job FK inserts.
        account=s.scalar(select(User).where(User.id==user_id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not account:raise WalletConflict("Account not found")
        # Claim before mutation; the row and balance update commit or rollback together.
        claim = self.store.insert(WalletEntry).values(
            user_id=user_id,kind=kind,operation_key=key,amount_minor=delta,balance_after=0,
        ).on_conflict_do_nothing(index_elements=[WalletEntry.user_id,WalletEntry.kind,WalletEntry.operation_key])
        inserted=s.scalar(claim.returning(WalletEntry.id)) is not None
        row=s.scalar(select(WalletEntry).where(WalletEntry.user_id==user_id, WalletEntry.kind==kind,
                                             WalletEntry.operation_key==key))
        if row is None:
            raise WalletConflict("Missing ledger claim")
        if not inserted:
            if row.amount_minor != delta:
                raise WalletConflict("Operation already used with a different amount")
            return row.balance_after
        predicate=(User.id==user_id,User.credit_debt_minor==account.credit_debt_minor)
        repaid=0
        if delta>0:
            repaid=min(delta,account.credit_debt_minor)
        net=delta-repaid
        if delta < 0:
            predicate += (User.credits_minor >= -delta, User.is_blocked.is_(False), User.credit_debt_minor==0)
        else:
            upper = (2**53-1) if kind == "refund" else MAX_BALANCE
            predicate += (User.credits_minor <= upper-net,)
        result=s.execute(update(User).where(*predicate).values(credits_minor=User.credits_minor+net,credit_debt_minor=User.credit_debt_minor-repaid)
                         .returning(User.credits_minor,User.credit_debt_minor)).one_or_none()
        balance=result[0] if result else None
        if balance is None:
            if delta < 0:
                raise InsufficientCredits("Insufficient credits or account unavailable")
            raise WalletConflict("Account unavailable or balance limit exceeded")
        row.balance_after=balance
        if repaid:
            s.add(WalletDebtEntry(user_id=user_id,kind=kind,operation_key=key,amount_minor=-repaid,
                debt_after=result[1],created_at=datetime.now(timezone.utc)))
        return balance

    def reverse_payment_in(self,s,user_id,key,amount):
        """Internal refund delta; caller holds its unique cumulative receipt and account lock."""
        validate_key(key);validate_amount(amount)
        account=s.scalar(select(User).where(User.id==user_id).with_for_update(key_share=True).execution_options(populate_existing=True))
        if not account:raise WalletConflict("Account not found")
        actual=min(amount,account.credits_minor);owed=amount-actual
        if account.credit_debt_minor>MAX_BALANCE-owed:raise WalletConflict("Debt limit exceeded")
        if s.scalar(select(WalletEntry.id).where(WalletEntry.user_id==user_id,WalletEntry.kind=="payment_reversal",WalletEntry.operation_key==key)) or s.scalar(select(WalletDebtEntry.id).where(WalletDebtEntry.user_id==user_id,WalletDebtEntry.kind=="payment_reversal",WalletDebtEntry.operation_key==key)):
            raise WalletConflict("Refund delta already applied")
        account.credits_minor-=actual;account.credit_debt_minor+=owed
        if actual:s.add(WalletEntry(user_id=user_id,kind="payment_reversal",operation_key=key,amount_minor=-actual,balance_after=account.credits_minor))
        if owed:s.add(WalletDebtEntry(user_id=user_id,kind="payment_reversal",operation_key=key,amount_minor=owed,debt_after=account.credit_debt_minor,created_at=datetime.now(timezone.utc)))

    def credit(self, user_id: int, key: str, amount: int) -> int:
        with self.store.transaction() as s:
            return self.credit_in(s,user_id,key,amount)

    def credit_in(self,s,user_id,key,amount):
        validate_key(key); validate_amount(amount)
        if s.get(User,user_id) is None:
            raise WalletConflict("Account not found")
        return self._apply(s,user_id,"credit",key,amount)

    def adjust_in(self,s,user_id,key,delta):
        """Internal audited administrative credit, never a cash-funded payment."""
        validate_key(key)
        if type(delta) is not int or delta==0:raise ValueError("Invalid manual adjustment")
        validate_amount(abs(delta))
        return self._apply(s,user_id,"admin_adjustment",key,delta)

    @staticmethod
    def _view(row):
        return Reservation(row.operation_key,row.amount_minor,row.status)

    def reserve_in(self, s, user_id: int, key: str, amount: int) -> Reservation:
        """Use the caller's transaction for atomic job creation + debit."""
        validate_key(key); validate_amount(amount)
        if s.get(User, user_id) is None:
            raise WalletConflict("Account not found")
        claim = self.store.insert(WalletReservation).values(
            user_id=user_id, operation_key=key, amount_minor=amount, status="held"
        ).on_conflict_do_nothing(index_elements=[WalletReservation.user_id, WalletReservation.operation_key])
        inserted = s.scalar(claim.returning(WalletReservation.id)) is not None
        row = s.scalar(select(WalletReservation).where(WalletReservation.user_id == user_id,
                                                        WalletReservation.operation_key == key))
        if row is None or row.amount_minor != amount:
            raise WalletConflict("Reservation identity mismatch")
        if inserted:
            self._apply(s, user_id, "reserve", key, -amount)
        return self._view(row)

    def reserve(self, user_id: int, key: str, amount: int) -> Reservation:
        with self.store.transaction() as s:
            return self.reserve_in(s, user_id, key, amount)

    def transition_in(self, s, user_id: int, key: str, target: str) -> Reservation:
        """Settle a reservation in the caller's job-state transaction."""
        validate_key(key)
        if target not in {"captured", "refunded"}:
            raise ValueError("Invalid settlement target")
        changed = s.scalar(update(WalletReservation).where(WalletReservation.user_id == user_id,
                WalletReservation.operation_key == key, WalletReservation.status == "held"
            ).values(status=target).returning(WalletReservation.id)) is not None
        row = s.scalar(select(WalletReservation).where(WalletReservation.user_id == user_id,
                                                        WalletReservation.operation_key == key))
        if row is None or row.status != target:
            raise WalletConflict("Invalid reservation transition")
        if changed and target == "refunded":
            self._apply(s, user_id, "refund", key, row.amount_minor)
        return self._view(row)

    def capture_actual_in(self,s,user_id,key,actual_minor):
        """One atomic capture of a held reservation, refunding only verified unused credits."""
        validate_key(key);validate_amount(actual_minor)
        row=s.scalar(select(WalletReservation).where(WalletReservation.user_id==user_id,WalletReservation.operation_key==key).with_for_update())
        if row is None or row.status not in ('held','captured') or actual_minor>row.amount_minor:
            raise WalletConflict("Invalid actual settlement")
        refund=row.amount_minor-actual_minor
        changed=s.scalar(update(WalletReservation).where(WalletReservation.id==row.id,WalletReservation.status=='held')
            .values(status='captured').returning(WalletReservation.id)) is not None
        if changed and refund:self._apply(s,user_id,'refund',key,refund)
        else:
            previous=s.scalar(select(WalletEntry.amount_minor).where(WalletEntry.user_id==user_id,WalletEntry.operation_key==key,WalletEntry.kind=='refund'))
            if previous!=(refund or None):raise WalletConflict("Actual settlement mismatch")
        return self._view(row)

    def _transition(self, user_id, key, target):
        with self.store.transaction() as s:
            return self.transition_in(s, user_id, key, target)

    def capture(self,user_id,key):
        return self._transition(user_id,key,"captured")

    def refund(self,user_id,key):
        return self._transition(user_id,key,"refunded")
