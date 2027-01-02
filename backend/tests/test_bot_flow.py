import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,BotReply,BotFlowState,GenerationJob
from apix_max.generation import GenerationService,ProviderOutcome
from apix_max.wallet import Wallet
from apix_max.worker import drain_once
from test_foundation import TOKEN,SECRET,auth
H={'X-Max-Bot-Api-Secret':SECRET}
def stamp():return int(time.time()*1000)
def message(text,uid=1,mid=None,chat_type='dialog',attachments=None):
    return {'update_type':'message_created','timestamp':stamp(),'message':{'sender':{'user_id':uid,'is_bot':False},
        'recipient':{'chat_id':uid+50,'chat_type':chat_type},'body':{'mid':mid or uuid4().hex,'text':text,'attachments':attachments or []}}}
def callback(payload,uid=1,cid=None,chat_type='dialog'):
    return {'update_type':'message_callback','timestamp':stamp(),'callback':{'timestamp':stamp(),'callback_id':cid or uuid4().hex,
        'payload':payload,'user':{'user_id':uid,'is_bot':False}},'message':{'sender':{'user_id':333,'is_bot':True},
        'recipient':{'chat_id':uid+50,'chat_type':chat_type,'user_id':uid},'body':{'mid':'bot-message'}}}

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'bot.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CatalogModel(key='qa-image',kind='image',enabled=True,revision=1,contract={
            'display_name':'QA Image','credits_minor':100,'credits':1,'generation':{'verified':True,'modes':['text'],
            'counts':[1],'max_prompt':10000,'max_refs':0,'reference_kinds':[],'pricing':'fixed','aspect_ratio':['1:1','9:16']}}))
    Wallet(store).credit(uid,'seed',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,bot_flows_enabled=True)) as c:
        yield store,uid,c

def send(env,event):
    store,_,c=env
    response=c.post('/api/max/webhook',headers=H,json=event);assert response.status_code==200
    if not response.json()['queued']:return None
    from apix_max.bot import parse_command
    with store.transaction() as s:return s.scalar(select(BotReply).where(BotReply.event_key==parse_command(event,native=True).event_key)).payload
def choose(body,label):
    return next(b['payload'] for row in body['attachments'][0]['payload']['buttons'] for b in row if b['text']==label)

def draft_to_quote(env):
    start=send(env,message('/start'))
    create=send(env,callback(choose(start,'✨ Создать')))
    selected=send(env,callback(choose(create,'🖼 Изображение')))
    assert 'QA Image' in [b['text'] for row in selected['attachments'][0]['payload']['buttons'] for b in row]
    options=send(env,callback(choose(selected,'QA Image')))
    prompt=send(env,callback(choose(options,'9:16')))
    assert 'Промпт: 0/10000' in prompt['text']
    event=message('a'*3000)
    first=send(env,event);assert '3000/10000' in first['text']
    assert send(env,event) is None
    second=send(env,message('b'*3000));assert '6001/10000' in second['text']
    quoted=send(env,callback(choose(second,'Проверить цену')))
    assert '1.00 кр.' in quoted['text']
    return quoted

def test_full_text_flow_replay_concurrency_and_private_status(env):
    store,uid,c=env;quoted=draft_to_quote(env)
    assert Wallet(store).balance(uid)==1000
    confirm=callback(choose(quoted,'Запустить'))
    # A separate actor may not act on this nonce.
    other=send(env,callback(choose(quoted,'Запустить'),uid=2))
    assert 'устарела' in other['text'] and Wallet(store).balance(uid)==1000
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(lambda _:c.post('/api/max/webhook',headers=H,json=confirm).json()['queued'],range(6)))
    assert results.count(True)==1
    assert Wallet(store).balance(uid)==900
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob));assert job.payload['prompt']=='a'*3000+'\n'+'b'*3000 and job.payload['aspect_ratio']=='9:16'
        assert s.scalar(select(func.count(GenerationJob.id)))==1
        jid=job.id
    assert 'не найдена' in send(env,message('/status '+str(jid),uid=2))['text']
    assert 'в очереди' in send(env,message('/status '+str(jid)))['text']
    # A newly minted callback ID for an old confirmation is also stale.
    assert 'устарела' in send(env,callback(choose(quoted,'Запустить')))['text']
    assert Wallet(store).balance(uid)==900

def test_price_change_and_cancel_never_admit(env):
    store,uid,c=env;quoted=draft_to_quote(env)
    with store.transaction() as s:
        model=s.get(CatalogModel,'qa-image');model.contract={**model.contract,'credits_minor':175,'credits':1.75};model.revision+=1
    renewed=send(env,callback(choose(quoted,'Запустить')))
    assert '1.75 кр.' in renewed['text']
    assert Wallet(store).balance(uid)==1000
    assert send(env,message('/cancel'))
    assert 'устарела' in send(env,callback(choose(renewed,'Запустить')))['text']
    with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)))==0

def test_group_and_attachment_no_dispatch(env):
    store,uid,c=env
    assert send(env,message('/photo',chat_type='chat')) is None
    assert send(env,callback('apix:menu:image',chat_type='chat')) is None
    assert 'не использован' in send(env,message('caption',attachments=[{'type':'image','payload':{'url':'https://external.invalid/photo'}}]))['text']
    with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)))==0

def test_callback_answer_transport_no_retry_and_rate_limit(env):
    store,uid,c=env
    send(env,callback('apix:menu:home',cid='cb-test-1'));send(env,callback('apix:menu:balance',cid='cb-test-2'))
    calls=[]
    def handler(r):
        calls.append(r)
        assert r.url.host=='platform-api2.max.ru' and r.url.path=='/answers'
        assert r.url.params['callback_id']=='cb-test-1' and 'user_id' not in r.url.params
        assert r.headers['Authorization']=='synthetic'
        return httpx.Response(200,json={'success':True})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert drain_once(store,client,token='synthetic',enabled=True)=='sent'
        assert drain_once(store,client,token='synthetic',enabled=True)=='rate_limited'
    assert len(calls)==1

def test_native_topup_bot_and_miniapp_share_one_invoice(tmp_path):
    from apix_max.db import CreditPlan,PaymentBinding,PaymentInvoice
    from apix_max.payments import PaymentService
    from test_payments import Adapter,proof,due
    url='sqlite:///'+str(tmp_path/'pay-bot.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CreditPlan(key='pay-test',label='15',credits_minor=1500,price_rub_minor=15050,enabled=True,position=1));s.flush()
        s.add(PaymentBinding(plan_key='pay-test',provider='lava',merchant_ref='synthetic',offer_id=str(uuid4()),
            product_name='Synthetic product',offer_name='Synthetic offer',enabled=True))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,payments_enabled=True,payment_merchant_ref='synthetic')) as c:
        env=(store,uid,c);plans=send(env,message('/topup'))
        assert 'Выберите пакет' in plans['text']
        plan=next(b for row in plans['attachments'][0]['payload']['buttons'] for b in row if b['text']=='15.00 кр. · 150.50 ₽')
        assert plan['type']=='callback' and 'open_app' not in str(plans)
        chosen=send(env,callback(plan['payload']))
        assert 'email' in chosen['text']
        assert 'корректный' in send(env,message('wrong email'))['text']
        confirmed=send(env,message('Buyer@example.test'))
        assert 'buyer@example.test' not in confirmed['text'].lower()
        assert 'Подтвердите сумму' in confirmed['text']
        with store.transaction() as s:assert s.scalar(select(func.count(PaymentInvoice.id)))==0
        confirm=callback(choose(confirmed,'Перейти к оплате'))
        waiting=send(env,confirm)
        assert 'Счёт в очереди' in waiting['text'] and 'open_app' not in str(waiting)
        assert send(env,confirm) is None
        assert 'устарела' in send(env,callback(choose(confirmed,'Перейти к оплате')))['text']
        with store.transaction() as s:request_key=s.scalar(select(PaymentInvoice)).request_key
        q=c.post('/api/v1/payments/quote',headers=auth(1),json={'plan_key':'pay-test','provider':'lava'}).json()
        payload={'plan_key':q['plan_key'],'provider':q['provider'],'quote':q['quote'],'price_rub_minor':q['price_rub_minor'],'credits_minor':q['credits_minor'],'request_key':request_key,'email':'buyer@example.test'}
        replay=c.post('/api/v1/payments/invoices',headers=auth(1),json=payload)
        assert replay.status_code in (200,201,202)
        assert c.post('/api/v1/payments/invoices',headers=auth(1),json={**payload,'request_key':str(uuid4())}).status_code==409
        waiting=send(env,message('/balance'))
        assert 'Ссылку отправим сюда' in waiting['text'] and 'attachments' not in waiting
        invoice=c.get('/api/v1/payments/active',headers=auth(1)).json()
        assert invoice['status']=='pending_create' and invoice['credits_minor']==1500 and replay.json()['id']==invoice['id']
        assert c.get('/api/v1/payments/invoices/'+invoice['id'],headers=auth(2)).status_code==404
        with store.transaction() as s:
            state=s.get(BotFlowState,uid).data
            assert 'email' not in state and s.scalar(select(func.count(PaymentInvoice.id)))==1
        # /start abandons payment conversation, never the canonical invoice.
        reset=send(env,message('/start'))
        assert '✨ Создать' in str(reset)
        assert c.get('/api/v1/payments/active',headers=auth(1)).json()['id']==invoice['id']
        with store.transaction() as s:assert s.get(BotFlowState,uid).data=={}
        svc=PaymentService(store,enabled=True,merchant_ref='synthetic');adapter=Adapter()
        assert svc.create_once(adapter)=='awaiting_payment'
        status=send(env,message('/balance'))
        link=next(b for row in status['attachments'][0]['payload']['buttons'] for b in row if b['type']=='link')
        assert link=={'type':'link','text':'Оплатить','url':'https://checkout.example.test/pay'}
        assert 'https://checkout.example.test/pay' not in status['text']
        assert 'Отменить неотправленный счёт' not in [b['text'] for row in status['attachments'][0]['payload']['buttons'] for b in row]
        adapter.result=proof(store,invoice['id'],adapter.external);due(store,invoice['id'])
        assert svc.reconcile_once(adapter)=='paid'
        assert status['attachments'][0]['payload']['buttons']==[[link]]
        checked=send(env,message('/balance'))
        assert 'Выберите пакет' in checked['text'] and 'https://checkout' not in checked['text']
        assert Wallet(store).balance(uid)==1500
        assert c.get('/api/v1/payments/active',headers=auth(1)).json() is None
    store.engine.dispose()


def test_dual_mode_photo_options_never_offer_text_ratio_or_4k_in_edit(env):
    from apix_max.bot_flow import BotFlow
    from apix_max.catalog import Catalog
    from apix_max.kie_candidates import stage_local
    from apix_max.kie_market import WAN27_PHOTO_PRO_KEY as key
    store,uid,_=env;catalog=Catalog(store);catalog.seed();catalog.grant_local_admin(1)
    stage_local(store,1,key=key)
    flow=BotFlow(store,GenerationService(store,enabled=True),'test_max_bot',media_enabled=True)
    with store.transaction() as s:
        row=s.get(CatalogModel,key);row.enabled=True
        d,_=flow._choose_model(s,{'step':'model','kind':'image','models':[{'key':key,'label':'WAN Pro'}]},0,1000)
        assert d['step']=='mode'
        edit=flow._next(flow._rotate(d,input_mode='image'))
        assert flow._options(edit,'aspect_ratio')==[] and flow._options(edit,'quality')==['1K','2K']
        assert 'aspect_ratio' not in edit['params']
        text=flow._next(flow._rotate({**d,'params':{}},input_mode='text'))
        assert flow._options(text,'quality')==['1K','2K','4K'] and len(flow._options(text,'aspect_ratio'))==8

def test_read_only_models_does_not_replace_generation_draft(env):
    store,uid,c=env;quoted=draft_to_quote(env)
    with store.transaction() as s:
        before=s.scalar(select(BotFlowState)).data
    view=send(env,message('/models'))
    assert 'Каталог APIX MAX' in view['text']
    with store.transaction() as s:
        after=s.scalar(select(BotFlowState)).data
        assert {k:v for k,v in before.items() if k!="last_event"}=={k:v for k,v in after.items() if k!="last_event"}
        assert after["last_event"]>=before["last_event"]
        assert s.scalar(select(func.count(GenerationJob.id)))==0
    assert Wallet(store).balance(uid)==1000

def rows(body):
    return body['attachments'][0]['payload']['buttons']


def test_telegram_home_parity_and_admin_authority(env):
    from apix_max.db import CatalogAdmin
    store,uid,c=env
    expected=[['😊 Приложение'],['✨ Создать','🤖 AI-ассистент'],
              ['📂 Мои работы','🔥 Лента идей'],['👑 Тренды','📌 Pinterest'],['💳 Пополнить','☰ Ещё']]
    payload=send(env,message('/start'))
    assert [[b['text'] for b in row] for row in rows(payload)]==expected
    assert payload['format']=='html' and '10 кредитов' in payload['text']
    assert rows(payload)[0][0]=={'type':'open_app','text':'😊 Приложение','web_app':'test_max_bot'}
    assert rows(payload)[2][1]['payload']=='section_feed'
    assert rows(payload)[3][0]['payload']=='section_trends'
    assert 'Доступ ограничен' in send(env,callback('apix:menu:test'))['text']
    more=send(env,callback(choose(payload,'☰ Ещё')))
    assert rows(more)[0][0]['payload']=='section_library'
    assert rows(more)[1][0]['payload']=='apix:menu:settings'
    assert 'Каталог моделей' in [b['text'] for row in rows(send(env,callback(choose(more,'❓ Как пользоваться')))) for b in row]
    pinterest=send(env,callback(choose(payload,'📌 Pinterest')))
    assert 'пока не подключён' in pinterest['text']
    assert send(env,callback(choose(pinterest,'🏠 На главную')))
    with store.transaction() as s:s.add(CatalogAdmin(user_id=uid))
    admin=send(env,message('/menu'))
    assert [[b['text'] for b in row] for row in rows(admin)]==[expected[0],['✨ Новая студия APIX'],*expected[1:],['🧪 Тест','👑 Админ-панель']]
    assert rows(admin)[1][0]['payload']=='section_studio'
    assert rows(admin)[-1][1]['payload']=='apix:menu:admin'
    assert 'Каталог моделей' in [b['text'] for row in rows(send(env,callback(choose(admin,'🧪 Тест')))) for b in row]
    with store.transaction() as s:
        assert s.scalar(select(func.count(GenerationJob.id)))==0
        assert s.get(BotFlowState,uid).data=={}
    assert Wallet(store).balance(uid)==1000


def test_home_navigation_never_discards_existing_draft(env):
    store,uid,_=env
    quoted=draft_to_quote(env)
    main=send(env,message('/menu'))
    assert ['🔥 Продолжить','🆕 Новая работа'] in [[b['text'] for b in row] for row in rows(main)]
    more=send(env,callback(choose(main,'☰ Ещё')))
    assert send(env,callback(choose(more,'🏠 На главную')))
    again=send(env,callback(choose(main,'🔥 Продолжить')))
    assert 'Промпт: 6001' in again['text']
    assert choose(again,'Запустить')==choose(quoted,'Запустить')
    assert Wallet(store).balance(uid)==1000
    assert 'отмените текущий черновик' in send(env,callback(choose(main,'🆕 Новая работа')))['text']
