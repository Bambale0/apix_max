from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,GenerationJob,BotFlowState,BotMediaImport
from apix_max.generation import GenerationService,ProviderOutcome
from apix_max.image_candidates import reviewed_image_candidates
from apix_max.media import MediaStore,Output
from apix_max.wallet import Wallet
from apix_max.pinterest import MODEL,matched_ratio
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message
from test_generation import MockProvider,SAMPLE
import pytest


def test_pinterest_configuration_preview_is_auth_only_and_closed(tmp_path):
    url='sqlite:///'+str(tmp_path/'preview-pinterest.db')
    store=Store(url);store.initialize_local_schema()
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        assert c.get('/api/v1/services/pinterest').status_code==401
        info=c.get('/api/v1/services/pinterest',headers=auth(1)).json()
        assert info['model']=='nano-banana-pro' and info['quality']=='2K'
        assert info['preview_only'] and not info['available'] and info['price_credits'] is None
        assert info['reference_limit']==4 and info['max_identity_angles']==2
        data={'reference_ids':['one','two'],'height_cm':170,'weight_kg':65}
        assert c.post('/api/v1/services/pinterest/quote',headers=auth(1),json=data).status_code==503
        assert c.post('/api/v1/services/pinterest/run',headers=auth(1),json={**data,'confirmed':True,'quote_revision':1,'quoted_minor':1,'idempotency_key':'preview-only'}).status_code==503
        uid=c.get('/api/v1/me',headers=auth(1)).json()['id']
        assert c.get('/api/v1/me',headers=auth(1)).json()['pinterest_preview']
        bot=store,uid,c
        home=send(bot,message('/menu'))
        start=send(bot,callback(choose(home,'📌 Pinterest')))
        assert 'РЕФЕРЕНС' in start['text'] and 'Загрузка файлов и платный запуск закрыты' in start['text']
        assert any(b.get('payload')=='section_pinterest' for r in start['attachments'][0]['payload']['buttons'] for b in r)
        attach=send(bot,message('caption',attachments=[{'type':'image','payload':{'url':'https://external.invalid/private-image'}}]))
        assert 'Файл не загружен' in attach['text'] and 'external.invalid' not in str(attach)
        identity=send(bot,callback(choose(attach,'Пропустить загрузку (тест)')))
        assert 'ТЫ' in identity['text']
        extra=send(bot,callback(choose(identity,'Пропустить загрузку (тест)')))
        assert 'До 2 фото' in extra['text']
        height=send(bot,callback(choose(extra,'➡️ Продолжить')))
        assert '120 до 230' in height['text']
        assert 'Введите целое число' in send(bot,message('119'))['text']
        weight=send(bot,message('170'));assert '30 до 250' in weight['text']
        assert 'Введите целое число' in send(bot,message('65.5'))['text']
        review=send(bot,message('65'));assert 'Рост: 170 см' in review['text'] and 'Вес: 65 кг' in review['text']
        assert 'РЕФЕРЕНС: не загружен' in review['text'] and 'Тариф не рассчитан' in review['text']
        with store.transaction() as s:
            d=s.get(BotFlowState,uid).data;nonce=d['nonce']
            assert 'reference_ids' not in d and 'external.invalid' not in str(d)
            assert s.scalar(select(func.count(BotMediaImport.id)))==0
        assert 'Запуск в тестовом режиме закрыт' in send(bot,callback('apix:'+nonce+':confirm'))['text']
        assert c.get('/api/v1/me',headers=auth(1)).json()['credits']==0
        with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)))==0
    with TestClient(create_app(settings,store)) as c:
        assert c.get('/api/v1/services/pinterest',headers=auth(1)).status_code==404


def test_pinterest_synthetic_recipe_owner_order_price_and_privacy(tmp_path):
    url='sqlite:///'+str(tmp_path/'local-pinterest.db');store=Store(url);store.initialize_local_schema()
    _,shape,route=reviewed_image_candidates()[MODEL]
    prices={quality:200 if quality=="2K" else 100 for quality in shape.quality}
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'A','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'B','',None,'ru')).id
        s.add(CatalogModel(key=MODEL,kind='image',enabled=True,revision=1,contract={
            'display_name':'Nano Banana Pro','credits_minor':100,'credits':1,'generation':{**shape.model_dump(),'quality_price_minor':prices}}))
    wallet=Wallet(store);wallet.credit(a,'seed',1000);wallet.credit(b,'seed',1000)
    media=MediaStore(store)
    # Header-only synthetic fixture matches 16:9 without decoding/external upload.
    scene=b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR'+(1600).to_bytes(4,'big')+(900).to_bytes(4,'big')+b'\x00'*9
    refs=[media.create_reference(a,Output(x,f'{i}.png','image/png'))['id'] for i,x in enumerate([scene,SAMPLE+b'A',SAMPLE+b'B',SAMPLE+b'C',SAMPLE+b'D'])]
    foreign=media.create_reference(b,Output(SAMPLE+b'F','foreign.png','image/png'))['id']
    recipe='PRIVATE QA RECIPE. Image 1 is scene; Image 2 is identity; later images are identity evidence. Measurements: {{PINTEREST_MEASUREMENTS}}.'
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    assert matched_ratio(scene,'image/png',shape.aspect_ratio)=='16:9'
    with pytest.raises(ValueError,match='synthetic local'):
        create_app(settings,store,generation_enabled=True,pinterest_enabled=True,pinterest_private_recipe=recipe)
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True,pinterest_enabled=True,
                               pinterest_private_recipe=recipe,publication_enabled=True,library_enabled=True,repeat_enabled=True,bot_flows_enabled=True)) as c:
        info=c.get('/api/v1/services/pinterest',headers=auth(1)).json()
        assert info['available'] and not info['preview_only'] and info['price_credits']==2
        assert recipe not in str(info)
        data={'reference_ids':refs[:4],'height_cm':168,'weight_kg':57}
        assert c.post('/api/v1/services/pinterest/quote',headers=auth(1),json={**data,'reference_ids':[refs[0],foreign]}).status_code==422
        assert c.post('/api/v1/services/pinterest/quote',headers=auth(1),json={**data,'reference_ids':[refs[0],refs[0]]}).status_code==422
        assert c.post('/api/v1/services/pinterest/quote',headers=auth(1),json={**data,'reference_ids':refs}).status_code==422
        assert c.post('/api/v1/services/pinterest/quote',headers=auth(1),json={**data,'height_cm':168.5}).status_code==422
        q=c.post('/api/v1/services/pinterest/quote',headers=auth(1),json=data).json()
        assert q['cost_minor']==200 and q['can_run']
        req={**data,'idempotency_key':'pinterest-synthetic-run','quote_revision':q['quote_revision'],'quoted_minor':q['cost_minor'],'confirmed':True}
        assert c.post('/api/v1/services/pinterest/run',headers=auth(1),json={**req,'confirmed':False}).status_code==422
        assert c.post('/api/v1/services/pinterest/run',headers=auth(1),json={**req,'quoted_minor':100}).status_code==409
        r=c.post('/api/v1/services/pinterest/run',headers=auth(1),json=req);assert r.status_code==202,r.text
        task=r.json()['task'];jid=task['id']
        assert task['prompt_hidden'] and task['prompt'] is None and task['service_id']=='pinterest'
        assert recipe not in str(task) and all(ref not in str(task) for ref in refs)
        assert c.post('/api/v1/services/pinterest/run',headers=auth(1),json=req).json()['task']['id']==jid
        assert c.post('/api/v1/services/pinterest/run',headers=auth(1),json={**req,'weight_kg':58}).status_code==409
        assert wallet.balance(a)==800
        with store.transaction() as s:
            row=s.get(GenerationJob,jid)
            assert row.payload['reference_ids']==refs[:4] and row.payload['reference_roles']==['scene','identity','identity_evidence','identity_evidence']
            assert row.payload['aspect_ratio']=='16:9' and row.payload['quality']=='2K'
            assert 'height 168 cm, weight 57 kg' in row.payload['prompt']
            assert row.repeat_source_id is None and row.trend_source_id is None
        mock=MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),)))
        assert GenerationService(store,enabled=True).run_once(mock)
        assert mock.calls[0]['payload']['reference_ids']==refs[:4]
        history=c.get('/api/v1/history',headers=auth(1)).json()
        assert history[0]['prompt_hidden'] and recipe not in str(history)
        assert c.get(f'/api/v1/generations/{jid}/own-recipe',headers=auth(1)).status_code==404
        assert c.post(f'/api/v1/generations/{jid}/share-library',headers=auth(1)).status_code==422
        assert c.post(f'/api/web/feed/generations/{jid}/publish',headers=auth(1)).status_code==200
        item=c.get(f'/api/v1/feed/{jid}',headers=auth(2)).json()
        assert item['prompt_hidden'] and not item['repeat_available'] and recipe not in str(item)
        assert c.get(f'/api/v1/feed/{jid}/repeat-plan',headers=auth(2)).status_code==404
        with store.transaction() as s:assert s.scalar(select(func.count(GenerationJob.id)))==1


def test_native_language_is_persisted_and_does_not_change_other_actor(tmp_path):
    url='sqlite:///'+str(tmp_path/'lang.db');store=Store(url);store.initialize_local_schema()
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True)) as c:
        bot=store,None,c
        r=send(bot,message('/settings',uid=1))
        assert '⚙️' in r['text'] and '✅ 🇷🇺 Русский' in str(r)
        en=send(bot,callback(choose(r,'🇬🇧 English'),uid=1))
        assert 'Settings' in en['text'] and '✅ 🇬🇧 English' in str(en)
        assert c.get('/api/v1/me',headers=auth(1)).json()['language']=='en'
        home=send(bot,message('/menu',uid=1))
        assert '✨ Create' in str(home)
        create=send(bot,callback(choose(home,'✨ Create'),uid=1))
        assert 'What are we creating?' in create['text']
        assert '⚙️' in send(bot,message('/settings',uid=2))['text']
        assert c.get('/api/v1/me',headers=auth(2)).json()['language']=='ru'
        assert c.post('/api/v1/settings/language',headers=auth(1),json={'language':'ru'}).status_code==200
        assert '✨ Создать' in str(send(bot,message('/menu',uid=1)))
