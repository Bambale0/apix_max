"""Synthetic MAX webhook/Mini App through exact TG signed 072 + isolated PostgreSQL."""
import asyncio
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select,func
from test_max_only_registration import pg  # noqa: F401
from api import internal_identity,internal_registration
from db.models import User as CentralUser,PlatformIdentity,CreditLedgerEntry
from db.session import get_session
from apix_max.app import Settings,create_app
from apix_max.canonical_client import CanonicalClient,Config
from apix_max.canonical_payment_client import CanonicalPaymentClient
from apix_max.db import Store,User,GenerationJob,WalletEntry,PaymentInvoice,CanonicalPaymentIntent
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import callback
ORIGIN="https://fixture.example"
CENTRAL_SECRET=b"fixture-cross-repo-signing-key-only-not-production"
class RealAsgiSyncTransport(httpx.BaseTransport):
    def __init__(self,app,loop):self.app=app;self.loop=loop;self.calls=[]
    def handle_request(self,request):
        assert request.url.host=="fixture.example" and request.url.scheme=="https"
        self.calls.append((request.method,request.url.path,request.headers.get("x-apix-actor")))
        async def send():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url=ORIGIN) as http:
                result=await http.request(request.method,request.url,headers=request.headers,content=request.read())
                # ASGI has already consumed and closed its canonical endpoint response;
                # no mocked body/headers, no external traffic.
                return httpx.Response(result.status_code,headers=result.headers,content=result.content)
        return asyncio.run_coroutine_threadsafe(send(),self.loop).result(timeout=20)



@pytest.mark.asyncio
async def test_max_native_and_miniapp_registration_actual_tg(pg,monkeypatch,tmp_path):
    _,factory=pg
    settings=internal_identity.settings
    monkeypatch.setattr(settings,'APIX_INTERNAL_LINK_ENABLED',True)
    monkeypatch.setattr(settings,'APIX_INTERNAL_MAX_KEYS',{'fixture':SecretStr(CENTRAL_SECRET.decode())})
    monkeypatch.setattr(settings,'APIX_CANONICAL_REGISTRATION_ENABLED',True)
    monkeypatch.setattr(settings,'APIX_CANONICAL_REGISTRATION_MAX_SUBJECTS',[1001,1002])
    app=FastAPI();app.include_router(internal_identity.router);app.include_router(internal_registration.router)
    async def session():
        async with factory() as s:yield s
    app.dependency_overrides[get_session]=session
    loop=asyncio.get_running_loop()
    transport=RealAsgiSyncTransport(app,loop)
    central=CanonicalClient(Config(ORIGIN,'fixture',CENTRAL_SECRET),httpx.Client(transport=transport))
    payment=CanonicalPaymentClient(Config(ORIGIN,'fixture',CENTRAL_SECRET),httpx.Client(transport=transport),checkout_hosts={'checkout.example.test'})
    monkeypatch.setenv('APIX_MAX_CANONICAL_REGISTRATION_ENABLED','1')
    monkeypatch.setenv('APIX_MAX_CANONICAL_REGISTRATION_OWNER_MAX_ID','1001')
    store=Store('sqlite:///'+str(tmp_path/'max.db'));store.initialize_local_schema()
    config=Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET)
    def user_journey():
        with TestClient(create_app(config,store,canonical_client=central,canonical_payment_client=payment,canonical_payment_owner=1001)) as web:
            h=auth(1001);prefix='/api/v1/canonical/accounts/registration/challenges'
            assert web.get('/api/v1/canonical/me',headers=h).json()['registration_mode']=='none'
            first=web.post(prefix,headers=h,json={}).json();assert first['state']=='pending'
            ident=first['challenge_id'];assert web.post(prefix,headers=h,json={}).json()==first
            assert web.get(prefix+'/'+ident,headers=auth(1002)).status_code==404
            event=callback('apix:canonical:register-confirm:'+ident,uid=1001)
            headers={'X-Max-Bot-Api-Secret':SECRET}
            assert web.post('/api/max/webhook',headers=headers,json=event).json()['queued']
            assert not web.post('/api/max/webhook',headers=headers,json=event).json()['queued']
            receipt=web.get(prefix+'/'+ident,headers=h).json();assert receipt['state']=='confirmed'
            view=web.get('/api/v1/canonical/me',headers=h).json()
            assert view['registration_mode']=='max_only' and view['account_id']==receipt['account_id'] and view['credits']=='0.0' and not view['payment_pilot_enabled']
            assert web.get('/api/v1/canonical/payments/plans',headers=h).status_code==403
            assert not any('/payments/' in p for _,p,_ in transport.calls)
            assert sum(p.endswith('/confirm') for _,p,_ in transport.calls)==1
        # Freeze creation in both services, keep independently authorized read.
        monkeypatch.setattr(settings,'APIX_CANONICAL_REGISTRATION_ENABLED',False)
        monkeypatch.setattr(settings,'APIX_CANONICAL_ACCOUNT_MODE_ENABLED',True)
        monkeypatch.setattr(settings,'APIX_CANONICAL_ACCOUNT_MODE_MAX_SUBJECTS',[1001])
        monkeypatch.setenv('APIX_MAX_CANONICAL_REGISTRATION_ENABLED','0')
        monkeypatch.setenv('APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED','1')
        monkeypatch.setenv('APIX_MAX_CANONICAL_ACCOUNT_MODE_OWNER_MAX_ID','1001')
        next_client=CanonicalClient(Config(ORIGIN,'fixture',CENTRAL_SECRET),httpx.Client(transport=transport))
        next_payment=CanonicalPaymentClient(Config(ORIGIN,'fixture',CENTRAL_SECRET),httpx.Client(transport=transport),checkout_hosts={'checkout.example.test'})
        with TestClient(create_app(config,store,canonical_client=next_client,canonical_payment_client=next_payment,canonical_payment_owner=1001)) as web:
            view=web.get('/api/v1/canonical/me',headers=h).json()
            assert view['registration_pilot_enabled'] is False and view['registration_mode']=='max_only' and not view['payment_pilot_enabled']
            assert web.post(prefix,headers=h,json={}).status_code==404
            assert web.get('/api/v1/canonical/payments/plans',headers=h).status_code==403
            monkeypatch.setattr(settings,'APIX_CANONICAL_ACCOUNT_MODE_ENABLED',False)
            assert web.get('/api/v1/canonical/me',headers=h).json()['registration_mode'] is None
            assert web.get('/api/v1/canonical/payments/plans',headers=h).status_code==403
            assert not any('/payments/' in p for _,p,_ in transport.calls)
        with store.transaction() as s:
            assert s.scalar(select(User).where(User.max_user_id==1001)).credits_minor==0
            for model in (GenerationJob,WalletEntry,PaymentInvoice,CanonicalPaymentIntent):assert s.scalar(select(func.count(model.id)))==0
        store.engine.dispose()
    await asyncio.to_thread(user_journey)
    async with factory() as s:
        uid=await s.scalar(select(PlatformIdentity.user_id).where(PlatformIdentity.subject==1001))
        owned=await s.get(CentralUser,uid)
        assert owned.tg_id is None and owned.credits==0 and owned.referral_balance==0
        assert await s.scalar(select(func.count(CreditLedgerEntry.id)))==0
