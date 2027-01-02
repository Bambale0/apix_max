"""Native MAX payment journey, real webhook entry and durable sender, fake banks."""
from datetime import timedelta
import json
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select, func
from fastapi.testclient import TestClient
from apix_max.app import Settings, create_app
from apix_max.auth import Identity
from apix_max.db import Store, CreditPlan, PaymentBinding, PaymentInvoice, BotReply, BotDispatchGate, BotFlowState
from apix_max.native_payment_delivery import MARKER, WAIT, publish_ready
from apix_max.payment_runtime import PaymentRuntime, TbankRuntime
from apix_max.payment_worker import run_once as lava_tick
from apix_max.tbank_worker import run_once as bank_tick
from apix_max.payments import PaymentService, now
from apix_max.tbank import TbankAdapter, make_token
from apix_max.wallet import Wallet
from apix_max.worker import drain_once
from test_foundation import TOKEN, SECRET, auth
from test_bot_flow import callback, choose, send, message
from test_payments import Adapter, proof, due
from test_tbank import CONTEXT, HOSTS, TERMINAL, PASSWORD, raw

CHECKOUT = "https://checkout.example.test/pay"
TBANK_CHECKOUT = "https://pay.tbank-online.com/synthetic-checkout"
TBANK_HOSTS = frozenset({"pay.tbank-online.com"})


@pytest.fixture
def native_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAX_PAYMENT_TBANK_WEBHOOK_ENABLED", "1")
    monkeypatch.setenv("MAX_PAYMENT_TBANK_WEBHOOK_PASSWORD", PASSWORD)
    url = "sqlite:///" + str(tmp_path / "native-pay.db")
    store = Store(url)
    store.initialize_local_schema()
    with store.transaction() as s:
        uid = store.get_or_create(s, Identity(1, "Synthetic", "", None, "ru")).id
        other = store.get_or_create(s, Identity(2, "Other", "", None, "ru")).id
        s.add(CreditPlan(key="native", label="15", credits_minor=1500, price_rub_minor=15050, enabled=True, position=1))
        s.flush()
        for provider, merchant in (("lava", "synthetic"), ("tbank", "mock-bank")):
            s.add(PaymentBinding(plan_key="native", provider=provider, merchant_ref=merchant, offer_id=str(uuid4()),
                product_name="Synthetic service", offer_name="Synthetic offer", enabled=True))
    tconf = TbankRuntime("mock-bank", TBANK_HOSTS, CONTEXT, True, True, True, False)
    lconf = PaymentRuntime("synthetic", HOSTS, True, True, True, False)
    with TestClient(create_app(Settings(url, TOKEN, "test_max_bot", SECRET), store,
        bot_flows_enabled=True, payments_enabled=True, payment_merchant_ref="synthetic",
        payment_checkout_hosts=HOSTS, tbank_runtime=tconf)) as client:
        yield store, uid, other, client, tconf, lconf
    store.engine.dispose()


def flatten(payload):
    return [b for a in payload.get("attachments", []) for row in a["payload"]["buttons"] for b in row]


def start_payment(env, provider):
    store, uid, other, client, _, _ = env
    native = (store, uid, client)
    home = send(native, message("/start"))
    plans = send(native, callback(choose(home, "💳 Пополнить")))
    assert all(b["type"] == "callback" for b in flatten(plans))
    selected = send(native, callback(choose(plans, "15.00 кр. · 150.50 ₽ · Способ " + ("2" if provider == "tbank" else "1"))))
    assert "email" in selected["text"] and "open_app" not in str(selected)
    if provider == "tbank":
        assert "корректный" in send(native, message("a"*65 + "@example.test"))["text"]
    confirmed = send(native, message("buyer@example.test"))
    assert "buyer@example.test" not in str(confirmed) and "open_app" not in str(confirmed)
    assert all(b["text"]!="Оплатить" for b in flatten(confirmed))
    assert next(b for b in flatten(confirmed) if b["text"]=="Создать счёт")["type"]=="callback"
    assert Wallet(store).balance(uid) == 0
    with store.transaction() as s:
        assert s.scalar(select(func.count(PaymentInvoice.id))) == 0
    pay = choose(confirmed, "Создать счёт")
    assert send(native, callback(pay, uid=2))
    event = callback(pay)
    pending = send(native, event)
    assert "Счёт в очереди" in pending["text"] and not flatten(pending)
    assert send(native, event) is None
    assert "устарела" in send(native, callback(pay))["text"]
    with store.transaction() as s:
        invoice = s.scalar(select(PaymentInvoice))
        assert invoice.user_id == uid and invoice.provider == provider
        assert s.scalar(select(func.count(PaymentInvoice.id))) == 1
        assert s.scalar(select(func.count(BotReply.id)).where(BotReply.status == WAIT)) == 2
        invoice_id = invoice.id
    assert client.get("/api/v1/payments/invoices/" + invoice_id, headers=auth(2)).status_code == 404
    # Resetting the conversation doesn't reset the invoice or lose delivery.
    send(native, message("/start"))
    return invoice_id


def drain_all(store, calls, *, fail_link=False, tbank_runtime=None):
    runtime=tbank_runtime or TbankRuntime("mock-bank",TBANK_HOSTS,CONTEXT,True,True,True,False)
    def max_transport(req):
        value = json.loads(req.content)
        body = value["message"] if req.url.path == "/answers" else value
        assert MARKER not in body
        for button in flatten(body):
            if button.get("type") == "link" and button.get("url") in (CHECKOUT,TBANK_CHECKOUT):
                assert req.url.path == "/messages" and req.url.params["user_id"] == "1"
                calls.append((req.url.path, body))
                if fail_link:
                    raise httpx.ReadTimeout("synthetic ambiguous MAX send")
                return httpx.Response(200, json={"message": {"body": {"mid": "checkout"}, "recipient": {"user_id": 1, "chat_type": "dialog"}}})
        calls.append((req.url.path, body))
        if req.url.path == "/answers":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"message": {"body": {"mid": "notice"}, "recipient": {"user_id": int(req.url.params["user_id"]), "chat_type": "dialog"}}})
    with httpx.Client(transport=httpx.MockTransport(max_transport)) as out:
        for _ in range(50):
            # Synthetic clock gate only; no wait or live account.
            with store.transaction() as s:
                for gate in s.scalars(select(BotDispatchGate)):
                    gate.not_before = now() - timedelta(seconds=1)
            state = drain_once(store, out, token="synthetic", enabled=True,tbank_runtime=runtime)
            if state == "idle":
                return
            assert state in ("sent", "unknown", "cancelled", "expired")
    pytest.fail("outbox did not drain")


@pytest.mark.parametrize("provider", ["lava", "tbank"])
def test_direct_native_checkout_and_callback_or_receipt_settle_once(native_env, provider):
    store, uid, other, web, tconf, lconf = native_env
    invoice_id = start_payment(native_env, provider)
    sent = []
    drain_all(store, sent)
    sent.clear()
    if provider == "lava":
        adapter = Adapter()
        assert lava_tick(store, lconf, adapter)["notices"] == 1
        drain_all(store, sent)
        assert lava_tick(store, lconf, adapter)["notices"] == 0
        assert adapter.calls == 1 and Wallet(store).balance(uid) == 0
        adapter.result = proof(store, invoice_id, adapter.external)
        due(store, invoice_id)
        assert lava_tick(store, lconf, adapter)["notices"] == 1
        assert lava_tick(store, lconf, adapter)["notices"] == 0
    else:
        bank_calls = []
        def handler(req):
            bank_calls.append(req.url.path)
            if req.url.path == "/v2/Init":
                data = json.loads(req.content)
                assert data["OrderId"] == invoice_id.replace("-", "") and data["Receipt"]["Email"] == "buyer@example.test"
                return httpx.Response(200, json={**raw(invoice_id, status="NEW"), "PaymentURL": TBANK_CHECKOUT})
            assert req.url.path == "/v2/GetState"
            return httpx.Response(200, json=raw(invoice_id))
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref="mock-bank",
                context=CONTEXT, checkout_hosts=TBANK_HOSTS, enabled=True)
            assert bank_tick(store, tconf, adapter)["notices"] == 1
            drain_all(store, sent)
            assert bank_tick(store, tconf, adapter)["notices"] == 0
            payload = raw(invoice_id)
            event = {**payload, "Token": make_token(payload, PASSWORD)}
            assert web.post("/api/v1/max-payments/tbank/events", json=event).text == "OK"
            assert Wallet(store).balance(uid) == 0
            assert bank_tick(store, tconf, adapter)["notices"] == 1
            assert web.post("/api/v1/max-payments/tbank/events", json=event).text == "OK"
            assert bank_tick(store, tconf, adapter)["notices"] == 0
        assert bank_calls == ["/v2/Init", "/v2/GetState"]
    drain_all(store, sent)
    assert len(sent) == 2
    assert flatten(sent[0][1]) == [{"type": "link", "text": "Оплатить", "url": TBANK_CHECKOUT if provider=="tbank" else CHECKOUT}]
    assert "Оплата подтверждена" in sent[1][1]["text"]
    assert all(x[0] == "/messages" and "open_app" not in str(x) and "Проверить оплату" not in str(x) for x in sent)
    assert Wallet(store).balance(uid) == 1500 and len(Wallet(store).entries(uid)) == 1
    assert Wallet(store).balance(other) == 0
    balance_view = send((store, uid, web), message("/balance"))
    assert "Баланс: 15.00 кр." in balance_view["text"] and "Выберите пакет" in balance_view["text"]


def test_unknown_bank_payment_never_reissues_or_exposes_link(native_env):
    store, uid, other, web, tconf, _ = native_env
    invoice_id = start_payment(native_env, "tbank")
    sent = []
    drain_all(store, sent)
    sent.clear()
    calls = []
    def handler(req):
        calls.append(req.url.path)
        if req.url.path == "/v2/Init":
            return httpx.Response(200, json=raw(invoice_id, status="NEW"))  # no PaymentURL
        return httpx.Response(200, json=raw(invoice_id, status="DEADLINE_EXPIRED"))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref="mock-bank",
            context=CONTEXT, checkout_hosts=HOSTS, enabled=True)
        assert bank_tick(store, tconf, adapter)["created"] == "unknown_payment"
        active = send((store, uid, web), message("/balance"))
        assert "Если ссылка появится" in active["text"] and not flatten(active)
        drain_all(store, sent)
        assert bank_tick(store, tconf, adapter)["notices"] == 0
        assert all(not flatten(v) for _,v in sent)
        due(store, invoice_id)
        result = bank_tick(store, tconf, adapter)
        assert result["reconciled"] == "failed" and result["notices"] == 1
        drain_all(store, sent)
        assert bank_tick(store, tconf, adapter)["notices"] == 0
    assert calls == ["/v2/Init", "/v2/GetState"] and Wallet(store).balance(uid) == 0
    assert all("open_app" not in str(v) and CHECKOUT not in str(v) and TBANK_CHECKOUT not in str(v) for _,v in sent)
    assert "Оплата не прошла" in sent[-1][1]["text"]


def test_notice_expiry_foreign_owner_and_uncertain_send_are_fenced(native_env):
    store, uid, other, web, _, lconf = native_env
    invoice_id = start_payment(native_env, "lava")
    sent = []
    drain_all(store, sent)
    sent.clear()
    adapter = Adapter()
    assert lava_tick(store, lconf, adapter)["notices"] == 1
    # Foreign synthetic outbox row with stolen marker must never send.
    with store.transaction() as s:
        ready = s.scalar(select(BotReply).where(BotReply.status == "pending"))
        s.add(BotReply(event_key="f"*64, max_user_id=2, payload=ready.payload, status="pending", created_at=now()))
    drain_all(store, sent, fail_link=True)
    assert len(sent) == 1 and flatten(sent[0][1])[0]["url"] == CHECKOUT
    assert lava_tick(store, lconf, adapter)["notices"] == 0
    drain_all(store, sent)
    assert len(sent) == 1 and adapter.calls == 1
    with store.transaction() as s:
        assert s.scalar(select(BotReply).where(BotReply.event_key=="f"*64)).status == "cancelled"
        assert s.scalar(select(func.count(BotReply.id)).where(BotReply.status=="unknown")) == 1
    # Owner explicitly reopening can retrieve the same valid link, not recreate.
    view = send((store, uid, web), message("/balance"))
    assert flatten(view) == [{"type":"link","text":"Оплатить","url":CHECKOUT}]
    with store.transaction() as s:
        s.get(PaymentInvoice, invoice_id).expires_at = now() - timedelta(seconds=1)
    drain_all(store, sent)
    assert len(sent) == 2 and not flatten(sent[-1][1])
    assert adapter.calls == 1 and Wallet(store).balance(uid) == 0


def test_publish_after_restart_and_terminal_before_link(native_env):
    store, uid, _, _, _, lconf = native_env
    invoice_id = start_payment(native_env, "lava")
    sent = []
    drain_all(store, sent)
    sent.clear()
    svc = PaymentService(store, enabled=True, merchant_ref=lconf.merchant_ref, checkout_hosts=HOSTS)
    adapter = Adapter()
    assert svc.create_once(adapter) == "awaiting_payment"
    # Simulate crash after provider commit but before the delivery release.
    reopened = Store(str(store.engine.url))
    try:
        retry_service = PaymentService(reopened, enabled=True, merchant_ref=lconf.merchant_ref, checkout_hosts=HOSTS)
        adapter.result = proof(reopened, invoice_id, adapter.external)
        due(reopened, invoice_id)
        assert retry_service.reconcile_once(adapter) == "paid"
        assert publish_ready(reopened, retry_service) == 1
        assert publish_ready(reopened, retry_service) == 0
    finally:
        reopened.engine.dispose()
    drain_all(store, sent)
    assert len(sent) == 1 and "Оплата подтверждена" in sent[0][1]["text"]
    assert not flatten(sent[0][1]) and Wallet(store).balance(uid) == 1500
    assert adapter.calls == 1


def test_tbank_only_worker_scrubs_abandoned_receipt_email(native_env):
    store, uid, _, web, tconf, _ = native_env
    native = (store, uid, web)
    plans = send(native, message("/topup"))
    send(native, callback(choose(plans, "15.00 кр. · 150.50 ₽ · Способ 2")))
    confirmed = send(native, message("buyer@example.test"))
    with store.transaction() as s:
        row = s.get(BotFlowState, uid)
        row.data = {**row.data, "email_until": int(now().timestamp()) - 1}
    with httpx.Client(transport=httpx.MockTransport(lambda req: pytest.fail("No payment admitted"))) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref="mock-bank",
            context=CONTEXT, checkout_hosts=HOSTS, enabled=True)
        assert bank_tick(store, tconf, adapter)["scrubbed"] == 1
    with store.transaction() as s:
        state = s.get(BotFlowState, uid).data
        assert state["pay_step"] == "email" and "email" not in state
    assert "устарела" in send(native, callback(choose(confirmed, "Создать счёт")))["text"]
    with store.transaction() as s:
        assert s.scalar(select(func.count(PaymentInvoice.id))) == 0


def test_tbank_current_runtime_subset_rechecked_before_native_delivery(native_env):
    store,uid,_,_,tconf,_=native_env
    invoice_id=start_payment(native_env,"tbank")
    sent=[]
    drain_all(store,sent);sent.clear()
    def handler(req):
        assert req.url.path=="/v2/Init"
        return httpx.Response(200,json={**raw(invoice_id,status="NEW"),"PaymentURL":TBANK_CHECKOUT})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",
            context=CONTEXT,checkout_hosts=TBANK_HOSTS,enabled=True)
        assert bank_tick(store,tconf,adapter)["notices"]==1
    # The origin was reviewed at materialization, but a merchant can narrow
    # the explicit runtime subset before the network send. Fail closed.
    legacy=TbankRuntime("mock-bank",frozenset({"securepayments.tinkoff.ru"}),CONTEXT,True,True,True,False)
    drain_all(store,sent,tbank_runtime=legacy)
    assert sent==[] and Wallet(store).balance(uid)==0


@pytest.mark.parametrize("missing_first", [False, True])
def test_poller_requires_only_reviewed_delivery_context_and_reopens_same_invoice(native_env, tmp_path, monkeypatch, missing_first):
    """Actual polling path: config-only recovery without another bank Init."""
    import os
    from apix_max.test_poller import TestPoller

    store, uid, other, web, tconf, _ = native_env
    invoice_id = start_payment(native_env, "tbank")
    drain_all(store, [])
    bank_calls = []

    def bank(req):
        bank_calls.append(req.url.path)
        assert req.url.path == "/v2/Init"
        return httpx.Response(200, json={**raw(invoice_id, status="NEW"), "PaymentURL": TBANK_CHECKOUT})

    with httpx.Client(transport=httpx.MockTransport(bank)) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref="mock-bank",
            context=CONTEXT, checkout_hosts=TBANK_HOSTS, enabled=True)
        assert bank_tick(store, tconf, adapter)["notices"] == 1

    # Simulate the independent poll service, not the fully configured API or
    # payment worker. In particular no terminal/webhook secret or admission.
    for key in list(os.environ):
        if key.startswith("MAX_PAYMENT_"):
            monkeypatch.delenv(key)
    assert not TbankRuntime.from_env(os.environ).checkout_hosts
    sent = []
    updates = []
    marker = 0

    def transport(req):
        nonlocal marker
        if req.url.path == "/updates":
            assert req.method == "GET"
            marker += 1
            batch = updates[:]
            updates.clear()
            return httpx.Response(200, json={"updates": batch, "marker": marker})
        if req.url.path == "/api/max/webhook":
            assert req.url.host == "api"
            ack = web.post("/api/max/webhook",
                headers={"X-Max-Bot-Api-Secret": req.headers["X-Max-Bot-Api-Secret"]},
                json=json.loads(req.content))
            assert ack.status_code == 200 and ack.json()["ok"]
            return httpx.Response(200, json=ack.json())
        assert req.url.path in ("/messages", "/answers")
        value = json.loads(req.content)
        body = value["message"] if req.url.path == "/answers" else value
        assert MARKER not in body
        sent.append((req.url.path, dict(req.url.params), body))
        if req.url.path == "/answers":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"message": {"body": {"mid": uuid4().hex},
            "recipient": {"user_id": int(req.url.params["user_id"]), "chat_type": "dialog"}}})

    with httpx.Client(transport=httpx.MockTransport(transport)) as max_client:
        poller = TestPoller(Settings(str(store.engine.url), TOKEN, "test_max_bot", SECRET),
            store, max_client, tmp_path / "payment-poll-marker.json")

        def cycle(*events):
            # Move only the synthetic per-user send gate; no sleep or real clock.
            with store.transaction() as s:
                for gate in s.scalars(select(BotDispatchGate)):
                    gate.not_before = now() - timedelta(seconds=1)
            updates.extend(events)
            poller.poll_once()

        if missing_first:
            cycle()
            assert sent == []
            with store.transaction() as s:
                row = s.get(PaymentInvoice, invoice_id)
                assert row.active and row.status == "awaiting_payment" and row.checkout_url == TBANK_CHECKOUT
                notice = next(x for x in s.scalars(select(BotReply)) if x.payload.get(MARKER, {}).get("kind") == "checkout")
                assert notice.status == "cancelled"

        # Operator copies exactly these nonsecret fields to poll.environment.
        delivery_env = {
            "MAX_PAYMENT_TBANK_MERCHANT_REF": tconf.merchant_ref,
            "MAX_PAYMENT_TBANK_CHECKOUT_HOSTS": ",".join(sorted(tconf.checkout_hosts)),
            "MAX_PAYMENT_TBANK_REVIEWED": "1",
            "MAX_PAYMENT_TBANK_FISCAL_REVIEWED": "1",
            **{"MAX_PAYMENT_TBANK_" + key.upper(): value for key, value in CONTEXT.items()},
        }
        for key, value in delivery_env.items():
            monkeypatch.setenv(key, value)
        assert {k for k in os.environ if k.startswith("MAX_PAYMENT_")} == set(delivery_env)
        current = TbankRuntime.from_env(os.environ)
        assert current.merchant_ref == tconf.merchant_ref and current.checkout_hosts == TBANK_HOSTS
        assert current.context == CONTEXT
        assert not any((current.worker_enabled, current.create_enabled, current.admission_enabled, current.admin_enabled))

        # Restart the sender with the same persisted poll marker and database.
        poller = TestPoller(Settings(str(store.engine.url), TOKEN, "test_max_bot", SECRET),
            store, max_client, tmp_path / "payment-poll-marker.json")
        cycle()
        if missing_first:
            assert sent == []  # never silently resend a cancelled outbox claim
        else:
            assert len(sent) == 1 and sent[0][0] == "/messages"
            assert sent[0][1]["user_id"] == "1"
            assert flatten(sent[0][2]) == [{"type": "link", "text": "Оплатить", "url": TBANK_CHECKOUT}]
        cycle(message("/start"))
        home = sent[-1][2]
        assert all(b.get("url") != TBANK_CHECKOUT for b in flatten(home))
        cycle(callback(choose(home, "💳 Пополнить")))
        assert sent[-1][0] == "/answers"
        assert flatten(sent[-1][2]) == [{"type": "link", "text": "Оплатить", "url": TBANK_CHECKOUT}]
        cycle(message("/topup"))
        assert sent[-1][0] == "/messages" and sent[-1][1]["user_id"] == "1"
        assert flatten(sent[-1][2]) == [{"type": "link", "text": "Оплатить", "url": TBANK_CHECKOUT}]
        cycle(message("/topup", uid=2))
        assert sent[-1][1]["user_id"] == "2"
        assert all(b.get("url") != TBANK_CHECKOUT for b in flatten(sent[-1][2]))

    with store.transaction() as s:
        row = s.get(PaymentInvoice, invoice_id)
        assert row.active and row.status == "awaiting_payment" and row.checkout_url == TBANK_CHECKOUT
        assert s.scalar(select(func.count(PaymentInvoice.id))) == 1
    assert bank_calls == ["/v2/Init"]
    assert Wallet(store).balance(uid) == Wallet(store).balance(other) == 0
