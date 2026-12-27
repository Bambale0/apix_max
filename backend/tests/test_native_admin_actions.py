from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,CatalogAdmin,CatalogModel,CatalogChange,UserAdminRole,UserAccessEvent,PromptModerator,LibraryPrompt
from test_foundation import TOKEN,SECRET
from test_bot_flow import send,choose,callback,message


def test_native_actions_roles_confirmation_revision_and_audit(tmp_path):
    url='sqlite:///'+str(tmp_path/'native-actions.db')
    store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'Admin','',None,'ru')).id
        target=store.get_or_create(s,Identity(2,'Target','',None,'ru')).id
        s.add_all([CatalogAdmin(user_id=uid),UserAdminRole(user_id=uid),PromptModerator(user_id=uid)])
        s.add(CatalogModel(key='qa-model',kind='image',enabled=True,revision=1,contract={
            'display_name':'QA Model','credits_minor':100,'credits':1,'generation':{
                'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}}))
        s.flush()
        row=LibraryPrompt(user_id=target,model_key='qa-model',fingerprint='f'*64,title='Synthetic prompt',description='test',
            prompt_text='A synthetic test prompt',category='other',public_key=str(uuid4()),status='pending')
        s.add(row);s.flush();pid=row.id
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,bot_flows_enabled=True,
                            synthetic_model_catalog=True,generation_enabled=True,user_admin_enabled=True,library_enabled=True)) as c:
        env=store,uid,c
        admin=send(env,message('/admin'))
        assert 'Панель администратора' in admin['text']
        assert 'ограничен' in send(env,message('/adminprice qa-model 2.50',uid=2))['text']
        preview=send(env,message('/adminprice qa-model 2.50'))
        confirm=choose(preview,'✅ Сохранить тарифы')
        assert 'ограничен' in send(env,callback(confirm,uid=2))['text']
        with store.transaction() as s:
            assert s.get(CatalogModel,'qa-model').contract['credits_minor']==100
        assert 'сохранён' in send(env,callback(confirm))['text']
        assert 'изменились' in send(env,callback(confirm))['text']
        with store.transaction() as s:
            assert s.get(CatalogModel,'qa-model').contract['credits_minor']==250
            assert s.scalar(select(func.count(CatalogChange.id)))==1
        # Approve only after explicit confirmation and current status.
        page=send(env,callback('apix:admin:moderation:view:'+str(pid)))
        preview=send(env,callback(choose(page,'Одобрить')))
        accept=choose(preview,'✅ Подтвердить')
        with store.transaction() as s:assert s.get(LibraryPrompt,pid).status=='pending'
        assert 'approved' in send(env,callback(accept))['text']
        assert 'изменились' in send(env,callback(accept))['text']
        page=send(env,callback('apix:admin:users:view:'+str(target)))
        preview=send(env,callback(choose(page,'Заблокировать')))
        decision=choose(preview,'✅ Подтвердить')
        with store.transaction() as s:assert not s.get(User,target).is_blocked
        assert 'Статус изменён' in send(env,callback(decision))['text']
        with store.transaction() as s:
            assert s.get(User,target).is_blocked
            assert s.scalar(select(func.count(UserAccessEvent.id)))==1
        assert 'защищена' in send(env,callback('apix:admin:users:view:'+str(uid)))['text']
