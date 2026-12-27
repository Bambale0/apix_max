from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.db import GenerationJob,FeedLike,LibraryReaction,BotFlowState
from apix_max.feed import FeedService
from apix_max.trends import TrendService,TrendDraft
from apix_max.library import LibraryService,PromptSubmission,Review
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from test_generation import env,payload,MockProvider,SAMPLE
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message,rows


def links(reply):
    return [b for row in rows(reply) for b in row if b['type']=='open_app']


def test_native_feed_exact_view_filters_likes_and_owner_remove(env):
    url,store,svc,w,a,b=env
    reference=MediaStore(store).create_reference(a,Output(SAMPLE,'private.png','image/png'))['id']
    job=svc.submit(a,'image',payload(mode='image',reference_ids=[reference],prompt='PRIVATE FEED SECRET'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
    service=FeedService(store,enabled=True)
    service.publish(a,job['id'])
    hidden=svc.submit(a,'image',payload('private',prompt='UNPUBLISHED SECRET'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'hidden.png','image/png'),))))
    before=w.balance(a),w.balance(b)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
                               publication_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,b,c
        home=send(bot,message('/menu',uid=2))
        card=send(bot,callback(choose(home,'🔥 Лента идей'),uid=2))
        assert 'synthetic-image' in card['text'] and 'PRIVATE' not in str(card) and reference not in str(card)
        assert not any(str(hidden['id'])==x['payload'].split('_')[-1] for x in links(card))
        assert any(x['payload']==f"feedview_{job['id']}" for x in links(card))
        assert not any(x['payload'].startswith('remix_') for x in links(card))
        share=send(bot,callback(choose(card,'📤 Поделиться'),uid=2))
        assert f"https://max.ru/test_max_bot?startapp=feedview_{job['id']}" in share['text']
        assert 'Убрать из ленты' not in str(card)
        like=choose(card,'❤️ Нравится')
        first=send(bot,callback(like,uid=2,cid='one'))
        assert '❤️ 1' in first['text']
        assert send(bot,callback(like,uid=2,cid='one')) is None
        assert '❤️ 1' in send(bot,callback(like,uid=2,cid='two'))['text']
        top=send(bot,callback(choose(card,'👑 Топ дня'),uid=2))
        assert '👑 Топ дня' in top['text']
        own=send(bot,callback(choose(card,'📂 Мои публикации'),uid=2))
        assert 'Пока нет' in own['text']
        owner=send(bot,message('/feed',uid=1))
        remove=choose(owner,'🗑 Убрать из ленты')
        assert 'недоступны' in send(bot,callback(remove,uid=2))['text']
        confirm=send(bot,callback(remove,uid=1))
        assert 'Оригинал останется' in confirm['text']
        old=choose(confirm,'✅ Да, удалить')
        assert 'Работа убрана' in send(bot,callback(old,uid=1))['text']
        assert 'недоступны' in send(bot,callback(like,uid=2))['text']
        service.publish(a,job['id'])
        assert 'недоступны' in send(bot,callback(old,uid=1))['text']
        assert c.get(f"/api/v1/feed/{job['id']}",headers=auth(2)).status_code==200
        assert w.balance(a)==before[0] and w.balance(b)==before[1]
        with store.transaction() as s:
            assert s.scalar(select(func.count()).select_from(GenerationJob))==2
            assert s.scalar(select(func.count()).select_from(FeedLike))==0 # revoked old publication, no stale reaction


def test_native_trend_folders_library_scope_and_draft_preservation(env):
    url,store,svc,w,a,b=env
    trends=TrendService(store,svc,enabled=True)
    trends.grant_local_manager(1)
    for i in range(10):
        row=trends.create(a,TrendDraft(title=f'Trend {i}',category=f'Folder {i:02d}',kind='image',
            model='synthetic-image',prompt='PRIVATE TREND RECIPE',reference_slots=[]))
        trends.transition(a,row['id'],1,'publish')
    row=trends.create(a,TrendDraft(title='Private draft',category='Hidden folder',kind='image',model='synthetic-image',prompt='hidden'))
    library=LibraryService(store,enabled=True)
    library.grant_local_moderator(2)
    private=library.submit(a,PromptSubmission(title='Private pending',description='Pending desc',prompt_text='PRIVATE PENDING CONTENT',model='synthetic-image',tags=['Фото'],consent=True),None)['id']
    public=library.submit(a,PromptSubmission(title='Public prompt',description='Approved desc',prompt_text='Public approved content',model='synthetic-image',tags=['Фото'],consent=True),None)['id']
    library.review(b,public,'approve',Review())
    before=w.balance(a),w.balance(b)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,
                               publication_enabled=True,library_enabled=True,trends_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,b,c
        draft=send(bot,message('/photo',uid=2))
        assert 'Выберите модель' in draft['text']
        with store.transaction() as s:
            original=s.get(BotFlowState,b).data.copy()
        folders=send(bot,message('/trends',uid=2))
        assert 'Folder 00' in str(folders) and 'Folder 08' not in str(folders) and 'Hidden folder' not in str(folders)
        next_page=send(bot,callback(choose(folders,'▶️'),uid=2))
        assert 'Folder 08' in str(next_page) and 'Folder 00' not in str(next_page)
        card=send(bot,callback(choose(next_page,'📁 Folder 08'),uid=2))
        assert 'Trend 8' in card['text'] and 'PRIVATE TREND RECIPE' not in str(card)
        assert any(x['payload'].startswith('trend_') for x in links(card))
        assert any(x['payload'].startswith('trendview_') for x in links(card))
        archive=trends.create(a,TrendDraft(title='Later hidden',category='Folder 99',kind='image',model='synthetic-image',prompt='private'))
        assert 'Folder 99' not in str(next_page)
        assert 'Folder 08' in str(send(bot,callback(choose(card,'← Категории'),uid=2)))
        assert 'больше недоступны' in send(bot,callback('apix:content:folder:cat-'+'0'*24+':0:0',uid=2))['text']
        library_home=send(bot,message('/library',uid=2))
        catalog=send(bot,callback(choose(library_home,'🧠 Best prompts'),uid=2))
        assert 'Public prompt' in str(catalog) and 'Private pending' not in str(catalog)
        assert 'больше недоступны' in send(bot,callback(f'apix:content:prompt:{private}',uid=2))['text']
        approved=send(bot,callback(choose(catalog,'📌 Public prompt'),uid=2))
        assert 'Approved desc' in approved['text'] and 'Public approved content' not in approved['text'] and 'PRIVATE PENDING CONTENT' not in str(approved)
        assert links(approved)[0]['payload']==f'prompt_{public}'
        like=choose(approved,'❤️ Нравится')
        assert '❤️ 1' in send(bot,callback(like,uid=2))['text']
        assert '❤️ 1' in send(bot,callback(like,uid=2))['text']
        tagpage=send(bot,callback(choose(catalog,'📁 Разделы'),uid=2))
        collection=send(bot,callback(choose(tagpage,'📁 фото'),uid=2))
        assert 'Public prompt' in str(collection) and 'Private pending' not in str(collection)
        own=send(bot,callback(choose(catalog,'📊 Мои промпты'),uid=1))
        assert 'Private pending' in str(own)
        pending=send(bot,callback(choose(own,'📁 Private pending'),uid=1))
        assert 'PRIVATE PENDING CONTENT' in pending['text'] and 'На модерации' in pending['text']
        share=send(bot,callback(choose(approved,'📤 Поделиться'),uid=2))
        assert f'https://max.ru/test_max_bot?startapp=prompt_{public}' in share['text']
        owner_approved=send(bot,callback(choose(own,'📁 Public prompt'),uid=1))
        remove=choose(owner_approved,'🔴 Деактивировать')
        assert 'недоступны' in send(bot,callback(remove,uid=2))['text']
        confirm=send(bot,callback(remove,uid=1))
        old=choose(confirm,'✅ Да, скрыть')
        assert 'Скрыт' in send(bot,callback(old,uid=1))['text']
        assert 'недоступны' in send(bot,callback(f'apix:content:prompt:{public}',uid=2))['text']
        resumed=send(bot,message('/resume',uid=2))
        assert 'Выберите модель' in resumed['text']
        with store.transaction() as s:
            after=s.get(BotFlowState,b).data
            assert {k:v for k,v in original.items() if k!='last_event'}=={k:v for k,v in after.items() if k!='last_event'}
            assert s.scalar(select(func.count()).select_from(GenerationJob))==0
            assert s.scalar(select(func.count()).select_from(LibraryReaction))==1
        assert w.balance(a)==before[0] and w.balance(b)==before[1]


def test_owned_native_publish_and_library_require_single_use_confirmation(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload(prompt='Owned synthetic prompt'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
    ident=job['id']
    before=w.balance(a),w.balance(b)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,synthetic_model_catalog=True,
                               publication_enabled=True,library_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,a,c
        status=send(bot,message('/status '+str(ident),uid=1))
        assert any(x['payload']==f'task_{ident}' for x in links(status))
        assert 'недоступны' in send(bot,callback(f'apix:content:publishconfirm:{ident}:fake',uid=1))['text']
        press=choose(status,'📤 Опубликовать в ленте')
        prepare=send(bot,callback(press,uid=1))
        old=choose(prepare,'✅ Опубликовать')
        assert c.get('/api/v1/feed',headers=auth(2)).json()==[]
        assert 'недоступны' in send(bot,callback(old,uid=2))['text']
        home=send(bot,message('/menu',uid=1))
        assert 'Продолжить' not in str(home)
        assert 'недоступны' in send(bot,callback(old,uid=1))['text']
        prepare=send(bot,callback(press,uid=1))
        confirm=choose(prepare,'✅ Опубликовать')
        assert 'Работа опубликована' in send(bot,callback(confirm,uid=1))['text']
        assert 'Owned synthetic prompt' not in str(c.get('/api/v1/feed',headers=auth(2)).json())
        assert 'недоступны' in send(bot,callback(confirm,uid=1))['text']
        status=send(bot,message('/status '+str(ident),uid=1))
        prepare=send(bot,callback(choose(status,'📚 В библиотеку'),uid=1))
        lib=choose(prepare,'✅ Отправить на модерацию')
        assert c.get('/api/v1/prompts/my',headers=auth(1)).json()['total']==0
        assert 'недоступны' in send(bot,callback(lib,uid=2))['text']
        pending=send(bot,callback(lib,uid=1))
        assert 'На модерации' in pending['text']
        assert 'Owned synthetic prompt' in pending['text']
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['total']==0
        assert 'недоступны' in send(bot,callback(lib,uid=1))['text']
        assert c.get('/api/v1/prompts/my',headers=auth(1)).json()['total']==1
        assert w.balance(a)==before[0] and w.balance(b)==before[1]
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==1
