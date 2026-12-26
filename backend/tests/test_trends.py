from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from apix_max.db import GenerationJob
from apix_max.trends import TrendService
from test_foundation import TOKEN,SECRET,auth
from test_generation import env,MockProvider,SAMPLE

def test_curated_trend_admin_slot_order_publish_archive_and_recovery(env):
    url,store,svc,w,a,b=env
    media=MediaStore(store);trends=TrendService(store,svc,enabled=True);trends.grant_local_manager(1)
    cover=media.create_reference(a,Output(SAMPLE,'cover.png','image/png'))['id']
    b1,b2=[media.create_reference(b,Output(SAMPLE+bytes([i]),f'{i}.png','image/png'))['id'] for i in [1,2]]
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    data={'title':'Synthetic curated trend','category':'Фото','kind':'image','model':'synthetic-image','prompt':'PRIVATE TREND PROMPT',
        'mode':'image','count':1,'reference_slots':['Ваше лицо','Ваше лицо с макияжем'],'cover_id':cover}
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True)) as closed:
        assert closed.get('/api/v1/trends',headers=auth(2)).json()==[]
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True,trends_enabled=True,library_enabled=True)) as c:
        assert c.get('/api/v1/me',headers=auth(1)).json()['trend_manager']
        assert not c.get('/api/v1/me',headers=auth(2)).json()['trend_manager']
        route='/api/v1/max-admin/trends'
        assert c.post(route,headers=auth(2),json=data).status_code==403
        assert c.post(route,headers=auth(1),json=data|{'cover_id':b1}).status_code==422
        assert c.post(route,headers=auth(1),json=data|{'reference_slots':['one','two','three']}).status_code==422
        draft=c.post(route,headers=auth(1),json=data).json()
        tid=draft['id'];admin=f'{route}/{tid}';public=f'/api/v1/trends/{tid}'
        assert draft['status']=='draft' and c.get(public,headers=auth(2)).status_code==404
        assert c.post(admin+'/publish',headers=auth(1),json={'expected_revision':99}).status_code==409
        published=c.post(admin+'/publish',headers=auth(1),json={'expected_revision':1}).json()
        assert published['status']=='published'
        assert c.patch(admin,headers=auth(1),json=data|{'expected_revision':published['revision']}).status_code==409
        list_result=c.get('/api/v1/trends',headers=auth(2)).json()
        assert list_result[0]['native_trend'] and 'PRIVATE TREND PROMPT' not in str(list_result) and cover not in str(list_result)
        preview=list_result[0]['preview_url'];assert c.get(preview).content==SAMPLE
        assert c.get('/api/v1/media/'+cover,headers=auth(2)).status_code==404
        category=c.get('/api/v1/trend-categories',headers=auth(2)).json()['items'][0]
        assert category['trend_count']==1
        assert c.get('/api/v1/trend-categories/'+category['key']+'/trends',headers=auth(2)).json()['items'][0]['id']==tid
        second=c.post(route,headers=auth(1),json=data|{'title':'Newer trend','cover_id':None}).json()
        c.post(f"{route}/{second['id']}/publish",headers=auth(1),json={'expected_revision':1})
        assert c.get('/api/v1/trend-categories/'+category['key']+'/trends',headers=auth(2)).json()['items'][0]['id']==second['id']
        plan=c.get(public+'/native-plan',headers=auth(2)).json()
        assert plan['reference_slots']==data['reference_slots'] and 'PRIVATE TREND PROMPT' not in str(plan)
        req={'recipe_key':plan['recipe_key'],'reference_ids':[b2,b1]}
        assert c.post(public+'/native-quote',headers=auth(2),json=req|{'reference_ids':[cover,b1]}).status_code==422
        price=c.post(public+'/native-quote',headers=auth(2),json=req).json()
        request=req|{'request_key':'curated-first','quote_revision':price['quote_revision'],'quoted_minor':price['cost_minor']}
        response=c.post(public+'/native-run',headers=auth(2),json=request)
        assert response.status_code==202
        job=response.json();assert job['prompt_hidden'] and job['curated_trend_id']==tid and job['prompt'] is None
        assert c.post(public+'/native-run',headers=auth(2),json=request).json()['id']==job['id']
        assert w.balance(b)==900
        with store.transaction() as s:
            row=s.get(GenerationJob,job['id'])
            assert row.payload['reference_ids']==[b2,b1] and row.root_author_id==a and row.payload['prompt']==data['prompt']
        assert c.get(public,headers=auth(2)).json()['uses_count']==0
        assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
        assert c.get(public,headers=auth(2)).json()['uses_count']==1
        assert c.post(f"/api/v1/generations/{job['id']}/share-library",headers=auth(2)).status_code==422
        assert c.post(admin+'/archive',headers=auth(1),json={'expected_revision':published['revision']}).json()['status']=='archived'
        assert c.get(preview).status_code==404 and c.get(public,headers=auth(2)).status_code==404
        assert c.post(public+'/native-run',headers=auth(2),json=request).json()['id']==job['id']
        assert c.post(public+'/native-run',headers=auth(2),json=request|{'request_key':'new-after-archive'}).status_code==404 and w.balance(b)==900
