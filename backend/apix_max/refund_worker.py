"""Independent, disabled-by-default T-Bank refund status reconciliation; no refund POST."""
import os
import httpx
from .db import Store
from .payment_runtime import TbankRuntime,PaymentRuntime
from .tbank import TbankAdapter
from .tbank_tls import acquiring_tls_context
from .refunds import reconcile_tbank_once
from .lava import LavaAdapter
from .lava_refunds import reconcile_lava_once

def run_tbank():
    if os.environ.get("MAX_PAYMENT_TBANK_REFUND_REVIEWED")!="1" or os.environ.get("MAX_PAYMENT_TBANK_REFUND_WORKER_ENABLED")!="1":
        print("MAX refund reconciliation disabled")
        return
    config=TbankRuntime.from_env({**os.environ,"MAX_PAYMENT_TBANK_WORKER_ENABLED":"1"})
    if not config.worker_enabled:
        print("MAX refund configuration unavailable")
        return
    try:tls=acquiring_tls_context(os.environ)
    except (OSError,ValueError):
        print("MAX acquiring TLS trust configuration unavailable")
        return
    with httpx.Client(timeout=httpx.Timeout(10,connect=3),follow_redirects=False,trust_env=False,verify=tls) as client:
        adapter=TbankAdapter(client,terminal_key=os.environ.get("MAX_PAYMENT_TBANK_TERMINAL_KEY",""),password=os.environ.get("MAX_PAYMENT_TBANK_PASSWORD",""),
            merchant_ref=config.merchant_ref,context=config.context,checkout_hosts=config.checkout_hosts,enabled=True,bearer=os.environ.get("MAX_PAYMENT_TBANK_BEARER_TOKEN"))
        if not adapter.enabled:
            print("MAX refund credentials unavailable")
            return
        store=Store(os.environ["APIX_MAX_DATABASE_URL"])
        try:print(reconcile_tbank_once(store,adapter,enabled=True))
        finally:store.engine.dispose()

def run_lava():
    if os.environ.get("MAX_PAYMENT_LAVA_REFUND_REVIEWED")!="1" or os.environ.get("MAX_PAYMENT_LAVA_REFUND_WORKER_ENABLED")!="1":
        print("MAX Lava refund reconciliation disabled")
        return
    config=PaymentRuntime.from_env({**os.environ,"MAX_PAYMENT_WORKER_ENABLED":"1"})
    if not config.worker_enabled:
        print("MAX Lava refund configuration unavailable")
        return
    with httpx.Client(timeout=httpx.Timeout(10,connect=3),follow_redirects=False,trust_env=False) as client:
        adapter=LavaAdapter(client,api_key=os.environ.get("MAX_PAYMENT_LAVA_API_KEY",""),merchant_ref=config.merchant_ref,
            checkout_hosts=config.checkout_hosts,enabled=True)
        if not adapter.enabled:
            print("MAX Lava refund credentials unavailable")
            return
        store=Store(os.environ["APIX_MAX_DATABASE_URL"])
        try:print(reconcile_lava_once(store,adapter,enabled=True))
        finally:store.engine.dispose()

def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    run_tbank()
    run_lava()

if __name__=="__main__":main()
