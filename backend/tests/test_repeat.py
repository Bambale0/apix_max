from fastapi.testclient import TestClient
from sqlalchemy import select
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import GenerationJob
from apix_max.feed import FeedService
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from test_foundation import TOKEN,SECRET,auth
from test_generation import env,payload,MockProvider,SAMPLE

def test_repeat_owner_refs_hidden_prompt_and_root_attribution(env):
    url,store,svc,wallet,a,b=env
    media=MediaStore(store)
    with store.transaction() as s:
        third=store.get_or_create(s,Identity(3,'C','',None,'ru')).id
    wallet.credit(third,'seed',1000)
    def photo(owner,name):return media.create_reference(owner,Output(SAMPLE+name.encode(),name+'.png','image/png'))['id']
    source_ref=photo(a,'source')
    b1,b2=photo(b,'b1'),photo(b,'b2')
    c1,c2=photo(third,'c1'),photo(third,'c2')
    source=svc.submit(a,'image',payload(mode='image',reference_ids=[source_ref,source_ref],prompt='ORIGINAL PRIVATE PROMPT'))
    provider=MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'output.png','image/png'),)))
    assert svc.run_once(provider)
    feed=FeedService(store,enabled=True)
    feed.publish(a,source['id'])
    app=create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,publication_enabled=True,repeat_enabled=True)
    with TestClient(app) as c:
        base=f"/api/v1/feed/{source['id']}"
        plan=c.get(base+'/repeat-plan',headers=auth(2)).json()
        assert plan['reference_count']==2 and 'ORIGINAL PRIVATE PROMPT' not in str(plan) and source_ref not in str(plan)
        assert c.get(base,headers=auth(2)).json()['repeat_available'] is True
        body={'recipe_key':plan['recipe_key'],'reference_ids':[b2,b1]}
        assert c.post(base+'/repeat-quote',headers=auth(2),json=body|{'reference_ids':[source_ref,source_ref]}).status_code==422
        assert c.post(base+'/repeat-quote',headers=auth(2),json=body|{'reference_ids':[b1]}).status_code==422
        q=c.post(base+'/repeat-quote',headers=auth(2),json=body).json()
        assert q['cost_minor']==100
        launch=body|{'request_key':'repeat-first','quote_revision':q['quote_revision'],'quoted_minor':q['cost_minor']}
        stale=c.post(base+'/repeat',headers=auth(2),json=launch|{'quoted_minor':99})
        assert stale.status_code==409 and stale.json()['error']['details']['admission']=='not_admitted'
        reply=c.post(base+'/repeat',headers=auth(2),json=launch)
        assert reply.status_code==202; first=reply.json(); assert first['prompt'] is None and first['prompt_hidden']
        assert wallet.balance(b)==900
        assert c.post(base+'/repeat',headers=auth(2),json=launch).json()['id']==first['id']
        assert c.post(base+'/repeat',headers=auth(2),json=launch|{'reference_ids':[b1,b2]}).status_code==409
        assert wallet.balance(b)==900
        with store.transaction() as s:
            row=s.get(GenerationJob,first['id'])
            assert row.payload['reference_ids']==[b2,b1] and row.payload['prompt']=='ORIGINAL PRIVATE PROMPT'
            assert (row.repeat_source_id,row.root_source_id,row.root_author_id)==(source['id'],source['id'],a)
        assert c.get('/api/v1/generation-intents/repeat-first',headers=auth(1)).status_code==404
        assert c.get(base,headers=auth(2)).json()['remixes']==0
        assert svc.run_once(provider)
        assert provider.calls[-1]['payload']['reference_ids']==[b2,b1]
        assert c.get(base,headers=auth(2)).json()['remixes']==1
        feed.publish(b,first['id'])
        repeated=f"/api/v1/feed/{first['id']}"
        plan2=c.get(repeated+'/repeat-plan',headers=auth(3)).json()
        body2={'recipe_key':plan2['recipe_key'],'reference_ids':[c1,c2]}
        q2=c.post(repeated+'/repeat-quote',headers=auth(3),json=body2).json()
        third_job=c.post(repeated+'/repeat',headers=auth(3),json=body2|{'request_key':'repeat-chain','quote_revision':q2['quote_revision'],'quoted_minor':q2['cost_minor']}).json()
        assert third_job['prompt_hidden'] and svc.run_once(provider)
        with store.transaction() as s:
            row=s.get(GenerationJob,third_job['id'])
            assert (row.repeat_source_id,row.root_source_id,row.root_author_id)==(first['id'],source['id'],a)
            assert row.payload['reference_ids']==[c1,c2]
        assert c.get(base,headers=auth(2)).json()['remixes']==2
        assert c.get(repeated,headers=auth(3)).json()['remixes']==1
        feed.remove(a,source['id'])
        assert c.post(base+'/repeat',headers=auth(2),json=launch).json()['id']==first['id']
        assert c.post(base+'/repeat',headers=auth(2),json=launch|{'request_key':'new-after-revoke'}).status_code==404
        assert wallet.balance(b)==900 and wallet.balance(third)==900 and wallet.balance(a)==900
        history=c.get('/api/v1/history',headers=auth(2)).json()
        assert 'ORIGINAL PRIVATE PROMPT' not in str(history) and source_ref not in str(history)

def test_repeat_is_disabled_by_default(env):
    url,store,svc,_,a,_=env
    job=svc.submit(a,'image',payload())
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'out.png','image/png'),))))
    FeedService(store,enabled=True).publish(a,job['id'])
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,publication_enabled=True)) as c:
        assert c.get(f"/api/v1/feed/{job['id']}",headers=auth(2)).json()['repeat_available'] is False
        assert c.get(f"/api/v1/feed/{job['id']}/repeat-plan",headers=auth(2)).status_code==503
