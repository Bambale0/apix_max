from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,BotFlowState,GenerationJob,BotMediaImport,CatalogModel,MediaObject
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,choose,callback,message
from test_model_preview import labels

def state(store,uid):
    with store.transaction() as s:return s.get(BotFlowState,uid).data

def test_photo_composer_model_first_editable_contract_and_preserved_draft(tmp_path):
    url='sqlite:///'+str(tmp_path/'photo.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    Wallet(store).credit(uid,'seed',1000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,uid,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        page=send(bot,message('/photo'))
        assert labels(page)[:3]==['🍌 Nano Banana 3','🎨 Muse Image 2','🍌 Nano Banana Pro']
        assert 'Цена' not in page['text'] and 'Тестовый режим' in page['text']
        page=press(page,'🍌 Nano Banana 3')
        assert {'📐 Формат','💎 Качество','🔢 Количество','🔀 Режим','📎 Референсы','🧠 Сменить модель','📸 Промпт по фото','🎬 Промпт по видео'}<=set(labels(page))
        assert '1K' in page['text'] and '1:1' in page['text']
        stale=choose(page,'💎 Качество')
        page=press(page,'📐 Формат')
        assert '✅ 1:1' in labels(page)
        page=press(page,'16:9')
        assert 'Кнопка устарела' in send(bot,callback(stale))['text']
        page=press(page,'💎 Качество');page=press(page,'2K')
        page=press(page,'🔢 Количество');page=press(page,'4')
        page=send(bot,message('Описание героя'))
        page=send(bot,message('Стиль'))
        assert 'Описание героя\nСтиль' in page['text']
        page=press(page,'✏️ Изменить промпт')
        page=send(bot,message('Новый промпт'))
        assert 'Новый промпт' in page['text'] and 'Описание героя' not in page['text']
        page=send(bot,message('Подпись',attachments=[{'type':'image','payload':{'url':'https://external.invalid/private','token':'private-token'}}]))
        assert 'файл не загружен' in page['text'] and 'Подпись' in page['text']
        assert 'external.invalid' not in str(state(store,uid)) and 'private-token' not in str(state(store,uid))
        page=press(page,'📎 Референсы')
        for _ in range(5):page=press(page,'➕ Добавить тестовый слот')
        assert 'Тестовые слоты: 5/14' in page['text'] and 'Файлов загружено: 0' in page['text']
        page=press(page,'← Назад')
        assert 'Режим: По фото' in page['text']
        page=press(page,'🧠 Сменить модель')
        page=press(page,'🍌 Nano Banana Pro')
        assert 'меньше слотов' in page['text'] and state(store,uid)['model']=='nano-banana-3'
        page=press(page,'← К задаче')
        page=press(page,'📎 Референсы');page=press(page,'➖ Убрать последний слот');page=press(page,'← Назад')
        page=press(page,'🧠 Сменить модель');page=press(page,'🍌 Nano Banana Pro')
        d=state(store,uid)
        assert d['model']=='nano-banana-pro' and d['planned_refs']==4 and d['prompt']=='Новый промпт\nПодпись'
        assert d['params']=={'aspect_ratio':'16:9','quality':'2K','count':1} and 'Несовместимые параметры' in page['text']
        assert '🔢 Количество' not in labels(page)
        page=press(page,'🔀 Режим');page=press(page,'По описанию')
        assert 'Сначала уберите тестовые слоты' in page['text']
        page=press(page,'← Назад')
        before=state(store,uid)
        page=press(page,'📸 Промпт по фото')
        assert 'Выберите модель' in page['text'] and '← К задаче фото' in labels(page)
        # Model selection and return from analysis retain the exact photo draft.
        model=next(l for l in labels(page) if l!='← К задаче фото' and l!='Открыть студию')
        page=press(page,model)
        page=press(page,'← К задаче фото')
        after=state(store,uid)
        for key in ('model','prompt','params','planned_refs','draft_id'):assert after[key]==before[key]
        page=press(page,'Проверить настройки')
        assert 'Задача не создана' in page['text'] and 'Запустить' not in labels(page)
        denied=send(bot,callback('apix:'+state(store,uid)['nonce']+':confirm'))
        assert 'Запуск в тестовом режиме закрыт' in denied['text']
        page=press(page,'📎 Референсы');page=press(page,'Очистить слоты');page=press(page,'← Назад')
        page=press(page,'🍌 nana banano · быстрый режим')
        assert '✅ Pro' in labels(page) and 'Banana 2' in labels(page) and 'Nano Banana 2.1' in labels(page)
        assert not any('ВИП' in l for l in labels(page))
        page=press(page,'Nano Banana 2.1')
        page=press(page,'4K')
        assert state(store,uid)['model']=='nano-banana-2.1' and state(store,uid)['params']['quality']=='4K'
        page=send(bot,message('/resume'))
        assert 'Новый промпт' in page['text'] and 'Nano Banana 2.1' in page['text']
        page=press(page,'🧠 Сменить модель')
        denied=send(bot,callback('apix:'+state(store,uid)['nonce']+':photo_model:kie-private-model'))
        assert 'Модель перестала быть доступна' in denied['text']
        assert Wallet(store).balance(uid)==1000
        with store.transaction() as s:
            for table in (GenerationJob,BotMediaImport,MediaObject):assert s.scalar(select(func.count()).select_from(table))==0
            assert s.scalar(select(func.count()).select_from(CatalogModel).where(CatalogModel.enabled.is_(True)))==0

def test_legacy_photo_wizard_resume_and_actor_isolation(tmp_path):
    url='sqlite:///'+str(tmp_path/'old.db');store=Store(url);store.initialize_local_schema()
    from datetime import datetime,timezone
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(BotFlowState(user_id=uid,updated_at=datetime.now(timezone.utc),data={
            'step':'prompt','preview':True,'kind':'image','model':'nano-banana-3','nonce':'legacy',
            'input_mode':'reference','prompt':'Старый черновик','params':{'aspect_ratio':'9:16','quality':'4K','count':3},'draft_id':'legacy-draft'}))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,uid,c
        page=send(bot,message('/resume'))
        assert 'Старый черновик' in page['text']
        d=state(store,uid)
        assert d['photo_editor'] is True and d['input_mode']=='image' and d['planned_refs']==0 and d['draft_id']=='legacy-draft'
        assert d['params']=={'aspect_ratio':'9:16','quality':'4K','count':3}
        foreign=send(bot,callback(choose(page,'Очистить промпт'),uid=2))
        assert 'Старый черновик' not in foreign['text']
        assert state(store,uid)['prompt']=='Старый черновик'

def test_every_reviewed_photo_route_has_exact_editable_options(tmp_path):
    from apix_max.model_preview import reviewed_previews
    from apix_max.photo_editor import ref_limit
    url='sqlite:///'+str(tmp_path/'all-models.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot=store,uid,c
        for row,spec in reviewed_previews():
            if row.kind!='image':continue
            menu=send(bot,message('/photo'))
            selected=next(b['payload'] for group in menu['attachments'][0]['payload']['buttons'] for b in group if b['payload'].endswith(':photo_model:'+row.key))
            reply=send(bot,callback(selected))
            d=state(store,uid)
            assert d['model']==row.key and d['input_mode'] in spec.modes and d['step']=='photo_edit'
            assert 'Проверить настройки' in labels(reply) and 'Запустить' not in labels(reply)
            assert str(ref_limit(spec)) in reply['text']
            mode=d['input_mode']
            for field,label,options in [('aspect_ratio','📐 Формат',spec.options_for('aspect_ratio',mode,0)),('quality','💎 Качество',spec.options_for('quality',mode,0)),('count','🔢 Количество',spec.counts)]:
                assert (label in labels(reply))==(bool(options) and (field!='count' or len(options)>1))
                if options:assert d['params'][field] in options
            send(bot,message('/cancel'))
        assert Wallet(store).balance(uid)==0
