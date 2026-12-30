from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,BotFlowState,GenerationJob,BotMediaImport,CatalogModel,MediaObject
from apix_max.wallet import Wallet
from apix_max.model_preview import reviewed_previews
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,choose,callback,message
from test_model_preview import labels

def state(store,uid):
    with store.transaction() as s:return s.get(BotFlowState,uid).data

def test_happywan_direct_editor_duration_long_prompt_and_reference_labels(tmp_path):
    url='sqlite:///'+str(tmp_path/'video.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    Wallet(store).credit(uid,'seed',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,uid,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        page=send(bot,message('/video'))
        assert {'HappyWan · Видео','✍️ Ролик по описанию','🖼 Оживить фото','🎞 Видео как референс','🧠 Все модели вручную'}<=set(labels(page))
        assert not any('Движение и камера'==x for x in labels(page))
        page=press(page,'HappyWan · Видео')
        assert {'PRO · референсы','Длительность · 5 с','Формат · 9:16','Звук: вкл.','Длинный промпт'}<=set(labels(page))
        old=choose(page,'Длительность · 5 с')
        page=press(page,'Длительность · 5 с');page=press(page,'+1 с')
        assert '✅ 6 с' in labels(page)
        page=press(page,'45 с')
        assert 'Кнопка устарела' in send(bot,callback(old))['text']
        page=press(page,'1080p');page=press(page,'Звук: вкл.')
        page=press(page,'Длинный промпт')
        for _ in range(4):page=send(bot,message('a'*3900))
        assert state(store,uid)['prompt'].count('a')==15600
        page=send(bot,message('b'*3900))
        assert state(store,uid)['prompt'].count('b')==3900
        refused=send(bot,message('c'*900))
        assert 'Лимит промпта' in refused['text'] and state(store,uid)['prompt'].count('c')==0
        page=press(refused,'✏️ Изменить промпт')
        page=send(bot,message('Сцена @Image 1 @Video 1 @Audio 1'))
        page=press(page,'📎 Референсы')
        for label in ('➕ Фото (слот)','➕ Видео (слот)','➕ Аудио (слот)'):page=press(page,label)
        assert all(m in page['text'] for m in ('@Image 1','@Video 1','@Audio 1','Файлов загружено: 0'))
        denied=press(page,'🎙 Обнулить аудиореференсы')
        assert 'ярлыки' in denied['text'] and state(store,uid)['planned_video_refs']['audio']==1
        page=press(denied,'← Назад')
        page=press(page,'✏️ Изменить промпт');page=send(bot,message('Сцена @Image 1 @Video 1'))
        page=press(page,'📎 Референсы');page=press(page,'🎙 Обнулить аудиореференсы')
        assert state(store,uid)['planned_video_refs']=={'image':1,'video':1}
        page=press(page,'← Назад')
        page=press(page,'Проверить настройки')
        assert 'Задача не создана' in page['text'] and 'Запустить' not in labels(page)
        assert 'Запуск в тестовом режиме закрыт' in send(bot,callback('apix:'+state(store,uid)['nonce']+':confirm'))['text']
        page=press(page,'🧠 Сменить модель');page=press(page,'🌱 Seedance 2.5')
        assert 'не подходят' in page['text'] and state(store,uid)['model']=='happywan'
        page=press(page,'← К задаче')
        page=press(page,'✏️ Изменить промпт');page=send(bot,message('Сцена @Image 1'))
        page=press(page,'📎 Референсы');page=press(page,'➖ Видео');page=press(page,'← Назад')
        page=press(page,'🧠 Сменить модель');page=press(page,'🌱 Seedance 2.5')
        assert state(store,uid)['model']=='bytedance/seedance-2-5' and state(store,uid)['planned_video_refs']=={'image':1}
        assert state(store,uid)['params']['duration']==5 and state(store,uid)['params']['resolution']=='1080p'
        assert 'Несовместимые параметры' in page['text'] and 'только фотореференсы' in page['text']
        page=press(page,'📎 Референсы')
        assert '➕ Видео (слот)' not in labels(page) and '➕ Аудио (слот)' not in labels(page)
        forged=send(bot,callback('apix:'+state(store,uid)['nonce']+':video_ref_add:audio'))
        assert 'не поддерживается' in forged['text']
        page=press(forged,'← Назад')
        page=send(bot,message('Подпись',attachments=[{'type':'audio','payload':{'url':'https://external.invalid/private','token':'private-token'}}]))
        assert 'файл не загружен' in page['text']
        assert 'external.invalid' not in str(state(store,uid)) and 'private-token' not in str(state(store,uid))
        assert Wallet(store).balance(uid)==1000
        with store.transaction() as s:
            for table in (GenerationJob,BotMediaImport,MediaObject):assert s.scalar(select(func.count()).select_from(table))==0
            assert s.scalar(select(func.count()).select_from(CatalogModel).where(CatalogModel.enabled.is_(True)))==0

def test_wan_requires_visual_kling_unsupported_routes_and_scenario_filter(tmp_path):
    url='sqlite:///'+str(tmp_path/'wan.db');store=Store(url);store.initialize_local_schema()
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,None,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        home=send(bot,message('/video'))
        selected=press(home,'🎞 Видео как референс')
        assert 'HappyWan' in labels(selected) and '🌱 Seedance 2.5' not in labels(selected)
        page=press(selected,'← К сценариям');page=press(page,'🧠 Все модели вручную')
        page=press(page,'🌊 Wan 3.0')
        assert '📐 Формат' not in labels(page) and '🔊 Звук' in labels(page)
        page=press(page,'📎 Референсы');page=press(page,'➕ Аудио (слот)');page=press(page,'← Назад')
        page=send(bot,message('Сцена @Audio 1'))
        page=press(page,'Проверить настройки')
        assert 'визуальный референс' in page['text']
        page=press(page,'📎 Референсы');page=press(page,'➕ Фото (слот)');page=press(page,'← Назад')
        page=press(page,'Проверить настройки')
        assert 'Задача не создана' in page['text']
        page=send(bot,message('/cancel'))
        page=send(bot,message('/video'));page=press(page,'🧠 Все модели вручную');page=press(page,'🎬 Kling 4')
        assert 'первый/последний кадры' in page['text']
        page=press(page,'📎 Референсы')
        assert '➕ Фото (слот)' in labels(page) and not any('Видео (слот)' in x or 'Аудио (слот)' in x or 'Первый кадр' in x for x in labels(page))

def test_every_video_model_exact_controls_and_no_job(tmp_path):
    url='sqlite:///'+str(tmp_path/'all-video.db');store=Store(url);store.initialize_local_schema()
    from apix_max.video_editor import options
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,None,c
        for row,spec in reviewed_previews():
            if row.kind!='video':continue
            menu=send(bot,message('/video'));menu=send(bot,callback(choose(menu,'🧠 Все модели вручную')))
            selected=next(b['payload'] for group in menu['attachments'][0]['payload']['buttons'] for b in group if b['payload'].endswith(':video_model:'+row.key))
            reply=send(bot,callback(selected))
            with store.transaction() as s:uid=s.scalar(select(BotFlowState.user_id))
            d=state(store,uid)
            assert d['model']==row.key and d['step']=='video_edit'
            assert 'Проверить настройки' in labels(reply) and 'Запустить' not in labels(reply)
            for field in ('duration','aspect_ratio','resolution','generate_audio','quality','count'):
                vals=options(spec,field,d['input_mode'],{})
                if vals:assert d['params'][field] in vals
                else:assert field not in d['params']
            send(bot,message('/cancel'))
        with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0

def test_legacy_video_preview_draft_is_migrated_without_prompt_or_settings_loss(tmp_path):
    from datetime import datetime,timezone
    url='sqlite:///'+str(tmp_path/'legacy-video.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(BotFlowState(user_id=uid,updated_at=datetime.now(timezone.utc),data={
            'kind':'video','preview':True,'step':'prompt','nonce':'legacy','model':'happywan','draft_id':'legacy-draft',
            'input_mode':'reference','prompt':'Старый промпт','params':{'duration':14,'aspect_ratio':'9:16','resolution':'1080p','generate_audio':False,'count':1}}))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,uid,c
        page=send(bot,message('/resume'))
        d=state(store,uid)
        assert d['video_editor'] and d['input_mode']=='reference' and d['planned_video_refs']=={} and d['draft_id']=='legacy-draft'
        assert d['prompt']=='Старый промпт' and d['params']=={'duration':14,'aspect_ratio':'9:16','resolution':'1080p','generate_audio':False,'count':1}
        assert 'Длительность · 14 с' in labels(page)
        foreign=send(bot,callback(choose(page,'Очистить промпт'),uid=2))
        assert 'Старый промпт' not in foreign['text'] and state(store,uid)['prompt']=='Старый промпт'


def test_max_long_paste_exact_twenty_thousand_and_overflow_blocks_quote(tmp_path):
    url='sqlite:///'+str(tmp_path/'paste.db');store=Store(url);store.initialize_local_schema()
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,None,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        page=press(send(bot,message('/video')),'HappyWan · Видео')
        page=press(page,'Длинный промпт')
        parts=['я'*3999+' ', '\n'+'б'*3999, 'в'*4000, 'г'*4000, 'д'*4000]
        for chunk in parts:page=send(bot,message(chunk))
        with store.transaction() as s:uid=s.scalar(select(BotFlowState.user_id))
        assert state(store,uid)['prompt']==''.join(parts)
        assert len(state(store,uid)['prompt'])==20000
        overflow=send(bot,message('лишнее'))
        assert 'Лимит промпта' in overflow['text'] and state(store,uid)['prompt']==''.join(parts)
        rejected=press(overflow,'Проверить настройки')
        assert 'Лимит промпта' in rejected['text'] and state(store,uid)['step']=='video_edit'
        page=press(rejected,'✏️ Изменить промпт');page=send(bot,message('Новое описание'))
        page=press(page,'Проверить настройки');assert 'Задача не создана' in page['text']
