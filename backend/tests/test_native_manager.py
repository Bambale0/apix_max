from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.db import CatalogModel,CuratedTrend,PaymentBinding,CreditPlan,PaymentConfigChange,PaymentInvoice
from apix_max.trends import TrendService,TrendDraft
from apix_max.payment_admin import PaymentAdmin
from apix_max.payment_runtime import TbankRuntime
from test_tbank import CONTEXT,HOSTS
from test_foundation import TOKEN,SECRET
from test_generation import env
from test_bot_flow import send,choose,callback,message

def test_native_trend_manager_edit_model_and_publish_explicit_revision(env):
    url,store,svc,w,a,b=env
    trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    with store.transaction() as s:
        original=s.get(CatalogModel,'synthetic-image')
        s.add(CatalogModel(key='another-image',kind='image',enabled=True,revision=1,contract={**original.contract,'display_name':'Другой QA'}))
    row=trends.create(a,TrendDraft(title='Private title',category='Folder',kind='image',model='synthetic-image',prompt='PRIVATE ORIGINAL',reference_slots=[]))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,trends_enabled=True,generation_enabled=True,bot_flows_enabled=True,synthetic_model_catalog=True)) as c:
        bot=store,a,c
        admin=send(bot,message('/admin'))
        assert 'Доступ ограничен' in send(bot,callback('apix:manage:trends:list:0',uid=2))['text']
        listing=send(bot,callback(choose(admin,'👑 Тренды')))
        card=send(bot,callback(choose(listing,'#'+str(row['id'])+' Private title')))
        draft=send(bot,callback(choose(card,'Редактировать')))
        models=send(bot,callback(choose(draft,'Сменить модель')))
        changed=send(bot,callback(choose(models,'Другой QA')))
        preview=send(bot,callback(choose(changed,'Проверить и сохранить')))
        confirm=choose(preview,'✅ Подтвердить')
        with store.transaction() as s:assert s.get(CuratedTrend,row['id']).model_key=='synthetic-image'
        assert 'устарела' in send(bot,callback(confirm,uid=2))['text']
        assert 'сохранён' in send(bot,callback(confirm))['text']
        with store.transaction() as s:
            saved=s.get(CuratedTrend,row['id'])
            assert saved.model_key=='another-image' and saved.recipe['prompt']=='PRIVATE ORIGINAL' and saved.revision==2
        send(bot,callback(confirm))
        with store.transaction() as s:assert s.get(CuratedTrend,row['id']).revision==2
        card=send(bot,callback('apix:manage:trends:view:'+str(row['id'])))
        preview=send(bot,callback(choose(card,'Опубликовать')))
        confirm=choose(preview,'✅ Подтвердить')
        with store.transaction() as s:assert s.get(CuratedTrend,row['id']).status=='draft'
        assert 'опубликован' in send(bot,callback(confirm))['text']
        with store.transaction() as s:assert s.get(CuratedTrend,row['id']).status=='published'

def test_native_tbank_plan_edit_keeps_binding_and_no_invoice(env):
    url,store,svc,w,a,b=env
    admin=PaymentAdmin(store,enabled=True,merchant_ref='mock-bank',allow_activation=True,provider='tbank');admin.grant_local(1)
    binding_id=str(uuid4())
    with store.transaction() as s:
        plan=CreditPlan(key='qa-15',label='QA 15',credits_minor=1500,price_rub_minor=15000,enabled=True,position=1)
        s.add(plan);s.flush();key=plan.key
        s.add(PaymentBinding(plan_key=key,provider='tbank',merchant_ref='mock-bank',offer_id=binding_id,product_name='Synthetic product',offer_name='Synthetic offer',enabled=True))
    runtime=TbankRuntime('mock-bank',HOSTS,CONTEXT,True,True,True,True)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,synthetic_model_catalog=True,tbank_runtime=runtime)) as c:
        bot=store,a,c
        admin_page=send(bot,message('/admin'))
        assert 'Доступ ограничен' in send(bot,callback('apix:manage:tbank:list:0',uid=2))['text']
        page=send(bot,callback(choose(admin_page,'💳 Пакеты Т-Банка')))
        payload=next(bt['payload'] for lines in page['attachments'][0]['payload']['buttons'] for bt in lines if bt.get('payload','').startswith('apix:manage:tbank:view:'))
        detail=send(bot,callback(payload))
        assert binding_id not in str(detail) and 'mock-bank' not in str(detail)
        edit=send(bot,callback(choose(detail,'Изменить сумму')))
        preview=send(bot,message('15 170.50'))
        confirm=choose(preview,'✅ Подтвердить')
        assert 'устарела' in send(bot,callback(confirm,uid=2))['text']
        assert 'сохранён' in send(bot,callback(confirm))['text']
        send(bot,callback(confirm))
        with store.transaction() as s:
            plan=s.get(CreditPlan,key)
            binding=s.scalar(select(PaymentBinding).where(PaymentBinding.plan_key==key,PaymentBinding.provider=='tbank'))
            assert plan.credits_minor==1500 and plan.price_rub_minor==17050 and binding.enabled and binding.offer_id==binding_id and binding.merchant_ref=='mock-bank'
            assert s.scalar(select(func.count(PaymentConfigChange.id)))==1
            assert s.scalar(select(func.count(PaymentInvoice.id)))==0

def test_native_trend_create_with_owner_cover_and_stale_edit(env):
    url,store,svc,w,a,b=env
    from apix_max.media import MediaStore,Output
    from test_generation import SAMPLE
    from apix_max.trends import TrendChange
    media=MediaStore(store)
    own=media.create_reference(a,Output(SAMPLE,'owner-cover.png','image/png'))['id']
    media.create_reference(b,Output(SAMPLE,'foreign-cover.png','image/png'))
    trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,trends_enabled=True,generation_enabled=True,bot_flows_enabled=True,synthetic_model_catalog=True)) as c:
        bot=store,a,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        page=press(send(bot,message('/admin')),'👑 Тренды')
        page=press(page,'Новый фото-тренд')
        for field,value in [('Название','New QA'),('Категория','QA'),('Описание','Description')]:
            page=press(page,field);page=send(bot,message(value))
        page=press(page,'Промпт')
        page=send(bot,message('exact first '))
        page=send(bot,message(' second part'))
        page=press(page,'Готово')
        page=press(page,'Сменить модель')
        page=press(page,'synthetic-image')
        page=press(page,'Обложка')
        assert 'foreign-cover' not in str(page)
        pick=next(x['text'] for row in page['attachments'][0]['payload']['buttons'] for x in row if x['text'].startswith('owner-cover'))
        page=press(page,pick)
        preview=press(page,'Проверить и сохранить')
        prompt=press(preview,'Прочитать промпт')
        assert 'exact first  second part' in prompt['text']
        preview=press(prompt,'Назад к подтверждению')
        assert 'сохранён' in press(preview,'✅ Подтвердить')['text']
        with store.transaction() as s:
            row=s.scalar(select(CuratedTrend))
            assert row.cover_id==own and row.status=='draft' and row.recipe['prompt']=='exact first  second part'
            ident=row.id;data={k:v for k,v in trends._admin_view(row).items() if k in TrendDraft.model_fields}
        detail=send(bot,callback(f'apix:manage:trends:view:{ident}'))
        draft=press(detail,'Редактировать')
        preview=press(draft,'Проверить и сохранить')
        trends.edit(a,ident,TrendChange(**{**data,'title':'Concurrent edit'},expected_revision=1))
        assert 'изменились' in press(preview,'✅ Подтвердить')['text']
        with store.transaction() as s:assert s.get(CuratedTrend,ident).title=='Concurrent edit'

def test_native_management_closed_outside_explicit_preprod_or_synthetic(env):
    url,store,svc,w,a,b=env
    TrendService(store,svc,enabled=True).grant_local_manager(1)
    PaymentAdmin(store,enabled=True,merchant_ref='mock-bank',provider='tbank').grant_local(1)
    runtime=TbankRuntime('mock-bank',HOSTS,CONTEXT,False,False,False,True)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,trends_enabled=True,bot_flows_enabled=True,tbank_runtime=runtime)) as c:
        bot=store,a,c
        assert 'Доступ ограничен' in send(bot,callback('apix:manage:trends:list:0'))['text']
        assert 'Доступ ограничен' in send(bot,callback('apix:manage:tbank:list:0'))['text']

from test_preprod import env as preprod_env

def test_native_manager_real_preprod_scope_remains_owner_only(preprod_env):
    store,uid,_,ctx=preprod_env
    from apix_max.auth import Identity
    from apix_max.db import TrendManager,PaymentAdminRole
    with store.transaction() as s:
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        for actor in (uid,other):
            s.add(TrendManager(user_id=actor));s.add(PaymentAdminRole(user_id=actor))
    runtime=TbankRuntime('mock-bank',HOSTS,CONTEXT,False,False,False,True)
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               preprod_context=ctx,trends_enabled=True,tbank_runtime=runtime,manual_credit_test_enabled=True)) as c:
        bot=store,uid,c
        owner=send(bot,message('/admin'))
        assert '👑 Тренды' in str(owner) and 'Пакеты Т-Банка' in str(owner)
        assert send(bot,message('/admin',uid=2)) is None
        assert send(bot,callback('apix:manage:tbank:list:0',uid=2)) is None
        assert send(bot,callback('apix:manage:trends:list:0',uid=2)) is None

def test_native_incompatible_model_never_changes_original(env):
    url,store,svc,w,a,b=env
    trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    with store.transaction() as s:
        old=s.get(CatalogModel,'synthetic-image')
        contract={**old.contract,'display_name':'Incompatible','generation':{**old.contract['generation'],'counts':[2]}}
        s.add(CatalogModel(key='bad-image',kind='image',enabled=True,revision=1,contract=contract))
    row=trends.create(a,TrendDraft(title='Original',category='Folder',kind='image',model='synthetic-image',prompt='PRIVATE ORIGINAL',reference_slots=[]))
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,trends_enabled=True,generation_enabled=True,bot_flows_enabled=True,synthetic_model_catalog=True)) as c:
        bot=store,a,c
        def press(page,label):return send(bot,callback(choose(page,label)))
        detail=send(bot,callback(f"apix:manage:trends:view:{row['id']}"))
        draft=press(detail,'Редактировать')
        models=press(draft,'Сменить модель')
        changed=press(models,'Incompatible')
        rejected=press(changed,'Проверить и сохранить')
        assert 'совместимость' in rejected['text'] and '✅ Подтвердить' not in str(rejected)
        with store.transaction() as s:
            saved=s.get(CuratedTrend,row['id'])
            assert saved.revision==1 and saved.model_key=='synthetic-image' and saved.recipe['prompt']=='PRIVATE ORIGINAL'

def test_native_amount_edit_never_accidentally_enables_inconsistent_plan(env):
    url,store,svc,w,a,b=env
    PaymentAdmin(store,enabled=True,merchant_ref='mock-bank',allow_activation=True,provider='tbank').grant_local(1)
    with store.transaction() as s:
        plan=CreditPlan(key='inconsistent',label='QA disabled',credits_minor=1500,price_rub_minor=15000,enabled=False,position=1)
        s.add(plan);s.flush()
        s.add(PaymentBinding(plan_key=plan.key,provider='tbank',merchant_ref='mock-bank',offer_id=str(uuid4()),product_name='Synthetic product',offer_name='Synthetic offer',enabled=True))
    runtime=TbankRuntime('mock-bank',HOSTS,CONTEXT,True,True,True,True)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,synthetic_model_catalog=True,tbank_runtime=runtime)) as c:
        bot=store,a,c
        card=send(bot,callback('apix:manage:tbank:view:inconsistent'))
        edit=send(bot,callback(choose(card,'Изменить сумму')))
        preview=send(bot,message('15 170.50'))
        confirm=choose(preview,'✅ Подтвердить')
        assert 'недоступно' in send(bot,callback(confirm))['text']
        with store.transaction() as s:
            plan=s.get(CreditPlan,'inconsistent')
            assert not plan.enabled and plan.price_rub_minor==15000 and plan.revision==1
            assert s.scalar(select(func.count(PaymentConfigChange.id)))==0
