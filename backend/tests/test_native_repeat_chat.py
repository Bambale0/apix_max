from fastapi.testclient import TestClient
from sqlalchemy import select
from apix_max.app import Settings,create_app
from apix_max.db import GenerationJob,BotMediaImport
from apix_max.feed import FeedService
from apix_max.trends import TrendService,TrendDraft
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from test_foundation import TOKEN,SECRET
from test_generation import env,payload,MockProvider,SAMPLE
from test_bot_flow import send,choose,callback,message,stamp

def started(payload,uid=2):
    return {'update_type':'bot_started','timestamp':stamp(),'chat_type':'dialog','chat_id':uid+50,'payload':payload,'user':{'user_id':uid,'is_bot':False}}

def test_native_feed_repeat_deep_link_hidden_recipe_exact_refs_and_single_charge(env):
    url,store,svc,w,a,b=env
    media=MediaStore(store)
    src=media.create_reference(a,Output(SAMPLE,'source.png','image/png'))['id']
    mine=[media.create_reference(b,Output(SAMPLE,f'{i}.png','image/png'))['id'] for i in range(2)]
    job=svc.submit(a,'image',payload(mode='image',reference_ids=[src,src],prompt='PRIVATE ORIGINAL'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    feed=FeedService(store,enabled=True);feed.publish(a,job['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,publication_enabled=True,repeat_enabled=True,
                   bot_flows_enabled=True,bot_media_enabled=True,synthetic_model_catalog=True)
    with TestClient(app) as c:
        bot=store,b,c
        card=send(bot,started('feedview_'+str(job['id'])))
        assert 'Повторить в чате' in str(card)
        d=send(bot,callback(choose(card,'Повторить в чате'),uid=2))
        assert 'PRIVATE ORIGINAL' not in str(d) and src not in str(d) and w.balance(b)==1000
        event=message('',uid=2,attachments=[{'type':'image','payload':{'url':'https://example.test/1'}},{'type':'image','payload':{'url':'https://example.test/2'}}])
        d=send(bot,event)
        assert w.balance(b)==1000
        with store.transaction() as s:
            imports=s.scalars(select(BotMediaImport).where(BotMediaImport.user_id==b).order_by(BotMediaImport.ordinal)).all()
            assert len(imports)==2
            for row,owned in zip(imports,mine):row.status='done';row.media_id=owned
        q=send(bot,callback(choose(d,'Проверить цену'),uid=2))
        assert '1.00 кр.' in q['text'] and 'PRIVATE ORIGINAL' not in str(q)
        confirm=choose(q,'Запустить')
        ev=callback(confirm,uid=2)
        assert 'принята' in send(bot,ev)['text']
        assert send(bot,ev) is None
        send(bot,callback(confirm,uid=2))
        assert w.balance(b)==900
        with store.transaction() as s:
            repeat=s.scalar(select(GenerationJob).where(GenerationJob.user_id==b))
            assert repeat.payload['reference_ids']==mine and repeat.payload['prompt']=='PRIVATE ORIGINAL'
            assert (repeat.repeat_source_id,repeat.root_source_id,repeat.root_author_id)==(job['id'],job['id'],a)

def test_native_trend_deep_link_and_repeat_requires_confirm(env):
    url,store,svc,w,a,b=env
    trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    trend=trends.create(a,TrendDraft(title='Exact Trend',category='Folder',kind='image',model='synthetic-image',prompt='PRIVATE TREND',reference_slots=[]))
    trends.transition(a,trend['id'],1,'publish')
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,trends_enabled=True,bot_flows_enabled=True,synthetic_model_catalog=True)
    with TestClient(app) as c:
        bot=store,b,c
        card=send(bot,started('trendview_'+str(trend['id'])))
        assert 'Exact Trend' in card['text'] and 'PRIVATE TREND' not in str(card)
        d=send(bot,callback(choose(card,'Повторить в чате'),uid=2))
        q=send(bot,callback(choose(d,'Проверить цену'),uid=2))
        assert '1.00 кр.' in q['text'] and w.balance(b)==1000
        confirm=choose(q,'Запустить')
        assert 'принята' in send(bot,callback(confirm,uid=2))['text']
        assert w.balance(b)==900
        with store.transaction() as s:
            row=s.scalar(select(GenerationJob).where(GenerationJob.user_id==b))
            assert row.trend_source_id==trend['id'] and row.root_author_id==a

def test_revoked_recipe_foreign_confirm_and_group_start_fail_closed(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload(prompt='HIDDEN'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    feed=FeedService(store,enabled=True);feed.publish(a,job['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,publication_enabled=True,repeat_enabled=True,
                   bot_flows_enabled=True,synthetic_model_catalog=True)
    with TestClient(app) as c:
        bot=store,b,c
        link='feedview_'+str(job['id'])
        group=started(link);group['chat_type']='chat'
        assert send(bot,group) is None
        card=send(bot,started(link))
        share=send(bot,callback(choose(card,'📤 Поделиться'),uid=2))
        assert f'https://max.ru/test_max_bot?start={link}' in share['text']
        d=send(bot,callback(choose(card,'Повторить в чате'),uid=2))
        quoted=send(bot,callback(choose(d,'Проверить цену'),uid=2))
        confirm=choose(quoted,'Запустить')
        send(bot,callback(confirm,uid=1))
        assert w.balance(a)==900 and w.balance(b)==1000
        feed.remove(a,job['id'])
        assert 'недоступен' in send(bot,callback(confirm,uid=2))['text']
        assert w.balance(b)==1000
        assert 'недоступны' in send(bot,started(link))['text']

def test_repeat_preserves_paused_draft_and_rejects_bad_reference_count(env):
    url,store,svc,w,a,b=env
    media=MediaStore(store);src=media.create_reference(a,Output(SAMPLE,'source.png','image/png'))['id']
    job=svc.submit(a,'image',payload(mode='image',reference_ids=[src]))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    feed=FeedService(store,enabled=True);feed.publish(a,job['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,publication_enabled=True,repeat_enabled=True,
                   bot_flows_enabled=True,bot_media_enabled=True,synthetic_model_catalog=True)
    with TestClient(app) as c:
        bot=store,b,c
        # Opening a repeat from a previously viewed card preserves the paused
        # draft; a new /start deep link now deliberately clears it.
        card=send(bot,started('feedview_'+str(job['id'])))
        send(bot,message('/photo',uid=2))
        d=send(bot,callback(choose(card,'Повторить в чате'),uid=2))
        q=send(bot,callback(choose(d,'Проверить цену'),uid=2))
        assert 'Запустить' not in str(q)
        d=send(bot,message('',uid=2,attachments=[{'type':'video','payload':{'url':'https://example.test/1'}}]))
        assert 'Добавьте только' in d['text']
        assert 'Выберите модель' in send(bot,callback(choose(d,'Отмена'),uid=2))['text']
        assert w.balance(b)==1000

def test_miniapp_link_endpoint_checks_public_visibility(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload())
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    from test_foundation import auth
    feed=FeedService(store,enabled=True)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,publication_enabled=True,synthetic_model_catalog=True)) as c:
        route=f"/api/v1/feed/{job['id']}/link"
        assert c.get(route,headers=auth(2)).status_code==404
        feed.publish(a,job['id'])
        assert c.get(route,headers=auth(2)).json()=={'link':f"https://max.ru/test_max_bot?start=feedview_{job['id']}"}
        assert c.get(route).status_code==401
        feed.remove(a,job['id'])
        assert c.get(route,headers=auth(2)).status_code==404


def test_start_deep_links_clear_old_state_before_public_card(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload())
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    FeedService(store,enabled=True).publish(a,job['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,publication_enabled=True,repeat_enabled=True,
                   bot_flows_enabled=True,bot_media_enabled=True,synthetic_model_catalog=True)
    from apix_max.db import BotFlowState
    with TestClient(app) as c:
        bot=store,b,c
        for native_start in (True,False):
            send(bot,message('/photo',uid=2))
            event=started('feedview_'+str(job['id'])) if native_start else message('/start feedview_'+str(job['id']),uid=2)
            card=send(bot,event)
            assert 'Повторить в чате' in str(card)
            with store.transaction() as s:assert s.get(BotFlowState,b).data=={}
        assert w.balance(b)==1000
