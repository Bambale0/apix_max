import pytest
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from test_foundation import TOKEN,SECRET,auth
from test_generation import env,payload,MockProvider,SAMPLE

def test_feed_isolated_ownership_revoke_and_no_source_leak(env):
    url,store,service,wallet,a,b=env
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    reference=MediaStore(store).create_reference(a,Output(SAMPLE,'source.png','image/png'))['id']
    job=service.submit(a,'image',payload(mode='image',reference_ids=[reference],prompt='PRIVATE SOURCE PROMPT'))
    jid=job['id']
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True)) as closed:
        assert closed.post(f'/api/web/feed/generations/{jid}/publish',headers=auth(1)).status_code==503
        assert closed.get('/api/v1/feed',headers=auth(1)).json()==[]
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True,publication_enabled=True)) as c:
        publish=f'/api/web/feed/generations/{jid}/publish'
        remove=f'/api/v1/feed/{jid}/remove'
        item=f'/api/v1/feed/{jid}'
        assert c.post(publish,headers=auth(1)).status_code==422
        assert c.post(publish,headers=auth(2)).status_code==404
        assert service.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
        original=service.get(a,jid)['result_url']
        own=c.get(f'/api/v1/generations/{jid}',headers=auth(1)).json()
        assert own['publication_allowed'] is True and own['is_public_feed'] is False
        assert c.get('/api/v1/feed',headers=auth(2)).json()==[]
        assert c.post(publish,headers=auth(1)).json()=={'is_public_feed':True}
        listed=c.get('/api/v1/feed',headers=auth(2)).json()
        assert len(listed)==1 and listed[0]['prompt_hidden'] and not listed[0]['is_mine']
        assert listed[0]['repeat_available'] is False and listed[0]['native_generation']
        assert 'PRIVATE SOURCE PROMPT' not in str(listed) and reference not in str(listed) and original not in str(listed)
        public=listed[0]['result_url']
        assert c.get(public).content==SAMPLE
        assert c.get(public).headers['X-Content-Type-Options']=='nosniff'
        assert c.get(original,headers=auth(2)).status_code==404
        assert c.get('/api/v1/me/feed',headers=auth(2)).json()==[]
        assert c.get('/api/v1/me/feed',headers=auth(1)).json()[0]['is_mine']
        assert c.get(item,headers=auth(2)).json()['result_url']==public
        assert c.post(publish,headers=auth(1)).status_code==200
        assert c.get(item,headers=auth(2)).json()['result_url']==public
        for _ in range(3):
            assert c.post(item+'/like',headers=auth(2)).json()['likes_count']==1
        assert c.post(item+'/like',headers=auth(1)).json()['likes_count']==1
        assert c.get('/api/v1/feed?source=top_day',headers=auth(2)).json()[0]['likes_count']==1
        assert c.post(remove,headers=auth(2)).status_code==404
        assert c.post(remove,headers=auth(1)).json()=={'is_public_feed':False}
        assert c.get(public).status_code==404
        assert c.get(item,headers=auth(2)).status_code==404
        assert c.get(original,headers=auth(1)).content==SAMPLE
        assert c.post(publish,headers=auth(1)).status_code==200
        republished=c.get(item,headers=auth(2)).json()
        assert republished['result_url']!=public and republished['likes_count']==0
        assert c.get(public).status_code==404
        assert wallet.balance(a)==900
