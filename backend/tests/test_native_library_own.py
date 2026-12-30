"""Actual MAX webhook regressions for native library search/submit and immutable own reuse."""
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.db import GenerationJob,LibraryPrompt,BotFlowState,BotMediaImport,MediaObject,CatalogModel
from apix_max.library import LibraryService,PromptSubmission,Review
from apix_max.generation import GenerationInput
from apix_max.media import MediaStore,Output
from apix_max.wallet import Wallet
from test_generation import env as library_env,SAMPLE
from test_preprod import env as preprod_env,PNG
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message,rows


def test_native_library_search_and_arbitrary_moderated_submission(library_env):
    url,store,svc,w,a,b=library_env
    service=LibraryService(store,enabled=True);service.grant_local_moderator(2)
    pub=service.submit(a,PromptSubmission(title='Красивый КОТ',description='Public description',
        prompt_text='Public prompt text',model='synthetic-image',consent=True),None)['id']
    hidden=service.submit(a,PromptSubmission(title='Кот скрытый',description='Private',
        prompt_text='Private text secret',model='synthetic-image',consent=True),None)['id']
    service.review(b,pub,'approve',Review())
    before=w.balance(a),w.balance(b)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,
        synthetic_model_catalog=True,library_enabled=True,bot_flows_enabled=True)) as c:
        bot=store,b,c
        home=send(bot,message('/library',uid=2))
        search=send(bot,callback(choose(home,'🔎 Поиск'),uid=2))
        result=send(bot,message('кот',uid=2))
        assert 'Красивый КОТ' in str(result) and 'Кот скрытый' not in str(result)
        # Literal wildcard strings cannot become a broad unrestricted search.
        empty=send(bot,message('%_',uid=2));assert 'Ничего не найдено' in empty['text']
        result=send(bot,message('КоТ',uid=2))
        card=send(bot,callback(choose(result,'📌 Красивый КОТ'),uid=2))
        assert choose(card,'Использовать в чате')
        # Active generation cannot be displaced by library submission.
        send(bot,message('/photo',uid=2));home=send(bot,message('/library',uid=2))
        assert 'черновик' in send(bot,callback(choose(home,'➕ Добавить свой в чате'),uid=2))['text'].lower()
        send(bot,message('/cancel',uid=2));home=send(bot,message('/library',uid=2))
        models=send(bot,callback(choose(home,'➕ Добавить свой в чате'),uid=2))
        choice=next(b['payload'] for row in rows(models) for b in row if b['type']=='callback' and 'synthetic-image' in b['text'].lower())
        assert 'название' in send(bot,callback(choice,uid=2))['text'].lower()
        send(bot,message('Мой новый промпт',uid=2))
        send(bot,message('Описание работы',uid=2))
        send(bot,message('Текст моего промпта без референсов',uid=2))
        preview=send(bot,message('Фото, Кот',uid=2))
        assert 'Текст моего промпта' in preview['text'] and 'модерацию' in preview['text']
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(LibraryPrompt))==2
        confirm=choose(preview,'✅ Отправить на модерацию')
        assert 'недоступна' in send(bot,callback(confirm,uid=1))['text'].lower()
        published=send(bot,callback(confirm,uid=2))
        assert 'На модерации' in published['text']
        assert 'недоступна' in send(bot,callback(confirm,uid=2))['text'].lower()
        with store.transaction() as s:
            row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.title=='Мой новый промпт'))
            assert row.status=='pending' and row.user_id==b and row.cover_media_id is None
            assert row.prompt_text=='Текст моего промпта без референсов'
            assert s.scalar(select(func.count()).select_from(LibraryPrompt))==3
            assert s.scalar(select(func.count()).select_from(GenerationJob))==0
        assert 'Мой новый промпт' not in str(c.get('/api/v1/prompts',headers=auth(1)).json())
    assert (w.balance(a),w.balance(b))==before


def test_native_own_recipe_borrows_ordered_references_without_deleting_history(preprod_env):
    store,uid,c,ctx=preprod_env;bot=store,uid,c
    media=MediaStore(store);ref=media.create_reference(uid,Output(PNG,'old.png','image/png'))['id']
    # Make the actual previously accepted model/input card, with duplicated slots.
    with store.transaction() as s:
        row=s.get(CatalogModel,'nano-banana-3');cfg=row.contract['generation']
        value=GenerationInput(model=row.key,prompt='Мой собственный исторический промпт',mode='image',
            count=1,quality='1K',aspect_ratio='1:1',reference_ids=[ref,ref])
        job=GenerationJob(user_id=uid,request_key=uuid4().hex,request_hash='0'*64,kind='image',
            model_key=row.key,catalog_revision=row.revision,cost_minor=100,payload=value.model_dump(),status='done',result={})
        s.add(job);s.flush();jid=job.id
    before=Wallet(store).balance(uid)
    card=send(bot,message('/status '+str(jid)))
    restore=choose(card,'Восстановить в чате')
    assert send(bot,callback(restore,uid=2)) is None
    opened=send(bot,callback(restore));assert 'исторический' in opened['text']
    with store.transaction() as s:
        d=s.get(BotFlowState,uid).data
        imports=s.scalars(select(BotMediaImport).where(BotMediaImport.draft_id==d['draft_id']).order_by(BotMediaImport.ordinal)).all()
        assert [x.media_id for x in imports]==[ref,ref]
        assert all(x.source['borrowed_owned_reference'] is True and x.status=='done' for x in imports)
        assert s.scalar(select(func.count()).select_from(MediaObject))==1
    # Cancel via /cancel, then restore and clear all attached refs.
    send(bot,message('/cancel'))
    assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==PNG
    opened=send(bot,callback(restore))
    refs=send(bot,callback(choose(opened,'📎 Референсы')))
    clear=next(b['payload'] for row in rows(refs) for b in row if b.get('payload','').endswith(':photo_ref_clear'))
    send(bot,callback(clear));assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==PNG
    send(bot,message('/cancel'))
    opened=send(bot,callback(restore))
    refs=send(bot,callback(choose(opened,'📎 Референсы')))
    send(bot,callback(choose(refs,'➖ Убрать последнее фото')))
    assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==PNG
    send(bot,message('/cancel'))
    opened=send(bot,callback(restore));quote=send(bot,callback(choose(opened,'Проверить цену')))
    assert 'Стоимость:' in quote['text'] and Wallet(store).balance(uid)==before
    send(bot,callback(choose(quote,'Отменить черновик')))
    assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==PNG
    opened=send(bot,callback(restore));send(bot,callback(choose(opened,'Отменить черновик')))
    assert c.get('/api/v1/media/'+ref,headers=auth(1)).content==PNG
    with store.transaction() as s:
        assert s.get(GenerationJob,jid).payload['reference_ids']==[ref,ref]
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
        assert s.scalar(select(func.count()).select_from(MediaObject))==1
        s.get(GenerationJob,jid).repeat_source_id=jid
    assert 'недоступ' in send(bot,callback(restore))['text'].lower()
    assert Wallet(store).balance(uid)==before


def test_native_own_happywan_clear_audio_keeps_historical_audio_and_order(preprod_env):
    import io,wave
    store,uid,c,ctx=preprod_env;bot=store,uid,c;media=MediaStore(store)
    pic=media.create_reference(uid,Output(PNG,'old.png','image/png'))['id']
    track=io.BytesIO()
    with wave.open(track,'wb') as sound:
        sound.setnchannels(1);sound.setsampwidth(2);sound.setframerate(8000);sound.writeframes(b'\x00'*(6*8000*2))
    audio=track.getvalue();aid=media.create_reference(uid,Output(audio,'old.wav','audio/wav'))['id']
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan')
        value=GenerationInput(model=row.key,prompt='Мои собственные материалы',mode='image',count=1,
            duration=5,resolution='480p',aspect_ratio='9:16',generate_audio=True,reference_ids=[pic,aid])
        job=GenerationJob(user_id=uid,request_key=uuid4().hex,request_hash='0'*64,kind='video',
            model_key=row.key,catalog_revision=row.revision,cost_minor=1000,payload=value.model_dump(),status='done',result={})
        s.add(job);s.flush();jid=job.id
    before=Wallet(store).balance(uid)
    restore=choose(send(bot,message('/status '+str(jid))),'Восстановить в чате')
    opened=send(bot,callback(restore));assert 'материалы' in opened['text']
    refs=send(bot,callback(choose(opened,'📎 Референсы')))
    send(bot,callback(choose(refs,'🎙 Обнулить аудиореференсы')))
    with store.transaction() as s:
        d=s.get(BotFlowState,uid).data
        imports=s.scalars(select(BotMediaImport).where(BotMediaImport.draft_id==d['draft_id'],BotMediaImport.status=='done')).all()
        assert [x.media_id for x in imports]==[pic]
    assert c.get('/api/v1/media/'+aid,headers=auth(1)).content==audio
    send(bot,message('/cancel'))
    assert c.get('/api/v1/media/'+pic,headers=auth(1)).content==PNG
    with store.transaction() as s:
        assert s.get(GenerationJob,jid).payload['reference_ids']==[pic,aid]
        # An incompatible historical input must never be silently reordered.
        row=s.get(GenerationJob,jid);row.payload={**row.payload,'reference_ids':[aid,pic]}
    rejected=send(bot,callback(restore));assert 'недоступен' in rejected['text']
    with store.transaction() as s:
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
        assert s.scalar(select(func.count()).select_from(MediaObject))==2
        assert s.scalar(select(func.count()).select_from(BotMediaImport).where(BotMediaImport.status=='done'))==0
    assert Wallet(store).balance(uid)==before
