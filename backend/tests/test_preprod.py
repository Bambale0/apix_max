from uuid import uuid4
import pytest
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import Store,User,CatalogAdmin,CatalogModel,GenerationJob,ManualCreditAdminRole,MediaObject
from apix_max.generation import GenerationService,ProviderOutcome
from apix_max.generation_runtime import GenerationRuntime,route_registry
from apix_max.model_registry import ModelRegistry
from apix_max.model_policy import NeironychOnly
from apix_max.preprod_runtime import Preprod
from apix_max.preprod_catalog import activate_priced,upgrade_happywan
from apix_max.max_media import MaxMediaTransport,import_once
from apix_max.media import Output
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'preprod.db');store=Store(url);store.initialize_local_schema();store.model_policy=NeironychOnly()
    Catalog(store).seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CatalogAdmin(user_id=uid));s.add(ManualCreditAdminRole(user_id=uid))
    ModelRegistry(store).stage_local(1)
    upgrade_happywan(store,uid)
    with store.transaction() as s:
        keys=['nano-banana-3','happywan']
        registry=route_registry()
        routes={key:registry[key,s.get(CatalogModel,key).contract['provider']['version']] for key in keys}
    runtime=GenerationRuntime(routes,frozenset({'storage.example.invalid'}),True,True,True)
    ctx=Preprod(1,uid,runtime)
    assert activate_priced(store,ctx)==2
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               bot_media_enabled=True,bot_delivery_enabled=True,manual_credit_test_enabled=True,
                               preprod_context=ctx,preview_reference_hosts=('i.oneme.ru',))) as c:
        yield store,uid,c,ctx

def test_owner_only_native_photo_real_quote_and_mock_worker(env):
    store,uid,c,ctx=env; bot=store,uid,c
    assert c.get('/api/v1/me',headers=auth(2)).status_code==403
    assert send(bot,message('/photo',uid=2)) is None
    with store.transaction() as s:assert s.scalar(select(func.count(User.id)))==1
    assert c.get('/api/v1/me',headers=auth(1)).json()['preprod_owner']
    # Existing audited manual adjustment supports self only in the isolated owner contour.
    body={'target_max_id':'1','delta_minor':1000,'reason':'promotional','request_key':str(uuid4())}
    q=c.post('/api/v1/max-admin/manual-credits/preview',headers=auth(1),json=body)
    assert q.status_code==200,q.text
    result=c.post('/api/v1/max-admin/manual-credits/'+q.json()['id']+'/confirm',headers=auth(1),json={'confirmed':True})
    assert result.status_code==200,result.text
    assert Wallet(store).balance(uid)==1000
    page=send(bot,message('/photo'))
    labels=[b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row]
    label=next(x for x in labels if 'Nano Banana 3' in x)
    page=send(bot,callback(choose(page,label)))
    page=send(bot,message('Нарисуй круг',attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/photo'}}]))
    assert 'Файлы приняты' in page['text']
    def fetch(req):
        assert req.url.host=='i.oneme.ru' and 'authorization' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
    page=send(bot,message('/resume'))
    quote=send(bot,callback(choose(page,'Проверить цену')))
    assert 'Стоимость:' in quote['text'],quote['text']
    assert Wallet(store).balance(uid)==1000
    press=callback(choose(quote,'Запустить'))
    job=send(bot,press)
    assert 'принята' in job['text']
    assert send(bot,press) is None
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));assert row.cost_minor==100 and row.user_id==uid and row.payload['mode']=='image'
        assert len(row.payload['reference_ids'])==1 and s.get(MediaObject,row.payload['reference_ids'][0]).data==PNG
    assert Wallet(store).balance(uid)==900
    class Provider:
        def submit(self,**kwargs):return ProviderOutcome('done',media=(Output(PNG,'result.png','image/png'),))
    assert not GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid+1).run_once(Provider())
    assert GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid).run_once(Provider())
    with store.transaction() as s:assert s.scalar(select(GenerationJob)).status=='done'


def test_native_video_quote_remains_confirm_only(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    page=send(bot,message('/video'))
    page=send(bot,callback(choose(page,'HappyWan · Видео')))
    page=send(bot,message('Панорама города'))
    page=send(bot,callback(choose(page,'Проверить цену')))
    assert 'Стоимость:' in page['text'],page['text']
    with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0
    confirm=send(bot,callback(choose(page,'Запустить')))
    assert 'принята' in confirm['text']
    with store.transaction() as s: row=s.scalar(select(GenerationJob));assert row.model_key=='happywan' and row.payload['provider_route_version']==ctx.runtime.routes['happywan'].version


def test_native_admin_owner_self_credit_idempotent(env):
    store,uid,c,ctx=env;bot=store,uid,c
    home=send(bot,message('/menu'))
    admin=send(bot,callback(choose(home,'👑 Админ-панель')))
    assert 'Панель администратора' in admin['text']
    assert all(b['type']=='callback' for row in admin['attachments'][0]['payload']['buttons'] for b in row)
    credit=send(bot,callback(choose(admin,'💰 Начислить тестовые кредиты')))
    preview=send(bot,callback(choose(credit,'+100 кр.')))
    assert '100.00' in preview['text']
    assert Wallet(store).balance(uid)==0
    confirm=choose(preview,'✅ Подтвердить')
    assert send(bot,callback(confirm,uid=2)) is None
    press=callback(confirm)
    assert 'учтено' in send(bot,press)['text']
    assert send(bot,press) is None
    assert 'учтено' in send(bot,callback(confirm))['text']
    assert Wallet(store).balance(uid)==10000
    assert 'Панель администратора' in send(bot,message('/admin'))['text']


def test_preprod_bank_requires_explicit_opt_in_and_verified_owner(env, monkeypatch):
    from apix_max import test_runtime, preprod_runtime
    from apix_max.db import CreditPlan, PaymentBinding
    from apix_max.tbank_contract import terminal_hash
    store, uid, _, ctx = env
    with store.transaction() as s:
        plan = s.scalar(select(CreditPlan).order_by(CreditPlan.position))
        plan.enabled = True
        s.add(PaymentBinding(plan_key=plan.key, provider="tbank", merchant_ref="synthetic-bank",
                             offer_id=str(uuid4()), product_name="Synthetic service",
                             offer_name="Synthetic offer", enabled=True))
    monkeypatch.setattr(preprod_runtime, "configuration", lambda local_store, environ: ctx)
    for k, v in {
        "APIX_MAX_DATABASE_URL": str(store.engine.url), "MAX_BOT_TOKEN": TOKEN,
        "MAX_BOT_USERNAME": "test_max_bot", "MAX_WEBHOOK_SECRET": SECRET,
        "MAX_DEDICATED_TEST_RUNTIME": "1", "MAX_DEDICATED_PREPROD": "1",
        "MAX_PAYMENT_TBANK_MERCHANT_REF": "synthetic-bank",
        "MAX_PAYMENT_TBANK_CHECKOUT_HOSTS": "checkout.example.test",
        "MAX_PAYMENT_TBANK_TERMINAL_HASH": terminal_hash("synthetic"),
        "MAX_PAYMENT_TBANK_TAXATION": "usn_income", "MAX_PAYMENT_TBANK_TAX": "none",
        "MAX_PAYMENT_TBANK_PAYMENT_OBJECT": "service", "MAX_PAYMENT_TBANK_PAYMENT_METHOD": "full_payment",
        "MAX_PAYMENT_TBANK_FFD": "1.05", "MAX_PAYMENT_TBANK_REVIEWED": "1",
        "MAX_PAYMENT_TBANK_FISCAL_REVIEWED": "1", "MAX_PAYMENT_TBANK_WORKER_ENABLED": "1",
        "MAX_PAYMENT_TBANK_CREATE_ENABLED": "1", "MAX_PAYMENT_TBANK_ADMISSION_ENABLED": "1",
    }.items():
        monkeypatch.setenv(k,v)
    monkeypatch.delenv("MAX_DEDICATED_PREPROD_TBANK", raising=False)
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == []
    monkeypatch.setenv("MAX_DEDICATED_PREPROD_TBANK","1")
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == ["tbank"]
        assert client.get("/api/v1/payment-methods",headers=auth(2)).status_code == 403
        assert client.get("/api/v1/capabilities",headers=auth(1)).json()["payments"] is True
    monkeypatch.setenv("MAX_PAYMENT_TBANK_ADMISSION_ENABLED","0")
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == []


def test_native_happywan_full_prompt_with_reference_caption_replay(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    def press(page,label):return send(bot,callback(choose(page,label)))
    page=press(send(bot,message('/video')),'HappyWan · Видео')
    page=press(page,'Длинный промпт')
    parts=['@Image 1 '+'a'*3991,'b'*3999+' ', '\n'+'c'*3999,'d'*4000,'е'*4000]
    event=message(parts[0],attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/photo'}}])
    page=send(bot,event)
    assert 'Файлы приняты' in page['text'] and send(bot,event) is None
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG))) as client:
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
    for chunk in parts[1:]:page=send(bot,message(chunk))
    quote=press(page,'Проверить цену')
    assert 'Стоимость:' in quote['text'],quote['text']
    confirm=callback(choose(quote,'Запустить'))
    assert 'принята' in send(bot,confirm)['text'] and send(bot,confirm) is None
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob))
        assert row.payload['prompt']==''.join(parts) and len(row.payload['prompt'])==20000
        assert s.get(MediaObject,row.payload['reference_ids'][0]).data==PNG
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1


def test_native_av_size_config_and_video_token_fallback_are_bounded(env,monkeypatch):
    from apix_max.db import BotMediaImport
    store,uid,c,ctx=env;bot=store,uid,c
    page=send(bot,message('/video'));page=send(bot,callback(choose(page,'HappyWan · Видео')))
    src={'type':'file','payload':{'filename':'reference.mp4','size':21*1024*1024,'url':'https://i.oneme.ru/file'}}
    denied=send(bot,message('',attachments=[src]))
    assert 'вне лимита' in denied['text']
    monkeypatch.setenv('MAX_TEST_NATIVE_AV_REFERENCE_MAX_BYTES',str(32*1024*1024))
    accepted=send(bot,message('',attachments=[src]))
    assert 'Файлы приняты' in accepted['text']
    raw={'type':'video','payload':{'url':'https://unreviewed.invalid/video','token':'valid-token'}}
    accepted=send(bot,message('',attachments=[raw]))
    assert 'Файлы приняты' in accepted['text']
    with store.transaction() as s:
        rows=s.scalars(select(BotMediaImport).order_by(BotMediaImport.ordinal)).all()
        assert len(rows)==2 and rows[1].source['url'] is None and rows[1].source['video_token']=='valid-token'
    too_large={'type':'file','payload':{'filename':'oversized.mp4','size':33*1024*1024,'url':'https://i.oneme.ru/file'}}
    assert 'вне лимита' in send(bot,message('',attachments=[too_large]))['text']
