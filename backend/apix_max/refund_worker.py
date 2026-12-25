"""Independent, disabled-by-default T-Bank refund status reconciliation; no refund POST."""
import os
import httpx
from .db import Store
from .payment_runtime import TbankRuntime
from .tbank import TbankAdapter
from .refunds import reconcile_tbank_once

def main():
    if os.environ.get("MAX_PAYMENT_TBANK_REFUND_REVIEWED")!="1" or os.environ.get("MAX_PAYMENT_TBANK_REFUND_WORKER_ENABLED")!="1":
        print("MAX refund reconciliation disabled")
        return
    config=TbankRuntime.from_env({**os.environ,"MAX_PAYMENT_TBANK_WORKER_ENABLED":"1"})
    if not config.worker_enabled:
        print("MAX refund configuration unavailable")
        return
    with httpx.Client(timeout=httpx.Timeout(10,connect=3),follow_redirects=False,trust_env=False) as client:
        adapter=TbankAdapter(client,terminal_key=os.environ.get("MAX_PAYMENT_TBANK_TERMINAL_KEY",""),password=os.environ.get("MAX_PAYMENT_TBANK_PASSWORD",""),
            merchant_ref=config.merchant_ref,context=config.context,checkout_hosts=config.checkout_hosts,enabled=True,bearer=os.environ.get("MAX_PAYMENT_TBANK_BEARER_TOKEN"))
        if not adapter.enabled:
            print("MAX refund credentials unavailable")
            return
        store=Store(os.environ["APIX_MAX_DATABASE_URL"])
        try:print(reconcile_tbank_once(store,adapter,enabled=True))
        finally:store.engine.dispose()

if __name__=="__main__":main()
