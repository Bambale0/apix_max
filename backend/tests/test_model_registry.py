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
    assert ModelRegistry(store).stage_local(1)=={'staged':10,'unchanged':0,'enabled':0}
    assert ModelRegistry(store).stage_local(1)=={'staged':0,'unchanged':10,'enabled':0}
    assert store.catalog('image')==[] and store.catalog('video')==[]
    with store.transaction() as s:
        row=s.get(CatalogModel,'nano-banana-3');rev=row.revision
        assert row.contract['generation']['quality_price_minor']=={'1K':100,'2K':150,'4K':200}
        assert row.contract['candidate_evidence']['source_tiers']['4K']['upstream_public_rub']=='3.02'
        assert s.get(CatalogModel,'happywan').contract['generation']['resolution_price_minor']=={'480p':200,'720p':400,'1080p':600}
    with pytest.raises(CatalogConflict):catalog.change_price(uid,'nano-banana-3',PriceChange(expected_revision=rev,credits_minor=110))
    changed=catalog.change_price(uid,'nano-banana-3',PriceChange(expected_revision=rev,credits_minor=110,quality_price_minor={'1K':110,'2K':155,'4K':205}))
    assert changed['revision']==rev+1 and not changed['enabled']
    assert ModelRegistry(store).stage_local(1)['unchanged']==10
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
    assert len(rows)==len(routes)==10 and sum(len(r['evidence']) for r in rows)==26
    for row in rows:
        key=row['key'];spec=row['generation'];route=routes[key]
        options={k:spec[k][0] for k in ('quality','resolution','duration','aspect_ratio') if spec.get(k)}
        call=[]
        def handler(req):
            call.append(req);body=json.loads(req.content)
            assert body['model']==row['upstream_model']
            assert 'quality' not in body
            if row['kind']=='image':
                assert req.url.path=='/v1/images/generations'
                assert body['resolution']==options['quality'].lower()
                return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
            assert req.url.path=='/v1/videos/generations' and body['resolution']==options['resolution']
            return httpx.Response(202,json={'request_id':str(uuid4())})
        payload={'model':key,'prompt':'Synthetic', 'mode':'text','reference_ids':[],'count':1,'provider_route_version':route.version,**options}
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
