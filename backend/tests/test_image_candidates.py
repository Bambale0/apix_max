import base64
from uuid import uuid4
import httpx
import pytest
from apix_max.auth import Identity
from apix_max.catalog import Catalog,CatalogConflict,CatalogDenied,PriceChange
from apix_max.db import CatalogModel,Store
from apix_max.generation import GenerationService,GenerationError,GenerationInput
from apix_max.generation_runtime import route_registry
from apix_max.image_candidates import CAPS,reviewed_image_candidates,upgrade_local_images,GATEWAY_COMMIT
from apix_max.media import MediaStore,Output
from apix_max.model_registry import ModelRegistry
from apix_max.neironych import NeironychAdapter

PNG=b'\x89PNG\r\n\x1a\nsynthetic'


def test_image_upgrade_preserves_price_requires_disabled_model_and_no_activation(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'images.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id;store.get_or_create(s,Identity(2,'Other','',None,'ru'))
    catalog.grant_local_admin(1)
    with pytest.raises(CatalogConflict):upgrade_local_images(store,1)
    ModelRegistry(store).stage_local(1)
    with pytest.raises(CatalogDenied):upgrade_local_images(store,2)
    with store.transaction() as s:rev=s.get(CatalogModel,'nano-banana-2').revision
    catalog.change_price(uid,'nano-banana-2',PriceChange(expected_revision=rev,credits_minor=125,quality_price_minor={'1K':125,'2K':150,'4K':225}))
    assert upgrade_local_images(store,1)=={'upgraded':4,'unchanged':0,'enabled':0}
    assert upgrade_local_images(store,1)=={'upgraded':0,'unchanged':4,'enabled':0}
    assert ModelRegistry(store).stage_local(1)['unchanged']==19
    with store.transaction() as s:
        row=s.get(CatalogModel,'nano-banana-2');assert row.revision==rev+2 and row.contract['generation']['quality_price_minor']=={'1K':125,'2K':150,'4K':225}
        assert row.contract['candidate_evidence']['gateway_contract_commit']==GATEWAY_COMMIT
    assert store.catalog('image')==[]
    with store.transaction() as s:s.get(CatalogModel,'nano-banana-2').enabled=True
    with pytest.raises(CatalogConflict):upgrade_local_images(store,1)


def test_four_exact_edit_routes_admission_and_transport(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'routes.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id;other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1);upgrade_local_images(store,1)
    with store.transaction() as s:
        for k in CAPS:s.get(CatalogModel,k).enabled=True # synthetic only
    media=MediaStore(store);svc=GenerationService(store,enabled=True)
    photo=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id'];foreign=media.create_reference(other,Output(PNG,'other.png','image/png'))['id']
    registry=route_registry()
    for key,(_,spec,route) in reviewed_image_candidates().items():
        cap,ratios=CAPS[key];assert registry[key,route.version]==route
        p=GenerationInput(model=key,prompt='Synthetic',mode='image',quality=spec.quality[-1],aspect_ratio=ratios[-1],reference_ids=[photo]*cap)
        q=svc.quote(uid,'image',p);assert q.cost_minor==spec.quality_price_minor[p.quality]
        text=p.model_copy(update={'mode':'text','reference_ids':[]});assert svc.quote(uid,'image',text).cost_minor==q.cost_minor
        for changes in ({'reference_ids':[photo]*(cap+1)},{'reference_ids':[foreign]},{'aspect_ratio':'auto'},{'count':2},{'quality':'8K'}):
            with pytest.raises(GenerationError):svc.quote(uid,'image',p.model_copy(update=changes))
        calls=[]
        def handler(req):
            calls.append(req);assert req.url.path=='/v1/images/edits' and req.content.count(b'name="image[]"')==cap
            assert req.content.count(PNG)==cap and p.quality.lower().encode() in req.content and p.aspect_ratio.encode() in req.content
            return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            adapter=NeironychAdapter(client,'synthetic',{key:route},media,enabled=True)
            payload={**p.model_dump(),'provider_route_version':route.version}
            for changes in ({'reference_ids':[photo]*(cap+1)},{'reference_ids':[foreign]},{'aspect_ratio':'auto'},{'count':2},{'quality':'8K'},{'mode':'text'}):
                assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='image',payload={**payload,**changes}).state=='rejected'
            assert not calls
            result=adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='image',payload=payload)
            assert result.state=='done' and result.media[0].data==PNG and len(calls)==1


def test_image_upgrade_atomic_refuses_existing_job(tmp_path):
    from apix_max.generation import SubmitInput
    from apix_max.wallet import Wallet
    store=Store('sqlite:///'+str(tmp_path/'existing.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1);key='nano-banana-pro'
    with store.transaction() as s:s.get(CatalogModel,key).enabled=True
    Wallet(store).credit(uid,'synthetic',1000);svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,prompt='Synthetic',quality='1K');q=svc.quote(uid,'image',p)
    svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='synthetic',quote_revision=q.revision,quoted_minor=q.cost_minor))
    with store.transaction() as s:s.get(CatalogModel,key).enabled=False
    with pytest.raises(CatalogConflict):upgrade_local_images(store,1)
    with store.transaction() as s:
        for k in CAPS:assert 'matched-v1' in s.get(CatalogModel,k).contract['provider']['version']
