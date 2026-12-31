import json
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.canonical_client import CanonicalClient,Config,signature
from apix_max.canonical_payment_client import CanonicalPaymentClient
from apix_max.canonical_pilot_client import CanonicalPilotClient
from apix_max.db import Store,User,WalletEntry,PaymentInvoice,GenerationJob,CanonicalPaymentIntent,BotReply
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import callback,message
from test_canonical_read import KEY,ORIGIN,CHALLENGE,ACCOUNT

PATH='/api/v1/canonical/accounts/registration/challenges'
PAY='/api/v1/canonical/payments'

@pytest.mark.parametrize('enabled,mode_only',[(False,False),(True,False),(False,True)])
def test_registration_pilot_explicit_confirmation_and_payment_fence(tmp_path,monkeypatch,enabled,mode_only):
    monkeypatch.setenv('APIX_MAX_CANONICAL_REGISTRATION_ENABLED','1' if enabled else '0')
    monkeypatch.setenv('APIX_MAX_CANONICAL_REGISTRATION_OWNER_MAX_ID','123')
    monkeypatch.setenv('APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED','1' if mode_only else '0')
    monkeypatch.setenv('APIX_MAX_CANONICAL_ACCOUNT_MODE_OWNER_MAX_ID','123')
    if mode_only:
        for flag in ('APIX_MAX_CANONICAL_PHOTO_REFS_ENABLED','APIX_MAX_CANONICAL_PHOTO_INGRESS_ENABLED','APIX_MAX_CANONICAL_NB2_EDIT_ENABLED','APIX_MAX_CANONICAL_CATALOG_ENABLED','APIX_MAX_CANONICAL_PHOTO_EXPANSION_ENABLED','APIX_MAX_CANONICAL_VIDEO_PILOT_ENABLED','APIX_MAX_CANONICAL_SEEDANCE25_PILOT_ENABLED','APIX_MAX_CANONICAL_EXTRA_PHOTO_PILOT_ENABLED','APIX_MAX_CANONICAL_GPT_PHOTO_PILOT_ENABLED','APIX_MAX_CANONICAL_VIDEO_REFS_ENABLED','APIX_MAX_CANONICAL_AUDIO_REFS_ENABLED'):
            monkeypatch.setenv(flag,'1')
    store=Store('sqlite:///'+str(tmp_path/'registration.db'));store.initialize_local_schema()
    mode='max_only' if mode_only else 'none';state='pending';calls=[];mode_down=False
    def remote(req):
        nonlocal mode,state
        actor=int(req.headers['x-apix-actor']);path=req.url.path
        assert req.headers['x-apix-signature']==signature(KEY,req.method,req.url.raw_path.decode(),'key-test',actor,int(req.headers['x-apix-timestamp']),req.headers['x-apix-nonce'],req.content)
        assert req.headers.get('x-max-init-data') is None
        calls.append((req.method,path))
        if path.endswith('/account'):return httpx.Response(503) if mode_down else httpx.Response(200,json={'mode':mode,'payment_eligible':mode=='telegram_linked'})
        if path.endswith('/me'):return httpx.Response(200,json={'linked':True,'account_id':ACCOUNT,'credits':'0.0','referral_balance_rub':'0.0'} if mode!='none' else {'linked':False})
        if path.endswith('/plans'):return httpx.Response(200,json={'items':[]})
        if path.endswith('/confirm'):
            assert json.loads(req.content)=={'confirm':True};state='confirmed';mode='max_only'
        if path.endswith('/cancel'):state='cancelled'
        v={'challenge_id':CHALLENGE,'state':state,'expires_at':'2027-01-01T00:00:00Z'}
        if state=='confirmed':v['account_id']=ACCOUNT
        return httpx.Response(200,json=v)
    client=(CanonicalPilotClient if mode_only else CanonicalClient)(Config(ORIGIN,'key-test',KEY),httpx.Client(transport=httpx.MockTransport(remote)))
    payment=CanonicalPaymentClient(Config(ORIGIN,'key-test',KEY),httpx.Client(transport=httpx.MockTransport(remote)),checkout_hosts={'checkout.example.test'})
    settings=Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store,canonical_client=client,canonical_payment_client=payment,canonical_payment_owner=123,canonical_pilot_owner=123 if mode_only else None)) as web:
        view=web.get('/api/v1/canonical/me',headers=auth()).json()
        if mode_only:
            assert view['registration_pilot_enabled'] is False and view['account_mode_read_enabled'] is True
            assert all(view.get(flag) is True for flag in ('photo_pilot_enabled','photo_refs_enabled','photo_ingress_enabled','photo_edit_enabled','catalog_read_enabled'))
            assert view['av_ref_kinds']==['audio','video']
            assert view['registration_mode']=='max_only' and view['credits']=='0.0' and not view['payment_pilot_enabled']
            assert web.post(PATH,headers=auth()).status_code==404
            assert web.post(PATH+'/'+CHALLENGE+'/confirm',headers=auth(),json={'confirm':True}).status_code==404
            assert web.get('/api/v1/canonical/accounts/registration/account',headers=auth()).json()=={'mode':'max_only','payment_eligible':False}
            assert web.get('/api/v1/canonical/accounts/registration/account',headers=auth(124)).status_code==404
            assert web.get(PAY+'/plans',headers=auth()).status_code==403
            assert web.post(PAY+'/quote',headers=auth(),json={'plan_key':'small'}).status_code==403
            assert not any('/payments/' in p for _,p in calls)
            mode_down=True
            assert web.get('/api/v1/canonical/me',headers=auth()).json()['registration_mode'] is None
            assert web.get(PAY+'/plans',headers=auth()).status_code==403
            assert web.post(PAY+'/quote',headers=auth(),json={'plan_key':'small'}).status_code==403
            assert not any('/payments/' in p for _,p in calls)
            mode_down=False;mode='telegram_linked'
            assert web.get('/api/v1/canonical/me',headers=auth()).json()['payment_pilot_enabled']
            assert web.get(PAY+'/plans',headers=auth()).status_code==200
            with store.transaction() as s:
                for cls in (WalletEntry,PaymentInvoice,GenerationJob,CanonicalPaymentIntent):assert s.scalar(select(func.count(cls.id)))==0
            return
        if not enabled:
            assert 'registration_pilot_enabled' not in view
            assert web.post(PATH,headers=auth()).status_code==404
            assert not any('/registration/' in p for _,p in calls)
            return
        assert view['registration_mode']=='none' and not view['payment_pilot_enabled']
        assert web.post(PATH).status_code==401
        assert web.post(PATH,headers=auth(124)).status_code==404
        assert web.post(PATH,headers=auth(),json={'credits':999}).status_code==422
        assert web.post(PATH,headers=auth(),json={}).json()['state']=='pending'
        confirm=PATH+'/'+CHALLENGE+'/confirm'
        for bad in (False,1,'true'):
            assert web.post(confirm,headers=auth(),json={'confirm':bad}).status_code==422
        assert web.post(confirm,headers=auth(),json={'confirm':True,'credits':999}).status_code==422
        assert web.post(confirm,headers=auth(),content='{"confirm":false,"confirm":true}').status_code==422
        assert not any(p.endswith('/confirm') for _,p in calls)
        # Real native webhook entry; forged header rejected, callback deduplicated.
        event=callback('apix:canonical:register-confirm:'+CHALLENGE,uid=123)
        assert web.post('/api/max/webhook',json=event).status_code==401
        headers={'X-Max-Bot-Api-Secret':SECRET}
        assert web.post('/api/max/webhook',headers=headers,json=event).json()['queued']
        assert not web.post('/api/max/webhook',headers=headers,json=event).json()['queued']
        assert sum(p.endswith('/confirm') for _,p in calls)==1
        current=web.get('/api/v1/canonical/me',headers=auth()).json()
        assert current['registration_mode']=='max_only' and current['credits']=='0.0' and not current['payment_pilot_enabled']
        for suffix in ('/plans','/active','/history','/'+CHALLENGE):assert web.get(PAY+suffix,headers=auth()).status_code==403
        assert web.post(PAY+'/quote',headers=auth(),json={'plan_key':'small'}).status_code==403
        assert web.post(PAY+'/'+CHALLENGE+'/admit',headers=auth(),json={'receipt_email':'a@example.test'}).status_code==403
        assert not any('/payments/' in p for _,p in calls)
        # Separate synthetic linked actor mode remains eligible subject to central checkout gate.
        mode='telegram_linked'
        assert web.get('/api/v1/canonical/me',headers=auth()).json()['payment_pilot_enabled']
        assert web.get(PAY+'/plans',headers=auth()).status_code==200
        with store.transaction() as s:
            assert s.scalar(select(User).where(User.max_user_id==123)).credits_minor==0
            for cls in (WalletEntry,PaymentInvoice,GenerationJob,CanonicalPaymentIntent):assert s.scalar(select(func.count(cls.id)))==0
            assert 'Аккаунт APIX подключён' in repr(s.scalar(select(BotReply)).payload)
    store.engine.dispose()
