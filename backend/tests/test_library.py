from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.library import LibraryService
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore,Output
from test_foundation import TOKEN,SECRET,auth
from test_generation import env,payload,MockProvider,SAMPLE

def test_moderated_library_consent_owner_cover_and_reactions(env):
    url,store,svc,w,a,b=env
    with store.transaction() as s:
        third=store.get_or_create(s,Identity(3,'Moderator','',None,'ru')).id
    library=LibraryService(store,enabled=True)
    library.grant_local_moderator(3)
    media=MediaStore(store)
    cover=media.create_reference(a,Output(SAMPLE,'cover.png','image/png'))['id']
    foreign=media.create_reference(b,Output(SAMPLE,'foreign.png','image/png'))['id']
    settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    data={'title':'Synthetic recipe','description':'Synthetic description','prompt_text':'Explicitly published synthetic prompt',
          'model':'synthetic-image','tags':['Фото','фото','portrait'],'preview_url':'/api/v1/media/'+cover,'consent':True}
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True)) as closed:
        assert closed.get('/api/v1/prompts',headers=auth(2)).json()=={'items':[],'total':0}
        assert closed.post('/api/web/prompts',headers=auth(1),json=data).status_code==503
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True,library_enabled=True)) as c:
        assert c.get('/api/v1/me',headers=auth(3)).json()['prompt_moderator'] is True
        assert c.get('/api/v1/me',headers=auth(2)).json()['prompt_moderator'] is False
        assert c.post('/api/web/prompts',headers=auth(1),json=data|{'consent':False}).status_code==422
        assert c.post('/api/web/prompts',headers=auth(1),json=data|{'preview_url':'https://external.example/cover.png'}).status_code==422
        assert c.post('/api/web/prompts',headers=auth(1),json=data|{'preview_url':'/api/v1/media/'+foreign}).status_code==422
        reply=c.post('/api/web/prompts',headers=auth(1),json=data)
        assert reply.status_code==201
        prompt=reply.json();assert prompt['status']=='pending'
        pid=prompt['id'];detail=f'/api/v1/prompts/{pid}';admin=f'/api/web/admin/prompts/{pid}'
        assert c.post('/api/web/prompts',headers=auth(1),json=data).json()['id']==pid
        assert c.get('/api/v1/prompts/my',headers=auth(1)).json()['total']==1
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['total']==0
        assert c.get(detail,headers=auth(2)).status_code==404
        assert c.post(detail+'/use',headers=auth(2)).status_code==404
        assert c.post(admin+'/approve',headers=auth(2),json={}).status_code==403
        assert c.get('/api/web/admin/prompts?status=pending',headers=auth(3)).json()['items'][0]['moderation_cover']
        assert c.get(admin+'/cover',headers=auth(3)).content==SAMPLE
        assert c.get(admin+'/cover',headers=auth(2)).status_code==403
        library.grant_local_moderator(1)
        assert c.post(admin+'/approve',headers=auth(1),json={}).status_code==403
        assert c.post(admin+'/approve',headers=auth(3),json={}).json()['status']=='approved'
        listed=c.get('/api/v1/prompts?category=photo',headers=auth(2)).json()
        assert listed['total']==1 and listed['items'][0]['prompt_text']==data['prompt_text']
        assert listed['items'][0]['tags']==['portrait','фото']
        pubcover=listed['items'][0]['preview_url'];assert cover not in pubcover
        assert c.get(pubcover).content==SAMPLE
        assert c.get('/api/v1/media/'+cover,headers=auth(2)).status_code==404
        assert c.get(detail+'/link',headers=auth(2)).json()['link'].endswith(f'?startapp=prompt_{pid}')
        for _ in range(3):
            assert c.post(detail+'/like',headers=auth(2)).json()['likes']==1
            assert c.post(detail+'/use',headers=auth(2)).json()['uses_count']==1
        assert c.get('/api/v1/prompts?source=tag&tag=фото',headers=auth(2)).json()['total']==1
        assert c.get('/api/v1/prompts?source=collections',headers=auth(2)).json()['total']==2
        assert c.post(detail+'/deactivate',headers=auth(2)).status_code==404
        assert c.post(detail+'/deactivate',headers=auth(1)).json()['status']=='deactivated'
        assert c.get(pubcover).status_code==404 and c.get(detail,headers=auth(2)).status_code==404
        assert c.get('/api/v1/media/'+cover,headers=auth(1)).content==SAMPLE
        assert w.balance(a)==1000 and w.balance(b)==1000
        rejected=c.post('/api/web/prompts',headers=auth(1),json=data|{'title':'Other example'}).json()['id']
        assert c.post(f'/api/web/admin/prompts/{rejected}/reject',headers=auth(3),json={'reason':'Needs revision'}).json()['status']=='rejected'
        assert c.get(f'/api/v1/prompts/{rejected}',headers=auth(1)).json()['reject_reason']=='Needs revision'
        assert c.get(f'/api/v1/prompts/{rejected}',headers=auth(2)).status_code==404

def test_publish_owned_generation_prompt_only_explicit_moderation(env):
    url,store,svc,w,a,b=env
    job=svc.submit(a,'image',payload(prompt='Private generation prompt'))
    assert svc.run_once(MockProvider(ProviderOutcome('done',media=(Output(SAMPLE,'result.png','image/png'),))))
    job_id=job['id']
    LibraryService(store).grant_local_moderator(2)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,library_enabled=True)) as c:
        endpoint=f'/api/v1/generations/{job_id}/share-library'
        generation=f'/api/v1/generations/{job_id}'
        assert c.get(generation,headers=auth(1)).json()['library_allowed'] is True
        assert c.post(endpoint,headers=auth(2)).status_code==404
        p=c.post(endpoint,headers=auth(1)).json()
        assert p['status']=='pending' and p['is_prompt_library']
        assert c.get(generation,headers=auth(1)).json()['is_prompt_library']
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['total']==0
        assert c.post(f"/api/web/admin/prompts/{p['id']}/approve",headers=auth(2),json={}).status_code==200
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['items'][0]['prompt_text']=='Private generation prompt'
        assert c.post(generation+'/remove-library',headers=auth(1)).json()['is_prompt_library'] is False
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['total']==0
        assert c.post(endpoint,headers=auth(1)).json()['status']=='pending'
        assert c.get('/api/v1/prompts',headers=auth(2)).json()['total']==0
        assert w.balance(a)==900
