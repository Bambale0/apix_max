from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import CatalogModel,GenerationJob,MediaObject,Store
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
from apix_max.media import MediaStore,Output
from apix_max.own_media import OwnMedia
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth

PNG=b'\x89PNG\r\n\x1a\nsynthetic'


def test_own_recipe_and_idempotent_result_clone_never_charge_or_expose_other_owner(tmp_path):
    url='sqlite:///'+str(tmp_path/'own.db');store=Store(url);store.initialize_local_schema();media=MediaStore(store);svc=GenerationService(store,enabled=True)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id;other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        s.add(CatalogModel(key='qa-image',kind='image',enabled=True,revision=1,contract={'display_name':'QA','credits_minor':100,'generation':{'verified':True,'modes':['text','image'],'counts':[1,2],'max_prompt':1000,'max_refs':3,'reference_kinds':['image'],'pricing':'fixed','aspect_ratio':['1:1'],'provider_route_version':'synthetic:v1'}}))
    Wallet(store).credit(uid,'synthetic',1000)
    ref=media.create_reference(uid,Output(PNG,'ref.png','image/png'))['id']
    p=GenerationInput(model='qa-image',prompt='My own prompt',mode='image',aspect_ratio='1:1',count=2,reference_ids=[ref,ref]);q=svc.quote(uid,'image',p)
    job=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='synthetic',quote_revision=q.revision,quoted_minor=q.cost_minor));jid=job['id']
    class Mock:
        def submit(self,**params):return ProviderOutcome('done',media=(Output(PNG,'first.png','image/png'),Output(PNG+b'2','second.png','image/png')))
    assert svc.run_once(Mock());balance=Wallet(store).balance(uid);assert balance==800
    originals=svc.get(uid,jid)['result']['media_ids'];settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    with TestClient(create_app(settings,store,generation_enabled=True,synthetic_model_catalog=True)) as c:
        endpoint=f'/api/v1/generations/{jid}'
        recipe=c.get(endpoint+'/own-recipe',headers=auth(1));assert recipe.status_code==200
        body=recipe.json();assert body['prompt']==p.prompt and body['count']==2 and body['references']==[{'url':'/api/v1/media/'+ref,'kind':'image'}]*2
        assert 'provider_route_version' not in body and 'reference_ids' not in body and 'conversation' not in body
        assert c.get(endpoint+'/own-recipe',headers=auth(2)).status_code==404
        assert c.post(endpoint+'/clone-reference?index=1',headers=auth(2)).status_code==404
        assert c.post(endpoint+'/clone-reference?index=2',headers=auth(1)).status_code==404
        clone=c.post(endpoint+'/clone-reference?index=1',headers=auth(1));assert clone.status_code==201
        cloned=clone.json();assert cloned['purpose']=='reference' and cloned['id'] not in originals
        assert c.get('/api/v1/media/'+cloned['id'],headers=auth(1)).content==PNG+b'2'
        assert c.get('/api/v1/media/'+cloned['id'],headers=auth(2)).status_code==404
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids=list(pool.map(lambda _:OwnMedia(store).clone_result(uid,jid,0)['id'],range(8)))
        assert len(set(ids))==1 and ids[0] not in originals
        assert c.post(endpoint+'/clone-reference?index=0',headers=auth(1)).json()['id']==ids[0]
        # A clone of a user's own result is a valid new reference, unlike the
        # original result object. This quote does not submit or reserve funds.
        assert svc.quote(uid,'image',p.model_copy(update={'reference_ids':[ids[0]]})).cost_minor==200
        with store.transaction() as s:
            row=s.get(GenerationJob,jid);row.repeat_source_id=jid
        assert c.get(endpoint+'/own-recipe',headers=auth(1)).status_code==404
        assert c.post(endpoint+'/clone-reference?index=1',headers=auth(1)).json()['id']==cloned['id']
    with TestClient(create_app(settings,store)) as closed:
        assert closed.post(f'/api/v1/generations/{jid}/clone-reference',headers=auth(1)).status_code==503
    with store.transaction() as s:
        assert s.scalar(select(func.count(GenerationJob.id)))==1
        assert s.scalar(select(func.count(MediaObject.id)))==5 # initial ref, two original outputs, two clone refs
        assert all(s.get(MediaObject,i).purpose=='result' for i in originals)
    assert Wallet(store).balance(uid)==balance and Wallet(store).balance(other)==0
