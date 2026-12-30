"""Isolated actual authenticated MAX ingress + mocked channel posting contract."""
import httpx
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import GenerationJob,BotReply
from apix_max.feed import FeedService
from apix_max.generation import ProviderOutcome
from apix_max.media import Output
from test_generation import env,payload,MockProvider,SAMPLE
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,choose,callback,message,stamp,H

BOT_ID=333
CHANNEL=-100
OTHER=-200


def registry_event(kind='bot_added',channel=CHANNEL,when=None,is_channel=True):
    # Documented channel variant has no user field.
    return {'update_type':kind,'timestamp':when if when is not None else stamp(),'chat_id':channel,'is_channel':is_channel}


def last_reply(store):
    with store.transaction() as s:return s.scalars(select(BotReply).order_by(BotReply.id.desc())).first().payload


class FakeMax:
    def __init__(self):
        self.calls=[];self.posts=[];self.allowed=True;self.actor_allowed=True;self.outcome='sent'
        self.transport=httpx.MockTransport(self.handle)
    def handle(self,r):
        assert r.url.host=='platform-api2.max.ru' and r.headers['Authorization']=='synthetic'
        self.calls.append((r.method,r.url.path))
        if r.url.path=='/me':return httpx.Response(200,json={'user_id':BOT_ID,'username':'test_max_bot','is_bot':True})
        if r.method=='GET' and r.url.path.startswith('/chats/'):
            channel=int(r.url.path.split('/')[2])
            if r.url.path.endswith('/members/admins'):
                actor=2 if channel==CHANNEL else 1
                return httpx.Response(200,json={'members':[
                    {'user_id':actor,'is_bot':False,'is_owner':self.actor_allowed,'is_admin':True,'permissions':[]},
                    {'user_id':BOT_ID,'is_bot':True,'is_owner':False,'is_admin':True,'permissions':['write'] if self.allowed else ['read_all_messages']}
                ],'marker':None})
            return httpx.Response(200,json={'chat_id':channel,'type':'channel','status':'active',
                'title':'Allowed channel' if channel==CHANNEL else 'FOREIGN SECRET CHANNEL'})
        if r.method=='POST' and r.url.path=='/messages':
            import json
            assert set(r.url.params)=={'chat_id'} and r.url.params['chat_id']==str(CHANNEL)
            self.posts.append(json.loads(r.content))
            if self.outcome=='timeout':raise httpx.ReadTimeout('synthetic unknown',request=r)
            if self.outcome=='malformed':return httpx.Response(200,json={'message':{'body':{'mid':'x'},'recipient':{'chat_id':OTHER,'chat_type':'channel'}}})
            return httpx.Response(200,json={'message':{'body':{'mid':'synthetic-post'},'recipient':{'chat_id':CHANNEL,'chat_type':'channel'}}})
        raise AssertionError((r.method,r.url.path))


@pytest.fixture
def fixture(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload(prompt='PRIVATE SOURCE PROMPT'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
    feed=FeedService(store,enabled=True);feed.publish(a,job['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
        publication_enabled=True,bot_flows_enabled=True,channel_share_enabled=True,repeat_enabled=True,generation_enabled=True)
    with TestClient(app) as c:
        yield store,a,b,c,feed,job['id']


def begin(fixture):
    store,a,b,c,feed,jid=fixture;bot=store,b,c
    for channel in (CHANNEL,OTHER):
        assert c.post('/api/max/webhook',headers=H,json=registry_event(channel=channel)).status_code==200
    card=send(bot,message('/feed',uid=2))
    link=send(bot,callback(choose(card,'📤 Поделиться'),uid=2))
    start=choose(link,'В канал с кнопкой')
    waiting=send(bot,callback(start,uid=2));assert 'провер' in waiting['text'].lower()
    return bot,start


def preview(fixture,transport):
    from apix_max.channel_share import ChannelShareWorker
    store,a,b,c,feed,jid=fixture;bot,start=begin(fixture)
    worker=ChannelShareWorker(store,transport.transport,token='synthetic',username='test_max_bot',enabled=True,repeat_enabled=True)
    assert worker.drain_once()=='choose'
    selection=last_reply(store)
    assert 'Allowed channel' in str(selection) and 'FOREIGN SECRET' not in str(selection)
    btn=next(b['payload'] for row in selection['attachments'][0]['payload']['buttons'] for b in row if 'Allowed channel' in b['text'])
    assert 'недоступ' in send(bot,callback(btn,uid=1))['text'].lower()
    send(bot,callback(btn,uid=2))
    assert worker.drain_once()=='ready'
    card=last_reply(store)
    assert 'Allowed channel' in card['text'] and 'без медиа' in card['text'].lower()
    assert f'https://max.ru/test_max_bot?start=feedview_{jid}' in card['text'] and 'PRIVATE SOURCE PROMPT' not in str(card)
    confirm=choose(card,'✅ Опубликовать пост')
    return bot,start,worker,confirm


def test_exact_channel_post_one_durable_confirmation(fixture):
    from apix_max.db import ChannelShareIntent,MaxChannelRegistry
    fake=FakeMax();bot,start,worker,confirm=preview(fixture,fake);store,a,b,c,feed,jid=fixture
    assert not fake.posts
    assert 'недоступ' in send(bot,callback(confirm,uid=1))['text'].lower()
    event=callback(confirm,uid=2)
    assert 'очеред' in send(bot,event)['text'].lower()
    assert send(bot,event) is None
    assert 'недоступ' in send(bot,callback(confirm,uid=2))['text'].lower()
    # Competing workers must claim one durable outbound post only once.
    from concurrent.futures import ThreadPoolExecutor
    from apix_max.channel_share import ChannelShareWorker
    second=ChannelShareWorker(store,fake.transport,token='synthetic',username='test_max_bot',enabled=True,repeat_enabled=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda w:w.drain_once(),[worker,second]))
    assert results.count('sent')==1 and all(x in ('sent','idle','busy') for x in results)
    assert worker.drain_once()=='idle' and len(fake.posts)==1
    assert fake.posts[0]['attachments']==[{'type':'inline_keyboard','payload':{'buttons':[[{
        'type':'link','text':'Повторить работу','url':f'https://max.ru/test_max_bot?start=feedview_{jid}'
    }]]}}]
    assert 'PRIVATE SOURCE PROMPT' not in str(fake.posts)
    with store.transaction() as s:
        row=s.scalar(select(ChannelShareIntent));assert row.state=='sent' and row.post_mid=='synthetic-post' and row.actor_id==b
        assert s.scalar(select(func.count()).select_from(ChannelShareIntent))==1
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
        assert s.scalar(select(func.count()).select_from(MaxChannelRegistry))==2


@pytest.mark.parametrize('change',['permission','actor_permission','removed','republication'])
def test_fresh_rights_source_and_registry_revocation_prevent_post(fixture,change):
    fake=FakeMax();bot,start,worker,confirm=preview(fixture,fake);store,a,b,c,feed,jid=fixture
    send(bot,callback(confirm,uid=2))
    if change=='permission':fake.allowed=False
    elif change=='actor_permission':fake.actor_allowed=False
    elif change=='removed':
        ts=stamp()
        c.post('/api/max/webhook',headers=H,json=registry_event('bot_removed',when=ts))
        c.post('/api/max/webhook',headers=H,json=registry_event('bot_added',when=ts)) # same stamp must not resurrect
    else:
        feed.remove(a,jid);feed.publish(a,jid)
    assert worker.drain_once()=='rejected'
    assert fake.posts==[]


@pytest.mark.parametrize('outcome',['timeout','malformed'])
def test_uncertain_channel_send_never_requeues_or_allows_blind_new_post(fixture,outcome):
    fake=FakeMax();bot,start,worker,confirm=preview(fixture,fake)
    fake.outcome=outcome
    send(bot,callback(confirm,uid=2))
    assert worker.drain_once()=='unknown' and worker.drain_once()=='idle'
    assert len(fake.posts)==1
    assert 'не подтвержд' in send(bot,callback(start,uid=2))['text'].lower()
    assert worker.drain_once()=='idle' and len(fake.posts)==1
    # Toggling public visibility creates a new key but cannot launder the
    # uncertain same-source delivery into a second outbound send.
    store,a,b,c,feed,jid=fixture
    feed.remove(a,jid);feed.publish(a,jid)
    assert 'не подтвержд' in send(bot,callback(start,uid=2))['text'].lower()
    assert worker.drain_once()=='idle' and len(fake.posts)==1


def test_preview_rechecks_actor_and_bot_rights_and_real_transport_refused(fixture):
    from apix_max.channel_share import ChannelShareWorker
    fake=FakeMax();bot,start=begin(fixture);store,a,b,c,feed,jid=fixture
    with httpx.HTTPTransport() as real,pytest.raises(ValueError):
        ChannelShareWorker(store,real,token='synthetic',username='test_max_bot',enabled=True,repeat_enabled=True)
    worker=ChannelShareWorker(store,fake.transport,token='synthetic',username='test_max_bot',enabled=True,repeat_enabled=True)
    assert worker.drain_once()=='choose'
    selection=last_reply(store)
    btn=next(b['payload'] for row in selection['attachments'][0]['payload']['buttons'] for b in row if 'Allowed channel' in b['text'])
    send(bot,callback(btn,uid=2))
    fake.allowed=False
    assert worker.drain_once()=='rejected'
    assert '✅ Опубликовать пост' not in str(last_reply(store))
    assert fake.posts==[]


def test_channel_registry_rejects_untrusted_and_non_channel_events_and_default_closed(env):
    from apix_max.db import MaxChannelRegistry
    url,store,svc,w,a,b=env
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store)) as closed:
        assert closed.post('/api/max/webhook',headers=H,json=registry_event()).status_code==200
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(MaxChannelRegistry))==0
    with pytest.raises(ValueError):create_app(settings,store,channel_share_enabled=True,publication_enabled=True,bot_flows_enabled=True)
    with TestClient(create_app(settings,store,synthetic_model_catalog=True,publication_enabled=True,
                               bot_flows_enabled=True,channel_share_enabled=True)) as c:
        assert c.post('/api/max/webhook',headers={'X-Max-Bot-Api-Secret':'invalid'},json=registry_event()).status_code==401
        assert c.post('/api/max/webhook',headers=H,json=registry_event(is_channel=False)).status_code==200
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(MaxChannelRegistry))==0
