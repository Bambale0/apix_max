"""CI-only fresh disposable PostgreSQL service, never a production DB."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse
import pytest
from alembic import command
from alembic.config import Config
from apix_max.auth import Identity
from apix_max.db import Store, User, CatalogAdmin
from apix_max.catalog import Catalog, PriceChange
from apix_max.wallet import Wallet, InsufficientCredits

URL=os.environ.get('APIX_TEST_POSTGRES_URL','')
@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_migrations_and_concurrent_wallet(monkeypatch):
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL); w=Wallet(store)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'Test','',None,'ru')).id
    assert w.credit(uid,'initial',100)==100
    assert w.credit(uid,'initial',100)==100
    assert w.balance(uid)==100
    def attempt(i):
        try: return w.reserve(uid,'job-'+str(i),60).status
        except InsufficientCredits: return 'rejected'
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,range(8)))
    assert results.count('held')==1 and results.count('rejected')==7
    assert w.balance(uid)==40
    i=results.index('held')
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(lambda _:w.refund(uid,'job-'+str(i)).status,range(8)))==['refunded']*8
    assert w.balance(uid)==100 and len(w.entries(uid))==3
    with store.transaction() as s:
        user=s.get(User,uid)
        event='pg-'+uuid.uuid4().hex
        assert store.queue_reply(s,event,user,{'synthetic':True}) is True
        assert store.queue_reply(s,event,user,{'synthetic':True}) is False
        s.add(CatalogAdmin(user_id=uid))
    catalog=Catalog(store); catalog.seed()
    model=next(r for r in catalog.admin_list(uid) if r['key']=='muse-image-2')
    updated=catalog.change_price(uid,'muse-image-2',PriceChange(expected_revision=model['revision'], credits_minor=234))
    assert updated['revision']==model['revision']+1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_generation_atomic_claim_and_settlement(monkeypatch):
    from sqlalchemy import select, func
    from apix_max.db import CatalogModel, GenerationJob, WalletReservation
    from apix_max.generation import GenerationService, SubmitInput, ProviderOutcome
    from apix_max.media import Output
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL); w=Wallet(store); svc=GenerationService(store,enabled=True)
    key='pg-gen-'+uuid.uuid4().hex
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'Test','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={
            'display_name':'Synthetic test','credits_minor':100,'generation':{'verified':True,'modes':['text'],
              'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    assert w.credit(uid,'initial',100)==100
    payload=SubmitInput(model=key,prompt='synthetic test',request_key='same',quote_revision=1,quoted_minor=100)
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda _:svc.submit(uid,'image',payload)['id'],range(8)))
    assert len(set(ids))==1 and w.balance(uid)==0
    class Mock:
        def submit(self,**params):return ProviderOutcome('done',media=(Output(b'synthetic','original.png','image/png'),))
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:svc.run_once(Mock()),range(8)))
    assert results.count(True)==1 and svc.get(uid,ids[0])['status']=='done'
    with store.transaction() as s:
        assert s.scalar(select(func.count(GenerationJob.id)).where(GenerationJob.user_id==uid))==1
        assert s.scalar(select(WalletReservation.status).where(WalletReservation.user_id==uid))=='captured'
        viewer=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'Viewer','',None,'ru')).id
    from apix_max.feed import FeedService, FeedMissing
    feed=FeedService(store,enabled=True)
    job=ids[0]
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(r['is_public_feed'] for r in pool.map(lambda _:feed.publish(uid,job),range(8)))
    first=feed.item(viewer,job)['result_url']
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert [r['likes_count'] for r in pool.map(lambda _:feed.like(viewer,job),range(8))]==[1]*8
        assert all(not r['is_public_feed'] for r in pool.map(lambda _:feed.remove(uid,job),range(8)))
    with pytest.raises(FeedMissing):feed.item(viewer,job)
    feed.publish(uid,job)
    assert feed.item(viewer,job)['result_url']!=first and feed.item(viewer,job)['likes_count']==0
    from apix_max.repeat import RepeatService,RepeatInput,RepeatSubmit
    repeat=RepeatService(store,svc,enabled=True)
    w.credit(viewer,'repeat-seed',100)
    recipe=repeat.plan(job)
    params=RepeatInput(recipe_key=recipe['recipe_key'])
    priced=repeat.quote(viewer,job,params)
    submitted=RepeatSubmit(**params.model_dump(),request_key='repeat-unique',quote_revision=priced.revision,quoted_minor=priced.cost_minor)
    with ThreadPoolExecutor(max_workers=8) as pool:
        repeated=list(pool.map(lambda _:repeat.submit(viewer,job,submitted)['id'],range(8)))
    assert len(set(repeated))==1 and w.balance(viewer)==0
    assert svc.run_once(Mock())
    with store.transaction() as s:
        record=s.get(GenerationJob,repeated[0])
        assert (record.repeat_source_id,record.root_source_id,record.root_author_id)==(job,job,uid)
    assert feed.item(viewer,job)['remixes']==1
    from apix_max.library import LibraryService,PromptSubmission,Review
    from apix_max.db import PromptModerator
    with store.transaction() as s:
        reviewer=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'Reviewer','',None,'ru')).id
        s.add(PromptModerator(user_id=reviewer))
    library=LibraryService(store,enabled=True)
    data=PromptSubmission(title='Synthetic library',prompt_text='Synthetic prompt for review',model=key,tags=['test'],consent=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        prompts=list(pool.map(lambda _:library.submit(uid,data,None)['id'],range(8)))
    assert len(set(prompts))==1
    prompt_id=prompts[0]
    assert library.review(reviewer,prompt_id,'approve',Review())['status']=='approved'
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert [r['likes'] for r in pool.map(lambda _:library.react(viewer,prompt_id,'like'),range(8))]==[1]*8
        assert [r['uses_count'] for r in pool.map(lambda _:library.react(viewer,prompt_id,'use'),range(8))]==[1]*8
    assert library.deactivate(uid,prompt_id)['status']=='deactivated'
    from apix_max.trends import TrendService,TrendDraft
    from apix_max.db import TrendManager
    with store.transaction() as s:s.add(TrendManager(user_id=reviewer))
    trends=TrendService(store,svc,enabled=True)
    trend=trends.create(reviewer,TrendDraft(title='Synthetic trend',category='QA',kind='image',model=key,prompt='Private template'))
    trend=trends.transition(reviewer,trend['id'],trend['revision'],'publish')
    assert w.credit(viewer,'trend-seed',100)==100
    plan=trends.plan(trend['id'])
    params=RepeatInput(recipe_key=plan['recipe_key'])
    priced=trends.quote(viewer,trend['id'],params)
    submitted=RepeatSubmit(**params.model_dump(),request_key='trend-unique',quote_revision=priced.revision,quoted_minor=priced.cost_minor)
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda _:trends.submit(viewer,trend['id'],submitted)['id'],range(8)))
    assert len(set(ids))==1 and w.balance(viewer)==0
    assert svc.run_once(Mock())
    with store.transaction() as s:
        record=s.get(GenerationJob,ids[0])
        assert record.trend_source_id==trend['id'] and record.root_author_id==reviewer
    assert trends.item(trend['id'])['uses_count']==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_sponsored_quota_serializes_all_users(monkeypatch):
    from apix_max.db import CatalogModel,WalletReservation
    from apix_max.generation import GenerationService,SubmitInput,GenerationDisabled
    from apix_max.text_candidates import text_candidates
    from sqlalchemy import select,func
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(cfg,'head')
    store=Store(URL);key='qa-sponsored-'+uuid.uuid4().hex;svc=GenerationService(store,enabled=True)
    spec=text_candidates(actor_limit=2,global_limit=3)['max-assistant'][3]
    with store.transaction() as s:
        users=[store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'QA','',None,'ru')).id for _ in range(2)]
        s.add(CatalogModel(key=key,kind='assistant',enabled=True,revision=1,contract={'display_name':'QA','credits':0,'credits_minor':0,'generation':spec.model_dump()}))
    def attempt(i):
        actor=users[i%2];params=SubmitInput(model=key,prompt='synthetic',request_key='qa-'+str(i),quote_revision=1,quoted_minor=0)
        try:return actor,svc.submit(actor,'assistant',params)['id']
        except GenerationDisabled:return actor,None
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(attempt,range(12)))
    assert sum(job is not None for _,job in results)==3
    assert all(sum(a==u and job is not None for a,job in results)<=2 for u in users)
    with store.transaction() as s:assert s.scalar(select(func.count(WalletReservation.id)).where(WalletReservation.user_id.in_(users)))==0
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_bot_callback_atomic_confirmation(monkeypatch):
    from apix_max.bot import Command
    from apix_max.bot_flow import BotFlow
    from apix_max.generation import GenerationService
    from apix_max.db import CatalogModel,BotFlowState,GenerationJob
    from sqlalchemy import select,func
    import time
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='qa-bot-'+uuid.uuid4().hex;identity=Identity(uuid.uuid4().int % (2**62)+1,'QA','',None,'ru')
    flow=BotFlow(store,GenerationService(store,enabled=True),'test_max_bot')
    nonce=uuid.uuid4().hex[:16]
    with store.transaction() as s:
        uid=store.get_or_create(s,identity).id
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'QA','credits_minor':100,'credits':1,
            'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
        from datetime import datetime,timezone
        s.add(BotFlowState(user_id=uid,updated_at=datetime.now(timezone.utc),data={'step':'confirm','nonce':nonce,'kind':'image','model':key,'label':'QA','max_prompt':1000,'prompt':'synthetic','params':{'count':1},'quote':{'revision':1,'minor':100,'can_run':True,'request_key':'qa-bot:'+uuid.uuid4().hex,'issued':int(time.time())}}))
    wallet=Wallet(store);wallet.credit(uid,'seed',100)
    event=Command(uuid.uuid4().hex*2,identity,'callback','apix:'+nonce+':confirm','cb-qa',int(time.time()*1000))
    def attempt(_):
        with store.transaction() as s:return flow.process(s,s.get(User,uid),event)
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(attempt,range(8)))
    assert results.count(True)==1
    assert wallet.balance(uid)==0
    with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)).where(GenerationJob.user_id==uid))==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_bot_import_claim_once(monkeypatch):
    import httpx
    from datetime import datetime,timezone
    from apix_max.db import BotFlowState,BotMediaImport,MediaObject
    from apix_max.max_media import MaxMediaTransport,import_once
    from sqlalchemy import select,func
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);did=str(uuid.uuid4());now=datetime.now(timezone.utc)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'QA','',None,'ru')).id
        s.add(BotFlowState(user_id=uid,data={'draft_id':did,'step':'prompt'},updated_at=now))
        s.add(BotMediaImport(user_id=uid,draft_id=did,ordinal=1,kind='image',source={'kind':'image','url':'https://media.example.invalid/qa'},status='pending',attempts=0,created_at=now))
    calls=[]
    def handler(req):
        calls.append(req.url.path);return httpx.Response(200,headers={'Content-Type':'image/png'},content=b'\x89PNG\r\n\x1a\nsynthetic')
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        transport=MaxMediaTransport(client,'mock',download_hosts=['media.example.invalid'],enabled=True)
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:import_once(store,transport,enabled=True),range(8)))
    assert results.count('done')==1 and calls==['/qa']
    with store.transaction() as s:
        assert s.scalar(select(func.count(MediaObject.id)).where(MediaObject.user_id==uid))==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_bot_result_materialize_and_send_once(monkeypatch):
    from datetime import datetime,timezone
    import httpx
    from apix_max.db import CatalogModel,GenerationJob,BotResultPart
    from apix_max.max_results import MaxResultTransport,request_result,materialize_once,drain_result_once
    from sqlalchemy import select,func
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='qa-result-'+uuid.uuid4().hex;max_uid=uuid.uuid4().int % (2**62)+1
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(max_uid,'QA','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='assistant',enabled=False,revision=1,contract={'display_name':'QA'}));s.flush()
        job=GenerationJob(user_id=uid,request_key=uuid.uuid4().hex,request_hash='a'*64,kind='assistant',model_key=key,
            catalog_revision=1,cost_minor=0,payload={'prompt':'synthetic'},status='done',
            result={'text':'synthetic result'},created_at=datetime.now(timezone.utc),completed_at=datetime.now(timezone.utc))
        s.add(job);s.flush();jid=job.id;request_result(store,s,uid,jid)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:materialize_once(store,enabled=True),range(8)))
    assert results.count('materialized')==1
    with store.transaction() as s:assert s.scalar(select(func.count(BotResultPart.id)).where(BotResultPart.job_id==jid))==1
    calls=[]
    def handler(req):
        calls.append(req.url.path);assert req.url.params['user_id']==str(max_uid)
        return httpx.Response(200,json={'message':{'body':{'mid':'m-pg-result'}}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxResultTransport(client,'mock',enabled=True)
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:drain_result_once(store,tr,enabled=True),range(8)))
    assert results.count('sent')==1 and calls==['/messages']
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_payment_single_active_and_exact_credit(monkeypatch):
    from test_payments import setup,Adapter,proof,due
    from apix_max.payments import PaymentConflict
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);svc,uid,p=setup(store,'pg-pay-'+uuid.uuid4().hex)
    def admit(i):
        try:return svc.submit(uid,p.model_copy(update={'request_key':str(i)}))['id']
        except PaymentConflict:return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=[i for i in pool.map(admit,range(8)) if i]
    assert len(ids)==1
    adapter=Adapter()
    with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:svc.create_once(adapter),range(8)))
    assert adapter.calls==1
    adapter.result=proof(store,ids[0],adapter.external);due(store,ids[0])
    with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:svc.reconcile_once(adapter),range(8)))
    assert Wallet(store).balance(uid)==1500 and len(Wallet(store).entries(uid))==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_payment_config_revision_and_scrub(monkeypatch):
    from datetime import timedelta
    from test_payments import setup
    from test_payment_admin import change
    from apix_max.db import PaymentAdminRole,BotFlowState
    from apix_max.payment_admin import PaymentAdmin
    from apix_max.payments import PaymentConflict,now
    from apix_max.payment_worker import scrub_expired_bot_emails
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);svc,uid,p=setup(store,'pg-admin-'+uuid.uuid4().hex)
    with store.transaction() as s:
        s.add(PaymentAdminRole(user_id=uid))
        s.add(BotFlowState(user_id=uid,data={'step':'payment','pay_step':'confirm','email':'synthetic@example.test','email_until':int(now().timestamp())-1,'nonce':'stale','resume':{}},updated_at=now()-timedelta(minutes=11)))
    admin=PaymentAdmin(store,enabled=True,merchant_ref='synthetic',allow_activation=True)
    row=next(row for row in admin.list(uid)['plans'] if row['plan_key']==p.plan_key)
    def attempt(i):
        try:return admin.change(uid,p.plan_key,change(row,price_rub_minor=16050+i))
        except PaymentConflict:return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=[value for value in pool.map(attempt,range(6)) if value]
    assert len(results)==1 and len(admin.audit(uid,p.plan_key))==1
    assert scrub_expired_bot_emails(store)>=1
    with store.transaction() as s:assert 'email' not in s.get(BotFlowState,uid).data
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_payment_two_methods_one_active(monkeypatch):
    from test_tbank import setup_tbank
    from apix_max.payments import PaymentConflict
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);hub,bank,uid,lava,tbank=setup_tbank(store,'pg-cross-'+uuid.uuid4().hex)
    def admit(i):
        try:return hub.submit(uid,(lava if i%2 else tbank).model_copy(update={'request_key':str(i)}))
        except PaymentConflict:return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=[value for value in pool.map(admit,range(8)) if value]
    assert len(results)==1 and hub.active(uid)['id']==results[0]['id']
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_first_touch_and_atomic_referral_settlement(monkeypatch):
    from test_referrals import make_user,code,seed,active_policy,pay_input
    from test_payments import Adapter,proof,due
    from apix_max.db import ReferralLineage,ReferralCommission,ReferralFirstReward
    from apix_max.payments import PaymentService
    from sqlalchemy import select,func,update
    from sqlalchemy.exc import DBAPIError
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);a=make_user(store);b=make_user(store);mid=uuid.uuid4().int%(2**62)+1
    choices=["ref_"+code(store,a),"ref_"+code(store,b)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda i:make_user(store,mid=mid,payload=choices[i%2]),range(8)))
    assert len(set(ids))==1;payer=ids[0]
    with store.transaction() as s:
        winner=s.get(ReferralLineage,payer).l1_id
    assert winner in (a,b)
    with pytest.raises(DBAPIError):
        with store.transaction() as s:s.execute(update(ReferralLineage).where(ReferralLineage.user_id==payer).values(l1_id=b if winner==a else a))
    merchant='ref-'+uuid.uuid4().hex
    key=seed(store,'pg-ref-'+uuid.uuid4().hex,merchant_ref=merchant)
    refs=active_policy(store,a)
    svc=PaymentService(store,enabled=True,merchant_ref=merchant,referral_commissions_enabled=True)
    invoice=svc.submit(payer,pay_input(svc,key,'pg-ref-invoice'))
    adapter=Adapter();adapter.merchant_ref=merchant;assert svc.create_once(adapter)=='awaiting_payment'
    adapter.result=proof(store,invoice['id'],adapter.external);due(store,invoice['id'])
    with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:svc.reconcile_once(adapter),range(8)))
    assert Wallet(store).balance(payer)==1500 and Wallet(store).balance(winner)==300
    assert refs.stats(winner)['balance_minor']==6020
    with store.transaction() as s:
        assert s.scalar(select(func.count(ReferralCommission.id)).where(ReferralCommission.invoice_id==invoice['id']))==1
        assert s.scalar(select(func.count(ReferralFirstReward.payer_id)).where(ReferralFirstReward.payer_id==payer))==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_referral_cashout_hold_against_concurrent_exchange(monkeypatch):
    from test_referral_cashout import setup_cashouts,request,balance
    from apix_max.referral_cashout import CashoutSubmit,CashoutQuote
    from apix_max.referrals import ReferralConflict,DEFAULT_POLICY
    from apix_max.db import ReferralPolicy,ReferralCashout,ReferralCashoutEvent
    from sqlalchemy import select,func
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);svc,uid,reviewer,_=setup_cashouts(store)
    # Force mixed operations to contend for the same available funds.
    withdrawal=request(svc,uid,'withdrawal',150000)
    exchange=request(svc,uid,'exchange',100000)
    def admit(i):
        try:return svc.submit(uid,(withdrawal if i%2 else exchange).model_copy(update={'request_key':str(i)}))
        except ReferralConflict:return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=[value for value in pool.map(admit,range(8)) if value]
    assert len(results) in (1,2)
    visible,held,debt=balance(store,uid)
    assert visible>=0 and held>=0 and debt==0
    assert visible+held+sum(r['amount_minor'] for r in results if r['kind']=='exchange')==200000
    assert len([r for r in results if r['kind']=='withdrawal'])<=1
    with store.transaction() as s:
        assert s.scalar(select(func.count(ReferralCashout.id)).where(ReferralCashout.user_id==uid))==len(results)
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_cumulative_refund_exact_once_and_wallet_debt(monkeypatch):
    from test_refunds import paid_referral
    from apix_max.refunds import RefundService
    from apix_max.db import PaymentRefundEvent,ReferralRefundEvent,PaymentInvoice
    from sqlalchemy import select,func
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);(a,b,c,d),refs,svc,receipt=paid_referral(store,'refund-'+uuid.uuid4().hex,'pg-refund-'+uuid.uuid4().hex)
    w=Wallet(store);w.reserve(d,'used',1000);w.capture(d,'used')
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:RefundService(store).apply(receipt),range(8)))
    assert results.count('refunded')==1 and results.count('duplicate')==7
    with store.transaction() as s:
        assert s.get(User,d).credits_minor==0 and s.get(User,d).credit_debt_minor==1000
        event=s.scalar(select(PaymentRefundEvent).where(PaymentRefundEvent.invoice_id==receipt.invoice_id))
        assert event.credits_minor==1500
        assert s.scalar(select(func.count(ReferralRefundEvent.id)).where(ReferralRefundEvent.refund_event_id==event.id))==3
    assert w.credit(d,'debt-pay',1100)==100 and w.credit(d,'debt-pay',1100)==100
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_lava_signed_notice_serializes_paid_confirmation(monkeypatch):
    from test_lava_refunds import body_for,receive,run_worker,original,WHSEC
    from test_referrals import chain,seed,active_policy,pay_input
    from test_payments import Adapter,proof,due
    from apix_max.payments import PaymentService
    from apix_max.lava_refunds import LavaRefundInbox
    from apix_max.db import LavaRefundNotice,PaymentRefundEvent
    from sqlalchemy import select,func
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);a,b,c,d=chain(store);refs=active_policy(store,a)
    merchant='lava-refund-'+uuid.uuid4().hex;key=seed(store,'pg-lava-refund-'+uuid.uuid4().hex,merchant_ref=merchant)
    svc=PaymentService(store,enabled=True,merchant_ref=merchant,referral_commissions_enabled=True)
    invoice=svc.submit(d,pay_input(svc,key,'payment'))
    adapter=Adapter();adapter.merchant_ref=merchant;assert svc.create_once(adapter)=='awaiting_payment'
    adapter.result=proof(store,invoice['id'],adapter.external);due(store,invoice['id'])
    inbox=LavaRefundInbox(store,merchant_ref=merchant,secret=WHSEC,enabled=True)
    body=body_for(store,invoice['id'])
    # Duplicate signed deliveries race with payment confirmation.
    with ThreadPoolExecutor(max_workers=8) as pool:
        future=[pool.submit(receive,inbox,body) for _ in range(7)]
        paid=pool.submit(svc.reconcile_once,adapter)
        results=[f.result() for f in future];status=paid.result()
    assert results.count('queued')==1 and results.count('duplicate')==6
    assert status in ('paid','unknown_payment')
    with store.transaction() as s:
        assert s.scalar(select(func.count(LavaRefundNotice.id)).where(LavaRefundNotice.merchant_ref==merchant))==1
    if status=='paid':
        assert refs.stats(c)['refund_review_hold']
        assert run_worker(store,original(store,invoice['id']),merchant)[0]=='refunded'
    else:
        assert run_worker(store,original(store,invoice['id']),merchant)[0]=='prepaid_review'
    assert Wallet(store).balance(d)==0
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_feed_reward_concurrent_exact_once(monkeypatch):
    from test_feed_rewards import enable,repeat,completed_provider
    from apix_max.db import CatalogModel,GenerationJob,FeedRewardPayout,ReferralAccount
    from apix_max.generation import GenerationService,SubmitInput
    from apix_max.feed import FeedService
    from apix_max.repeat import RepeatService
    from apix_max.feed_rewards import FeedRewardService
    from sqlalchemy import select,func
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);key='pg-feed-reward-'+uuid.uuid4().hex;wallet=Wallet(store)
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'Synthetic','',None,'ru')).id
        b=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'Synthetic','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={
            'display_name':'Synthetic test','credits_minor':100,'generation':{'verified':True,'modes':['text'],
            'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    wallet.credit(a,'seed',1000);wallet.credit(b,'seed',1000)
    gen=GenerationService(store,enabled=True);feed=FeedService(store,enabled=True);enable(store,a)
    root=gen.submit(a,'image',SubmitInput(model=key,prompt='synthetic',request_key='root',quote_revision=1,quoted_minor=100))
    with store.transaction() as s:s.get(GenerationJob,root['id']).status='submitting'
    assert gen._settle(root['id'],'submitting',completed_provider().outcome);feed.publish(a,root['id'])
    repeat_service=RepeatService(store,gen,enabled=True,reward_admission_enabled=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda _:repeat(repeat_service,b,root['id'],'same')['id'],range(8)))
    assert len(set(ids))==1 and wallet.balance(b)==900
    with store.transaction() as s:s.get(GenerationJob,ids[0]).status='submitting'
    assert gen._settle(ids[0],'submitting',completed_provider().outcome)
    with ThreadPoolExecutor(max_workers=8) as pool:
        states=list(pool.map(lambda _:FeedRewardService(store).settle_once(enabled=True),range(8)))
    assert states.count('earned')==1
    with store.transaction() as s:
        assert s.get(ReferralAccount,a).balance_minor==500
        assert s.scalar(select(func.count(FeedRewardPayout.generation_id)).where(FeedRewardPayout.generation_id==ids[0]))==1
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_first_touch_risk_burst_serializes_and_preserves_lineage(monkeypatch):
    from test_referral_risk import enable_risk,referred
    from test_referrals import make_user
    from apix_max.db import ReferralLineage,ReferralRiskCase,ReferralRiskEvent
    from apix_max.referral_risk import RiskReview
    from sqlalchemy import select,func
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL);parent=make_user(store);admin=make_user(store);reviewer=make_user(store)
    risk=enable_risk(store,admin,reviewer,minimum=5)
    with ThreadPoolExecutor(max_workers=10) as pool:
        ids=list(pool.map(lambda _:referred(store,parent),range(12)))
    with store.transaction() as s:
        assert s.scalar(select(func.count(ReferralLineage.user_id)).where(ReferralLineage.l1_id==parent))==5
        row=s.scalar(select(ReferralRiskCase).where(ReferralRiskCase.referrer_id==parent))
        assert row.total_refs==5 and row.status=='open'
        cid=row.id
        assert s.scalar(select(func.count(ReferralRiskEvent.id)).where(ReferralRiskEvent.case_id==cid))==1
        assert not s.get(User,parent).is_blocked
    decision=risk.review(reviewer,cid,RiskReview(expected_version=1,action='release',reason='insufficient_evidence'))
    assert decision['status']=='released'
    new=referred(store,parent)
    with store.transaction() as s:assert s.get(ReferralLineage,new).l1_id==parent
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_scoped_generation_worker_claims_once_without_taking_other_versions(monkeypatch):
    from sqlalchemy import select
    from apix_max.db import CatalogModel,GenerationJob,WalletReservation
    from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
    from apix_max.generation_worker import cycle_once
    from apix_max.media import Output
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-scope-'+uuid.uuid4().hex;version='synthetic:v1';wallet=Wallet(store);svc=GenerationService(store,enabled=True)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed','provider_route_version':version}}))
    wallet.credit(uid,'initial',200);p=GenerationInput(model=key,prompt='synthetic');q=svc.quote(uid,'image',p)
    older=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='old',quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    newer=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='new',quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    with store.transaction() as s:
        row=s.get(GenerationJob,older);row.payload={**row.payload,'provider_route_version':'synthetic:old'}
    calls=[]
    class Mock:
        def submit(self,**params):
            calls.append(params['request_key']);return ProviderOutcome('done',media=(Output(b'synthetic','original.png','image/png'),))
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda _:cycle_once(store,Mock(),{(key,'image',version)},dispatch=True)['submitted'],range(8)))
    assert results.count(True)==1 and len(calls)==1
    with store.transaction() as s:
        assert s.get(GenerationJob,older).status=='pending' and s.get(GenerationJob,newer).status=='done'
        states=s.scalars(select(WalletReservation.status).where(WalletReservation.user_id==uid)).all();assert sorted(states)==['captured','held']
        # The synthetic old version is never handed to a later unscoped test.
        row=s.get(GenerationJob,older);row.status='unknown'
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_own_result_reference_clone_is_idempotent(monkeypatch):
    from sqlalchemy import select,func
    from apix_max.db import CatalogModel,GenerationJob,MediaObject
    from apix_max.media import MediaStore,Output
    from apix_max.own_media import OwnMedia
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-own-'+uuid.uuid4().hex;media=MediaStore(store)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='image',enabled=False,revision=1,contract={'display_name':'Synthetic'}));s.flush()
        original=media.create_in(s,uid,'result',Output(b'synthetic','original.png','image/png'));source=original.id
        row=GenerationJob(user_id=uid,request_key=uuid.uuid4().hex,request_hash='a'*64,kind='image',model_key=key,catalog_revision=1,cost_minor=100,payload={'model':key,'prompt':'Synthetic'},status='done',result={'media_ids':[source]})
        s.add(row);s.flush();jid=row.id
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda _:OwnMedia(store).clone_result(uid,jid,0)['id'],range(8)))
    assert len(set(ids))==1 and ids[0]!=source
    with store.transaction() as s:
        assert s.scalar(select(func.count(MediaObject.id)).where(MediaObject.user_id==uid))==2
        assert s.get(MediaObject,source).purpose=='result' and s.get(MediaObject,ids[0]).purpose=='reference'
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_market_duplicate_provider_id_cannot_cross_actor_boundary(monkeypatch):
    from sqlalchemy import select
    from apix_max.db import CatalogModel,GenerationJob,MarketTaskClaim,WalletReservation
    from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-market-'+uuid.uuid4().hex;version='kie-market-synthetic-v1';wallet=Wallet(store)
    scope={(key,'image',version)};svc=GenerationService(store,enabled=True,route_scope=scope)
    with store.transaction() as s:
        users=[store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id for _ in range(2)]
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed','provider_route_version':version}}))
    jobs=[]
    for uid in users:
        wallet.credit(uid,'initial',100);p=GenerationInput(model=key,prompt='synthetic');q=svc.quote(uid,'image',p)
        jobs.append(svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid.uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id'])
    with store.transaction() as s:
        for jid in jobs:s.get(GenerationJob,jid).status='submitting'
    task='pg-market-'+uuid.uuid4().hex
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(lambda jid:svc._settle(jid,'submitting',ProviderOutcome('accepted',task_id=task)),jobs))
    with store.transaction() as s:
        binding=s.get(MarketTaskClaim,task);assert binding.job_id in jobs
        winner=s.get(GenerationJob,binding.job_id);loser=s.get(GenerationJob,next(j for j in jobs if j!=winner.id))
        assert winner.status=='processing' and winner.provider_task_id==task
        assert loser.status=='unknown' and loser.provider_task_id is None and loser.error_code=='provider_task_conflict'
        assert s.scalars(select(WalletReservation.status).where(WalletReservation.user_id.in_(users))).all()==['held','held']
        winner.status='unknown'
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_market_upload_claim_once_before_network(monkeypatch):
    from apix_max.db import CatalogModel,GenerationJob,MarketUploadBinding
    from apix_max.generation import GenerationService,GenerationInput,SubmitInput
    from apix_max.kie_market import EDIT_VERSION,strict_json
    from apix_max.kie_upload import PrivateMarketUpload,UploadConflict
    from apix_max.media import MediaStore,Output
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-market-edit-'+uuid.uuid4().hex;media=MediaStore(store);svc=GenerationService(store,enabled=True)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['image'],'counts':[1],'max_prompt':1000,'max_refs':3,'reference_kinds':['image'],'pricing':'fixed','provider_route_version':EDIT_VERSION}}))
    ref=media.create_reference(uid,Output(b'\x89PNG\r\n\x1a\nsynthetic','p.png','image/png'))['id']
    Wallet(store).credit(uid,'initial',100);p=GenerationInput(model=key,prompt='synthetic',mode='image',reference_ids=[ref]);q=svc.quote(uid,'image',p)
    job=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid.uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    with store.transaction() as s:
        row=s.get(GenerationJob,job);row.status='submitting';operation=row.provider_client_id;payload=row.payload
    upload=PrivateMarketUpload(media,None,'synthetic',strict_json)
    def attempt(_):
        try:return bool(upload._files(uid,operation,payload))
        except UploadConflict:return False
    with ThreadPoolExecutor(max_workers=8) as pool:assert list(pool.map(attempt,range(8))).count(True)==1
    with store.transaction() as s:
        assert s.get(MarketUploadBinding,job).evidence==[]
        s.get(GenerationJob,job).status='unknown'
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_resumable_upload_claim_chunk_and_finalize_once(monkeypatch):
    from sqlalchemy import select,func
    from apix_max.db import MediaObject,MediaUploadChunk
    from apix_max.media_upload import MediaUploads,UploadInit,digest
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);up=MediaUploads(store)
    with store.transaction() as s:uid=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id
    data=b'\x89PNG\r\n\x1a\nsynthetic';sha=digest(data);body=UploadInit(request_key=digest(uuid.uuid4().bytes),filename='p.png',content_type='image/png',size_bytes=len(data),manifest_sha256=digest(sha.encode()))
    with ThreadPoolExecutor(max_workers=8) as pool:ids=list(pool.map(lambda _:up.start(uid,body)['id'],range(8)))
    assert len(set(ids))==1;sid=ids[0]
    with ThreadPoolExecutor(max_workers=8) as pool:assert len(list(pool.map(lambda _:up.put(uid,sid,0,sha,data),range(8))))==8
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:up.finalize(uid,sid)['media']['id'],range(8)))
    assert len(set(results))==1
    with store.transaction() as s:
        assert s.scalar(select(func.count(MediaObject.id)).where(MediaObject.user_id==uid))==1
        assert s.scalar(select(func.count(MediaUploadChunk.index)).where(MediaUploadChunk.session_id==sid))==0
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_user_admin_access_revision_one_winner(monkeypatch):
    from sqlalchemy import select,func
    from apix_max.db import UserAdminRole,UserAccessEvent
    from apix_max.user_admin import UserAdmin,AccessChange,UserAdminConflict
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);svc=UserAdmin(store,enabled=True)
    with store.transaction() as s:
        users=[store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id for _ in range(3)]
        for actor in users[:2]:s.add(UserAdminRole(user_id=actor))
    target=users[2];Wallet(store).credit(target,'synthetic',900)
    body=AccessChange(expected_revision=1,blocked=True,reason='security')
    def attempt(actor):
        try:return svc.change(actor,target,body)
        except UserAdminConflict:return None
    with ThreadPoolExecutor(max_workers=8) as pool:out=list(pool.map(attempt,users[:2]*4))
    assert sum(x is not None for x in out)==1
    with store.transaction() as s:
        u=s.get(User,target);assert u.is_blocked and u.access_revision==2 and u.credits_minor==900
        assert s.scalar(select(func.count(UserAccessEvent.id)).where(UserAccessEvent.user_id==target))==1
    assert svc.change(users[0],target,AccessChange(expected_revision=2,blocked=False,reason='resolved'))['access_revision']==3
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_operations_exact_join_without_cross_actor_reservation(monkeypatch):
    from apix_max.db import OperationsAdminRole,CatalogModel,GenerationJob
    from apix_max.operations_admin import OperationsAdmin
    from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-ops-'+uuid.uuid4().hex;svc=GenerationService(store,enabled=True);wallet=Wallet(store)
    with store.transaction() as s:
        admin,actor,other=[store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id for _ in range(3)]
        s.add(OperationsAdminRole(user_id=admin))
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    wallet.credit(actor,'synthetic',100);wallet.credit(other,'synthetic',100)
    p=GenerationInput(model=key,prompt='synthetic privacy');q=svc.quote(actor,'image',p);jid=svc.submit(actor,'image',SubmitInput(**p.model_dump(),request_key=uuid.uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    wallet.reserve(other,f'generation:{jid}',100)
    ops=OperationsAdmin(store,enabled=True);view=ops.listing(admin,model=key)['items']
    assert len(view)==1 and view[0]['ledger_evidence']=='matched' and view[0]['debit_minor']==-100
    with store.transaction() as s:s.get(GenerationJob,jid).status='submitting'
    assert svc._settle(jid,'submitting',ProviderOutcome('rejected'))
    row=ops.listing(admin,job_id=jid)['items'][0];assert row['reservation_status']=='refunded' and row['refund_minor']==100 and row['ledger_evidence']=='matched'
    assert wallet.balance(actor)==100 and wallet.balance(other)==0
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_manual_credit_same_intent_and_competing_preview_exact_once(monkeypatch):
    from sqlalchemy import select,func
    from apix_max.db import ManualCreditAdminRole,ManualCreditApplied,WalletEntry
    from apix_max.manual_credit import ManualCredit,ManualPreview,ManualConfirm,ManualConflict
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);svc=ManualCredit(store,enabled=True);wallet=Wallet(store)
    with store.transaction() as s:
        users=[store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')) for _ in range(3)]
        a,b,target=[u.id for u in users];target_max=str(users[2].max_user_id)
        for actor in (a,b):s.add(ManualCreditAdminRole(user_id=actor))
    wallet.credit(target,'synthetic',1000)
    body=ManualPreview(target_max_id=target_max,delta_minor=100,reason='correction',request_key=str(uuid.uuid4()))
    with ThreadPoolExecutor(max_workers=8) as pool:quotes=list(pool.map(lambda _:svc.preview(a,body),range(8)))
    assert len({q['id'] for q in quotes})==1;q=quotes[0]
    competing=svc.preview(b,body.model_copy(update={'request_key':str(uuid.uuid4())}))
    with ThreadPoolExecutor(max_workers=8) as pool:receipts=list(pool.map(lambda _:svc.apply(a,q['id'],ManualConfirm(confirmed=True)),range(8)))
    assert all(r==receipts[0] for r in receipts) and wallet.balance(target)==1100
    with pytest.raises(ManualConflict):svc.apply(b,competing['id'],ManualConfirm(confirmed=True))
    with store.transaction() as s:
        assert s.scalar(select(func.count(WalletEntry.id)).where(WalletEntry.user_id==target,WalletEntry.kind=='admin_adjustment'))==1
        assert s.get(ManualCreditApplied,q['id']) is not None
    store.engine.dispose()

@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_funding_shadow_read_only_snapshot_paid_vs_manual(monkeypatch):
    from apix_max.db import OperationsAdminRole,FinanceAdminRole,CatalogModel,GenerationJob
    from apix_max.funding_audit import FundingAudit
    from apix_max.finance_admin import FinanceAdmin
    from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
    from apix_max.media import Output
    from test_payments import setup as payment_setup,Adapter,proof,due
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'));command.upgrade(cfg,'head')
    store=Store(URL);key='pg-funding-'+uuid.uuid4().hex;svc=GenerationService(store,enabled=True);wallet=Wallet(store)
    with store.transaction() as s:
        admin=store.get_or_create(s,Identity(uuid.uuid4().int%(2**62)+1,'QA','',None,'ru')).id
        s.add(OperationsAdminRole(user_id=admin));s.add(FinanceAdminRole(user_id=admin))
        s.add(CatalogModel(key=key,kind='image',enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100,'generation':{'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
    # Unique merchant prevents worker selection of unrelated disposable invoices.
    from apix_max.db import PaymentBinding
    from apix_max.payments import PaymentService
    from sqlalchemy import select
    pay,uid,p=payment_setup(store,key='fund-'+uuid.uuid4().hex)
    merchant='fund-'+uuid.uuid4().hex
    with store.transaction() as s:
        binding=s.scalar(select(PaymentBinding).where(PaymentBinding.plan_key==p.plan_key));binding.merchant_ref=merchant
    pay=PaymentService(store,enabled=True,merchant_ref=merchant)
    from apix_max.payments import PaymentQuote
    q=pay.quote(PaymentQuote(plan_key=p.plan_key));p=p.model_copy(update={'quote':q['quote'],'price_rub_minor':q['price_rub_minor'],'credits_minor':q['credits_minor']})
    def job():
        params=GenerationInput(model=key,prompt='synthetic');quote=svc.quote(uid,'image',params)
        jid=svc.submit(uid,'image',SubmitInput(**params.model_dump(),request_key=uuid.uuid4().hex,quote_revision=quote.revision,quoted_minor=quote.cost_minor))['id']
        with store.transaction() as s:s.get(GenerationJob,jid).status='submitting'
        assert svc._settle(jid,'submitting',ProviderOutcome('done',media=(Output(b'synthetic','private.png','image/png'),)))
        return jid
    with store.transaction() as s:wallet.adjust_in(s,uid,'synthetic-manual',100)
    noncash=job()
    finance=FinanceAdmin(store,enabled=True);finance_before=finance.report(admin,1)
    invoice=pay.submit(uid,p)['id'];adapter=Adapter();adapter.merchant_ref=merchant
    assert pay.create_once(adapter)=='awaiting_payment'
    adapter.result=proof(store,invoice,adapter.external);due(store,invoice);assert pay.reconcile_once(adapter)=='paid'
    cash=job();before=wallet.entries(uid);audit=FundingAudit(store,enabled=True)
    finance_after=finance.report(admin,1)
    assert int(finance_after['totals']['gross_minor'])-int(finance_before['totals']['gross_minor'])==15050
    assert int(finance_after['usage']['captured_credits_minor'])-int(finance_before['usage']['captured_credits_minor'])==100
    assert finance_after['profit_available'] is False
    assert audit.audit(admin,noncash)['minimum_cash_funded_minor']==0
    assert audit.audit(admin,cash)['minimum_cash_funded_minor']==100
    assert wallet.entries(uid)==before
    # New admission callback must see flushed wallet evidence on PostgreSQL;
    # old jobs and direct generation never get forward claims.
    from apix_max.feed import FeedService
    from apix_max.repeat import RepeatService
    from apix_max.db import FeedFundingClaim
    from test_feed_rewards import repeat
    wallet.credit(admin,'source-fixture',100)
    params=GenerationInput(model=key,prompt='synthetic root');quote=svc.quote(admin,'image',params)
    source=svc.submit(admin,'image',SubmitInput(**params.model_dump(),request_key=uuid.uuid4().hex,quote_revision=quote.revision,quoted_minor=quote.cost_minor))['id']
    with store.transaction() as s:s.get(GenerationJob,source).status='submitting'
    assert svc._settle(source,'submitting',ProviderOutcome('done',media=(Output(b'synthetic','private.png','image/png'),)))
    FeedService(store,enabled=True).publish(admin,source)
    repeats=RepeatService(store,svc,enabled=True);request_key=uuid.uuid4().hex
    funded=repeat(repeats,uid,source,request_key)['id']
    assert repeat(repeats,uid,source,request_key)['id']==funded
    assert audit.audit(admin,funded)['forward_evidence']=='capture_pending'
    with store.transaction() as s:
        assert s.get(FeedFundingClaim,cash) is None
        assert s.get(FeedFundingClaim,funded).root_id==source
        s.get(GenerationJob,funded).status='submitting'
    assert svc._settle(funded,'submitting',ProviderOutcome('done',media=(Output(b'synthetic','private.png','image/png'),)))
    assert audit.audit(admin,funded)['forward_evidence']=='captured_candidate_only'
    store.engine.dispose()


@pytest.mark.skipif(not URL, reason='Disposable PostgreSQL CI service not supplied')
def test_pg_tbank_concurrent_callback_deduplicates_before_any_credit(monkeypatch):
    import json
    from sqlalchemy import select, func
    from apix_max.db import PaymentInvoice, TbankCallbackNotice
    from apix_max.payment_runtime import TbankRuntime
    from apix_max.tbank_callback import TbankCallbackInbox
    from test_tbank import setup_tbank, raw, CONTEXT, HOSTS, PASSWORD
    from test_tbank_callback import signed
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path == '/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL', URL)
    cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location', str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(cfg, 'head')
    store = Store(URL)
    try:
        hub, bank, uid, _, request = setup_tbank(store, 'callback-'+uuid.uuid4().hex)
        invoice_id = hub.submit(uid, request)['id']
        external = str(uuid.uuid4().int % (10**18) + 1)
        with store.transaction() as s:
            row = s.get(PaymentInvoice, invoice_id)
            row.status = 'awaiting_payment'; row.external_id = external
        runtime = TbankRuntime('mock-bank', HOSTS, CONTEXT, True, False, False, False)
        inbox = TbankCallbackInbox(store, runtime=runtime, password=PASSWORD, enabled=True)
        body = json.dumps(signed(raw(invoice_id, payment=external))).encode()
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: inbox.receive(body), range(8)))
        with store.transaction() as s:
            assert s.scalar(select(func.count()).select_from(TbankCallbackNotice).where(TbankCallbackNotice.invoice_id==invoice_id)) == 1
            assert s.get(PaymentInvoice, invoice_id).status == 'awaiting_payment'
        assert Wallet(store).balance(uid) == 0
    finally:
        store.engine.dispose()


@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_channel_share_schema_matches_runtime_and_default_off(monkeypatch):
    """DDL parity only; live channel worker cannot use the PostgreSQL transport."""
    from sqlalchemy import inspect
    from apix_max.db import MaxChannelRegistry,ChannelShareIntent
    from apix_max.app import Settings,create_app
    from test_foundation import TOKEN,SECRET
    assert urlparse(URL).hostname in ('localhost','127.0.0.1') and urlparse(URL).path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(cfg,'head')
    store=Store(URL)
    try:
        db=inspect(store.engine)
        for table in (MaxChannelRegistry.__table__,ChannelShareIntent.__table__):
            actual={c['name']:(c['nullable'],bool(c.get('primary_key',False))) for c in db.get_columns(table.name)}
            expected={c.name:(c.nullable,c.primary_key) for c in table.columns}
            # PostgreSQL inspector exposes PK separately.
            pk=set(db.get_pk_constraint(table.name)['constrained_columns'])
            assert {k:(v[0],k in pk) for k,v in actual.items()}==expected
            assert {x['name'] for x in db.get_indexes(table.name) if not x.get('duplicates_constraint')}=={i.name for i in table.indexes}
        assert 'ck_max_channel_share_state' in {x['name'] for x in db.get_check_constraints('max_channel_share_intents')}
        assert {'event_key'} in [set(x['column_names']) for x in db.get_unique_constraints('max_channel_share_intents')]
        assert any(x['referred_table']=='max_users' and x['constrained_columns']==['actor_id'] for x in db.get_foreign_keys('max_channel_share_intents'))
        with pytest.raises(ValueError):
            create_app(Settings(URL,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
                publication_enabled=True,bot_flows_enabled=True,channel_share_enabled=True)
    finally:store.engine.dispose()
