"""Explicit one-shot payment maintenance; no provider calls unless separately enabled."""
import os
import secrets
import httpx
from sqlalchemy import select,update
from .db import Store,BotFlowState
from .native_payment_delivery import publish_ready
from .payments import PaymentService,now
from .lava import LavaAdapter
from .payment_runtime import PaymentRuntime


def scrub_expired_bot_emails(store,limit=100):
    stamp=now();epoch=int(stamp.timestamp())
    with store.transaction() as s:
        rows=s.scalars(select(BotFlowState).where(BotFlowState.data["step"].as_string()=="payment",
            BotFlowState.data["pay_step"].as_string()=="confirm",BotFlowState.data["email_until"].as_integer()<=epoch)
            .order_by(BotFlowState.updated_at).limit(limit).with_for_update(skip_locked=True)).all()
        changed=0
        for row in rows:
            # Preserve the suspended generation draft; invalidate the stale confirmation.
            state=dict(row.data);state.pop("email",None);state.pop("email_until",None)
            state.update(pay_step="email",nonce=secrets.token_hex(8))
            result=s.scalar(update(BotFlowState).where(BotFlowState.user_id==row.user_id,BotFlowState.updated_at==row.updated_at)
                .values(data=state,updated_at=stamp).returning(BotFlowState.user_id))
            if result:changed+=1
        return changed


def run_once(store,config,adapter):
    scrubbed=scrub_expired_bot_emails(store)
    if not config.worker_enabled:return {"status":"disabled","scrubbed":scrubbed}
    service=PaymentService(store,enabled=True,merchant_ref=config.merchant_ref,checkout_hosts=config.checkout_hosts)
    # Disabling admissions/creates need not suspend read-only receipt reconciliation.
    created=service.create_once(adapter) if config.create_enabled else "disabled"
    reconciled=service.reconcile_once(adapter)
    return {"status":"checked","created":created,"reconciled":reconciled,"scrubbed":scrubbed,"notices":publish_ready(store,service)}


def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    config=PaymentRuntime.from_env(os.environ)
    if not config.worker_enabled:
        if os.environ.get("MAX_PAYMENT_SCRUB_ENABLED")=="1":
            store=Store(os.environ["APIX_MAX_DATABASE_URL"])
            print({"status":"scrub_only","scrubbed":scrub_expired_bot_emails(store)})
            store.engine.dispose()
        else:print("MAX payment worker disabled")
        return
    key=os.environ.get("MAX_PAYMENT_LAVA_API_KEY","")
    if not key:
        print("MAX payment credential missing")
        return
    store=Store(os.environ["APIX_MAX_DATABASE_URL"])
    with httpx.Client(timeout=httpx.Timeout(10,connect=3),follow_redirects=False,trust_env=False) as client:
        adapter=LavaAdapter(client,api_key=key,merchant_ref=config.merchant_ref,checkout_hosts=config.checkout_hosts,enabled=True)
        print(run_once(store,config,adapter))
    store.engine.dispose()


if __name__=="__main__":
    main()
