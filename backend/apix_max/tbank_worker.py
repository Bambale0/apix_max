"""One-shot T-Bank worker; no actual credentials or scheduling bundled."""
import os
import httpx
from .db import Store
from .native_payment_delivery import publish_ready
from .payment_worker import scrub_expired_bot_emails
from .payments import PaymentService
from .payment_runtime import TbankRuntime
from .tbank import TbankAdapter
from .tbank_tls import acquiring_tls_context


def run_once(store,config,adapter):
    if not config.worker_enabled:return {"status":"disabled"}
    scrubbed=scrub_expired_bot_emails(store)
    service=PaymentService(store,enabled=True,provider="tbank",merchant_ref=config.merchant_ref,
        provider_context=config.context,checkout_hosts=config.checkout_hosts)
    created=service.create_once(adapter) if config.create_enabled else "disabled"
    reconciled=service.reconcile_once(adapter)
    return {"status":"checked","created":created,"reconciled":reconciled,"scrubbed":scrubbed,"notices":publish_ready(store,service)}


def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    config=TbankRuntime.from_env(os.environ)
    if not config.worker_enabled:
        print("MAX T-Bank worker disabled")
        return
    terminal=os.environ.get("MAX_PAYMENT_TBANK_TERMINAL_KEY","")
    password=os.environ.get("MAX_PAYMENT_TBANK_PASSWORD","")
    try:tls=acquiring_tls_context(os.environ)
    except (OSError,ValueError):
        print("MAX acquiring TLS trust configuration unavailable")
        return
    with httpx.Client(timeout=httpx.Timeout(10,connect=3),follow_redirects=False,trust_env=False,verify=tls) as client:
        adapter=TbankAdapter(client,terminal_key=terminal,password=password,merchant_ref=config.merchant_ref,
            context=config.context,checkout_hosts=config.checkout_hosts,enabled=True,bearer=os.environ.get("MAX_PAYMENT_TBANK_BEARER_TOKEN"),
            notification_url=os.environ.get("MAX_PAYMENT_TBANK_NOTIFICATION_URL") or None)
        if not adapter.enabled:
            print("MAX T-Bank credential or terminal binding unavailable")
            return
        store=Store(os.environ["APIX_MAX_DATABASE_URL"])
        print(run_once(store,config,adapter));store.engine.dispose()


if __name__=="__main__":main()
