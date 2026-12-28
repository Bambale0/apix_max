import httpx
from fastapi.testclient import TestClient
from apix_max.app import Settings, create_app
from apix_max.db import PaymentInvoice
from apix_max.payment_runtime import TbankRuntime
from apix_max.tbank import TbankAdapter, make_token
from apix_max.wallet import Wallet
from test_foundation import TOKEN, SECRET
from test_tbank import env, TERMINAL, PASSWORD, CONTEXT, HOSTS, raw

PATH = '/api/v1/max-payments/tbank/events'


def signed(payload):
    return {**payload, 'Token': make_token(payload, PASSWORD)}


def app(store, monkeypatch):
    monkeypatch.setenv('MAX_PAYMENT_TBANK_WEBHOOK_ENABLED', '1')
    monkeypatch.setenv('MAX_PAYMENT_TBANK_WEBHOOK_PASSWORD', PASSWORD)
    runtime = TbankRuntime('mock-bank', HOSTS, CONTEXT, True, True, False, False)
    return create_app(Settings(str(store.engine.url), TOKEN, 'test_max_bot', SECRET), store, tbank_runtime=runtime)


def test_signed_callback_wakes_once_without_credit_then_get_state_settles(env, monkeypatch):
    store, hub, bank, uid, _, request = env
    invoice_id = hub.submit(uid, request)['id']
    calls = []
    def handler(req):
        calls.append(req.url.path)
        if req.url.path == '/v2/Init':
            return httpx.Response(200, json={**raw(invoice_id, status='NEW'), 'PaymentURL':'https://checkout.example.test/pay'})
        return httpx.Response(200, json=raw(invoice_id))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref='mock-bank', context=CONTEXT, checkout_hosts=HOSTS, enabled=True)
        assert bank.create_once(adapter) == 'awaiting_payment'
        with TestClient(app(store, monkeypatch)) as web:
            event = signed(raw(invoice_id))
            response = web.post(PATH, json=event)
            assert (response.status_code, response.text) == (200, 'OK')
            assert Wallet(store).balance(uid) == 0
            assert bank.reconcile_once(adapter) == 'paid'
            assert web.post(PATH, json=event).text == 'OK'
            assert Wallet(store).balance(uid) == 1500
            assert bank.reconcile_once(adapter) == 'idle'
    assert calls == ['/v2/Init', '/v2/GetState']


def test_invalid_callbacks_cannot_change_invoice_or_credit(env, monkeypatch):
    store, hub, bank, uid, _, request = env
    invoice_id = hub.submit(uid, request)['id']
    with TestClient(app(store, monkeypatch)) as web:
        event = signed(raw(invoice_id))
        for bad in ({**event, 'Amount': 15051}, signed(raw(invoice_id, amount=15051)),
                    signed(raw(invoice_id, terminal='foreign')), signed(raw('f'*32)),
                    signed({**raw(invoice_id), 'Currency':'USD'}), {**event, 'Token':'0'*64}):
            assert web.post(PATH, json=bad).status_code == 400
        assert web.post(PATH, content=b'{"Token":"a","Token":"b"}').status_code == 400
        assert web.post(PATH, content=b'x'*32769).status_code == 413
        # A payment callback cannot create, adopt or settle an invoice that has not been submitted to the bank.
        assert web.post(PATH, json=event).status_code == 400
        assert Wallet(store).balance(uid) == 0
        with store.transaction() as s:
            row = s.get(PaymentInvoice, invoice_id)
            assert row.status == 'pending_create' and row.external_id is None
    # Default route is disabled, without exposing whether a merchant exists.
    monkeypatch.delenv('MAX_PAYMENT_TBANK_WEBHOOK_ENABLED')
    with TestClient(create_app(Settings(str(store.engine.url), TOKEN, 'test_max_bot', SECRET), store)) as web:
        assert web.post(PATH, json=event).status_code == 404


def test_duplicate_out_of_order_and_refund_are_only_reconciliation_hints(env, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from apix_max.db import TbankCallbackNotice
    store, hub, bank, uid, _, request = env
    invoice_id = hub.submit(uid, request)['id']
    def handler(req):
        if req.url.path == '/v2/Init':
            import json
            body = json.loads(req.content)
            assert body['NotificationURL'] == 'https://max.example.test/api/v1/max-payments/tbank/events'
            assert body['Token'] == make_token(body, PASSWORD)
            return httpx.Response(200, json={**raw(invoice_id, status='NEW'), 'PaymentURL':'https://checkout.example.test/pay'})
        return httpx.Response(200, json=raw(invoice_id))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref='mock-bank', context=CONTEXT, checkout_hosts=HOSTS, enabled=True, notification_url='https://max.example.test/api/v1/max-payments/tbank/events')
        assert bank.create_once(adapter) == 'awaiting_payment'
        with TestClient(app(store, monkeypatch)) as web:
            event = signed(raw(invoice_id))
            assert web.post(PATH, json=signed(raw(invoice_id, payment='999'))).status_code == 400
            assert web.post(PATH, json=event).text == 'OK'
            with store.transaction() as s:
                s.get(PaymentInvoice, invoice_id).next_at = datetime.now(timezone.utc) + timedelta(hours=1)
            assert web.post(PATH, json=event).text == 'OK'
            assert bank.reconcile_once(adapter) == 'idle'  # duplicate did not undo worker backoff
            assert web.post(PATH, json=signed(raw(invoice_id, status='AUTHORIZED'))).text == 'OK'
            assert Wallet(store).balance(uid) == 0
            assert bank.reconcile_once(adapter) == 'paid'
            assert web.post(PATH, json=signed(raw(invoice_id, status='REFUNDED', amount=0))).text == 'OK'
            assert Wallet(store).balance(uid) == 1500
            with store.transaction() as s:
                row = s.get(PaymentInvoice, invoice_id)
                assert row.status == 'paid' and row.refund_next_at is not None
                assert len(s.scalars(select(TbankCallbackNotice)).all()) == 3


def test_callback_after_ambiguous_init_requires_check_order_before_get_state(env, monkeypatch):
    store, hub, bank, uid, _, request = env
    invoice_id = hub.submit(uid, request)['id']
    calls = []
    def handler(req):
        calls.append(req.url.path)
        if req.url.path == '/v2/Init':
            return httpx.Response(503)
        if req.url.path == '/v2/CheckOrder':
            return httpx.Response(200, json={'Success':True, 'ErrorCode':'0', 'TerminalKey':TERMINAL,
                'OrderId':invoice_id.replace('-', ''), 'Payments':[{'PaymentId':'123456789','Amount':15050,'Status':'CONFIRMED'}]})
        return httpx.Response(200, json=raw(invoice_id))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = TbankAdapter(client, terminal_key=TERMINAL, password=PASSWORD, merchant_ref='mock-bank', context=CONTEXT, checkout_hosts=HOSTS, enabled=True)
        assert bank.create_once(adapter) == 'unknown_create'
        with TestClient(app(store, monkeypatch)) as web:
            assert web.post(PATH, json=signed(raw(invoice_id))).text == 'OK'
            with store.transaction() as s:
                assert s.get(PaymentInvoice, invoice_id).external_id is None
            assert Wallet(store).balance(uid) == 0
            assert bank.reconcile_once(adapter) == 'recovered'
            assert Wallet(store).balance(uid) == 0
            from test_payments import due
            due(store, invoice_id)
            assert bank.reconcile_once(adapter) == 'paid'
    assert calls == ['/v2/Init', '/v2/CheckOrder', '/v2/GetState']
    assert Wallet(store).balance(uid) == 1500


def test_official_signature_vector_and_nested_card_data_are_not_stored(env, monkeypatch):
    import hashlib
    from sqlalchemy import select
    from apix_max.db import TbankCallbackNotice
    store, hub, bank, uid, _, request = env
    invoice_id = hub.submit(uid, request)['id']
    with store.transaction() as s:
        row = s.get(PaymentInvoice, invoice_id)
        row.status = 'unknown_create'
    payload = raw(invoice_id)
    payload.update({'Pan':'200000******0000','CardId':'000000','Data':{'card':'synthetic-only'}})
    expected = hashlib.sha256(''.join(str(v).lower() if isinstance(v,bool) else str(v) for _,v in sorted({**{k:v for k,v in payload.items() if not isinstance(v,dict)},'Password':PASSWORD}.items())).encode()).hexdigest()
    assert make_token(payload, PASSWORD) == expected
    with TestClient(app(store, monkeypatch)) as web:
        assert web.post(PATH, json={**payload, 'Token':expected}).text == 'OK'
    with store.transaction() as s:
        notice = s.scalar(select(TbankCallbackNotice))
        assert set(notice.__table__.columns.keys()) == {'invoice_id','status','evidence_digest','received_at'}
        assert len(notice.evidence_digest)==64 and Wallet(store).balance(uid)==0
