"""Conservative one-stage RUB acquiring contract; no merchant secrets in snapshots."""
from dataclasses import dataclass
from datetime import datetime,timezone
from hashlib import sha256
import re
from uuid import UUID

TBANK="tbank"

class InitDeadlineExpired(RuntimeError):
    """Definite local pre-Init expiry: adapter has not performed any HTTP."""


def redirect_deadline(value):
    if not isinstance(value,datetime):raise InitDeadlineExpired()
    stamp=value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).replace(microsecond=0)


@dataclass(frozen=True)
class OrderNotFound:
    """Authenticated exact CheckOrder absence, not an Init outcome or charge proof."""
    order_id: str
    terminal_hash: str

TAXES=frozenset(("none","vat0","vat5","vat7","vat10","vat22","vat105","vat107","vat110","vat122"))
TAXATION=frozenset(("osn","usn_income","usn_income_outcome","esn","patent"))
OBJECTS=frozenset(("service","payment","intellectual_activity","another"))
PENDING=frozenset(("NEW","FORM_SHOWED","PREAUTHORIZING","AUTHORIZING","PAY_CHECKING","3DS_CHECKING","3DS_CHECKED","AUTHORIZED","CONFIRMING","CONFIRM_CHECKING","AUTH_FAIL","REVERSING","REFUNDING","CANCEL_CHECKING"))
FAILED=frozenset(("REJECTED","DEADLINE_EXPIRED","CANCELED","REVERSED"))


def context_valid(context):
    return isinstance(context,dict) and set(context)=={"terminal_hash","taxation","tax","payment_object","payment_method","ffd"} and (
        isinstance(context["terminal_hash"],str) and bool(re.fullmatch(r"[a-f0-9]{64}",context["terminal_hash"])) and
        isinstance(context["taxation"],str) and context["taxation"] in TAXATION and isinstance(context["tax"],str) and context["tax"] in TAXES and
        isinstance(context["payment_object"],str) and context["payment_object"] in OBJECTS and context["payment_method"]=="full_payment" and context["ffd"]=="1.05")


def terminal_hash(value):
    return sha256(value.encode("utf-8")).hexdigest() if isinstance(value,str) and 1<=len(value)<=64 else None


def payment_id(value):
    # The published type is string; preserve exact identity without float coercion.
    if type(value) is int:value=str(value)
    return value if isinstance(value,str) and re.fullmatch(r"[0-9]{1,20}",value) and int(value)>0 else None


def order_id(row):
    return UUID(row.id).hex


def identity(row,proof,external_id):
    context=row.provider_context
    return (context_valid(context) and isinstance(proof,dict) and proof.get("Success") is True
        and str(proof.get("ErrorCode"))=="0" and terminal_hash(proof.get("TerminalKey"))==context["terminal_hash"]
        and proof.get("OrderId")==order_id(row) and payment_id(proof.get("PaymentId"))==external_id
        and (proof.get("Currency") is None or proof.get("Currency") in ("RUB","643",643)))


def amount_matches(row,proof):
    return type(proof.get("Amount")) is int and proof["Amount"]==row.price_rub_minor


def status(proof):
    value=proof.get("Status")
    if not isinstance(value,str):return "UNKNOWN"
    if value=="CONFIRMED":return "COMPLETED"
    if value in FAILED:return "FAILED"
    if value in PENDING:return "IN_PROGRESS"
    return "UNKNOWN"
