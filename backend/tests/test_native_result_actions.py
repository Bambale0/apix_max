"""Real durable media POST -> signed native callback seams (all suppliers mocked)."""
from datetime import datetime, timedelta, timezone
import json
from sqlalchemy import select, func
import httpx
from fastapi.testclient import TestClient
from apix_max.app import Settings, create_app
from apix_max.db import GenerationJob, BotReply, BotFlowState, MediaObject, BotMediaImport, FeedPublication, LibraryPrompt
from apix_max.generation import GenerationService, GenerationInput, SubmitInput, ProviderOutcome
from apix_max.media import Output, MediaStore
from apix_max.wallet import Wallet
from apix_max.max_results import MaxResultTransport, request_result, materialize_once, drain_result_once
from test_foundation import TOKEN, SECRET
from test_bot_flow import callback, message, send, choose
from test_preprod import env, PNG


def test_image_media_post_has_native_actions_and_no_implicit_charge(env):
    from apix_max.native_result_actions import dedicated_flow
    store, uid, _, ctx = env
    Wallet(store).credit(uid, 'seed', 100000)
    settings = Settings(str(store.engine.url), TOKEN, 'test_max_bot', SECRET)
    flow = dedicated_flow(store, settings.bot_username, ctx, ('i.oneme.ru',))
    svc = GenerationService(store, enabled=True, route_scope=ctx.runtime.scope, owner_scope=uid)
    params = GenerationInput(model='nano-banana-3', prompt='synthetic own prompt', quality='1K', aspect_ratio='1:1')
    q = svc.quote(uid, 'image', params)
    jid = svc.submit(uid, 'image', SubmitInput(**params.model_dump(), request_key='result-image', quote_revision=q.revision, quoted_minor=q.cost_minor))['id']
    class Provider:
        def submit(self, **kw): return ProviderOutcome('done', media=(Output(PNG, 'x.png', 'image/png'),))
    assert svc.run_once(Provider())
    with store.transaction() as s: request_result(store, s, uid, jid)
    assert materialize_once(store, enabled=True) == 'materialized'
    sent = []
    def net(req):
        if req.url.path == '/uploads': return httpx.Response(200, json={'url':'https://uploads.example.invalid/file'})
        if req.url.host == 'uploads.example.invalid': return httpx.Response(200, json={'photos':{'id':{'token':'photo-token'}}})
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={'message':{'body':{'mid':'m'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(net)) as client:
        tr = MaxResultTransport(client, 'mock', upload_hosts={'image':['uploads.example.invalid']},enabled=True)
        assert drain_result_once(store,tr,enabled=True,flow=flow) == 'ready'
        assert drain_result_once(store,tr,enabled=True,flow=flow,now=datetime.now(timezone.utc)+timedelta(seconds=10)) == 'sent'
    assert sent[0]['attachments'][0] == {'type':'image','payload':{'token':'photo-token'}}
    keyboard=sent[0]['attachments'][1]; assert keyboard['type']=='inline_keyboard'
    buttons={b['text']:b for row in keyboard['payload']['buttons'] for b in row}
    assert {'✨ Ремикс','🔁 Ещё вариант','💅 Изменить образ','🎬 Оживить','📋 Скопировать промпт','📤 В ленту','📚 В библиотеку','⚙️ Настройки','🆕 Новая серия','🏠 Главное меню'}<=buttons.keys()
    initial=Wallet(store).balance(uid)
    with TestClient(create_app(settings,store,generation_enabled=True,bot_flows_enabled=True,bot_media_enabled=True,bot_delivery_enabled=True,preprod_context=ctx,manual_credit_test_enabled=True,preview_reference_hosts=('i.oneme.ru',),publication_enabled=True,library_enabled=True,repeat_enabled=True,trends_enabled=True)) as c:
        bot=store,uid,c
        event=callback(buttons['🔁 Ещё вариант']['payload'])
        repeat=send(bot,event)
        assert 'Восстановлены' in repeat['text'] and send(bot,event) is None
        with store.transaction() as s:
            assert s.scalar(select(func.count(GenerationJob.id)))==1
            assert s.scalar(select(BotReply).order_by(BotReply.id.desc())).callback_id is None
        assert Wallet(store).balance(uid)==initial
        # First reply is a new /messages POST, not /answers (edits media).
        from apix_max.worker import drain_once
        delivered=[]
        def reply_net(req):
            assert req.url.path=='/messages' and req.url.params['user_id']=='1'
            delivered.append(json.loads(req.content))
            return httpx.Response(200,json={'message':{'body':{'mid':'new-reply'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
        with httpx.Client(transport=httpx.MockTransport(reply_net)) as client:
            from apix_max.db import BotDispatchGate
            with store.transaction() as s:s.get(BotDispatchGate,1).not_before=datetime.now(timezone.utc)-timedelta(seconds=1)
            assert drain_once(store,client,token='mock',enabled=True)=='sent'
        assert len(delivered)==1 and 'Восстановлены' in delivered[0]['text']
        send(bot,message('/cancel'))
        assert send(bot,callback(buttons['✨ Ремикс']['payload'],uid=2)) is None
        remix=send(bot,callback(buttons['✨ Ремикс']['payload']))
        assert 'Ремикс' in remix['text'] and 'Генерация только после' in remix['text']
        entered=send(bot,message('Сделай свет теплее'))
        assert 'Проверить цену' in str(entered) and Wallet(store).balance(uid)==initial
        with store.transaction() as s:
            d=s.get(BotFlowState,uid).data
            assert d['result_confirm_required'] and d['input_mode']=='image'
            ref=s.scalar(select(BotMediaImport).where(BotMediaImport.draft_id==d['draft_id']))
            clone=ref.media_id
            assert s.get(MediaObject,clone).data==PNG and s.get(MediaObject,clone).purpose=='reference'
            assert s.scalar(select(func.count(GenerationJob.id)))==1
        quote=send(bot,callback(choose(entered,'Проверить цену')))
        assert 'Стоимость:' in quote['text'] and Wallet(store).balance(uid)==initial
        send(bot,message('/cancel'))
        styles=send(bot,callback(buttons['💅 Изменить образ']['payload']))
        assert {b['text'] for row in styles['attachments'][0]['payload']['buttons'] for b in row}>={'👗 Одежда','💇 Прическа','🎨 Цвет волос','💅 Ногти'}
        send(bot,callback(choose(styles,'🎨 Цвет волос')))
        styled=send(bot,message('медный блонд'))
        styled_quote=send(bot,callback(choose(styled,'Проверить цену')))
        assert 'Стоимость:' in styled_quote['text']
        with store.transaction() as s:
            d=s.get(BotFlowState,uid).data
            assert 'Change ONLY' in d['quote']['input']['prompt'] and 'медный блонд' in d['quote']['input']['prompt']
            assert s.scalar(select(func.count(GenerationJob.id)))==1
        send(bot,message('/cancel'))
        anim=send(bot,callback(buttons['🎬 Оживить']['payload']))
        assert 'Выберите проверенную видеомодель' in anim['text']
        send(bot,message('/cancel'))
        pub=send(bot,callback(buttons['📤 В ленту']['payload']))
        with store.transaction() as s:assert s.get(FeedPublication,jid) is None
        send(bot,callback(choose(pub,'✅ Опубликовать')))
        lib=send(bot,callback(buttons['📚 В библиотеку']['payload']))
        with store.transaction() as s:assert s.scalar(select(func.count(LibraryPrompt.id)))==0
        send(bot,callback(choose(lib,'✅ Отправить на модерацию')))
        with store.transaction() as s:
            assert s.get(FeedPublication,jid) is not None
            assert s.scalar(select(LibraryPrompt)).status=='pending'
            assert s.scalar(select(func.count(GenerationJob.id)))==1
            job=s.get(GenerationJob,jid);mid=job.result['media_ids'][0]
            # Current owner and current result must match. A deleted/reordered
            # part cannot be used even on an already sent keyboard.
            job.result={'media_ids':[]}
        prompt_callback=buttons['🔁 Ещё вариант']['payload'].replace(':again:',':prompt:')
        assert buttons['📋 Скопировать промпт']=={'type':'clipboard','text':'📋 Скопировать промпт','payload':'synthetic own prompt'}
        assert 'недоступны' in send(bot,callback(prompt_callback))['text']
        with store.transaction() as s:
            job=s.get(GenerationJob,jid);job.result={'media_ids':[mid]};job.repeat_source_id=jid
        protected=send(bot,callback(prompt_callback))
        assert 'synthetic own prompt' not in str(protected) and 'недоступны' in protected['text']
        from apix_max.native_result_actions import rows
        with store.transaction() as s:
            from apix_max.db import User
            protected_rows=rows(flow,s,s.get(User,uid),s.get(GenerationJob,jid),0,mid)
            labels={b['text'] for row in protected_rows for b in row}
            assert not ({'📋 Скопировать промпт','📋 Показать промпт','📚 В библиотеку','📤 В ленту','✨ Ремикс','💅 Изменить образ'}&labels)
            assert '🎬 Оживить' in labels
        assert Wallet(store).balance(uid)==initial


def test_video_actual_post_long_clipboard_and_new_prompt(tmp_path,env):
    import shutil,subprocess,pytest
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    from apix_max.native_result_actions import dedicated_flow
    store,uid,_,ctx=env;Wallet(store).credit(uid,'long',100000)
    settings=Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET)
    flow=dedicated_flow(store,settings.bot_username,ctx,('i.oneme.ru',))
    svc=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid)
    prompt=('текст 😃\n '*2300)[:20000]
    params=GenerationInput(model='happywan',prompt=prompt,duration=4,resolution='480p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',params)
    jid=svc.submit(uid,'video',SubmitInput(**params.model_dump(),request_key='long-video',quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    video=tmp_path/'video.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=4','-c:v','mpeg4','-y',str(video)],check=True,timeout=10)
    class Provider:
        def submit(self,**kw):return ProviderOutcome('done',media=(Output(video.read_bytes(),'video.mp4','video/mp4'),))
    assert svc.run_once(Provider())
    with store.transaction() as s:request_result(store,s,uid,jid)
    assert materialize_once(store,enabled=True)=='materialized'
    posted=[]
    def net(req):
        if req.url.path=='/uploads':return httpx.Response(200,json={'url':'https://uploads.example.invalid/file','token':'video-token'})
        if req.url.host=='uploads.example.invalid':return httpx.Response(200,content=b'<retval>1</retval>')
        posted.append(json.loads(req.content))
        return httpx.Response(200,json={'message':{'body':{'mid':'video'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(net)) as client:
        tr=MaxResultTransport(client,'mock',upload_hosts={'video':['uploads.example.invalid']},enabled=True)
        assert drain_result_once(store,tr,enabled=True,flow=flow)=='ready'
        assert drain_result_once(store,tr,enabled=True,flow=flow,now=datetime.now(timezone.utc)+timedelta(seconds=10))=='sent'
    assert posted[0]['attachments'][0]['type']=='video'
    buttons={b['text']:b for row in posted[0]['attachments'][1]['payload']['buttons'] for b in row}
    assert {'🔄 Ещё вариант','✏️ Новый промпт','⚙️ Изменить параметры','📋 Показать промпт','📤 В ленту','📚 В библиотеку','🏠 Главное меню'}<=buttons.keys()
    initial=Wallet(store).balance(uid)
    with TestClient(create_app(settings,store,generation_enabled=True,bot_flows_enabled=True,bot_media_enabled=True,bot_delivery_enabled=True,preprod_context=ctx,manual_credit_test_enabled=True,preview_reference_hosts=('i.oneme.ru',),publication_enabled=True,library_enabled=True,repeat_enabled=True,trends_enabled=True)) as c:
        bot=store,uid,c;payload=buttons['📋 Показать промпт']['payload'];copied=[]
        while payload:
            page=send(bot,callback(payload));bs=[b for row in page['attachments'][0]['payload']['buttons'] for b in row]
            clip=next(b['payload'] for b in bs if b['type']=='clipboard')
            assert len(clip.encode('utf-16-le'))//2<=1024
            copied.append(clip);payload=next((b['payload'] for b in bs if b['text']=='▶️'),None)
        assert ''.join(copied)==prompt and len(copied)>10
        new=send(bot,callback(buttons['✏️ Новый промпт']['payload']))
        assert 'Введите новый промпт' in new['text']
        with store.transaction() as s:
            d=s.get(BotFlowState,uid).data
            assert d['prompt']=='' and d['params']['duration']==4 and d['params']['resolution']=='480p'
        entered=send(bot,message('новый текст'))
        assert 'Проверить цену' in str(entered) and Wallet(store).balance(uid)==initial
        quote=send(bot,callback(choose(entered,'Проверить цену')))
        assert 'Стоимость:' in quote['text']
        with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)))==1
        send(bot,message('/cancel'))
        stale=buttons['🔄 Ещё вариант']['payload'].replace(':0:',':1:')
        assert 'недоступны' in send(bot,callback(stale))['text']
        assert Wallet(store).balance(uid)==initial
