"""Explicit, fail-closed configuration; the web process needs no merchant key."""
from dataclasses import dataclass
import ipaddress
import re
from urllib.parse import urlsplit

# Exact bank-hosted form origins; API traffic still uses securepay.tinkoff.ru.
# Runtime env chooses an explicit subset, never a wildcard or implicit expansion.
TBANK_CHECKOUT_HOSTS=frozenset({"pay.tbank-online.com","pay.tbank.ru","securepayments.tinkoff.ru","securepay.tinkoff.ru"})


def reviewed_host(value):
    if not isinstance(value,str) or len(value)>253 or value!=value.lower() or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?",value) or "." not in value:
        return False
    if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label) for label in value.split(".")):return False
    try:ipaddress.ip_address(value);return False
    except ValueError:pass
    return not value.endswith((".localhost",".local",".internal",".onion")) and value not in ("t.me","telegram.me","max.ru")


def checkout_url(value,hosts=None):
    if not isinstance(value,str) or len(value)>2048 or any(ord(c)<33 for c in value) or "\\" in value:return None
    try:
        url=urlsplit(value)
        if url.scheme=="https" and reviewed_host(url.hostname) and url.netloc==url.hostname and url.path and not url.fragment:
            return value if hosts is None or url.hostname in hosts else None
    except ValueError:pass
    return None


@dataclass(frozen=True)
class PaymentRuntime:
    merchant_ref: str | None
    checkout_hosts: frozenset[str]
    worker_enabled: bool
    create_enabled: bool
    admission_enabled: bool
    admin_enabled: bool

    @classmethod
    def from_env(cls,env):
        merchant=env.get("MAX_PAYMENT_MERCHANT_REF","")
        valid=bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",merchant))
        raw_hosts=env.get("MAX_PAYMENT_LAVA_CHECKOUT_HOSTS","")
        hosts=frozenset(part.strip() for part in raw_hosts.split(",") if part.strip())
        reviewed=valid and bool(hosts) and all(reviewed_host(h) for h in hosts) and env.get("MAX_PAYMENT_LAVA_REVIEWED")=="1"
        worker=bool(reviewed and env.get("MAX_PAYMENT_WORKER_ENABLED")=="1")
        create=bool(worker and env.get("MAX_PAYMENT_CREATE_ENABLED")=="1")
        admission=bool(create and env.get("MAX_PAYMENT_ADMISSION_ENABLED")=="1")
        admin=bool(valid and env.get("MAX_PAYMENT_ADMIN_ENABLED")=="1")
        return cls(merchant if valid else None,hosts if reviewed else frozenset(),worker,create,admission,admin)


@dataclass(frozen=True)
class TbankRuntime:
    merchant_ref: str | None
    checkout_hosts: frozenset[str]
    context: dict
    worker_enabled: bool
    create_enabled: bool
    admission_enabled: bool
    admin_enabled: bool

    @classmethod
    def from_env(cls,env):
        from .tbank_contract import context_valid
        merchant=env.get("MAX_PAYMENT_TBANK_MERCHANT_REF","")
        valid=bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",merchant))
        hosts=frozenset(part.strip() for part in env.get("MAX_PAYMENT_TBANK_CHECKOUT_HOSTS","").split(",") if part.strip())
        context={"terminal_hash":env.get("MAX_PAYMENT_TBANK_TERMINAL_HASH",""),"taxation":env.get("MAX_PAYMENT_TBANK_TAXATION",""),
            "tax":env.get("MAX_PAYMENT_TBANK_TAX",""),"payment_object":env.get("MAX_PAYMENT_TBANK_PAYMENT_OBJECT",""),
            "payment_method":env.get("MAX_PAYMENT_TBANK_PAYMENT_METHOD",""),"ffd":env.get("MAX_PAYMENT_TBANK_FFD","")}
        reviewed=valid and bool(hosts) and hosts<=TBANK_CHECKOUT_HOSTS and context_valid(context) and env.get("MAX_PAYMENT_TBANK_REVIEWED")=="1" and env.get("MAX_PAYMENT_TBANK_FISCAL_REVIEWED")=="1"
        worker=bool(reviewed and env.get("MAX_PAYMENT_TBANK_WORKER_ENABLED")=="1")
        create=bool(worker and env.get("MAX_PAYMENT_TBANK_CREATE_ENABLED")=="1")
        admission=bool(create and env.get("MAX_PAYMENT_TBANK_ADMISSION_ENABLED")=="1")
        return cls(merchant if valid else None,hosts if reviewed else frozenset(),context,worker,create,admission,bool(valid and env.get("MAX_PAYMENT_TBANK_ADMIN_ENABLED")=="1"))
