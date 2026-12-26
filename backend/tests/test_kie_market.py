import json
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.catalog import Catalog,CatalogDenied,PriceChange
from apix_max.db import CatalogModel,GenerationJob,Store,WalletReservation
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,GenerationDisabled
from apix_max.generation_worker import cycle_once
from apix_max.kie_candidates import stage_local
from apix_max.kie_market import MarketAdapter,SEEDREAM_KEY,SEEDREAM_VERSION,market_routes
from apix_max.kie_runtime import KieRuntime
from apix_max.media import MediaStore
from apix_max.wallet import Wallet

PNG=b'\x89PNG\r\n\x1a\nsynthetic-result'
HOST='media.example.test'
URL='https://'+HOST+'/result.png?signature=synthetic'
TASK='task_synthetic_123'

@pytest.fixture
def setup(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'market.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1)
    assert stage_local(store,1)=={'staged':1,'unchanged':0,'enabled':0}
    Wallet(store).credit(uid,'synthetic',10000)
    return store,uid,catalog

def payload(**changes):
    return {'model':SEEDREAM_KEY,'provider_route_version':SEEDREAM_VERSION,'prompt':'Synthetic geometric pattern','mode':'text',
        'count':1,'aspect_ratio':'16:9','quality':'2K','reference_ids':[],**changes}

def response(*,quality='basic',ratio='16:9',prompt='Synthetic geometric pattern',**values):
    param=json.dumps({'model':SEEDREAM_KEY,'input':json.dumps({'prompt':prompt,'aspect_ratio':ratio,'quality':quality})})
    return {'code':200,'data':{'taskId':TASK,'model':SEEDREAM_KEY,'state':'success','creditsConsumed':6.5,'param':param,
        'resultJson':json.dumps({'resultUrls':[URL]}),**values}}

def test_candidate_source_price_and_edit_preserved(setup):
    store,uid,catalog=setup
    with store.transaction() as s:
        row=s.get(CatalogModel,SEEDREAM_KEY);assert not row.enabled and row.contract['generation']['quality_price_minor']=={'2K':150,'4K':250}
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_image']=='6.5';rev=row.revision
    with pytest.raises(CatalogDenied):stage_local(store,22)
    with pytest.raises(GenerationDisabled):GenerationService(store,enabled=True).quote(uid,'image',GenerationInput(model=SEEDREAM_KEY,prompt='x',quality='2K',aspect_ratio='1:1'))
    change=catalog.change_price(uid,SEEDREAM_KEY,PriceChange(expected_revision=rev,credits_minor=175,quality_price_minor={'2K':175,'4K':275}))
    assert not change['enabled'] and stage_local(store,1)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:assert s.get(CatalogModel,SEEDREAM_KEY).contract['generation']['quality_price_minor']=={'2K':175,'4K':275}

def test_live_worker_hard_closed(monkeypatch,capsys):
    from apix_max import kie_worker
    env={'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':SEEDREAM_KEY+'@'+SEEDREAM_VERSION,
        'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,'MAX_GENERATION_KIE_REVIEWED':'1',
        'MAX_GENERATION_KIE_DISPATCH_ENABLED':'1','MAX_GENERATION_KIE_RECOVERY_ENABLED':'1'}
    runtime=KieRuntime.from_env(env)
    assert runtime.reviewed and runtime.scope==frozenset({(SEEDREAM_KEY,'image',SEEDREAM_VERSION)})
    assert not runtime.live_dispatch and not runtime.live_recovery
    for bad in ('127.0.0.1','*.example.test','api.kie.ai','https://media.example.test'):
        with pytest.raises(ValueError):KieRuntime.from_env({**env,'MAX_GENERATION_KIE_RESULT_HOSTS':bad})
    with pytest.raises(ValueError):KieRuntime.from_env({**env,'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':SEEDREAM_KEY+'@unknown'})
    for k,v in env.items():monkeypatch.setenv(k,v)
    monkeypatch.delenv('APIX_MAX_DATABASE_URL',raising=False);monkeypatch.delenv('MAX_GENERATION_KIE_API_KEY',raising=False)
    monkeypatch.setattr(kie_worker,'Store',lambda *a,**k:pytest.fail('Disabled worker opened DB'))
    monkeypatch.setattr(kie_worker.httpx,'Client',lambda *a,**k:pytest.fail('Disabled worker opened client'))
    kie_worker.main();assert 'disabled' in capsys.readouterr().out

def test_transport_exact_and_unverified_failures(setup):
    store,uid,_=setup;calls=[];raw_calls=[];outcome=[response()]
    def api(req):
        calls.append(req);assert req.headers['Authorization']=='Bearer synthetic' and 'cookie' not in req.headers
        if req.method=='POST':
            assert req.url.path=='/api/v1/jobs/createTask'
            assert json.loads(req.content)=={'model':SEEDREAM_KEY,'input':{'prompt':payload()['prompt'],'aspect_ratio':'16:9','quality':'basic'}}
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}},headers={'set-cookie':'sid=unsafe'})
        assert req.url.path=='/api/v1/jobs/recordInfo' and req.url.params['taskId']==TASK
        return httpx.Response(200,json=outcome[0])
    def raw(req):
        raw_calls.append(req);assert req.method=='GET' and str(req.url)==URL
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        return httpx.Response(200,content=PNG,headers={'set-cookie':'sid=unsafe'})
    with httpx.Client(transport=httpx.MockTransport(api),cookies={'unsafe':'x'}) as a,httpx.Client(transport=httpx.MockTransport(raw),headers={'Authorization':'Bearer must-not-leak'},cookies={'unsafe':'x'}) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        args={'request_key':str(uuid4()),'actor_id':uid,'kind':'image'}
        for changes in ({'count':2},{'mode':'image'},{'quality':'1K'},{'aspect_ratio':'auto'},{'reference_ids':['x']},{'provider_route_version':'wrong'},{'prompt':'x'*3001}):
            assert adapter.submit(**args,payload=payload(**changes)).state=='rejected'
        assert not calls
        assert adapter.submit(**args,payload=payload()).task_id==TASK
        poll={'task_id':TASK,'request_key':args['request_key'],'actor_id':uid,'payload':payload()}
        assert adapter.poll(**poll).media[0].data==PNG
        assert adapter.poll(**poll).media[0].data==PNG
        assert len(raw_calls)==2
        for data in (response(taskId='other'),response(model='other'),response(creditsConsumed=7),response(creditsConsumed=None),response(resultJson=json.dumps({'resultUrls':['https://evil.example/x']})),response(resultJson=json.dumps({'resultUrls':[URL,URL]})),response(resultJson='{"resultUrls":[],"resultUrls":["x"]}')):
            outcome[0]=data;assert adapter.poll(**poll).state=='unknown'
        outcome[0]=response(state='fail',creditsConsumed=0);assert adapter.poll(**poll).result=={'reason':'terminal_unverified'}
        outcome[0]=response(state='generating');assert adapter.poll(**poll).state=='accepted'
        before=len(calls)
        assert adapter.recover(**args,payload=payload()).state=='unknown' and len(calls)==before
        assert len(raw_calls)==2 and sum(x.method=='POST' for x in calls)==1

def test_worker_one_shot_private_settlement_and_unknown_hold(setup):
    store,uid,_=setup;scope={(SEEDREAM_KEY,'image',SEEDREAM_VERSION)}
    with store.transaction() as s:s.get(CatalogModel,SEEDREAM_KEY).enabled=True # synthetic only
    svc=GenerationService(store,enabled=True)
    def job():
        p=GenerationInput(model=SEEDREAM_KEY,prompt='Synthetic',quality='4K',aspect_ratio='21:9');q=svc.quote(uid,'image',p)
        assert q.cost_minor==250
        return svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    good=job();failed=job();lost=job();duplicate=job();posts=[];stage=[response(quality='high',ratio='21:9',prompt='Synthetic')]
    def api(req):
        if req.method=='POST':
            posts.append(req);assert json.loads(req.content)['input']['quality']=='high'
            if len(posts)==3:raise httpx.ReadTimeout('unknown acceptance',request=req)
            return httpx.Response(200,json={'code':200,'data':{'taskId':TASK if len(posts)!=2 else TASK+'2'}})
        return httpx.Response(200,json=stage[0])
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=PNG))) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        now=datetime.now(timezone.utc)+timedelta(seconds=5)
        assert cycle_once(store,adapter,scope,recovery=True,now=now)['polled_terminal']
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        stage[0]=response(quality='high',ratio='21:9',prompt='Synthetic',state='fail',creditsConsumed=0,taskId=TASK+'2')
        assert cycle_once(store,adapter,scope,recovery=True,now=now)['polled_terminal']
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert not cycle_once(store,adapter,scope,dispatch=True)['submitted']
        cycle_once(store,adapter,scope,recovery=True,now=now+timedelta(minutes=1))
    with store.transaction() as s:
        assert s.get(GenerationJob,good).status=='done'
        assert s.get(GenerationJob,failed).status=='unknown' and s.get(GenerationJob,failed).error_code=='terminal_unverified'
        assert s.get(GenerationJob,lost).status=='unknown' and s.get(GenerationJob,lost).provider_task_id is None
        assert s.get(GenerationJob,duplicate).status=='unknown' and s.get(GenerationJob,duplicate).error_code=='provider_task_conflict'
        rows=s.scalars(select(WalletReservation).where(WalletReservation.user_id==uid)).all()
        assert sum(r.status=='captured' for r in rows)==1 and sum(r.status=='held' for r in rows)==3
        media_id=s.get(GenerationJob,good).result['media_ids'][0]
    assert MediaStore(store).get(uid,media_id,'result').data==PNG and len(posts)==4

def test_redirect_bounded_and_no_replay(setup):
    store,uid,_=setup;calls=[];media_response=[httpx.Response(302,headers={'location':'https://evil.example/x'})]
    def api(req):
        calls.append(req)
        if req.method=='POST':return httpx.Response(200,json={'code':429,'msg':'unverified rejection'})
        return httpx.Response(200,json=response())
    raw=[]
    def download(req):raw.append(req);return media_response[0]
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(download)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store,max_bytes=32),result_hosts={HOST},enabled=True)
        key=str(uuid4());assert adapter.submit(request_key=key,actor_id=uid,kind='image',payload=payload()).state=='unknown'
        assert adapter.recover(request_key=key,actor_id=uid,kind='image',payload=payload()).state=='unknown'
        assert len(calls)==1
        poll={'task_id':TASK,'request_key':key,'actor_id':uid,'payload':payload()}
        assert adapter.poll(**poll).state=='unknown' and len(raw)==1
        media_response[0]=httpx.Response(200,content=PNG*5)
        assert adapter.poll(**poll).state=='unknown' and len(raw)==2


def test_grok_fixed_two_image_task_exact_wallet_and_ordered_outputs(setup):
    from apix_max.kie_market import GROK_TEXT_KEY,GROK_TEXT_VERSION
    from apix_max.generation import GenerationError
    from apix_max.bot_flow import BotFlow
    store,uid,catalog=setup;scope={(GROK_TEXT_KEY,'image',GROK_TEXT_VERSION)}
    assert stage_local(store,1,key=GROK_TEXT_KEY)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=GROK_TEXT_KEY)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,GROK_TEXT_KEY);assert not row.enabled and row.contract['credits_minor']==200
        assert row.contract['generation']['fixed_bundle_outputs']==2 and row.contract['generation']['counts']==[2]
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_task']=='4';rev=row.revision
    catalog.change_price(uid,GROK_TEXT_KEY,PriceChange(expected_revision=rev,credits_minor=225))
    assert stage_local(store,1,key=GROK_TEXT_KEY)['unchanged']==1
    with store.transaction() as s:s.get(CatalogModel,GROK_TEXT_KEY).enabled=True # synthetic only
    public=next(m for m in store.catalog('image') if m['key']==GROK_TEXT_KEY)
    assert public['fixed_bundle_outputs']==2 and public['price_per_output'] is False and public['credits']==2.25
    svc=GenerationService(store,enabled=True)
    with store.transaction() as s:
        flow=BotFlow(store,svc,'synthetic');d,_=flow._start(s,'image',{},10000)
        idx=next(i for i,m in enumerate(d['models']) if m['key']==GROK_TEXT_KEY)
        d,_=flow._choose_model(s,d,idx,10000);assert d['params']['count']==2
    p=GenerationInput(model=GROK_TEXT_KEY,prompt='Synthetic pair',count=2,aspect_ratio='3:2')
    q=svc.quote(uid,'image',p);assert q.cost_minor==225
    for changes in ({'count':1},{'count':3},{'quality':'basic'},{'aspect_ratio':'auto'}):
        with pytest.raises(GenerationError):svc.quote(uid,'image',p.model_copy(update=changes))
    request=SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor)
    jid=svc.submit(uid,'image',request)['id'];assert svc.submit(uid,'image',request)['id']==jid and Wallet(store).balance(uid)==9775
    url2='https://'+HOST+'/second.jpg';jpeg=b'\xff\xd8\xffsynthetic-second'
    expected={'model':GROK_TEXT_KEY,'input':{'prompt':p.prompt,'aspect_ratio':'3:2'}}
    calls=[];raw=[]
    def data(**changes):return {'code':200,'data':{'taskId':TASK,'model':GROK_TEXT_KEY,'state':'success','creditsConsumed':4,
        'param':json.dumps(expected),'resultJson':json.dumps({'resultUrls':[URL,url2]}),**changes}}
    result=[data()]
    def api(req):
        calls.append(req)
        if req.method=='POST':assert json.loads(req.content)==expected;return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json=result[0])
    def storage(req):
        assert not {'authorization','cookie'}.intersection(req.headers);raw.append(str(req.url))
        return httpx.Response(200,content=jpeg if str(req.url)==url2 else PNG)
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(storage)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        payload={**p.model_dump(),'provider_route_version':GROK_TEXT_VERSION}
        op=str(uuid4())
        for change in ({'count':1},{'count':3},{'quality':'basic'},{'reference_ids':['x']},{'prompt':'x'*2001}):
            assert adapter.submit(request_key=op,actor_id=uid,kind='image',payload={**payload,**change}).state=='rejected'
        assert not calls
        poll={'task_id':TASK,'request_key':op,'actor_id':uid,'payload':payload}
        for bad in (data(resultJson=json.dumps({'resultUrls':[URL]})),data(resultJson=json.dumps({'resultUrls':[URL,URL]})),
                    data(resultJson=json.dumps({'resultUrls':[URL,url2,'https://evil.example/x']})),data(resultJson=json.dumps({'resultUrls':[URL,'https://evil.example/x']})),
                    data(creditsConsumed=5),data(param=json.dumps({'model':GROK_TEXT_KEY,'input':{**expected['input'],'enable_pro':True}}))):
            result[0]=bad;assert adapter.poll(**poll).state=='unknown'
        assert not raw
        result[0]=data()
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert raw==[URL,url2] and sum(x.method=='POST' for x in calls)==1
    with store.transaction() as s:
        j=s.get(GenerationJob,jid);assert j.status=='done' and j.cost_minor==225
        ids=j.result['media_ids'];assert len(ids)==2 and len(set(ids))==2
        reserve=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f'generation:{jid}'));assert reserve.status=='captured' and reserve.amount_minor==225
    media=MediaStore(store);assert [media.get(uid,i,'result').data for i in ids]==[PNG,jpeg]
    assert Wallet(store).balance(uid)==9775


def test_legacy_grok_video_exact_unit_receipt_and_original_mp4(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import GROK_VIDEO_KEY,GROK_VIDEO_VERSION
    from apix_max.generation import GenerationError
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    def clip(n):
        path=tmp_path/f'{n}.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',f'color=c=black:s=64x64:r=10:d={n}',
            '-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
        return path.read_bytes()
    six=clip(6);five=clip(5)
    store,uid,catalog=setup;scope={(GROK_VIDEO_KEY,'video',GROK_VIDEO_VERSION)}
    assert stage_local(store,1,key=GROK_VIDEO_KEY)['staged']==1
    assert stage_local(store,1,key=GROK_VIDEO_KEY)['unchanged']==1
    with store.transaction() as s:
        row=s.get(CatalogModel,GROK_VIDEO_KEY);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'480p':60,'720p':100}
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_second']=={'480p':'2.4','720p':'4.5'};rev=row.revision
    catalog.change_price(uid,GROK_VIDEO_KEY,PriceChange(expected_revision=rev,credits_minor=65,resolution_price_minor={'480p':65,'720p':110}))
    assert stage_local(store,1,key=GROK_VIDEO_KEY)['unchanged']==1
    with store.transaction() as s:s.get(CatalogModel,GROK_VIDEO_KEY).enabled=True # synthetic only
    service=GenerationService(store,enabled=True)
    p=GenerationInput(model=GROK_VIDEO_KEY,prompt='Synthetic scene',duration=6,aspect_ratio='16:9',resolution='480p')
    q=service.quote(uid,'video',p);assert q.cost_minor==390 and q.billable_duration_us==6_000_000
    assert service.quote(uid,'video',p.model_copy(update={'resolution':'720p'})).cost_minor==660
    invalid=({'duration':7},{'resolution':'1080p'},{'aspect_ratio':'auto'},{'generate_audio':False},{'mode':'image','reference_ids':['x']},{'prompt':'@Image 1'},{'count':2})
    for change in invalid:
        with pytest.raises(GenerationError):service.quote(uid,'video',p.model_copy(update=change))
    request=SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor)
    jid=service.submit(uid,'video',request)['id'];assert Wallet(store).balance(uid)==9610
    expected={'model':GROK_VIDEO_KEY,'input':{'prompt':p.prompt,'aspect_ratio':'16:9','duration':'6','resolution':'480p','mode':'normal'}}
    url='https://'+HOST+'/clip.mp4';calls=[];raw=[];download=[six]
    def data(**changes):return {'code':200,'data':{'taskId':TASK,'model':GROK_VIDEO_KEY,'state':'success','creditsConsumed':14.4,
        'param':json.dumps(expected),'resultJson':json.dumps({'resultUrls':[url]}),**changes}}
    result=[data()]
    def api(req):
        calls.append(req)
        if req.method=='POST':assert json.loads(req.content)==expected;return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json=result[0])
    def storage(req):assert 'authorization' not in req.headers and req.headers['accept']=='video/mp4';raw.append(str(req.url));return httpx.Response(200,content=download[0])
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(storage)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        payload={**p.model_dump(),'provider_route_version':GROK_VIDEO_VERSION,'billable_duration_us':6_000_000};op=str(uuid4())
        for change in (*invalid,{'billable_duration_us':7_000_000},{'mode':'normal'},{'resolution':'720p','quality':'high'}):
            assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert adapter.submit(request_key=op,actor_id=uid,kind='image',payload=payload).state=='rejected'
        assert not calls
        poll={'task_id':TASK,'request_key':op,'actor_id':uid,'payload':payload}
        for bad in (data(creditsConsumed=14),data(creditsConsumed='14.4'),data(creditsConsumed=None),data(param=json.dumps({'model':GROK_VIDEO_KEY,'input':{**expected['input'],'mode':'fun'}})),data(resultJson=json.dumps({'resultUrls':[url,url]}))):
            result[0]=bad;assert adapter.poll(**poll).state=='unknown'
        assert not raw
        result[0]=data();download[0]=five;assert adapter.poll(**poll).state=='unknown' # precise bill but wrong physical duration
        download[0]=six
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert raw==[url,url] and sum(x.method=='POST' for x in calls)==1
    with store.transaction() as s:
        j=s.get(GenerationJob,jid);assert j.status=='done' and j.cost_minor==390
        media_id=j.result['media_ids'][0]
        reserve=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f'generation:{jid}'));assert reserve.status=='captured'
    assert MediaStore(store).get(uid,media_id,'result').data==six and Wallet(store).balance(uid)==9610
    runtime=KieRuntime.from_env({'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':GROK_VIDEO_KEY+'@'+GROK_VIDEO_VERSION,'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,'MAX_GENERATION_KIE_REVIEWED':'1','MAX_GENERATION_KIE_DISPATCH_ENABLED':'1'})
    assert runtime.scope==frozenset(scope) and not runtime.live_dispatch


def test_kling_v3_turbo_native_audio_exact_resolution_and_receipt(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import KLING_TURBO_TEXT_KEY as key,KLING_TURBO_TEXT_VERSION as version
    from apix_max.generation import GenerationError
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    path=tmp_path/'three.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=3',
        '-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    mp4=path.read_bytes()
    store,uid,catalog=setup;scope={(key,'video',version)}
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);assert not row.enabled
        assert row.contract['generation']['resolution_price_minor']=={'720p':500,'1080p':700}
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_second']=={'720p':'20.2','1080p':'25.2'}
        revision=row.revision
    catalog.change_price(uid,key,PriceChange(expected_revision=revision,credits_minor=525,resolution_price_minor={'720p':525,'1080p':725}))
    assert stage_local(store,1,key=key)['unchanged']==1
    with store.transaction() as s:s.get(CatalogModel,key).enabled=True # synthetic only
    public=next(m for m in store.catalog('video') if m['key']==key)
    assert public['duration_options']==[3,5,8,10,15] and not public.get('generate_audio_option')
    service=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,prompt='Synthetic scene',duration=3,aspect_ratio='9:16',resolution='1080p')
    q=service.quote(uid,'video',p);assert q.cost_minor==2175 and q.billable_duration_us==3_000_000
    assert service.quote(uid,'video',p.model_copy(update={'resolution':'720p'})).cost_minor==1575
    invalid=({'duration':4},{'resolution':'480p'},{'aspect_ratio':'auto'},{'generate_audio':False},{'generate_audio':True},{'mode':'image','reference_ids':['x']},{'prompt':'@Image 1'},{'prompt':'x'*2501},{'count':2})
    for change in invalid:
        with pytest.raises(GenerationError):service.quote(uid,'video',p.model_copy(update=change))
    request=SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor)
    jid=service.submit(uid,'video',request)['id'];assert Wallet(store).balance(uid)==7825
    expected={'model':key,'input':{'prompt':p.prompt,'aspect_ratio':'9:16','duration':'3','resolution':'1080p'}}
    url='https://'+HOST+'/clip.mp4';calls=[];raw=[]
    def data(**changes):return {'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':75.6,'param':json.dumps(expected),'resultJson':json.dumps({'resultUrls':[url]}),**changes}}
    result=[data()]
    def api(req):
        calls.append(req)
        if req.method=='POST':assert json.loads(req.content)==expected;return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json=result[0])
    def storage(req):
        assert 'authorization' not in req.headers;raw.append(str(req.url));return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(storage)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        payload={**p.model_dump(),'provider_route_version':version,'billable_duration_us':3_000_000};op=str(uuid4())
        for change in (*invalid,{'billable_duration_us':4_000_000}):
            assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert not calls
        poll={'task_id':TASK,'request_key':op,'actor_id':uid,'payload':payload}
        for bad in (data(creditsConsumed=60.6),data(creditsConsumed='75.6'),data(param=json.dumps({'model':key,'input':{**expected['input'],'mode':'normal'}})),data(param=json.dumps({'model':key,'input':{**expected['input'],'sound':False}}))):
            result[0]=bad;assert adapter.poll(**poll).state=='unknown'
        assert not raw
        result[0]=data()
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert raw==[url] and sum(x.method=='POST' for x in calls)==1
    with store.transaction() as s:
        j=s.get(GenerationJob,jid);assert j.status=='done' and j.cost_minor==2175
        media_id=j.result['media_ids'][0]
        reserve=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f'generation:{jid}'));assert reserve.status=='captured'
    assert MediaStore(store).get(uid,media_id,'result').data==mp4 and Wallet(store).balance(uid)==7825
    rt=KieRuntime.from_env({'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':key+'@'+version,'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,'MAX_GENERATION_KIE_REVIEWED':'1','MAX_GENERATION_KIE_DISPATCH_ENABLED':'1'})
    assert rt.scope==frozenset(scope) and not rt.live_dispatch


def test_wan27_text_integer_duration_ratio_and_exact_receipt(setup,tmp_path):
    import shutil,subprocess
    from apix_max.kie_market import WAN27_TEXT_KEY as key,WAN27_TEXT_VERSION as version
    from apix_max.generation import GenerationError
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('requires local synthetic video fixture tools')
    path=tmp_path/'two.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=2','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    mp4=path.read_bytes()
    store,uid,catalog=setup;scope={(key,'video',version)}
    assert stage_local(store,1,key=key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,key);assert not row.enabled and row.contract['generation']['resolution_price_minor']=={'720p':300,'1080p':500}
        assert row.contract['candidate_evidence']['upstream_public_kie_credits_per_second']=={'720p':'16','1080p':'24'}
        row.enabled=True # synthetic only
    public=next(m for m in store.catalog('video') if m['key']==key)
    assert public['duration_options']==[2,3,5,8,10,12,15] and not public.get('generate_audio_option')
    service=GenerationService(store,enabled=True)
    p=GenerationInput(model=key,prompt='Synthetic scene',duration=2,aspect_ratio='4:3',resolution='1080p')
    q=service.quote(uid,'video',p);assert q.cost_minor==1000 and q.billable_duration_us==2_000_000
    assert service.quote(uid,'video',p.model_copy(update={'resolution':'720p'})).cost_minor==600
    invalid=({'duration':4},{'resolution':'480p'},{'aspect_ratio':'auto'},{'generate_audio':False},{'mode':'image','reference_ids':['x']},{'prompt':'@Audio 1'},{'prompt':'x'*5001},{'count':2})
    for change in invalid:
        with pytest.raises(GenerationError):service.quote(uid,'video',p.model_copy(update=change))
    request=SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor)
    jid=service.submit(uid,'video',request)['id'];assert Wallet(store).balance(uid)==9000
    expected={'model':key,'input':{'prompt':p.prompt,'ratio':'4:3','duration':2,'resolution':'1080p','prompt_extend':False,'watermark':False}}
    url='https://'+HOST+'/clip.mp4';calls=[];raw=[]
    def data(**changes):return {'code':200,'data':{'taskId':TASK,'model':key,'state':'success','creditsConsumed':48,'param':json.dumps(expected),'resultJson':json.dumps({'resultUrls':[url]}),**changes}}
    result=[data()]
    def api(req):
        calls.append(req)
        if req.method=='POST':assert json.loads(req.content)==expected;return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json=result[0])
    def storage(req):assert 'authorization' not in req.headers;raw.append(str(req.url));return httpx.Response(200,content=mp4)
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(storage)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        payload={**p.model_dump(),'provider_route_version':version,'billable_duration_us':2_000_000};op=str(uuid4())
        for change in (*invalid,{'billable_duration_us':3_000_000},{'audio_url':'https://external.test/ref.wav'},{'seed':42}):
            assert adapter.submit(request_key=op,actor_id=uid,kind='video',payload={**payload,**change}).state=='rejected'
        assert not calls
        poll={'task_id':TASK,'request_key':op,'actor_id':uid,'payload':payload}
        for change in ({'duration':'2'},{'duration':2.0},{'ratio':'16:9'},{'prompt_extend':True},{'prompt_extend':0},{'watermark':True},{'nsfw_checker':False},{'audio_url':'https://external.test/ref.wav'},{'mode':'normal'}):
            result[0]=data(param=json.dumps({'model':key,'input':{**expected['input'],**change}}));assert adapter.poll(**poll).state=='unknown'
        result[0]=data(creditsConsumed=32);assert adapter.poll(**poll).state=='unknown' and not raw
        result[0]=data(param=json.dumps({'model':key,'input':{**expected['input'],'nsfw_checker':True}}))
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert raw==[url] and sum(x.method=='POST' for x in calls)==1
    with store.transaction() as s:
        j=s.get(GenerationJob,jid);assert j.status=='done' and j.cost_minor==1000
        media_id=j.result['media_ids'][0]
    assert MediaStore(store).get(uid,media_id,'result').data==mp4 and Wallet(store).balance(uid)==9000
    rt=KieRuntime.from_env({'MAX_GENERATION_KIE_ROUTE_ALLOWLIST':key+'@'+version,'MAX_GENERATION_KIE_RESULT_HOSTS':HOST,'MAX_GENERATION_KIE_REVIEWED':'1','MAX_GENERATION_KIE_DISPATCH_ENABLED':'1'})
    assert rt.scope==frozenset(scope) and not rt.live_dispatch


@pytest.mark.parametrize('model_key,version,qualities,quality,retail,vendor',[
    ('wan/2-7-image','kie-market-wan27-photo-text-v1',{'1K':150,'2K':200},'1K',150,19.2),
    ('wan/2-7-image-pro','kie-market-wan27-photo-pro-text-v1',{'1K':150,'2K':200,'4K':250},'4K',250,48),
])
def test_wan27_variable_output_flat_source_task_and_exact_supplier_count(setup,model_key,version,qualities,quality,retail,vendor):
    from apix_max.generation import GenerationError
    store,uid,catalog=setup;scope={(model_key,'image',version)}
    assert stage_local(store,1,key=model_key)=={'staged':1,'unchanged':0,'enabled':0}
    assert stage_local(store,1,key=model_key)=={'staged':0,'unchanged':1,'enabled':0}
    with store.transaction() as s:
        row=s.get(CatalogModel,model_key);spec=row.contract['generation']
        assert not row.enabled and spec['quality_price_minor']==qualities and spec['counts']==[1,2,4] and spec['task_price_for_counts']
        row.enabled=True # synthetic only
    public=next(m for m in store.catalog('image') if m['key']==model_key)
    assert public['task_price_for_counts'] and public['price_per_output'] is False
    service=GenerationService(store,enabled=True)
    p=GenerationInput(model=model_key,prompt='Synthetic scene',count=4,aspect_ratio='8:1',quality=quality)
    for count in (1,2,4):assert service.quote(uid,'image',p.model_copy(update={'count':count})).cost_minor==retail
    for changes in ({'count':3},{'quality':'basic'},{'aspect_ratio':'auto'},{'mode':'image','reference_ids':['x']},{'prompt':'@Image 1'},{'prompt':'x'*5001}):
        with pytest.raises(GenerationError):service.quote(uid,'image',p.model_copy(update=changes))
    q=service.quote(uid,'image',p);request=SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor)
    jid=service.submit(uid,'image',request)['id'];assert Wallet(store).balance(uid)==10000-retail
    expected={'model':model_key,'input':{'prompt':p.prompt,'aspect_ratio':'8:1','resolution':quality,'n':4,'enable_sequential':False,'thinking_mode':False,'watermark':False,'seed':0}}
    urls=['https://'+HOST+f'/result{i}.png' for i in range(4)]
    calls=[];raw=[]
    def data(**changes):return {'code':200,'data':{'taskId':TASK,'model':model_key,'state':'success','creditsConsumed':vendor,'param':json.dumps(expected),'resultJson':json.dumps({'resultUrls':urls}),**changes}}
    result=[data()]
    def api(req):
        calls.append(req)
        if req.method=='POST':assert json.loads(req.content)==expected;return httpx.Response(200,json={'code':200,'data':{'taskId':TASK}})
        return httpx.Response(200,json=result[0])
    def storage(req):assert 'authorization' not in req.headers;raw.append(str(req.url));return httpx.Response(200,content=PNG+str(len(raw)).encode())
    with httpx.Client(transport=httpx.MockTransport(api)) as a,httpx.Client(transport=httpx.MockTransport(storage)) as b:
        adapter=MarketAdapter(a,b,'synthetic',market_routes(),MediaStore(store),result_hosts={HOST},enabled=True)
        payload={**p.model_dump(),'provider_route_version':version};op=str(uuid4())
        for change in ({'count':3},{'quality':'basic'},{'aspect_ratio':'auto'},{'reference_ids':['x']},{'prompt':'@Image 1'},{'enable_sequential':True}):
            assert adapter.submit(request_key=op,actor_id=uid,kind='image',payload={**payload,**change}).state=='rejected'
        assert not calls
        poll={'task_id':TASK,'request_key':op,'actor_id':uid,'payload':payload}
        for change in ({'n':1},{'n':4.0},{'enable_sequential':True},{'thinking_mode':True},{'seed':42},{'watermark':0},{'nsfw_checker':False},{'input_urls':['https://external.test/ref.png']}):
            result[0]=data(param=json.dumps({'model':model_key,'input':{**expected['input'],**change}}));assert adapter.poll(**poll).state=='unknown'
        for bad in (data(creditsConsumed=vendor/4),data(resultJson=json.dumps({'resultUrls':urls[:3]})),data(resultJson=json.dumps({'resultUrls':[urls[0]]*4}))):
            result[0]=bad;assert adapter.poll(**poll).state=='unknown'
        assert not raw
        result[0]=data()
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted']
        assert cycle_once(store,adapter,scope,recovery=True,now=datetime.now(timezone.utc)+timedelta(seconds=5))['polled_terminal']
    assert raw==urls and sum(x.method=='POST' for x in calls)==1
    with store.transaction() as s:
        j=s.get(GenerationJob,jid);assert j.status=='done' and j.cost_minor==retail
        mids=j.result['media_ids'];assert len(mids)==4 and len(set(mids))==4
        reserve=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f'generation:{jid}'));assert reserve.status=='captured' and reserve.amount_minor==retail
    assert [MediaStore(store).get(uid,mid,'result').data for mid in mids]==[PNG+str(i).encode() for i in range(1,5)]
    assert Wallet(store).balance(uid)==10000-retail
