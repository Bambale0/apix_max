import hashlib
import json
import re
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import CatalogModel,GenerationJob,MarketUploadBinding,Store,WalletReservation
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,GenerationError
from apix_max.generation_worker import cycle_once
from apix_max.kie_candidates import stage_local
from apix_max.kie_market import MarketAdapter,EDIT_KEY,EDIT_VERSION,market_routes
from apix_max.kie_runtime import KieRuntime
from apix_max.media import MediaStore,Output
from apix_max.wallet import Wallet

PNG=b'\x89PNG\r\n\x1a\nsynthetic-result'
JPEG=b'\xff\xd8\xffsynthetic-photo'
HOST='results.example.test'
TASK='edit-'+uuid4().hex

@pytest.fixture
def setup(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'market-edit.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
    catalog.grant_local_admin(1);assert stage_local(store,1,key=EDIT_KEY)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=EDIT_KEY)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,EDIT_KEY);spec=row.contract['generation']
        assert not row.enabled and spec['modes']==['image'] and spec['max_refs']==3 and spec['quality_price_minor']=={'2K':150,'4K':250}
        row.enabled=True # synthetic test only
    Wallet(store).credit(uid,'synthetic',10000)
    media=MediaStore(store);a=media.create_reference(uid,Output(PNG,'name.png','image/png'))['id'];b=media.create_reference(uid,Output(JPEG,'name.jpg','image/jpeg'))['id']
    foreign=media.create_reference(other,Output(PNG,'foreign.png','image/png'))['id']
    return store,uid,media,a,b,foreign

def create_job(store,uid,refs):
    svc=GenerationService(store,enabled=True);p=GenerationInput(model=EDIT_KEY,prompt='Synthetic edit',mode='image',quality='4K',aspect_ratio='21:9',reference_ids=refs)
    q=svc.quote(uid,'image',p);assert q.cost_minor==250
    return svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']

def receipt(req,body):
    # Parse real multipart encoding, not adapter-internal method arguments.
    from email.parser import BytesParser
    from email.policy import default
    msg=BytesParser(policy=default).parsebytes(b'Content-Type: '+req.headers['content-type'].encode()+b'\r\n\r\n'+req.content)
    parts={p.get_param('name',header='content-disposition'):p for p in msg.iter_parts()}
    assert set(parts)=={'file','uploadPath','fileName'}
    name=parts['fileName'].get_payload(decode=True).decode();folder=parts['uploadPath'].get_payload(decode=True).decode()
    data=parts['file'].get_payload(decode=True)
    assert parts['file'].get_filename()==name and re.fullmatch(r'[a-f0-9]{32}\.(png|jpg)',name)
    assert re.fullmatch(r'max-studio/[a-f0-9]{32}',folder)
    assert data==body
    path='kieai/test/'+folder+'/'+name
    return {'success':True,'code':200,'data':{'fileName':name,'filePath':path,'downloadUrl':'https://tempfile.redpandaai.co/'+path,'fileSize':len(data),
        'mimeType':parts['file'].get_content_type(),'uploadedAt':'2026-12-26T00:00:00Z'}}

def test_edit_reference_upload_order_binding_and_private_result(setup):
    store,uid,media,a,b,foreign=setup
    with pytest.raises(GenerationError):create_job(store,uid,[foreign])
    with pytest.raises(GenerationError):create_job(store,uid,[a,b,a,b])
    job=create_job(store,uid,[a,b,a])
    uploaded=[];requests=[];poll_urls=[];raw_calls=[];create=[]
    def api(req):
        requests.append(req);assert req.headers['authorization']=='Bearer synthetic' and 'cookie' not in req.headers
        if req.url.host=='kieai.redpandaai.co':
            assert req.url.path=='/api/file-stream-upload' and req.method=='POST'
            obj=receipt(req,[PNG,JPEG,PNG][len(uploaded)])
            uploaded.append(obj['data']['downloadUrl'])
            return httpx.Response(200,json=obj,headers={'set-cookie':'sid=unsafe'})
        if req.method=='POST':
            data=json.loads(req.content);create.append(data)
            assert data=={'model':EDIT_KEY,'input':{'prompt':'Synthetic edit','aspect_ratio':'21:9','quality':'high','image_urls':uploaded}}
            with store.transaction() as s:
                proof=s.get(MarketUploadBinding,job).evidence
                assert [p['media_id'] for p in proof]==[a,b,a] and [p['url_sha256'] for p in proof]==[hashlib.sha256(u.encode()).hexdigest() for u in uploaded]
                assert all('url' not in p for p in proof)
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        assert req.url.params['taskId']==TASK
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':EDIT_KEY,'state':'success','creditsConsumed':6.5,
            'param':json.dumps({'model':EDIT_KEY,'input':json.dumps({**create[0]['input'],'image_urls':poll_urls})}),
            'resultJson':json.dumps({'resultUrls':['https://'+HOST+'/synthetic.png']})}})
    def raw(req):
        raw_calls.append(req);assert 'authorization' not in req.headers and 'cookie' not in req.headers
        return httpx.Response(200,content=PNG)
    with httpx.Client(transport=httpx.MockTransport(api),cookies={'unsafe':'x'}) as c,httpx.Client(transport=httpx.MockTransport(raw)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        scope={(EDIT_KEY,'image',EDIT_VERSION)};assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert len(uploaded)==3 and len(set(uploaded))==3 and len(create)==1
        with store.transaction() as s:row=s.get(GenerationJob,job);op=row.provider_client_id;payload=row.payload
        assert adapter.submit(request_key=op,actor_id=uid,kind='image',payload=payload).state=='unknown'
        assert len(requests)==4
        poll_urls[:]=[uploaded[1],uploaded[0],uploaded[2]]
        assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown'
        assert not raw_calls
        poll_urls[:]=uploaded
        now=datetime.now(timezone.utc)+timedelta(seconds=5)
        assert cycle_once(store,adapter,scope,recovery=True,now=now)['polled_terminal']
        assert len(raw_calls)==1
    with store.transaction() as s:
        row=s.get(GenerationJob,job);assert row.status=='done';mid=row.result['media_ids'][0]
        assert s.scalar(select(WalletReservation.status).where(WalletReservation.user_id==uid))=='captured'
    assert media.get(uid,mid,'result').data==PNG

@pytest.mark.parametrize('bad',['redirect','wrong-host','wrong-size','wrong-filename','encoded-path','wrong-path'])
def test_upload_receipt_fail_closed_before_paid_submission(setup,bad):
    store,uid,media,a,b,foreign=setup;job=create_job(store,uid,[a,b]);calls=[]
    def handler(req):
        calls.append(req);assert req.url.host=='kieai.redpandaai.co'
        if bad=='redirect':return httpx.Response(302,headers={'location':'https://evil.example/x'})
        obj=receipt(req,PNG);d=obj['data']
        if bad=='wrong-host':d['downloadUrl']=d['downloadUrl'].replace('tempfile.redpandaai.co','evil.example')
        elif bad=='wrong-size':d['fileSize']+=1
        elif bad=='wrong-filename':d['fileName']='some-other.png'
        elif bad=='encoded-path':d['downloadUrl']=d['downloadUrl'].replace('/max-studio/','/max-studio/%2e%2e/')
        elif bad=='wrong-path':d['downloadUrl']=d['downloadUrl'].replace('/max-studio/','/other/')
        return httpx.Response(200,json=obj)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c,httpx.Client(transport=httpx.MockTransport(lambda req:pytest.fail('Unexpected result fetch'))) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        assert cycle_once(store,adapter,{(EDIT_KEY,'image',EDIT_VERSION)},dispatch=True)['submitted']
    assert len(calls)==1
    with store.transaction() as s:
        assert s.get(GenerationJob,job).status=='failed'
        assert s.get(MarketUploadBinding,job).evidence==[]
        assert s.scalar(select(WalletReservation.status).where(WalletReservation.user_id==uid))=='refunded'

def test_edit_requires_separate_upload_review_and_owned_preflight(setup):
    store,uid,media,a,b,foreign=setup;job=create_job(store,uid,[a,b])
    env={'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':EDIT_KEY+'@'+EDIT_VERSION,'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,
        'MAX_GENERATION_KIE_REVIEWED':'1','MAX_GENERATION_KIE_DISPATCH_ENABLED':'1'}
    assert not KieRuntime.from_env(env).reviewed
    reviewed=KieRuntime.from_env({**env,'MAX_GENERATION_KIE_UPLOAD_REVIEWED':'1'})
    assert reviewed.reviewed and not reviewed.live_dispatch
    from apix_max.db import MediaObject
    with store.transaction() as s:s.get(MediaObject,b).sha256='0'*64
    with httpx.Client(transport=httpx.MockTransport(lambda req:pytest.fail('Invalid preflight must not upload'))) as c,httpx.Client(transport=httpx.MockTransport(lambda req:pytest.fail('Unexpected result fetch'))) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        assert cycle_once(store,adapter,{(EDIT_KEY,'image',EDIT_VERSION)},dispatch=True)['submitted']
    with store.transaction() as s:assert s.get(GenerationJob,job).status=='failed' and s.get(MarketUploadBinding,job) is None


def test_legacy_grok_animate_conditional_ratio_owned_upload_and_marker_mapping(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import GROK_ANIMATE_KEY,GROK_ANIMATE_VERSION
    from apix_max.db import MediaObject
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    path=tmp_path/'synthetic.mp4';subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=6','-c:v','mpeg4','-y',str(path)],check=True,timeout=10);mp4=path.read_bytes()
    store,uid,media,a,b,foreign=setup
    assert stage_local(store,1,key=GROK_ANIMATE_KEY)['staged']==1
    assert stage_local(store,1,key=GROK_ANIMATE_KEY)['unchanged']==1
    with store.transaction() as s:
        row=s.get(CatalogModel,GROK_ANIMATE_KEY);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'480p':60,'720p':100}
        row.enabled=True # synthetic only
    spec=next(x for x in store.catalog('video') if x['key']==GROK_ANIMATE_KEY)
    assert spec['aspect_ratio_min_refs']==2 and spec['reference_limits']=={'image':7} and spec['native_typed_references']
    svc=GenerationService(store,enabled=True)
    one=GenerationInput(model=GROK_ANIMATE_KEY,prompt='Animate @Image 1',mode='image',duration=6,resolution='480p',reference_ids=[a])
    assert svc.quote(uid,'video',one).cost_minor==360
    p=one.model_copy(update={'prompt':'Mix @Image 1 and @Image 2','reference_ids':[a,b],'aspect_ratio':'16:9','resolution':'720p'});q=svc.quote(uid,'video',p)
    assert q.cost_minor==600 and q.billable_duration_us==6_000_000
    from apix_max.trends import TrendService,TrendDraft
    trend=TrendDraft(title='Synthetic animation',category='QA',kind='video',model=GROK_ANIMATE_KEY,prompt='Animate @Image 1',mode='image',count=1,duration=6,resolution='480p',reference_slots=['Ваше фото'])
    with store.transaction() as s:
        assert TrendService(store,svc)._validate(s,uid,trend)['aspect_ratio'] is None
        with pytest.raises(GenerationError):TrendService(store,svc)._validate(s,uid,trend.model_copy(update={'aspect_ratio':'16:9'}))
        two=trend.model_copy(update={'reference_slots':['Фото 1','Фото 2'],'aspect_ratio':'16:9'})
        assert TrendService(store,svc)._validate(s,uid,two)['aspect_ratio']=='16:9'
        with pytest.raises(GenerationError):TrendService(store,svc)._validate(s,uid,two.model_copy(update={'aspect_ratio':None}))
    for params in (one.model_copy(update={'aspect_ratio':'16:9'}),p.model_copy(update={'aspect_ratio':None}),p.model_copy(update={'reference_ids':[a,foreign]}),p.model_copy(update={'reference_ids':[a]*8}),p.model_copy(update={'prompt':'@Image 3'}),p.model_copy(update={'prompt':'@image1'}),p.model_copy(update={'prompt':'<IMAGE_0>'}),p.model_copy(update={'generate_audio':False})):
        with pytest.raises(GenerationError):svc.quote(uid,'video',params)
    large=media.create_reference(uid,Output(PNG+b'x'*(10*1024*1024),'large.png','image/png'))['id']
    with pytest.raises(GenerationError):svc.quote(uid,'video',one.model_copy(update={'reference_ids':[large]}))
    job=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    calls=[];uploads=[];creates=[];poll_urls=[];downloads=[]
    scope={(GROK_ANIMATE_KEY,'video',GROK_ANIMATE_VERSION)}
    def api(req):
        calls.append(req);assert req.headers['authorization']=='Bearer synthetic' and 'cookie' not in req.headers
        if req.url.host=='kieai.redpandaai.co':
            obj=receipt(req,[PNG,JPEG][len(uploads)]);uploads.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            body=json.loads(req.content);creates.append(body)
            assert body=={'model':GROK_ANIMATE_KEY,'input':{'prompt':'Mix @image1 and @image2','duration':'6','resolution':'720p','mode':'normal','aspect_ratio':'16:9','image_urls':uploads}}
            with store.transaction() as s:assert [x['media_id'] for x in s.get(MarketUploadBinding,job).evidence]==[a,b]
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':GROK_ANIMATE_KEY,'state':'success','creditsConsumed':27,
            'param':json.dumps({'model':GROK_ANIMATE_KEY,'input':{**creates[0]['input'],'image_urls':poll_urls}}),
            'resultJson':json.dumps({'resultUrls':['https://'+HOST+'/synthetic.mp4']})}})
    def raw(req):downloads.append(req);assert 'authorization' not in req.headers;return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as c,httpx.Client(transport=httpx.MockTransport(raw)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        route=market_routes()[GROK_ANIMATE_KEY]
        one_payload={**one.model_dump(),'provider_route_version':route.version,'billable_duration_us':6_000_000}
        assert adapter._prepare(one_payload,route)['input']=={'prompt':'Animate @image1','duration':'6','resolution':'480p','mode':'normal'}
        with pytest.raises(ValueError):adapter._prepare({**one_payload,'aspect_ratio':'16:9'},route)
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert len(uploads)==2 and len(creates)==1
        with store.transaction() as s:row=s.get(GenerationJob,job);op=row.provider_client_id;payload=row.payload
        assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload=payload).state=='unknown' and len(calls)==3
        poll_urls[:]=list(reversed(uploads));assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown' and not downloads
        poll_urls[:]=uploads;assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    with store.transaction() as s:
        row=s.get(GenerationJob,job);assert row.status=='done' and row.payload['prompt']==p.prompt
        mid=row.result['media_ids'][0];assert s.scalar(select(WalletReservation.status).where(WalletReservation.operation_key==f'generation:{job}'))=='captured'
    assert len(downloads)==1 and media.get(uid,mid,'result').data==mp4 and Wallet(store).balance(uid)==9400
    env={'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':GROK_ANIMATE_KEY+'@'+GROK_ANIMATE_VERSION,'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,'MAX_GENERATION_KIE_REVIEWED':'1'}
    assert not KieRuntime.from_env(env).reviewed and KieRuntime.from_env({**env,'MAX_GENERATION_KIE_UPLOAD_REVIEWED':'1'}).reviewed


def test_kling_v3_turbo_one_owned_jpeg_png_without_markers(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import KLING_TURBO_IMAGE_KEY as key,KLING_TURBO_IMAGE_VERSION as version
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixtures')
    path=tmp_path/'three.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=3','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    mp4=path.read_bytes()
    store,uid,media,a,b,foreign=setup
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'720p':300,'1080p':500}
        row.enabled=True # synthetic only
    spec=next(x for x in store.catalog('video') if x['key']==key)
    assert spec['aspect_ratios']==[] and spec['modes']==['image'] and spec['max_refs']==1 and not spec['native_typed_references']
    svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,prompt='Animate the source photo',mode='image',duration=3,resolution='720p',reference_ids=[b])
    q=svc.quote(uid,'video',p);assert q.cost_minor==900 and q.billable_duration_us==3_000_000
    assert svc.quote(uid,'video',p.model_copy(update={'resolution':'1080p','reference_ids':[a]})).cost_minor==1500
    from apix_max.trends import TrendService,TrendDraft
    trend=TrendDraft(title='Synthetic animation',category='QA',kind='video',model=key,prompt=p.prompt,mode='image',count=1,duration=3,resolution='720p',reference_slots=['Ваше фото'])
    with store.transaction() as s:
        assert TrendService(store,svc)._validate(s,uid,trend)['aspect_ratio'] is None
        with pytest.raises(GenerationError):TrendService(store,svc)._validate(s,uid,trend.model_copy(update={'prompt':'Animate @Image 1'}))
        with pytest.raises(GenerationError):TrendService(store,svc)._validate(s,uid,trend.model_copy(update={'aspect_ratio':'16:9'}))

    webp=media.create_reference(uid,Output(b'RIFF\x10\x00\x00\x00WEBPsynthetic','ref.webp','image/webp'))['id']
    large=media.create_reference(uid,Output(PNG+b'x'*(10*1024*1024),'large.png','image/png'))['id']
    for changes in ({'reference_ids':[]},{'reference_ids':[a,b]},{'reference_ids':[foreign]},{'reference_ids':[webp]},{'reference_ids':[large]},
        {'aspect_ratio':'16:9'},{'generate_audio':False},{'mode':'text'},{'duration':4},{'prompt':'Animate @Image 1'}):
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=changes))
    job=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    calls=[];uploads=[];creates=[];poll_urls=[];downloads=[]
    scope={(key,'video',version)}
    def api(req):
        calls.append(req);assert req.headers['authorization']=='Bearer synthetic' and 'cookie' not in req.headers
        if req.url.host=='kieai.redpandaai.co':
            obj=receipt(req,JPEG);uploads.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            body=json.loads(req.content);creates.append(body)
            assert body=={'model':key,'input':{'prompt':p.prompt,'duration':'3','resolution':'720p','image_urls':uploads}}
            with store.transaction() as s:assert [x['media_id'] for x in s.get(MarketUploadBinding,job).evidence]==[b]
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':60.6,
            'param':json.dumps({'model':key,'input':{**creates[0]['input'],'image_urls':poll_urls}}),
            'resultJson':json.dumps({'resultUrls':['https://'+HOST+'/synthetic.mp4']})}})
    def raw(req):downloads.append(req);assert 'authorization' not in req.headers;return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as c,httpx.Client(transport=httpx.MockTransport(raw)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        route=market_routes()[key];payload={**p.model_dump(),'provider_route_version':version,'billable_duration_us':3_000_000}
        assert adapter._prepare(payload,route)['input']=={'prompt':p.prompt,'duration':'3','resolution':'720p'}
        for change in ({'aspect_ratio':'16:9'},{'reference_ids':[a,b]},{'prompt':'@Image 1'},{'generate_audio':False}):
            assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert not calls
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted'] and len(uploads)==len(creates)==1
        with store.transaction() as s:row=s.get(GenerationJob,job);op=row.provider_client_id;payload=row.payload
        assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload=payload).state=='unknown' and len(calls)==2
        poll_urls[:]=['https://tempfile.redpandaai.co/other/photo.jpg'];assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown' and not downloads
        poll_urls[:]=uploads;assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    with store.transaction() as s:
        row=s.get(GenerationJob,job);assert row.status=='done'
        mid=row.result['media_ids'][0];assert s.scalar(select(WalletReservation.status).where(WalletReservation.operation_key==f'generation:{job}'))=='captured'
    assert len(downloads)==1 and media.get(uid,mid,'result').data==mp4 and Wallet(store).balance(uid)==9100


def test_wan27_first_frame_only_uses_exact_owned_scalar_echo(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import WAN27_IMAGE_KEY as key,WAN27_IMAGE_VERSION as version
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixtures')
    path=tmp_path/'two.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=2','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    mp4=path.read_bytes()
    store,uid,media,a,b,foreign=setup
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'720p':300,'1080p':500}
        row.enabled=True # synthetic only
    spec=next(x for x in store.catalog('video') if x['key']==key)
    assert spec['aspect_ratios']==[] and spec['modes']==['image'] and spec['max_refs']==1 and not spec['native_typed_references']
    svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,prompt='Animate the first frame',mode='image',duration=2,resolution='720p',reference_ids=[a])
    q=svc.quote(uid,'video',p);assert q.cost_minor==600 and q.billable_duration_us==2_000_000
    webp=media.create_reference(uid,Output(b'RIFF\x10\x00\x00\x00WEBPsynthetic','ref.webp','image/webp'))['id']
    assert svc.quote(uid,'video',p.model_copy(update={'resolution':'1080p','reference_ids':[webp]})).cost_minor==1000
    for changes in ({'reference_ids':[]},{'reference_ids':[a,b]},{'reference_ids':[foreign]},{'aspect_ratio':'16:9'},
        {'generate_audio':False},{'mode':'text'},{'duration':4},{'prompt':'Animate @Image 1'}):
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=changes))
    job=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    calls=[];uploads=[];creates=[];echo={};downloads=[]
    scope={(key,'video',version)}
    def api(req):
        calls.append(req);assert req.headers['authorization']=='Bearer synthetic' and 'cookie' not in req.headers
        if req.url.host=='kieai.redpandaai.co':
            obj=receipt(req,PNG);uploads.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            body=json.loads(req.content);creates.append(body)
            assert body=={'model':key,'input':{'prompt':p.prompt,'duration':2,'resolution':'720p','prompt_extend':False,'watermark':False,'first_frame_url':uploads[0]}}
            with store.transaction() as s:assert [x['media_id'] for x in s.get(MarketUploadBinding,job).evidence]==[a]
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':32,
            'param':json.dumps({'model':key,'input':{**creates[0]['input'],**echo}}),
            'resultJson':json.dumps({'resultUrls':['https://'+HOST+'/synthetic.mp4']})}})
    def raw(req):downloads.append(req);assert 'authorization' not in req.headers;return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as c,httpx.Client(transport=httpx.MockTransport(raw)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        route=market_routes()[key];payload={**p.model_dump(),'provider_route_version':version,'billable_duration_us':2_000_000}
        assert adapter._prepare(payload,route)['input']=={'prompt':p.prompt,'duration':2,'resolution':'720p','prompt_extend':False,'watermark':False}
        for change in ({'aspect_ratio':'16:9'},{'reference_ids':[a,b]},{'prompt':'@Image 1'},{'first_clip_url':'https://external.test/video.mp4'},{'last_frame_url':'https://external.test/photo.png'}):
            assert adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert not calls
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted'] and len(uploads)==len(creates)==1
        with store.transaction() as s:row=s.get(GenerationJob,job);op=row.provider_client_id;payload=row.payload
        assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload=payload).state=='unknown' and len(calls)==2
        for change in ({'first_frame_url':'https://tempfile.redpandaai.co/other/photo.png'},{'image_urls':uploads},{'last_frame_url':uploads[0]},{'first_clip_url':'https://external.test/video.mp4'},{'duration':'2'},{'watermark':True}):
            echo.clear();echo.update(change);assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown'
        assert not downloads
        echo.clear();assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    with store.transaction() as s:
        row=s.get(GenerationJob,job);assert row.status=='done'
        mid=row.result['media_ids'][0];assert s.scalar(select(WalletReservation.status).where(WalletReservation.operation_key==f'generation:{job}'))=='captured'
    assert len(downloads)==1 and media.get(uid,mid,'result').data==mp4 and Wallet(store).balance(uid)==9400


def test_wan27_photo_dual_mode_preserves_prices_order_and_quality(setup):
    import struct,zlib
    from apix_max.catalog import PriceChange
    from apix_max.kie_market import WAN27_PHOTO_PRO_KEY as key,WAN27_PHOTO_PRO_VERSION as version
    from apix_max.image_dimensions import dimensions
    store,uid,media,*_=setup
    def png(width,height,shade=0):
        def chunk(name,data):return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data))
        return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,0,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+bytes([shade])*width)*height))+chunk(b'IEND',b'')
    # Model-specific probe rejects dimensions, without modifying original bytes.
    a,b=png(240,320),png(300,240,128)
    assert dimensions(a,'image/png')==(240,320)
    assert dimensions(b,'image/png')==(300,240)
    assert dimensions(PNG,'image/png') is None
    ids=[media.create_reference(uid,Output(data,'ref.png','image/png'))['id'] for data in (a,b)]
    tiny=media.create_reference(uid,Output(png(239,320),'tiny.png','image/png'))['id']
    assert stage_local(store,1,key=key)['staged']==1
    # Simulate the precise old disabled text-only v1 contract and admin prices.
    with store.transaction() as s:
        row=s.get(CatalogModel,key);old=dict(row.contract);spec=dict(old['generation'])
        spec.update(modes=['text'],provider_route_version='kie-market-wan27-photo-pro-text-v1',max_refs=0,reference_kinds=[],max_reference_bytes=None,aspect_ratio_modes=[],quality_by_mode={},reference_content_types=[],reference_max_file_bytes=None,reference_min_dimension=None,quality_price_minor={'1K':175,'2K':225,'4K':275})
        old.update(generation=spec,provider={**old['provider'],'version':spec['provider_route_version']},candidate_evidence={**old['candidate_evidence'],'route_version':spec['provider_route_version']})
        row.contract=old
    assert stage_local(store,1,key=key)['staged']==1
    assert stage_local(store,1,key=key)['unchanged']==1
    with store.transaction() as s:
        row=s.get(CatalogModel,key);spec=row.contract['generation']
        assert not row.enabled and spec['quality_price_minor']=={'1K':175,'2K':225,'4K':275}
        assert spec['modes']==['text','image'] and spec['max_refs']==9
        row.enabled=True
    public=next(m for m in store.catalog('image') if m['key']==key)
    assert public['aspect_ratio_modes']==['text'] and public['quality_by_mode']['image']==['1K','2K']
    svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,mode='image',prompt='Synthetic photo edit',count=2,quality='2K',reference_ids=[*ids,ids[0]])
    for patch in ({'quality':'4K'},{'aspect_ratio':'1:1'},{'reference_ids':[tiny]},{'reference_ids':[ids[0]]*10},{'mode':'text'}):
        with pytest.raises(GenerationError):svc.quote(uid,'image',p.model_copy(update=patch))
    q=svc.quote(uid,'image',p);assert q.cost_minor==225
    jid=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    uploaded=[];created=[];raw=[];echo=[];result_urls=['https://'+HOST+'/one.png','https://'+HOST+'/two.png']
    def handler(req):
        if req.url.host=='kieai.redpandaai.co':
            obj=receipt(req,[a,b,a][len(uploaded)]);uploaded.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            data=json.loads(req.content);created.append(data)
            assert data=={'model':key,'input':{'prompt':p.prompt,'resolution':'2K','n':2,'enable_sequential':False,'thinking_mode':False,'watermark':False,'seed':0,'input_urls':uploaded}}
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':24,'param':json.dumps({'model':key,'input':{**created[0]['input'],'input_urls':echo}}),'resultJson':json.dumps({'resultUrls':result_urls})}})
    def download(req):raw.append(str(req.url));return httpx.Response(200,content=PNG)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c,httpx.Client(transport=httpx.MockTransport(download)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        scope={(key,'image',version)};assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        with store.transaction() as s:job=s.get(GenerationJob,jid);op=job.provider_client_id;payload=job.payload
        echo[:]=[uploaded[1],uploaded[0],uploaded[2]]
        assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown'
        assert raw==[]
        echo[:]=uploaded
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert len(uploaded)==3 and len(created)==1 and raw==result_urls
    with store.transaction() as s:
        job=s.get(GenerationJob,jid);assert job.status=='done' and job.cost_minor==225 and len(job.result['media_ids'])==2


@pytest.mark.parametrize('mode,key,version,source,vendor',[
    ('text','happyhorse/text-to-video','kie-market-happyhorse-text-v1',{'720p':400,'1080p':800},144),
    ('image','happyhorse/image-to-video','kie-market-happyhorse-image-v1',{'720p':500,'1080p':1000},144),
])
def test_happyhorse_original_route_receipt_and_source_price(setup,tmp_path,mode,key,version,source,vendor):
    import shutil,subprocess,struct,zlib
    from apix_max.image_dimensions import minimum_dimensions
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    path=tmp_path/'three.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=3','-c:v','mpeg4','-y',str(path)],check=True,timeout=10);mp4=path.read_bytes()
    store,uid,media,*_=setup
    def png(width,height):
        def chunk(name,data):return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data))
        return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,0,0,0,0))+chunk(b'IDAT',zlib.compress(bytes((width+1)*height)))+chunk(b'IEND',b'')
    original=png(750,300)
    assert minimum_dimensions(original,'image/png',300,2500)
    assert not minimum_dimensions(png(751,300),'image/png',300,2500)
    assert not minimum_dimensions(png(300,299),'image/png',300,2500)
    def ref(data):return media.create_reference(uid,Output(data,'ref.png','image/png'))['id']
    photo=ref(original);too_wide=ref(png(751,300));too_small=ref(png(300,299))
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);assert not row.enabled and row.contract['generation']['resolution_price_minor']==source
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_second']=={'720p':'28','1080p':'48'}
        row.enabled=True
    public=next(m for m in store.catalog('video') if m['key']==key)
    assert public['duration_options']==[3,5,8,10,12,15] and not public['generate_audio_option']
    svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,mode=mode,prompt='Synthetic minimal scene',duration=3,resolution='1080p',aspect_ratio='4:3' if mode=='text' else None,reference_ids=[] if mode=='text' else [photo])
    q=svc.quote(uid,'video',p);assert q.cost_minor==3*source['1080p'] and q.billable_duration_us==3_000_000
    invalid=[{'duration':4},{'resolution':'480p'},{'generate_audio':False},{'prompt':'@Image 1'},{'count':2}]
    invalid+=([{'aspect_ratio':'9:16'},{'reference_ids':[too_wide]},{'reference_ids':[too_small]},{'reference_ids':[photo,photo]},{'reference_ids':[]}] if mode=='image' else [{'reference_ids':[photo]},{'aspect_ratio':None}])
    for change in invalid:
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=change))
    jid=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    uploads=[];created=[];raw=[];echo={};consumed=[vendor]
    url='https://'+HOST+'/clip.mp4'
    def handler(req):
        if req.url.host=='kieai.redpandaai.co':
            assert mode=='image';obj=receipt(req,original);uploads.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            body=json.loads(req.content);created.append(body)
            expected={'prompt':p.prompt,'duration':3,'resolution':'1080p','seed':0}
            if mode=='text':expected['aspect_ratio']='4:3'
            else:expected['image_urls']=uploads
            assert body=={'model':key,'input':expected}
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':consumed[0],'param':json.dumps({'model':key,'input':{**created[0]['input'],**echo}}),'resultJson':json.dumps({'resultUrls':[url]})}})
    def download(req):raw.append(str(req.url));assert 'authorization' not in req.headers;return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c,httpx.Client(transport=httpx.MockTransport(download)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        scope={(key,'video',version)};assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        with store.transaction() as s:job=s.get(GenerationJob,jid);op=job.provider_client_id;payload=job.payload
        changes=[{'duration':'3'},{'duration':3.0},{'seed':False},{'seed':1},{'audio_url':'https://external.test/a.wav'}]
        if mode=='image':changes += [{'image_urls':['https://tempfile.redpandaai.co/wrong/ref.png']},{'aspect_ratio':'1:1'}]
        for patch in changes:
            echo.clear();echo.update(patch);assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown'
        echo.clear();consumed[0]=84
        assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown' and not raw
        consumed[0]=vendor
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert len(uploads)==(1 if mode=='image' else 0) and len(created)==1 and raw==[url]
    with store.transaction() as s:
        job=s.get(GenerationJob,jid);assert job.status=='done' and job.cost_minor==q.cost_minor
        mid=job.result['media_ids'][0]
    assert media.get(uid,mid,'result').data==mp4 and Wallet(store).balance(uid)==10000-q.cost_minor


@pytest.mark.parametrize('mode,audio,resolution,retail,vendor',[
    ('text',False,'std',1800,45.3),
    ('text',True,'pro',2400,90.6),
    ('text',None,'4K',3000,226.5),
    ('image',False,'pro',2400,60.6),
    ('image',True,'std',1800,68.1),
])
def test_kling30_single_shot_audio_specific_receipt_and_source_frame_binding(setup,tmp_path,mode,audio,resolution,retail,vendor):
    import shutil,subprocess
    from apix_max.kie_market import KLING30_KEY as key,KLING30_VERSION as version
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    path=tmp_path/'three.mp4';subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=3','-c:v','mpeg4','-y',str(path)],check=True,timeout=10);mp4=path.read_bytes()
    store,uid,media,a,b,foreign=setup
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);spec=row.contract['generation'];assert not row.enabled and spec['resolution_price_minor']=={'std':600,'pro':800,'4K':1000}
        assert row.contract['candidate_evidence']['upstream_public_kie_silent_credits_per_second']=={'std':'15.1','pro':'20.2','4K':'75.5'}
        row.enabled=True
    public=next(m for m in store.catalog('video') if m['key']==key)
    assert public['modes']==['text','image'] and public['max_refs']==2 and public['aspect_ratio_modes']==['text'] and public['generate_audio_option']
    svc=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,mode=mode,prompt='Synthetic scene',duration=3,resolution=resolution,aspect_ratio='16:9' if mode=='text' else None,reference_ids=[] if mode=='text' else [a,b],generate_audio=audio)
    q=svc.quote(uid,'video',p);assert q.cost_minor==retail
    for v in (True,False,None):assert svc.quote(uid,'video',p.model_copy(update={'generate_audio':v})).cost_minor==retail
    for changes in ({'resolution':'2K'},{'duration':2},{'prompt':'@element_dog'},{'reference_ids':[foreign]},{'reference_ids':[a,b,a]},{'aspect_ratio':'1:1' if mode=='image' else None}):
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update=changes))
    jid=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    uploads=[];created=[];raw=[];echo={};consumed=[vendor];url='https://'+HOST+'/clip.mp4'
    def api(req):
        if req.url.host=='kieai.redpandaai.co':
            assert mode=='image';obj=receipt(req,[PNG,JPEG][len(uploads)]);uploads.append(obj['data']['downloadUrl']);return httpx.Response(200,json=obj)
        if req.method=='POST':
            data=json.loads(req.content);created.append(data)
            expected={'prompt':p.prompt,'duration':'3','mode':resolution,'sound':audio is not False,'multi_shots':False}
            if mode=='text':expected['aspect_ratio']='16:9'
            else:expected['image_urls']=uploads
            assert data=={'model':key,'input':expected}
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json={'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':consumed[0],'param':json.dumps({'model':key,'input':{**created[0]['input'],**echo}}),'resultJson':json.dumps({'resultUrls':[url]})}})
    def download(req):raw.append(str(req.url));return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as c,httpx.Client(transport=httpx.MockTransport(download)) as r:
        adapter=MarketAdapter(c,r,'synthetic',market_routes(),media,result_hosts={HOST},enabled=True,upload_reviewed=True)
        scope={(key,'video',version)};assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        with store.transaction() as s:job=s.get(GenerationJob,jid);op=job.provider_client_id;payload=job.payload
        changes=[{'sound':audio is False},{'sound':1 if audio is not False else 0},{'multi_shots':True},{'multi_prompt':[{'duration':3,'prompt':'other'}]},{'kling_elements':[{'name':'foreign'}]},{'duration':3}]
        if mode=='image':changes.extend([{'image_urls':list(reversed(uploads))},{'aspect_ratio':'16:9'}])
        else:changes.append({'image_urls':['https://tempfile.redpandaai.co/wrong/ref.png']})
        for patch in changes:
            echo.clear();echo.update(patch);assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown'
        echo.clear();consumed[0]=1
        assert adapter.poll(task_id=TASK,request_key=op,actor_id=uid,payload=payload).state=='unknown' and not raw
        consumed[0]=vendor;echo.update({'multi_prompt':[],'kling_elements':[]})
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert len(uploads)==(2 if mode=='image' else 0) and len(created)==1 and raw==[url]
    with store.transaction() as s:
        job=s.get(GenerationJob,jid);assert job.status=='done' and job.cost_minor==retail
        mid=job.result['media_ids'][0]
    assert media.get(uid,mid,'result').data==mp4 and Wallet(store).balance(uid)==10000-retail
