import base64,json
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.catalog import Catalog,CatalogConflict,CatalogDenied,PriceChange
from apix_max.db import CatalogModel,Store
from apix_max.generation import GenerationService,GenerationDisabled,GenerationError,GenerationInput,SubmitInput
from apix_max.media import MediaStore,Output
from apix_max.model_registry import ModelRegistry,load_candidates,candidate_routes
from apix_max.neironych import NeironychAdapter
from apix_max.wallet import Wallet

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'

def test_seed_stage_no_activation_and_tariff_revision_invariants(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'registry.db'));store.initialize_local_schema()
    catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        outsider=store.get_or_create(s,Identity(2,'other','',None,'ru')).id
    with pytest.raises(CatalogDenied):ModelRegistry(store).stage_local(2)
    catalog.grant_local_admin(1)
    assert ModelRegistry(store).stage_local(1)=={'staged':19,'unchanged':0,'enabled':0}
    assert ModelRegistry(store).stage_local(1)=={'staged':0,'unchanged':19,'enabled':0}
    assert store.catalog('image')==[] and store.catalog('video')==[]
    with store.transaction() as s:
        row=s.get(CatalogModel,'nano-banana-3');rev=row.revision
        assert row.contract['generation']['quality_price_minor']=={'1K':100,'2K':150,'4K':200}
        assert row.contract['candidate_evidence']['source_tiers']['4K']['upstream_public_rub']=='3.02'
        assert s.get(CatalogModel,'happywan').contract['generation']['resolution_price_minor']=={'480p':200,'720p':400,'1080p':600}
    with pytest.raises(CatalogConflict):catalog.change_price(uid,'nano-banana-3',PriceChange(expected_revision=rev,credits_minor=110))
    changed=catalog.change_price(uid,'nano-banana-3',PriceChange(expected_revision=rev,credits_minor=110,quality_price_minor={'1K':110,'2K':155,'4K':205}))
    assert changed['revision']==rev+1 and not changed['enabled']
    assert ModelRegistry(store).stage_local(1)['unchanged']==19
    svc=GenerationService(store,enabled=True)
    params=GenerationInput(model='nano-banana-3',prompt='Synthetic QA input',quality='4K',aspect_ratio='1:1',count=2)
    with pytest.raises(GenerationDisabled):svc.quote(uid,'image',params)
    # Explicit synthetic test only. Production registry and CLI never do this.
    with store.transaction() as s:s.get(CatalogModel,'nano-banana-3').enabled=True
    Wallet(store).credit(uid,'synthetic',1000)
    q=svc.quote(uid,'image',params);assert q.cost_minor==410 and q.revision==rev+1
    view=store.catalog('image')[0];assert view['quality_prices']['4K']==2.05 and 'candidate_evidence' not in view and 'provider' not in view
    job=svc.submit(uid,'image',SubmitInput(**params.model_dump(),request_key='synthetic-job',quote_revision=q.revision,quoted_minor=q.cost_minor))
    assert Wallet(store).balance(uid)==590
    with pytest.raises(GenerationError):svc.quote(uid,'image',params.model_copy(update={'quality':'8K'}))
    with pytest.raises(GenerationError):svc.quote(uid,'image',params.model_copy(update={'mode':'text','reference_ids':['private-id']}))
    with store.transaction() as s:s.get(CatalogModel,'happywan').enabled=True
    v=GenerationInput(model='happywan',prompt='Synthetic QA',resolution='1080p',duration=5,aspect_ratio='9:16')
    assert svc.quote(uid,'video',v).cost_minor==3000
    assert svc.quote(uid,'video',v.model_copy(update={'resolution':'480p'})).cost_minor==1000
    published=store.catalog('video')[0]
    assert published['resolution_credits_per_sec']['1080p']==6 and published['price_table']['1080p']['5']==30
    with pytest.raises(GenerationError):svc.quote(uid,'video',v.model_copy(update={'resolution':'4K'}))

def test_all_pinned_routes_have_exact_mock_transport(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'routes.db'));store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    media=MediaStore(store);routes=candidate_routes();rows=load_candidates()
    assert len(rows)==len(routes)==19 and sum(len(r['evidence']) for r in rows)==43
    reference=media.create_reference(uid,Output(PNG,'ref.png','image/png'))['id']
    for row in rows:
        key=row['key'];spec=row['generation'];route=routes[key]
        options={k:spec[k][0] for k in ('quality','resolution','duration','aspect_ratio') if spec.get(k)}
        call=[]
        mode=spec['modes'][0]
        def handler(req):
            call.append(req)
            if mode=='image':
                assert req.url.path=='/v1/images/edits' and PNG in req.content and row['upstream_model'].encode() in req.content
                if route.image_size_matrix:assert route.image_size_matrix[options['quality']][options['aspect_ratio']].encode() in req.content
                else:assert options['quality'].lower().encode() in req.content
                return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
            body=json.loads(req.content)
            assert body['model']==row['upstream_model']
            if row['kind']=='image':
                assert req.url.path=='/v1/images/generations'
                if route.image_size_matrix:
                    assert body['size']==route.image_size_matrix[options['quality']][options['aspect_ratio']]
                    assert 'aspect_ratio' not in body and 'resolution' not in body
                    assert body.get('quality')==route.image_quality_value
                else:
                    assert body['resolution']==options['quality'].lower() and 'quality' not in body
                return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
            assert req.url.path=='/v1/videos/generations' and body['resolution']==options['resolution']
            return httpx.Response(202,json={'request_id':str(uuid4())})
        payload={'model':key,'prompt':'Synthetic', 'mode':mode,'reference_ids':[reference] if mode=='image' else [],'count':1,'provider_route_version':route.version,**options}
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            disabled=NeironychAdapter(client,'synthetic-key',routes,media)
            assert disabled.submit(request_key=str(uuid4()),actor_id=uid,kind=row['kind'],payload=payload).state=='unknown' and not call
            active=NeironychAdapter(client,'synthetic-key',routes,media,enabled=True)
            out=active.submit(request_key=str(uuid4()),actor_id=uid,kind=row['kind'],payload=payload)
            assert out.state==('done' if row['kind']=='image' else 'accepted') and len(call)==1

def test_registered_image_edit_keeps_bytes_and_resolution(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'edit.db'));store.initialize_local_schema()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    media=MediaStore(store);id=media.create_reference(uid,Output(PNG,'ref.png','image/png'))['id'];routes=candidate_routes()
    def handler(req):
        assert req.url.path=='/v1/images/edits' and req.content.count(b'name="image[]"')==14
        assert b'name="resolution"' in req.content and b'4k' in req.content and PNG in req.content
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        value=NeironychAdapter(client,'synthetic',routes,media,enabled=True)
        result=value.submit(request_key=str(uuid4()),actor_id=uid,kind='image',payload={'model':'nano-banana-3','mode':'image','prompt':'Synthetic edit',
          'count':1,'reference_ids':[id]*14,'quality':'4K','aspect_ratio':'1:1','provider_route_version':routes['nano-banana-3'].version})
        assert result.state=='done' and result.media[0].data==PNG

def test_expanded_quote_modes_and_exact_kling_billing(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'expanded.db'));store.initialize_local_schema()
    catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        catalog_admin_id=uid
    catalog.grant_local_admin(1)
    registry=ModelRegistry(store);registry.stage_local(1)
    keys=('seedream/5-pro-image-to-image','seedream/5-pro-text-to-image','gpt-image-2-text-to-image','gpt-image-2-image-to-image',
        'gpt-image-2.5-sunburst','wan/3-0-video','wan/3-0-video-prime','minimax-h3/text-to-video','kling-4.0/reference-to-video')
    with store.transaction() as s:
        for key in keys:s.get(CatalogModel,key).enabled=True # synthetic only
    svc=GenerationService(store,enabled=True);media=MediaStore(store);Wallet(store).credit(uid,'synthetic',100000)
    ref=media.create_reference(uid,Output(PNG,'reference.png','image/png'))['id']
    seedream=GenerationInput(model=keys[0],prompt='Synthetic',mode='image',quality='2K',aspect_ratio='16:9',reference_ids=[ref])
    assert svc.quote(uid,'image',seedream).cost_minor==200
    with pytest.raises(GenerationError):svc.quote(uid,'image',seedream.model_copy(update={'model':keys[1]}))
    with pytest.raises(GenerationError):svc.quote(uid,'image',seedream.model_copy(update={'count':2}))
    gpt=GenerationInput(model=keys[2],prompt='Synthetic',quality='1K',aspect_ratio='1:1')
    assert svc.quote(uid,'image',gpt).cost_minor==150
    with pytest.raises(GenerationError):svc.quote(uid,'image',gpt.model_copy(update={'quality':'4K'}))
    assert svc.quote(uid,'image',gpt.model_copy(update={'model':keys[4],'quality':'4K','aspect_ratio':'16:9'})).cost_minor==150
    wan=GenerationInput(model=keys[5],prompt='Synthetic',duration=5,resolution='720p',generate_audio=False)
    assert svc.quote(uid,'video',wan).cost_minor==2000
    prime=wan.model_copy(update={'model':keys[6],'aspect_ratio':'16:9','generate_audio':None})
    assert svc.quote(uid,'video',prime).cost_minor==9000
    with pytest.raises(GenerationError):svc.quote(uid,'video',prime.model_copy(update={'duration':3}))
    with pytest.raises(GenerationError):svc.quote(uid,'video',prime.model_copy(update={'generate_audio':False}))
    h3=wan.model_copy(update={'model':keys[7],'resolution':'2k','aspect_ratio':'16:9','generate_audio':None})
    assert svc.quote(uid,'video',h3).cost_minor==3500
    kling=h3.model_copy(update={'model':keys[8],'resolution':'720p'})
    with pytest.raises(GenerationError):svc.quote(uid,'video',kling.model_copy(update={'prompt':'@image_1'}))
    q=svc.quote(uid,'video',kling);assert q.cost_minor==14250 and q.billable_duration_us==5000000
    job=svc.submit(uid,'video',SubmitInput(**kling.model_dump(),request_key='kling-synthetic',quote_revision=q.revision,quoted_minor=q.cost_minor))
    from apix_max.db import GenerationJob
    with store.transaction() as s:payload=s.get(GenerationJob,job['id']).payload
    task=str(uuid4());op=str(uuid4());calls=[];billed=4
    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith('/content'):
            return httpx.Response(200,content=b'\x00\x00\x00\x18ftypisom'+b'synthetic')
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':billed}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=NeironychAdapter(client,'synthetic',candidate_routes(),media,enabled=True)
        assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).result=={'reason':'billing_mismatch'}
        assert not any(c.endswith('/content') for c in calls)
        billed=5
        assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).state=='done'
