import hashlib
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import Store,PaymentBinding,PaymentInvoice,User
from apix_max.payments import PaymentService,PaymentHub,PaymentQuote,PaymentSubmit,PaymentConflict,PaymentDisabled,now
from apix_max.payment_runtime import TbankRuntime,TBANK_CHECKOUT_HOSTS
from apix_max.tbank import TbankAdapter,make_token
from apix_max.tbank_contract import terminal_hash,order_id
from apix_max.wallet import Wallet
from test_payments import setup,due
from test_foundation import TOKEN,SECRET,auth

TERMINAL="syntheticterminal";PASSWORD="syntheticpassword"
CONTEXT={"terminal_hash":terminal_hash(TERMINAL),"taxation":"usn_income","tax":"none","payment_object":"service","payment_method":"full_payment","ffd":"1.05"}
HOSTS=frozenset({"checkout.example.test"})


def setup_tbank(store,key="tb-test"):
    lava,uid,p=setup(store,key)
    with store.transaction() as s:
        s.add(PaymentBinding(plan_key=p.plan_key,provider="tbank",merchant_ref="mock-bank",offer_id=str(uuid4()),
            product_name="Synthetic service",offer_name="Synthetic T-Bank offer",enabled=True))
    bank=PaymentService(store,provider="tbank",enabled=True,merchant_ref="mock-bank",provider_context=CONTEXT,checkout_hosts=HOSTS)
    hub=PaymentHub(store,[lava,bank])
    q=hub.quote(PaymentQuote(plan_key=p.plan_key,provider="tbank"))
    req=PaymentSubmit(plan_key=q["plan_key"],provider="tbank",email="buyer@example.test",request_key="bank-one",
        quote=q["quote"],price_rub_minor=q["price_rub_minor"],credits_minor=q["credits_minor"])
    return hub,bank,uid,p,req


@pytest.fixture
def env(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'tbank.db'));store.initialize_local_schema()
    yield (store,*setup_tbank(store))
    store.engine.dispose()


def raw(id,payment="123456789",status="CONFIRMED",amount=15050,terminal=TERMINAL):
    return {"Success":True,"ErrorCode":"0","TerminalKey":terminal,"OrderId":id.replace("-",""),"PaymentId":payment,"Amount":amount,"Status":status}


def test_signature_and_exact_one_stage_settlement(env):
    store,hub,bank,uid,lava_input,req=env
    assert {q["provider"] for q in hub.plans()}=={"lava","tbank"}
    invoice=hub.submit(uid,req)
    with pytest.raises(PaymentConflict):hub.submit(uid,lava_input)
    assert hub.submit(uid,req)==invoice and hub.get(uid,invoice["id"])==invoice
    calls=[]
    def handler(request):
        calls.append(request.url.path);assert request.url.host=="securepay.tinkoff.ru"
        import json
        body=json.loads(request.content)
        assert body["Token"]==make_token(body,PASSWORD)
        assert body["TerminalKey"]==TERMINAL
        if request.url.path=="/v2/Init":
            from apix_max.tbank_contract import redirect_deadline
            with store.transaction() as s:expected=redirect_deadline(s.get(PaymentInvoice,invoice["id"]).expires_at).isoformat(timespec="seconds")
            assert body["RedirectDueDate"]==expected and expected.endswith("+00:00")
            assert body["Amount"]==15050 and body["PayType"]=="O" and body["OrderId"]==invoice["id"].replace("-","")
            assert body["Receipt"]["Email"]=="buyer@example.test"
            assert body["Receipt"]["Items"]==[{"Name":"Synthetic service","Price":15050,"Quantity":1,"Amount":15050,"Tax":"none","PaymentMethod":"full_payment","PaymentObject":"service"}]
            assert body["Receipt"]["Payments"]=={"Electronic":15050}
            return httpx.Response(200,json={**raw(invoice["id"],status="NEW"),"PaymentURL":"https://checkout.example.test/pay"})
        assert request.url.path=="/v2/GetState" and body["PaymentId"]=="123456789"
        return httpx.Response(200,json=raw(invoice["id"]))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="awaiting_payment"
        assert hub.active(uid)["checkout_url"]=="https://checkout.example.test/pay"
        assert Wallet(store).balance(uid)==0
        due(store,invoice["id"]);assert bank.reconcile_once(adapter)=="paid"
        assert bank.reconcile_once(adapter)=="idle"
    assert calls==["/v2/Init","/v2/GetState"] and Wallet(store).balance(uid)==1500
    assert hub.active(uid) is None and hub.history(uid)[0]["checkout_url"] is None
    with store.transaction() as s:assert s.get(PaymentInvoice,invoice["id"]).provider_context==CONTEXT
    assert make_token({"TerminalKey":"demo","Amount":100,"OrderId":"abc","Receipt":{"nested":"ignored"}},"secret")==hashlib.sha256(b"100abcsecretdemo").hexdigest()


def test_unknown_init_recovery_requires_unique_exact_order(env):
    store,hub,bank,uid,_,req=env;id=hub.submit(uid,req)["id"];calls=[];many=True
    def handler(request):
        calls.append(request.url.path)
        if request.url.path=="/v2/Init":return httpx.Response(503)
        if request.url.path=="/v2/CheckOrder":
            items=[{"PaymentId":"123456789","Amount":15050,"Status":"NEW"}]
            if many:items.append({"PaymentId":"123456790","Amount":15050,"Status":"NEW"})
            return httpx.Response(200,json={"Success":True,"ErrorCode":"0","TerminalKey":TERMINAL,"OrderId":id.replace("-",""),"Payments":items})
        return httpx.Response(200,json=raw(id))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="unknown_create" and bank.create_once(adapter)=="idle"
        due(store,id);assert bank.reconcile_once(adapter)=="unknown_create"
        many=False;due(store,id);assert bank.reconcile_once(adapter)=="recovered"
        assert Wallet(store).balance(uid)==0
        due(store,id);assert bank.reconcile_once(adapter)=="paid"
    assert calls==["/v2/Init","/v2/CheckOrder","/v2/CheckOrder","/v2/GetState"] and Wallet(store).balance(uid)==1500


def test_wrong_amount_order_terminal_authorized_never_credit(env):
    store,hub,bank,uid,_,req=env;id=hub.submit(uid,req)["id"];response=raw(id,status="AUTHORIZED")
    def handler(request):
        if request.url.path=="/v2/Init":return httpx.Response(200,json={**raw(id,status="NEW"),"PaymentURL":"https://checkout.example.test.evil.test/pay"})
        return httpx.Response(200,json=response)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="unknown_payment"
        for proof in (raw(id,status="AUTHORIZED"),raw(id,amount=15049),raw(str(uuid4())),raw(id,terminal="other"),raw(id,status="PARTIAL_REFUNDED"),raw(id,status="REFUNDED")):
            response=proof;due(store,id);assert bank.reconcile_once(adapter)=="unknown_payment"
            assert Wallet(store).balance(uid)==0 and hub.active(uid)["id"]==id
        response=raw(id,status="DEADLINE_EXPIRED");due(store,id);assert bank.reconcile_once(adapter)=="failed"
    assert hub.active(uid) is None and Wallet(store).balance(uid)==0


def test_gate_context_and_api_methods(env):
    store,hub,bank,uid,_,req=env
    disabled=PaymentService(store,provider="tbank",enabled=True,merchant_ref="mock-bank")
    assert not disabled.plans()
    profile={**CONTEXT,"payment_method":"advance"}
    assert not PaymentService(store,provider="tbank",enabled=True,merchant_ref="mock-bank",provider_context=profile).plans()
    with pytest.raises(ValueError):hub.submit(uid,req.model_copy(update={"email":"a"*65+"@example.test"}))
    assert hub.active(uid) is None
    with store.transaction() as s:mid=s.get(User,uid).max_user_id
    runtime=TbankRuntime("mock-bank",HOSTS,CONTEXT,True,True,True,True)
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,payments_enabled=True,
        payment_merchant_ref="synthetic",tbank_runtime=runtime)) as c:
        assert set(c.get("/api/v1/payment-methods",headers=auth(mid)).json())=={"lava","tbank"}
        resp=c.post("/api/v1/payments/invoices",headers=auth(mid),json=req.model_dump())
        assert resp.status_code==202 and resp.json()["provider"]=="tbank" and "provider_context" not in resp.json()

def test_separate_runtime_release_gates():
    env={"MAX_PAYMENT_TBANK_MERCHANT_REF":"mock-bank","MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":"pay.tbank.ru",
        "MAX_PAYMENT_TBANK_TERMINAL_HASH":CONTEXT["terminal_hash"],"MAX_PAYMENT_TBANK_TAXATION":"usn_income","MAX_PAYMENT_TBANK_TAX":"none",
        "MAX_PAYMENT_TBANK_PAYMENT_OBJECT":"service","MAX_PAYMENT_TBANK_PAYMENT_METHOD":"full_payment","MAX_PAYMENT_TBANK_FFD":"1.05",
        "MAX_PAYMENT_TBANK_REVIEWED":"1","MAX_PAYMENT_TBANK_FISCAL_REVIEWED":"1","MAX_PAYMENT_TBANK_ADMIN_ENABLED":"1",
        "MAX_PAYMENT_TBANK_WORKER_ENABLED":"1","MAX_PAYMENT_TBANK_CREATE_ENABLED":"1","MAX_PAYMENT_TBANK_ADMISSION_ENABLED":"1"}
    assert TbankRuntime.from_env(env).admission_enabled
    assert TbankRuntime.from_env(env).checkout_hosts==frozenset({"pay.tbank.ru"})
    legacy={**env,"MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":"securepayments.tinkoff.ru,securepay.tinkoff.ru"}
    assert TbankRuntime.from_env(legacy).checkout_hosts==frozenset({"securepayments.tinkoff.ru","securepay.tinkoff.ru"})
    assert TbankRuntime.from_env({**legacy,"MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":"securepayments.tinkoff.ru,securepay.tinkoff.ru,pay.tbank.ru,pay.tbank-online.com"}).checkout_hosts==TBANK_CHECKOUT_HOSTS
    direct={**env,"MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":"pay.tbank-online.com"}
    assert TbankRuntime.from_env(direct).admission_enabled and TbankRuntime.from_env(direct).checkout_hosts==frozenset({"pay.tbank-online.com"})
    for host in ("pay.tbank.ru.evil.test","other.tbank.ru","*.tbank.ru","checkout.example.test","pay.tbank-online.com.evil.test","other.tbank-online.com","*.tbank-online.com","pay-tbank-online.com","tbank-online.com","pay.tbank-online.com:443","https://pay.tbank-online.com"):
        assert not TbankRuntime.from_env({**env,"MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":host}).worker_enabled
    for gate in ("MAX_PAYMENT_TBANK_REVIEWED","MAX_PAYMENT_TBANK_FISCAL_REVIEWED","MAX_PAYMENT_TBANK_WORKER_ENABLED","MAX_PAYMENT_TBANK_CREATE_ENABLED","MAX_PAYMENT_TBANK_ADMISSION_ENABLED"):
        assert not TbankRuntime.from_env({**env,gate:"0"}).admission_enabled
    assert not TbankRuntime.from_env({**env,"MAX_PAYMENT_TBANK_PAYMENT_METHOD":"advance"}).admission_enabled
    assert not TbankRuntime.from_env({**env,"MAX_PAYMENT_TBANK_CHECKOUT_HOSTS":"127.0.0.1"}).worker_enabled
    with httpx.Client(transport=httpx.MockTransport(lambda req:pytest.fail("wrong terminal must not call bank"))) as client:
        adapter=TbankAdapter(client,terminal_key="other",password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert not adapter.enabled and adapter.read("123456789") is None


def test_exact_signed_check_order_335_releases_only_after_grace(env):
    from datetime import datetime,timedelta,timezone
    import json
    from apix_max.db import TbankCallbackNotice
    store,hub,bank,uid,_,req=env;id=hub.submit(uid,req)["id"];calls=[]
    expected={"Success":False,"ErrorCode":"335","Message":f"OrderId {id.replace('-','')} не найден для TerminalKey {TERMINAL}"}
    response=expected
    def handler(request):
        calls.append(request.url.path);body=json.loads(request.content)
        assert body["Token"]==make_token(body,PASSWORD) and body["TerminalKey"]==TERMINAL
        assert body["OrderId"]==id.replace("-","")
        if request.url.path=="/v2/Init":return httpx.Response(503)
        if response is None:return httpx.Response(503)
        return httpx.Response(200,json=response)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="unknown_create"
        due(store,id);assert bank.reconcile_once(adapter)=="unknown_create"
        with store.transaction() as s:s.get(PaymentInvoice,id).created_at=datetime.now(timezone.utc)-timedelta(minutes=3)
        for ambiguous in (None,{"Success":False,"ErrorCode":"335"}, {**expected,"Message":"wrong order"},
            {**expected,"TerminalKey":"different"}, {**expected,"ErrorCode":"204"}, {**expected,"PaymentId":"123456789"},
            {**expected,"Payments":[{"PaymentId":"123456789"}]}):
            response=ambiguous;due(store,id);assert bank.reconcile_once(adapter)=="unknown_create"
        # Authenticated notice prevents retirement irrespective of a later 335.
        response=expected
        with store.transaction() as s:s.add(TbankCallbackNotice(invoice_id=id,status="NEW",received_at=datetime.now(timezone.utc),evidence_digest="a"*64))
        due(store,id);assert bank.reconcile_once(adapter)=="unknown_create"
        with store.transaction() as s:s.delete(s.scalar(select(TbankCallbackNotice).where(TbankCallbackNotice.invoice_id==id)))
        due(store,id);assert bank.reconcile_once(adapter)=="order_not_found"
        assert bank.reconcile_once(adapter)=="idle" and bank.create_once(adapter)=="idle"
    assert calls.count("/v2/Init")==1 and all(x in ("/v2/Init","/v2/CheckOrder") for x in calls)
    assert hub.active(uid) is None and hub.get(uid,id)["status"]=="failed" and Wallet(store).balance(uid)==0
    assert hub.submit(uid,req)["id"]==id
    assert hub.submit(uid,req.model_copy(update={"request_key":"bank-two"}))["id"]!=id

@pytest.mark.parametrize("status,url,reason",[
    ("NEW",None,"missing"),
    ("NEW","http://checkout.example.test/private-token","invalid_url"),
    ("NEW","https://unreviewed.example.test/private-token","host_not_allowlisted"),
    ("FORM_SHOWED","https://checkout.example.test/private-token","status_not_new"),
])
def test_accepted_init_without_checkout_is_diagnosed_without_secrets(env,caplog,status,url,reason):
    store,hub,bank,uid,_,req=env;invoice=hub.submit(uid,req)
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200,json={**raw(invoice["id"],status=status),"PaymentURL":url})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="unknown_payment"
        assert bank.create_once(adapter)=="idle"
    assert calls==["/v2/Init"] and hub.active(uid)["checkout_url"] is None
    assert "MAX acquiring Init accepted without checkout: "+reason in caplog.text
    for secret in (invoice["id"],"123456789","private-token",TERMINAL,PASSWORD):
        assert secret not in caplog.text
    assert Wallet(store).balance(uid)==0


def test_retained_reviewed_init_candidate_recovers_only_exact_existing_form(env,caplog):
    store,hub,bank,uid,_,req=env
    invoice_id=hub.submit(uid,req)["id"]
    candidate="https://pay.tbank-online.com/opaque-private-checkout?secret=private-query"
    legacy=frozenset({"securepayments.tinkoff.ru","securepay.tinkoff.ru"})
    updated=legacy|{"pay.tbank-online.com"}
    before=PaymentService(store,enabled=True,provider="tbank",merchant_ref="mock-bank",provider_context=CONTEXT,checkout_hosts=legacy)
    after=PaymentService(store,enabled=True,provider="tbank",merchant_ref="mock-bank",provider_context=CONTEXT,checkout_hosts=updated)
    calls=[];response=raw(invoice_id,status="NEW")
    def handler(request):
        calls.append(request.url.path)
        if request.url.path=="/v2/Init":return httpx.Response(200,json={**raw(invoice_id,status="NEW"),"PaymentURL":candidate})
        assert request.url.path=="/v2/GetState"
        # Deliberately undocumented replacement URL in the status response:
        # only the actual authenticated original Init URL may be exposed.
        return httpx.Response(200,json={**response,"PaymentURL":"https://pay.tbank-online.com/unrelated"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        old=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=legacy,enabled=True)
        fresh=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=updated,enabled=True)
        assert before.create_once(old)=="unknown_payment" and before.get(uid,invoice_id)["checkout_url"] is None
        with store.transaction() as s:assert s.get(PaymentInvoice,invoice_id).checkout_url==candidate
        assert "checkout_host=pay.tbank-online.com" in caplog.text
        assert "opaque-private-checkout" not in caplog.text and "private-query" not in caplog.text
        due(store,invoice_id);assert before.reconcile_once(old)=="unknown_payment"
        assert before.create_once(old)=="idle"
        for state in (raw(invoice_id,status="NEW",amount=15049),raw(invoice_id,status="NEW",payment="999"),raw(invoice_id,status="AUTHORIZED")):
            response=state;due(store,invoice_id);assert after.reconcile_once(fresh)=="unknown_payment"
            assert after.get(uid,invoice_id)["checkout_url"] is None
        response=raw(invoice_id,status="FORM_SHOWED")
        due(store,invoice_id);assert after.reconcile_once(fresh)=="awaiting_payment"
        assert after.get(uid,invoice_id)["checkout_url"]==candidate
        assert before.get(uid,invoice_id)["checkout_url"] is None  # explicit env subset
        response=raw(invoice_id,status="CONFIRMED");due(store,invoice_id)
        assert after.reconcile_once(fresh)=="paid" and after.reconcile_once(fresh)=="idle"
    assert calls.count("/v2/Init")==1 and all(x in ("/v2/Init","/v2/GetState") for x in calls)
    assert Wallet(store).balance(uid)==1500 and len(Wallet(store).entries(uid))==1
    with store.transaction() as s:assert s.get(PaymentInvoice,invoice_id).checkout_url is None


def test_discarded_old_init_url_is_never_reconstructed_from_getstate(env):
    store,hub,bank,uid,_,req=env
    invoice_id=hub.submit(uid,req)["id"]
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        if request.url.path=="/v2/Init":return httpx.Response(200,json=raw(invoice_id,status="NEW"))
        return httpx.Response(200,json={**raw(invoice_id,status="NEW"),"PaymentURL":"https://pay.tbank-online.com/unverified"})
    service=PaymentService(store,enabled=True,provider="tbank",merchant_ref="mock-bank",provider_context=CONTEXT,checkout_hosts={"pay.tbank-online.com"})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts={"pay.tbank.ru"},enabled=True)
        assert service.create_once(adapter)=="unknown_payment"
        due(store,invoice_id);assert service.reconcile_once(adapter)=="unknown_payment"
        assert service.active(uid)["checkout_url"] is None
        assert service.create_once(adapter)=="idle"
    assert calls==["/v2/Init","/v2/GetState"] and Wallet(store).balance(uid)==0


def test_local_redirect_deadline_prevents_too_late_init_without_ambiguous_hold(env):
    from datetime import timedelta
    from apix_max.tbank_contract import InitDeadlineExpired
    store,hub,bank,uid,_,req=env
    invoice_id=hub.submit(uid,req)["id"]
    with store.transaction() as s:s.get(PaymentInvoice,invoice_id).expires_at=now()+timedelta(seconds=30)
    calls=[]
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail("No Init after deadline margin"))) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        with store.transaction() as s:
            row=s.get(PaymentInvoice,invoice_id)
            with pytest.raises(InitDeadlineExpired):adapter.create(row)
        assert bank.create_once(adapter)=="expired"
        assert bank.create_once(adapter)=="idle"
    assert hub.active(uid) is None and hub.get(uid,invoice_id)["status"]=="expired" and Wallet(store).balance(uid)==0


def test_tbank_exact_zero_canceled_getstate_retires_unpaid_only(env):
    store,hub,bank,uid,_,req=env
    invoice_id=hub.submit(uid,req)["id"]
    response=raw(invoice_id,status="CANCELED",amount=0);calls=[]
    def handler(request):
        calls.append(request.url.path)
        if request.url.path=="/v2/Init":return httpx.Response(200,json=raw(invoice_id,status="NEW"))
        return httpx.Response(200,json=response)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=HOSTS,enabled=True)
        assert bank.create_once(adapter)=="unknown_payment"
        for invalid in (raw(invoice_id,status="CANCELED",amount=1), raw(invoice_id,status="CANCELED",amount=False),
            raw(invoice_id,status="CANCELED",amount="0"),raw(invoice_id,status="CANCELED",amount=0,payment="999"),
            raw(invoice_id,status="CANCELED",amount=0,terminal="wrong"),raw(str(uuid4()),status="CANCELED",amount=0),
            raw(invoice_id,status="DEADLINE_EXPIRED",amount=0),raw(invoice_id,status="CONFIRMED",amount=0)):
            response=invalid;due(store,invoice_id)
            assert bank.reconcile_once(adapter)=="unknown_payment" and hub.active(uid) and Wallet(store).balance(uid)==0
        response=raw(invoice_id,status="CANCELED",amount=0);due(store,invoice_id)
        assert bank.reconcile_once(adapter)=="failed"
        assert bank.reconcile_once(adapter)=="idle" and bank.create_once(adapter)=="idle"
    assert calls.count("/v2/Init")==1 and hub.active(uid) is None and Wallet(store).balance(uid)==0
    assert len(Wallet(store).entries(uid))==0
    assert hub.get(uid,invoice_id)["status"]=="failed" and hub.get(uid,invoice_id)["checkout_url"] is None


@pytest.mark.parametrize("bad_url",[
    "https://pay.tbank-online.com.evil.test/opaque",
    "https://other.tbank-online.com/opaque",
    "https://pay-tbank-online.com/opaque",
    "https://pay.tbank-online.com@evil.test/opaque",
    "https://pay.tbank-online.com:443/opaque",
    "http://pay.tbank-online.com/opaque",
    "https://pay.tbank-online.com./opaque",
])
def test_actual_origin_lookalikes_never_exposed_or_retained(env,bad_url):
    store,hub,bank,uid,_,req=env
    invoice_id=hub.submit(uid,req)["id"]
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200,json={**raw(invoice_id,status="NEW"),"PaymentURL":bad_url})
    safe=frozenset({"pay.tbank-online.com"})
    service=PaymentService(store,enabled=True,provider="tbank",merchant_ref="mock-bank",provider_context=CONTEXT,checkout_hosts=safe)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=TbankAdapter(client,terminal_key=TERMINAL,password=PASSWORD,merchant_ref="mock-bank",context=CONTEXT,checkout_hosts=safe,enabled=True)
        assert service.create_once(adapter)=="unknown_payment"
        assert service.active(uid)["checkout_url"] is None
        assert service.create_once(adapter)=="idle"
    with store.transaction() as s:assert s.get(PaymentInvoice,invoice_id).checkout_url is None
    assert calls==["/v2/Init"] and Wallet(store).balance(uid)==0
