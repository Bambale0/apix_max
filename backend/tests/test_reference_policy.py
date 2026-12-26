import json
from uuid import uuid4
import httpx
import pytest
from apix_max.auth import Identity
from apix_max.catalog import Catalog,CatalogConflict,CatalogDenied,PriceChange
from apix_max.db import CatalogModel,Store
from apix_max.generation import GenerationService,GenerationError,GenerationInput
from apix_max.media import MediaStore,Output
from apix_max.model_registry import ModelRegistry
from apix_max.neironych import NeironychAdapter
from apix_max.omni_candidates import advanced_candidates,advanced_transport_candidates,upgrade_local_references,WAN_KEYS,KLING_KEY
from apix_max.upload_tickets import UploadTicketTransport
from test_omni_refs import PNG,audio_bytes,make_ticket


def test_contract_stage_upgrade_preserves_prices_and_stays_disabled(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'upgrade.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        store.get_or_create(s,Identity(2,'Other','',None,'ru'))
    catalog.grant_local_admin(1)
    with pytest.raises(CatalogConflict):upgrade_local_references(store,1)
    ModelRegistry(store).stage_local(1)
    with pytest.raises(CatalogDenied):upgrade_local_references(store,2)
    with store.transaction() as s:rev=s.get(CatalogModel,WAN_KEYS[0]).revision
    catalog.change_price(uid,WAN_KEYS[0],PriceChange(expected_revision=rev,credits_minor=225,resolution_price_minor={'480p':225,'720p':425,'1080p':625}))
    assert upgrade_local_references(store,1)=={'upgraded':6,'unchanged':0,'enabled':0}
    assert upgrade_local_references(store,1)=={'upgraded':0,'unchanged':6,'enabled':0}
    assert ModelRegistry(store).stage_local(1)['unchanged']==19
    with store.transaction() as s:
        row=s.get(CatalogModel,WAN_KEYS[0]);assert row.revision==rev+2 and row.contract['generation']['resolution_price_minor']['720p']==425
        assert row.contract['candidate_evidence']['supersedes'] and not row.enabled
    assert store.catalog('video')==[]
    with store.transaction() as s:s.get(CatalogModel,WAN_KEYS[0]).enabled=True
    with pytest.raises(CatalogConflict):upgrade_local_references(store,1)


def test_exact_reference_quote_and_preflight_before_any_ticket(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'quotes.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1);upgrade_local_references(store,1)
    with store.transaction() as s:
        for k in (*WAN_KEYS,KLING_KEY):s.get(CatalogModel,k).enabled=True # synthetic only
    visible={m['key']:m for m in store.catalog('video')}
    assert visible[WAN_KEYS[1]]['native_typed_references'] is True and visible[WAN_KEYS[1]]['reference_limits']=={'image':10,'audio':5}
    assert 'reference_policy' not in visible[WAN_KEYS[1]] and 'generation' not in visible[WAN_KEYS[1]]
    media=MediaStore(store);svc=GenerationService(store,enabled=True)
    photo=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id']
    foreign=media.create_reference(other,Output(PNG,'other.png','image/png'))['id']
    audio=media.create_reference(uid,Output(audio_bytes(),'voice.wav','audio/wav'))['id']
    fake=media.create_reference(uid,Output(b'not audio','bad.wav','audio/wav'))['id']
    video=media.create_reference(uid,Output(b'not video','bad.mp4','video/mp4'))['id']
    p=GenerationInput(model=WAN_KEYS[1],mode='image',prompt='Animate @Image 1 and @Image 2 using @Audio 1',duration=5,aspect_ratio='16:9',resolution='720p',reference_ids=[photo,audio,photo])
    quote=svc.quote(uid,'video',p);assert quote.cost_minor==9000 and quote.billable_duration_us==5_000_000
    for changes in ({'reference_ids':[photo,foreign,photo]},{'reference_ids':[photo,fake,photo]},{'reference_ids':[audio]},
                    {'reference_ids':[photo,video]},{'reference_ids':[photo]*11},{'prompt':'@Audio 2'},{'prompt':'@image_1'},
                    {'generate_audio':False},{'mode':'text'}):
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=changes))
    kling=p.model_copy(update={'model':KLING_KEY,'reference_ids':[photo,photo],'prompt':'Animate @Image 2','generate_audio':False})
    q=svc.quote(uid,'video',kling);assert q.cost_minor==14250 and q.billable_duration_us==5_000_000
    with pytest.raises(GenerationError):svc.quote(uid,'video',kling.model_copy(update={'reference_ids':[photo,audio]}))
    routes={k:r for k,(_,_,r) in advanced_candidates().items()};calls=[];posts=[];uploads=[]
    def upstream(req):
        calls.append(req.url.path)
        if req.url.path=='/v1/media/uploads':return httpx.Response(200,json=make_ticket(len(calls)))
        posts.append(json.loads(req.content));return httpx.Response(202,json={'request_id':str(uuid4())})
    def storage(req):
        assert 'authorization' not in req.headers;uploads.append(req.content);return httpx.Response(200)
    with httpx.Client(transport=httpx.MockTransport(upstream)) as client,httpx.Client(transport=httpx.MockTransport(storage)) as raw:
        adapter=NeironychAdapter(client,'synthetic',routes,media,enabled=True,upload_transport=UploadTicketTransport(raw,{'upload.example.test','media.example.test'}))
        payload={**p.model_dump(),'provider_route_version':routes[p.model].version,'billable_duration_us':5_000_000}
        for bad in ({'reference_ids':[photo,video]},{'reference_ids':[photo,fake]},{'reference_ids':[photo]*11},{'prompt':'@Image 3'},{'reference_ids':[foreign]}):
            assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,**bad}).state=='rejected'
        assert not calls and not uploads
        assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload=payload).state=='accepted'
        assert calls==['/v1/media/uploads']*3+['/v1/videos/generations'] and uploads==[PNG,audio_bytes(),PNG]
        assert posts[0]['prompt']==p.prompt and len(posts[0]['reference_images'])==2 and len(posts[0]['reference_audios'])==1 and 'generate_audio' not in posts[0]


def test_transport_only_durations_and_dependencies_are_exact():
    plans=advanced_transport_candidates();wan=plans['wan-3'];h3=plans['minimax-h3'];kling=plans['kling-4.0']
    def check(policy,refs,mode='video',duration=5,prompt='Use @Video 1'):
        return policy.check(mode=mode,duration=duration,prompt=prompt,refs=refs)
    def ft(kind,us):return kind,100,us
    check(wan,[ft('video',15_000_000)],duration=15)
    for refs,duration in (([ft('video',15_000_001)],5),([ft('video',8_000_000),ft('video',8_000_000)],5),([ft('video',15_000_000)],16),([ft('video',None)],5)):
        with pytest.raises(ValueError):check(wan,refs,duration=duration)
    check(h3,[ft('video',2_000_000),ft('audio',15_000_000)])
    for refs in ([ft('video',1_999_999)],[ft('video',2_000_000),ft('audio',15_000_001)], [ft('video',8_000_000),ft('video',8_000_000)]):
        with pytest.raises(ValueError):check(h3,refs)
    with pytest.raises(ValueError):check(h3,[ft('audio',3_000_000)],mode='audio',prompt='@Audio 1')
    check(kling,[ft('video',30_000_000)])
    for refs in ([ft('video',2_999_999)],[ft('video',15_000_000),ft('video',15_000_001)],[ft('video',3_000_000),ft('audio',3_000_000)]):
        with pytest.raises(ValueError):check(kling,refs)


def test_seedance_image_only_revisions_exact_default_seconds_and_preflight(tmp_path):
    from apix_max.omni_candidates import SEEDANCE_KEYS,SEEDANCE_GATEWAY_COMMIT
    from apix_max.generation_runtime import route_registry
    store=Store('sqlite:///'+str(tmp_path/'seedance.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1);upgrade_local_references(store,1)
    with store.transaction() as s:
        for k in SEEDANCE_KEYS:
            row=s.get(CatalogModel,k);assert row.contract['candidate_evidence']['gateway_contract_commit']==SEEDANCE_GATEWAY_COMMIT
            row.enabled=True # synthetic only
    media=MediaStore(store);svc=GenerationService(store,enabled=True)
    photo=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id']
    audio=media.create_reference(uid,Output(audio_bytes(),'voice.wav','audio/wav'))['id'];video=media.create_reference(uid,Output(b'invalid','video.mp4','video/mp4'))['id']
    for key,cap in zip(SEEDANCE_KEYS,(9,30)):
        _,spec,route=advanced_candidates()[key];assert route_registry()[key,route.version]==route
        p=GenerationInput(model=key,mode='image',prompt=f'Animate @Image {cap}',duration=5,aspect_ratio='16:9',resolution='720p',reference_ids=[photo]*cap,
            generate_audio=False if key==SEEDANCE_KEYS[1] else None)
        q=svc.quote(uid,'video',p);assert q.cost_minor==spec.resolution_price_minor['720p']*5 and q.billable_duration_us==5_000_000
        assert svc.quote(uid,'video',p.model_copy(update={'mode':'text','reference_ids':[],'prompt':'Synthetic'})).cost_minor==q.cost_minor
        for changes in ({'reference_ids':[photo]*(cap+1)},{'reference_ids':[photo,audio]},{'reference_ids':[photo,video]},{'aspect_ratio':'adaptive'},{'duration':3},{'resolution':'4k'}):
            with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=changes))
        calls=[];uploads=[];posts=[]
        def upstream(req):
            calls.append(req.url.path)
            if req.url.path=='/v1/media/uploads':return httpx.Response(200,json=make_ticket(len(calls)))
            posts.append(json.loads(req.content));return httpx.Response(202,json={'request_id':str(uuid4())})
        def storage(req):uploads.append(req.content);return httpx.Response(200)
        with httpx.Client(transport=httpx.MockTransport(upstream)) as client,httpx.Client(transport=httpx.MockTransport(storage)) as raw:
            adapter=NeironychAdapter(client,'synthetic',{key:route},media,enabled=True,upload_transport=UploadTicketTransport(raw,{'upload.example.test','media.example.test'}))
            payload={**p.model_dump(),'provider_route_version':route.version,'billable_duration_us':5_000_000}
            for bad in ({'reference_ids':[photo]*(cap+1)},{'reference_ids':[photo,audio]},{'aspect_ratio':'adaptive'},{'duration':3},{'resolution':'4k'},{'prompt':f'@Image {cap+1}'}):
                assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,**bad}).state=='rejected'
            assert not calls and not uploads
            assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload=payload).state=='accepted'
            assert len(uploads)==cap and all(x==PNG for x in uploads) and len(posts[0]['reference_images'])==cap
            assert not {'reference_videos','reference_audios','draft','omni_reference_task_type'}.intersection(posts[0])


def test_grok_15_reference_upgrade_exact_source_rates_and_marker_translation(tmp_path):
    from apix_max.omni_candidates import GROK_KEY,GROK_RATIOS
    from apix_max.generation_runtime import route_registry
    store=Store('sqlite:///'+str(tmp_path/'grok.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1);upgrade_local_references(store,1)
    base,spec,route=advanced_candidates()[GROK_KEY];assert route_registry()[GROK_KEY,route.version]==route
    with store.transaction() as s:
        row=s.get(CatalogModel,GROK_KEY);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'480p':60,'720p':100}
        row.enabled=True # synthetic only
    media=MediaStore(store);svc=GenerationService(store,enabled=True)
    photo=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id']
    foreign=media.create_reference(other,Output(PNG,'other.png','image/png'))['id']
    audio=media.create_reference(uid,Output(audio_bytes(),'voice.wav','audio/wav'))['id']
    p=GenerationInput(model=GROK_KEY,mode='image',prompt='Animate @Image 1 and @Image 7',duration=5,aspect_ratio='16:9',resolution='720p',reference_ids=[photo]*7)
    q=svc.quote(uid,'video',p);assert q.cost_minor==500 and q.billable_duration_us==5_000_000
    assert svc.quote(uid,'video',p.model_copy(update={'resolution':'480p'})).cost_minor==300
    assert svc.quote(uid,'video',p.model_copy(update={'mode':'text','reference_ids':[],'prompt':'Animate'})).cost_minor==500
    invalid=({'reference_ids':[photo]*8},{'reference_ids':[photo,foreign]},{'reference_ids':[photo,audio]},{'prompt':'@Image 8'},{'prompt':'<IMAGE_0>'},{'prompt':'<AUDIO_0>'},{'prompt':'@image1'},{'resolution':'1080p'},{'aspect_ratio':'auto'},{'duration':16},{'generate_audio':False})
    for change in invalid:
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=change))
    for refs in ([('image',10*1024*1024+1,None)],[('image',10*1024*1024,None)]*5):
        with pytest.raises(ValueError):route.reference_policy.check(mode='image',prompt='@Image 1',duration=5,refs=refs)
    calls=[];posts=[];uploads=[];task=str(uuid4());op=str(uuid4());billed=5
    def upstream(req):
        calls.append(req.url.path)
        if req.url.path=='/v1/media/uploads':return httpx.Response(200,json=make_ticket(len(calls)))
        if req.url.path=='/v1/videos/generations':posts.append(json.loads(req.content));return httpx.Response(202,json={'request_id':task})
        if req.url.path.endswith('/content'):return httpx.Response(200,content=b'\x00\x00\x00\x18ftypisom'+b'synthetic')
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':billed}})
    def storage(req):assert 'authorization' not in req.headers;uploads.append(req.content);return httpx.Response(200)
    with httpx.Client(transport=httpx.MockTransport(upstream)) as client,httpx.Client(transport=httpx.MockTransport(storage)) as raw:
        adapter=NeironychAdapter(client,'synthetic',{GROK_KEY:route},media,enabled=True,upload_transport=UploadTicketTransport(raw,{'upload.example.test','media.example.test'}))
        payload={**p.model_dump(),'provider_route_version':route.version,'billable_duration_us':5_000_000}
        for change in invalid:assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert not calls and not uploads
        assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload=payload).state=='accepted'
        assert len(uploads)==7 and all(x==PNG for x in uploads)
        assert posts[0]['prompt']=='Animate <IMAGE_0> and <IMAGE_6>' and len(posts[0]['reference_images'])==7
        assert payload['prompt']==p.prompt and not {'reference_videos','reference_audios','generate_audio'}.intersection(posts[0])
        billed=6;assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).result=={'reason':'billing_mismatch'}
        assert not any(c.endswith('/content') for c in calls)
        billed=5;assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).state=='done'
