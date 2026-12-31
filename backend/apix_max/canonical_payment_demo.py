"""Explicit dedicated MAX DEMO transport; always canonical, never a bank client."""
from dataclasses import dataclass
import re
from .canonical_client import Config
from .canonical_payment_client import CanonicalPaymentClient

# Exact reviewed TG DEMO adapter checkout hostname. No wildcard or user override.
DEMO_CHECKOUT_HOSTS=frozenset({"securepayments.tinkoff.ru"})

def demo_requested(env):
    return env.get("APIX_MAX_CANONICAL_PAYMENT_DEMO_ENABLED")=="1"

@dataclass(frozen=True)
class DemoPaymentConfig:
    canonical:Config
    owner:int

    @classmethod
    def from_env(cls,env,dedicated_owner,account_mode_owner):
        if not demo_requested(env) or env.get("APIX_MAX_CANONICAL_READ_ENABLED")!="1" or env.get("MAX_DEDICATED_PREPROD")!="1" or env.get("APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED")!="1":
            raise ValueError("DEMO payments require dedicated canonical preprod")
        raw=env.get("APIX_MAX_CANONICAL_PAYMENT_DEMO_OWNER_MAX_ID","")
        if not re.fullmatch(r"[1-9][0-9]{0,18}",raw) or not 1<=int(raw)<2**63:
            raise ValueError("Explicit DEMO payment owner required")
        owner=int(raw)
        if dedicated_owner!=owner or account_mode_owner!=owner:
            raise ValueError("DEMO payment and account mode owner must match dedicated preprod")
        return cls(Config.from_env(env),owner)

    def client(self):
        # Strict TLS, redirects disabled, no bank keys. TG separately verifies DEMO
        # readiness, merchant, plans and individual actor before its own admission.
        return CanonicalPaymentClient(self.canonical,checkout_hosts=DEMO_CHECKOUT_HOSTS)
