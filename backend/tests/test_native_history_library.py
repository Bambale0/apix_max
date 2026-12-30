"""Native MAX history, public library use and bounded feed pages via actual entry points."""
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, func
from apix_max.app import Settings, create_app
from apix_max.db import GenerationJob, FeedPublication, LibraryReaction, BotFlowState, CatalogModel, User
from apix_max.library import LibraryService, PromptSubmission, Review
from apix_max.media import MediaStore, Output
from test_generation import env, SAMPLE
from test_foundation import TOKEN, SECRET, auth
from test_bot_flow import send, choose, callback, message, rows


def add_job(s, uid, *, result=None):
    j=GenerationJob(user_id=uid,request_key=uuid4().hex,request_hash='0'*64,kind='image',
        model_key='synthetic-image',catalog_revision=1,cost_minor=100,payload={'prompt':'private'},
        status='done' if result else 'pending',result=result)
    s.add(j);s.flush();return j.id


def ids(reply):
    return [int(b['payload'].split(':')[-1]) for row in rows(reply) for b in row
            if b.get('payload','').startswith('apix:status:')]


def test_private_native_history_seek_all_pages(env):
    url,store,svc,w,a,b=env
    expected=[];other=[]
    with store.transaction() as s:
        for i in range(31):
            expected.append(add_job(s,a));other.append(add_job(s,b))
    expected.reverse()
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,bot_flows_enabled=True)) as c:
        bot=store,a,c
        first=send(bot,message('/works'));assert ids(first)==expected[:12]
        # New work must not shift older pages.
        with store.transaction() as s:newest=add_job(s,a)
        second=send(bot,callback(choose(first,'Следующие →')));assert ids(second)==expected[12:24]
        third=send(bot,callback(choose(second,'Следующие →')));assert ids(third)==expected[24:]
        assert 'Следующие →' not in str(third)
        prev=send(bot,callback(choose(third,'← Предыдущие')));assert ids(prev)==expected[12:24]
        assert ids(send(bot,callback(choose(prev,'← Предыдущие'))))==expected[:12]
        assert ids(send(bot,message('/works')))==[newest]+expected[:11]
        forged=send(bot,callback(f'apix:works:older:{other[-1]}'))
        assert not set(ids(forged))&set(other)
        assert 'не найдена' in send(bot,message('/status '+str(other[0])))['text']


def test_library_native_use_approved_text_only_and_no_launch(env):
    url,store,svc,w,a,b=env
    library=LibraryService(store,enabled=True);library.grant_local_moderator(2)
    ref=MediaStore(store).create_reference(a,Output(SAMPLE,'cover.png','image/png'))['id']
    pub=library.submit(a,PromptSubmission(title='Public prompt',description='Approved desc',
        prompt_text='Exact public prompt. @Image1',model='synthetic-image',consent=True),ref)['id']
    hidden=library.submit(a,PromptSubmission(title='Private pending',description='Pending desc',
        prompt_text='PRIVATE PENDING CONTENT',model='synthetic-image',consent=True),None)['id']
    library.review(b,pub,'approve',Review())
    before=w.balance(a),w.balance(b)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,
        synthetic_model_catalog=True,library_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,b,c
        card=send(bot,callback(f'apix:content:prompt:{pub}',uid=2))
        button=choose(card,'Использовать в чате')
        # An existing draft cannot be silently replaced or count a use.
        send(bot,message('/photo',uid=2))
        assert 'черновик' in send(bot,callback(button,uid=2))['text'].lower()
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(LibraryReaction))==0
        send(bot,message('/cancel',uid=2))
        assert 'недоступен' in send(bot,callback(f'apix:libraryuse:{hidden}',uid=2))['text'].lower()
        draft=send(bot,callback(button,uid=2));assert 'Промпт' in draft['text'] or 'параметр' in draft['text'].lower()
        with store.transaction() as s:
            d=s.get(BotFlowState,b).data
            assert d['prompt']=='Exact public prompt. @Image1' and d['model']=='synthetic-image'
            assert ref not in str(d) and ref not in str(draft)
            assert s.scalar(select(func.count()).select_from(GenerationJob))==0
            assert s.scalar(select(func.count()).select_from(LibraryReaction))==1
        send(bot,message('/cancel',uid=2))
        with store.transaction() as s:s.get(CatalogModel,'synthetic-image').enabled=False
        assert 'недоступен' in send(bot,callback(button,uid=2))['text'].lower()
        with store.transaction() as s:
            s.get(CatalogModel,'synthetic-image').enabled=True
            s.get(User,a).is_blocked=True
        assert 'недоступен' in send(bot,callback(button,uid=2))['text'].lower()
        with store.transaction() as s:s.get(User,a).is_blocked=False
        library.deactivate(a,pub)
        assert 'недоступен' in send(bot,callback(button,uid=2))['text'].lower()
    assert (w.balance(a),w.balance(b))==before


def test_feed_offset_more_than_five_hundred(env):
    url,store,svc,w,a,b=env
    expected=[]
    with store.transaction() as s:
        for i in range(512):
            id=add_job(s,a,result={'media_ids':[]});expected.append(id)
            s.add(FeedPublication(generation_id=id,public_key=str(uuid4())))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
        publication_enabled=True,bot_flows_enabled=True)) as c:
        found=[]
        for offset in range(0,600,96):
            reply=c.get(f'/api/v1/feed?source=recent&limit=96&offset={offset}',headers=auth(2))
            assert reply.status_code==200
            found.extend(row['id'] for row in reply.json())
        assert found==list(reversed(expected))
        # Same bounded endpoint is scoped to the viewer's own publications.
        own=[]
        for offset in range(0,600,96):
            reply=c.get(f'/api/v1/me/feed?limit=96&offset={offset}',headers=auth(1));assert reply.status_code==200
            own.extend(row['id'] for row in reply.json())
        assert own==list(reversed(expected))
        assert c.get('/api/v1/me/feed?offset=0',headers=auth(2)).json()==[]
        assert c.get('/api/v1/feed?offset=-1',headers=auth(2)).status_code==422
