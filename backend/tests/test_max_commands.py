import httpx
import pytest
from fastapi.testclient import TestClient

from apix_max.app import Settings, create_app
from apix_max.max_commands import PUBLIC_COMMANDS, CommandSyncError, ensure_commands
from test_foundation import TOKEN, SECRET
from test_generation import env
from test_bot_flow import message, send


@pytest.mark.parametrize('existing', (None, [], 'omitted'))
def test_checked_empty_profile_registration_and_exact_readback(existing):
    state = {} if existing == 'omitted' else {'commands': existing}
    methods = []
    def handler(request):
        methods.append(request.method)
        assert request.url.host == 'platform-api2.max.ru'
        assert request.headers['Authorization'] == TOKEN
        assert not request.url.query
        if request.method == 'GET':
            assert request.url.path == '/me'
            return httpx.Response(200, json={'username':'test_max_bot','is_bot':True,'user_id':123,'first_name':'Test',**state})
        assert request.url.path == '/me/commands'
        import json
        state.update(json.loads(request.content))
        assert state['commands'] == PUBLIC_COMMANDS
        return httpx.Response(200, json=state)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert ensure_commands(client, token=TOKEN, username='test_max_bot', apply=False) == 'not_configured'
        assert methods == ['GET']
        assert ensure_commands(client, token=TOKEN, username='test_max_bot', apply=True) == 'registered'
        assert ensure_commands(client, token=TOKEN, username='test_max_bot', apply=True) == 'unchanged'
    assert methods == ['GET','GET','PATCH','GET','GET']


@pytest.mark.parametrize('profile', [
    {'username':'other_bot','is_bot':True,'user_id':123,'first_name':'Test','commands':None},
    {'username':'test_max_bot','is_bot':False,'user_id':123,'first_name':'Test','commands':None},
    {'username':'test_max_bot','is_bot':True,'user_id':123,'first_name':'Test','commands':[{'name':'custom','description':'Existing'}]},
    {'username':'test_max_bot','is_bot':True,'user_id':123,'first_name':'Test','commands':{}},
    {'username':'test_max_bot','is_bot':True},
    {'username':'test_max_bot','is_bot':True,'user_id':True,'first_name':'Test'},
    {'username':'test_max_bot','is_bot':True,'user_id':123,'first_name':''},
])
def test_unexpected_identity_or_existing_configuration_never_mutates(profile):
    def handler(request):
        assert request.method == 'GET'
        return httpx.Response(200, json=profile)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CommandSyncError):
            ensure_commands(client, token=TOKEN, username='test_max_bot', apply=True)


@pytest.mark.parametrize('status,body', [(200,{'success':False}), (401,{}), (429,{}), (503,{}), (302,{})])
def test_refused_or_unknown_patch_never_retries(status,body):
    methods=[]
    def handler(request):
        methods.append(request.method)
        if request.method == 'PATCH':
            return httpx.Response(status, json=body)
        return httpx.Response(200,json={'username':'test_max_bot','is_bot':True,'user_id':123,'first_name':'Test','commands':None})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CommandSyncError):
            ensure_commands(client, token=TOKEN, username='test_max_bot', apply=True)
    assert methods == ['GET','PATCH']


def test_all_telegram_public_shortcuts_reach_signed_native_webhook(env):
    url,store,svc,w,a,b=env
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,
                              bot_flows_enabled=True,publication_enabled=True,
                              trends_enabled=True,library_enabled=True,
                              synthetic_model_catalog=True)) as c:
        bot=store,b,c
        assert [x['name'] for x in PUBLIC_COMMANDS] == ['start','menu','help','assistant','feed','trends','prompts']
        for item in PUBLIC_COMMANDS:
            result=send(bot,message('/'+item['name'],uid=2))
            assert result and result['text']
            if item['name']=='prompts':
                assert result['text'] == send(bot,message('/library',uid=2))['text']
