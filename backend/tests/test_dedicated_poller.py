import os
import time
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apix_max.app import Settings, create_app
from apix_max.db import Store, BotReply, User
from apix_max.test_poller import TestPoller, PollHeld, exclusive_cursor, read_marker, persist_marker, bounded_json, main
from apix_max.test_runtime import app
from test_foundation import TOKEN, SECRET, auth


@pytest.fixture
def local(tmp_path):
    settings = Settings('sqlite:///'+str(tmp_path/'max.db'), TOKEN, 'test_max_bot', SECRET)
    store = Store(settings.database_url)
    store.initialize_local_schema()
    with TestClient(create_app(settings, store, bot_flows_enabled=True)) as api:
        yield settings, store, api, tmp_path/'marker.json'
    store.engine.dispose()


def start(uid=123):
    return {'update_type':'bot_started','timestamp':int(time.time()*1000),'chat_id':uid+10,
            'user':{'user_id':uid,'first_name':'Test','is_bot':False}}


def fake(local, *, identity=True, subscriptions=(), fail_second=False, local_identity=True):
    settings, store, api, cursor = local
    a, b = start(123), start(124)
    old = start(125); old['timestamp'] -= 500000
    group = {'update_type':'message_created','timestamp':int(time.time()*1000),
             'message':{'sender':{'user_id':126,'is_bot':False},'recipient':{'chat_id':-42,'chat_type':'chat'},
                        'body':{'mid':'group','text':'/balance'}}}
    sent, forwarded, markers = [], [], []
    def handler(req):
        if req.url.host == 'api':
            assert req.headers.get('Authorization') is None
            if req.url.path == '/health':
                return httpx.Response(200,json={'status':'ok'})
            if req.url.path == '/api/v1/auth/config':
                return httpx.Response(200,json={'platform':'max','bot_username':settings.bot_username if local_identity else 'other_bot'})
            assert req.headers['X-Max-Bot-Api-Secret'] == SECRET
            event = json.loads(req.content)
            forwarded.append(event)
            if fail_second and len(forwarded)==2:
                return httpx.Response(503)
            result=api.post('/api/max/webhook',headers={'X-Max-Bot-Api-Secret':SECRET},json=event)
            return httpx.Response(result.status_code,json=result.json())
        assert req.url.host == 'platform-api2.max.ru'
        assert req.headers['Authorization'] == TOKEN
        assert 'X-Max-Bot-Api-Secret' not in req.headers
        if req.url.path == '/me':
            return httpx.Response(200,json={'username':settings.bot_username if identity else 'other_bot','is_bot':True})
        if req.url.path == '/subscriptions':
            return httpx.Response(200,json={'subscriptions':list(subscriptions)})
        if req.url.path == '/updates':
            markers.append(req.url.params.get('marker'))
            return httpx.Response(200,json={'updates':[a,b,old,group],'marker':99})
        assert req.url.path == '/messages'
        uid = req.url.params['user_id']
        sent.append(uid)
        if uid == '124':
            raise httpx.ReadTimeout('ambiguous synthetic send')
        return httpx.Response(200,json={'message':{'body':{'mid':'sent'}}})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return TestPoller(settings, store, client, cursor), sent, forwarded, markers


def test_replay_partial_batch_and_uncertain_send(local):
    _, store, _, cursor = local
    poller, sent, forwarded, markers = fake(local, fail_second=True)
    poller.ready()
    with pytest.raises(PollHeld):
        poller.poll_once()
    assert not cursor.exists() and sent == []
    with store.transaction() as s:
        assert len(s.scalars(select(BotReply)).all()) == 1
    poller.poll_once()
    assert read_marker(cursor) == 99 and sent == ['123','124']
    assert len(forwarded) == 4 and markers == [None,None]
    poller.poll_once()
    assert sent == ['123','124'] and markers[-1] == '99'
    with store.transaction() as s:
        assert [x.status for x in s.scalars(select(BotReply).order_by(BotReply.id)).all()] == ['sent','unknown']
        assert len(s.scalars(select(User)).all()) == 2


@pytest.mark.parametrize('kwargs',[{'identity':False},{'local_identity':False},{'subscriptions':[{'url':'https://example.test/'}]}])
def test_readiness_fails_closed(local, kwargs):
    poller, sent, forwarded, markers = fake(local, **kwargs)
    with pytest.raises(PollHeld):
        poller.ready()
    assert not sent and not forwarded and not markers


def test_cursor_durable_and_single_consumer(tmp_path):
    marker=tmp_path/'cursor.json'
    assert read_marker(marker) is None
    with exclusive_cursor(marker):
        with pytest.raises(PollHeld):
            with exclusive_cursor(marker):
                pass
        persist_marker(marker,7)
        assert read_marker(marker)==7
        assert os.stat(marker).st_mode & 0o777 == 0o600
    with exclusive_cursor(marker):
        assert read_marker(marker)==7
    marker.write_text('true')
    with pytest.raises(PollHeld):
        read_marker(marker)


def test_response_bounds_and_redirect():
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200,content=b'x'*100))) as c:
        with pytest.raises(PollHeld):
            bounded_json(c,'GET','https://example.test',limit=10)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(302,headers={'Location':'https://other.test'}))) as c:
        with pytest.raises(PollHeld):
            bounded_json(c,'GET','https://example.test',limit=100)


def test_default_off_and_paid_features_closed(monkeypatch,local):
    settings,_,_,_=local
    monkeypatch.delenv('MAX_DEDICATED_TEST_RUNTIME',raising=False)
    monkeypatch.delenv('MAX_BOT_TOKEN',raising=False)
    main()  # No credentials or network needed for the off state.
    with pytest.raises(RuntimeError):
        app()
    for k,v in {'APIX_MAX_DATABASE_URL':settings.database_url,'MAX_BOT_TOKEN':TOKEN,'MAX_BOT_USERNAME':settings.bot_username,
                'MAX_WEBHOOK_SECRET':SECRET,'MAX_DEDICATED_TEST_RUNTIME':'1','MAX_PAYMENT_MERCHANT_REF':'synthetic',
                'MAX_PAYMENT_LAVA_CHECKOUT_HOSTS':'checkout.example.test','MAX_PAYMENT_LAVA_REVIEWED':'1',
                'MAX_PAYMENT_ADMIN_ENABLED':'1','MAX_PAYMENT_WORKER_ENABLED':'1','MAX_PAYMENT_CREATE_ENABLED':'1',
                'MAX_PAYMENT_ADMISSION_ENABLED':'1','MAX_REFERRAL_ATTRIBUTION_ENABLED':'1',
                'MAX_REFERRAL_ADMIN_ENABLED':'1','MAX_FINANCE_ADMIN_ENABLED':'1'}.items():
        monkeypatch.setenv(k,v)
    with TestClient(app()) as c:
        capabilities=c.get('/api/v1/capabilities',headers=auth()).json()
        assert capabilities['payments'] is False
        assert capabilities['generation'] is False
        profile=c.get('/api/v1/me',headers=auth()).json()
        assert profile['payment_admin'] is False
        assert profile['native_referrals_enabled'] is False
        assert profile['finance_admin'] is False
