from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from apix_max.app import Settings, create_app
from apix_max.auth import Identity
from apix_max.db import Store, CatalogModel, GenerationJob, MediaObject, WalletReservation
from apix_max.generation import GenerationService, GenerationInput, SubmitInput, ProviderOutcome, GenerationConflict, GenerationDisabled
from apix_max.media import MediaStore, Output
from apix_max.wallet import Wallet, InsufficientCredits
from test_foundation import TOKEN, SECRET, auth

# Synthetic bytes exercise unchanged transfer; this is not generated artwork.
SAMPLE=b'\x89PNG\r\n\x1a\nsynthetic-byte-fixture'

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'generation.db'); store=Store(url); store.initialize_local_schema()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'A','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'B','',None,'ru')).id
        for key,kind in [('synthetic-image','image'),('synthetic-video','video'),('synthetic-assistant','assistant')]:
            s.add(CatalogModel(key=key,kind=kind,enabled=True,revision=1,contract={
                'display_name':key,'credits_minor':100,'credits':1,'modes':['text','image'],
                'generation':{'verified':True,'modes':['text','image'],'counts':[1,2],'max_prompt':1000,
                              'max_refs':2,'reference_kinds':['image'],'pricing':'per_second' if kind=='video' else 'fixed',
                              'duration':[5,10] if kind=='video' else []}}))
    wallet=Wallet(store); wallet.credit(a,'seed',1000); wallet.credit(b,'seed',1000)
    service=GenerationService(store,enabled=True)
    return url,store,service,wallet,a,b


def payload(key='request-1',**kwargs):
    return SubmitInput(**({'model':'synthetic-image','prompt':'Synthetic QA prompt','request_key':key,'quote_revision':1,'quoted_minor':100}|kwargs))

class MockProvider:
    def __init__(self,outcome,poll=None):self.outcome=outcome;self.poll_outcome=poll;self.calls=[];self.poll_calls=[]
    def submit(self,**params):self.calls.append(params);return self.outcome
    def poll(self,**params):self.poll_calls.append(params);return self.poll_outcome


def test_default_disabled_and_catalog_contract(env):
    _,store,service,wallet,a,_=env
    with pytest.raises(GenerationDisabled):GenerationService(store).quote(a,'image',GenerationInput(model='synthetic-image',prompt='test'))
    with pytest.raises(GenerationDisabled):service.quote(a,'music',GenerationInput(model='synthetic-image',prompt='test'))
    assert service.quote(a,'video',GenerationInput(model='synthetic-video',prompt='test',duration=5)).cost_minor==500
    assert wallet.balance(a)==1000


def test_owner_scope_idempotency_price_and_atomic_reserve(env):
    _,store,service,wallet,a,b=env
    quote=service.quote(a,'image',GenerationInput(model='synthetic-image',prompt='test'))
    assert (quote.cost_minor,quote.revision)==(100,1)
    first=service.submit(a,'image',payload())
    assert first['status']=='pending' and service.submit(a,'image',payload())['id']==first['id']
    assert wallet.balance(a)==900
    with pytest.raises(GenerationConflict):service.submit(a,'image',payload(prompt='Different'))
    with pytest.raises(GenerationConflict):service.submit(a,'image',payload('stale',quoted_minor=99))
    assert service.history(b)==[]
    with store.transaction() as s:
        assert s.scalar(select(func.count(GenerationJob.id)))==1
        assert s.scalar(select(func.count(WalletReservation.id)))==1


def test_concurrent_idempotent_job_and_insufficient_rollback(env):
    _,store,service,wallet,a,_=env
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids=list(pool.map(lambda _:service.submit(a,'image',payload())['id'],range(8)))
    assert len(set(ids))==1 and wallet.balance(a)==900
    for n in range(9):service.submit(a,'image',payload(f'another-{n}'))
    with pytest.raises(InsufficientCredits):service.submit(a,'image',payload('insufficient'))
    assert wallet.balance(a)==0
    assert len(service.history(a))==10
    with store.transaction() as s:assert s.scalar(select(func.count(WalletReservation.id)))==10


def test_success_and_ambiguous_never_resubmit(env):
    _,store,service,wallet,a,_=env
    job=service.submit(a,'image',payload()); first=MockProvider(ProviderOutcome('accepted',task_id='synthetic'))
    assert service.run_once(first) and not service.run_once(first) and len(first.calls)==1
    assert first.calls[0]['actor_id']==a and service.get(a,job['id'])['status']=='processing'
    with store.transaction() as s:assert str(UUID(first.calls[0]['request_key']))==s.get(GenerationJob,job['id']).provider_client_id
    first.poll_outcome=ProviderOutcome('unknown'); assert not service.poll_once(first)
    assert service.get(a,job['id'])['status']=='processing'
    first.poll_outcome=ProviderOutcome('done',media=(Output(SAMPLE,'output.png','image/png'),))
    assert service.poll_once(first,now=datetime.now(timezone.utc)+timedelta(seconds=15)) and not service.poll_once(first)
    done=service.get(a,job['id']); assert done['status']=='done' and done['credits_spent']==1
    output=MediaStore(store).get(a,done['result']['media_ids'][0]); assert output.data==SAMPLE
    assert wallet.balance(a)==900
    second=service.submit(a,'image',payload('unknown'))
    unknown=MockProvider(ProviderOutcome('unknown')); assert service.run_once(unknown) and not service.run_once(unknown)
    assert service.get(a,second['id'])['recovery_required'] and wallet.balance(a)==800


def test_definitive_reject_refunds_but_wrong_result_does_not(env):
    _,store,service,wallet,a,_=env
    job=service.submit(a,'image',payload()); worker=MockProvider(ProviderOutcome('rejected'))
    assert service.run_once(worker); assert wallet.balance(a)==1000 and service.get(a,job['id'])['status']=='failed'
    job=service.submit(a,'image',payload('malformed')); worker=MockProvider(ProviderOutcome('done',result={'text':'not an image'}))
    assert service.run_once(worker); assert service.get(a,job['id'])['recovery_required'] and wallet.balance(a)==900
    with store.transaction() as s:assert s.scalar(select(func.count(MediaObject.id)))==0


def test_api_reference_access_and_private_result_download(env):
    url,store,service,_,a,_=env
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store)) as closed:
        assert closed.post('/api/v1/generate/image/quote',headers=auth(1),json={'model':'synthetic-image','prompt':'test'}).status_code==503
        assert closed.put('/api/v1/media/reference',headers=auth(1),content=SAMPLE).status_code==503
        assert closed.get('/api/v1/models/image',headers=auth(1)).json()==[]
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True)) as c:
        models=c.get('/api/v1/models/image',headers=auth(1)).json()
        assert len(models)==1 and models[0]['native_generation'] and 'generation' not in models[0]
        h1={**auth(1),'X-File-Name':'%D0%A4%D0%B0%D0%B9%D0%BB.png','Content-Type':'image/png'}
        up=c.put('/api/v1/media/reference',headers=h1,content=SAMPLE)
        assert up.status_code==201; ref=up.json()['id']; assert up.json()['filename']=='Файл.png'
        assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==SAMPLE
        assert c.get('/api/v1/media/'+ref,headers=auth(2)).status_code==404
        assert c.post('/api/web/upload-media/check',headers=auth(1),json={'url':'/api/v1/media/'+ref}).json()=={'status':'available'}
        assert c.post('/api/web/upload-media/check',headers=auth(2),json={'url':'/api/v1/media/'+ref}).json()=={'status':'missing'}
        assert c.post('/api/web/upload-media/check',headers=auth(1),json={'url':'https://evil.example/api/v1/media/'+ref}).json()=={'status':'forbidden'}
        body={'model':'synthetic-image','prompt':'test','mode':'image','reference_ids':[ref]}
        quote=c.post('/api/v1/generate/image/quote',headers=auth(1),json=body); assert quote.status_code==200
        assert c.post('/api/v1/generate/image/quote',headers=auth(2),json=body).status_code==422
        stale=c.post('/api/v1/generate/image',headers=auth(1),json=body|{'request_key':'stale-api','quote_revision':1,'quoted_minor':99})
        assert stale.status_code==409 and stale.json()['error']['details']['admission']=='not_admitted'
        assert c.get('/api/v1/generation-intents/stale-api',headers=auth(1)).status_code==404
        launch=c.post('/api/v1/generate/image',headers=auth(1),json=body|{'request_key':'api-test','quote_revision':1,'quoted_minor':100})
        assert launch.status_code==202; jid=launch.json()['id']
        assert c.get('/api/v1/generation-intents/api-test',headers=auth(1)).json()['id']==jid
        assert c.get('/api/v1/generation-intents/api-test',headers=auth(2)).status_code==404
        assert launch.json()['native_generation'] and launch.json()['publication_allowed'] is False
        assert c.get(f'/api/v1/generations/{jid}',headers=auth(2)).status_code==404
        assert c.get('/api/v1/history',headers=auth(2)).json()==[]
        assert service.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
        view=c.get(f'/api/v1/generations/{jid}',headers=auth(1)).json()
        assert view['result_url'].startswith('/api/v1/media/') and view['result_urls']==[view['result_url']]
        result=c.get(f'/api/web/generations/{jid}/download',headers=auth(1)); assert result.content==SAMPLE
        assert result.headers['X-Content-Type-Options']=='nosniff'
        assert c.get(f'/api/web/generations/{jid}/download',headers=auth(2)).status_code==404


def test_interrupted_submit_remains_held_and_never_resubmits(env):
    _,store,service,wallet,a,_=env
    job=service.submit(a,'image',payload())
    with store.transaction() as s:
        row=s.get(GenerationJob,job['id']); row.status='submitting';row.claimed_at=datetime.now(timezone.utc)-timedelta(minutes=3)
    assert service.mark_stale_submissions()==1 and service.mark_stale_submissions()==0
    assert service.get(a,job['id'])['recovery_required'] and wallet.balance(a)==900
    assert not service.run_once(MockProvider(ProviderOutcome('rejected')))


def test_unknown_only_read_receipt_recovery(env):
    _,store,service,wallet,a,_=env
    job=service.submit(a,'image',payload('recover'))
    class MockReceipt(MockProvider):
        def __init__(self):super().__init__(ProviderOutcome('unknown'));self.recoveries=[]
        def recover(self,**params):self.recoveries.append(params);return ProviderOutcome('rejected')
    provider=MockReceipt();assert service.run_once(provider)
    assert wallet.balance(a)==900 and service.reconcile_unknown_once(provider)
    assert len(provider.calls)==len(provider.recoveries)==1
    assert provider.calls[0]['request_key']==provider.recoveries[0]['request_key']
    assert wallet.balance(a)==1000 and service.get(a,job['id'])['status']=='failed'
    assert not service.reconcile_unknown_once(provider) and not service.run_once(provider)
