"""Owner result -> editable video, library existing private cover consent."""
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.db import GenerationJob,CatalogModel,MediaObject,BotFlowState,BotMediaImport,LibraryPrompt
from apix_max.media import MediaStore,Output
from apix_max.library import LibraryService,Review
from apix_max.wallet import Wallet
from test_preprod import env as preprod_env,PNG
from test_generation import env as library_env,SAMPLE
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message,rows


def test_native_animate_selected_owned_result_no_hidden_recipe_or_double_clone(preprod_env):
    store,uid,c,ctx=preprod_env;bot=store,uid,c;media=MediaStore(store)
    with store.transaction() as s:
        row=s.get(CatalogModel,'nano-banana-3')
        first=media.create_in(s,uid,'result',Output(PNG,'first.png','image/png')).id
        second=media.create_in(s,uid,'result',Output(PNG+b'2','second.png','image/png')).id
        job=GenerationJob(user_id=uid,request_key=uuid4().hex,request_hash='0'*64,kind='image',
            model_key=row.key,catalog_revision=row.revision,cost_minor=100,payload={'prompt':'INHERITED SECRET'},
            status='done',result={'media_ids':[first,second]})
        s.add(job);s.flush();jid=job.id;job.repeat_source_id=jid
    before=Wallet(store).balance(uid)
    card=send(bot,message('/status '+str(jid)))
    animate=choose(card,'Оживить фото')
    assert send(bot,callback(animate,uid=2)) is None
    def open_editor():
        selected=send(bot,callback(animate));assert 'Выберите результат' in selected['text']
        models=send(bot,callback(choose(selected,'Результат 2')))
        model=next(b['payload'] for row in rows(models) for b in row if b.get('payload','').endswith(':ownanim_model:0'))
        return send(bot,callback(model))
    editor=open_editor()
    assert 'HappyWan' in editor['text'] and 'INHERITED SECRET' not in str(editor)
    with store.transaction() as s:
        d=s.get(BotFlowState,uid).data;assert d['prompt']=='' and d['input_mode']=='reference' and d['planned_video_refs']=={'image':1}
        imported=s.scalar(select(BotMediaImport).where(BotMediaImport.draft_id==d['draft_id']))
        cloned=imported.media_id;assert cloned not in (first,second)
        assert s.get(MediaObject,cloned).data==PNG+b'2' and s.get(MediaObject,cloned).purpose=='reference'
        assert s.scalar(select(func.count()).select_from(MediaObject))==3
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
    assert 'черновик' in send(bot,callback(animate))['text'].lower()
    send(bot,message('/cancel'))
    assert c.get('/api/v1/media/'+cloned,headers=auth(1)).content==PNG+b'2'
    open_editor()
    entered=send(bot,message('Камера медленно приближается'))
    quote=send(bot,callback(choose(entered,'Проверить цену')))
    assert 'Стоимость:' in quote['text'] and Wallet(store).balance(uid)==before
    send(bot,callback(choose(quote,'Отменить черновик')))
    # If result order changes while model choice is open, reject rather than
    # clone a different result.
    selection=send(bot,callback(animate));models=send(bot,callback(choose(selection,'Результат 2')))
    model=next(b['payload'] for row in rows(models) for b in row if b.get('payload','').endswith(':ownanim_model:0'))
    with store.transaction() as s:s.get(GenerationJob,jid).result={'media_ids':[second,first]}
    assert 'недоступны' in send(bot,callback(model))['text'].lower()
    send(bot,message('/cancel'))
    with store.transaction() as s:
        assert s.get(MediaObject,first).purpose=='result' and s.get(MediaObject,second).data==PNG+b'2'
        assert s.scalar(select(func.count()).select_from(MediaObject))==3
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
    assert Wallet(store).balance(uid)==before


def test_native_library_optional_owned_cover_requires_preview_consent(library_env):
    url,store,svc,w,a,b=library_env;service=LibraryService(store,enabled=True);service.grant_local_moderator(2)
    media=MediaStore(store)
    owned=media.create_reference(a,Output(SAMPLE,'MyCover.png','image/png'))['id']
    foreign=media.create_reference(b,Output(SAMPLE,'ForeignCover.png','image/png'))['id']
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,
        synthetic_model_catalog=True,library_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,a,c
        home=send(bot,message('/library'))
        models=send(bot,callback(choose(home,'➕ Добавить свой в чате')))
        model=next(b['payload'] for row in rows(models) for b in row if b.get('payload','').endswith(':lib_model:0'))
        send(bot,callback(model));send(bot,message('Новая обложка'))
        send(bot,message('Описание публикации'));send(bot,message('Промпт владельца для модерации'))
        preview=send(bot,message('Фото'))
        cover=send(bot,callback(choose(preview,'Выбрать обложку')))
        assert 'MyCover.png' in str(cover) and 'ForeignCover.png' not in str(cover) and foreign not in str(cover)
        selected=next(b['payload'] for row in rows(cover) for b in row if 'MyCover.png' in b['text'])
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(LibraryPrompt))==0
        assert 'недоступна' in send(bot,callback(selected,uid=2))['text'].lower()
        preview=send(bot,callback(selected))
        assert 'MyCover.png' in preview['text'] and 'обложка' in preview['text'].lower()
        confirm=choose(preview,'✅ Отправить на модерацию')
        assert 'На модерации' in send(bot,callback(confirm))['text']
        with store.transaction() as s:
            row=s.scalar(select(LibraryPrompt));assert row.cover_media_id==owned and row.status=='pending' and row.user_id==a
            pid=row.id
        assert c.get('/api/v1/prompts/'+str(pid),headers=auth(2)).status_code==404
        service.review(b,pid,'approve',Review())
        public=c.get('/api/v1/prompts/'+str(pid),headers=auth(2)).json()
        assert public['status']=='approved' and public['preview_url'].startswith('/api/v1/prompt-cover/')
        assert owned not in public['preview_url']
        assert c.get(public['preview_url'],headers=auth(2)).content==SAMPLE
        assert c.get('/api/v1/media/'+owned,headers=auth(2)).status_code==404
