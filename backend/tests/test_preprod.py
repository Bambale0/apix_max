from uuid import uuid4
import pytest
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import Store,User,CatalogAdmin,CatalogModel,GenerationJob,ManualCreditAdminRole,MediaObject
from apix_max.generation import GenerationService,ProviderOutcome
from apix_max.generation_runtime import GenerationRuntime,route_registry
from apix_max.model_registry import ModelRegistry
from apix_max.model_policy import NeironychOnly
from apix_max.preprod_runtime import Preprod
from apix_max.preprod_catalog import activate_priced,upgrade_happywan
from apix_max.max_media import MaxMediaTransport,import_once
from apix_max.media import Output
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth
from test_bot_flow import send,choose,callback,message

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'preprod.db');store=Store(url);store.initialize_local_schema();store.model_policy=NeironychOnly()
    Catalog(store).seed()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CatalogAdmin(user_id=uid));s.add(ManualCreditAdminRole(user_id=uid))
    ModelRegistry(store).stage_local(1)
    upgrade_happywan(store,uid)
    with store.transaction() as s:
        keys=['nano-banana-3','happywan']
        registry=route_registry()
        routes={key:registry[key,s.get(CatalogModel,key).contract['provider']['version']] for key in keys}
    runtime=GenerationRuntime(routes,frozenset({'storage.example.invalid'}),True,True,True)
    ctx=Preprod(1,uid,runtime)
    assert activate_priced(store,ctx)==2
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               bot_media_enabled=True,bot_delivery_enabled=True,manual_credit_test_enabled=True,
                               preprod_context=ctx,preview_reference_hosts=('i.oneme.ru',))) as c:
        yield store,uid,c,ctx

def test_owner_only_native_photo_real_quote_and_mock_worker(env):
    store,uid,c,ctx=env; bot=store,uid,c
    assert c.get('/api/v1/me',headers=auth(2)).status_code==403
    assert send(bot,message('/photo',uid=2)) is None
    with store.transaction() as s:assert s.scalar(select(func.count(User.id)))==1
    assert c.get('/api/v1/me',headers=auth(1)).json()['preprod_owner']
    # Existing audited manual adjustment supports self only in the isolated owner contour.
    body={'target_max_id':'1','delta_minor':1000,'reason':'promotional','request_key':str(uuid4())}
    q=c.post('/api/v1/max-admin/manual-credits/preview',headers=auth(1),json=body)
    assert q.status_code==200,q.text
    result=c.post('/api/v1/max-admin/manual-credits/'+q.json()['id']+'/confirm',headers=auth(1),json={'confirmed':True})
    assert result.status_code==200,result.text
    assert Wallet(store).balance(uid)==1000
    page=send(bot,message('/photo'))
    labels=[b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row]
    label=next(x for x in labels if 'Nano Banana 3' in x)
    page=send(bot,callback(choose(page,label)))
    page=send(bot,message('Нарисуй круг',attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/photo'}}]))
    assert 'Файлы приняты' in page['text']
    def fetch(req):
        assert req.url.host=='i.oneme.ru' and 'authorization' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
    page=send(bot,message('/resume'))
    quote=send(bot,callback(choose(page,'Проверить цену')))
    assert 'Стоимость:' in quote['text'],quote['text']
    assert Wallet(store).balance(uid)==1000
    press=callback(choose(quote,'Запустить'))
    job=send(bot,press)
    assert 'принята' in job['text']
    assert send(bot,press) is None
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));assert row.cost_minor==100 and row.user_id==uid and row.payload['mode']=='image'
        assert len(row.payload['reference_ids'])==1 and s.get(MediaObject,row.payload['reference_ids'][0]).data==PNG
    assert Wallet(store).balance(uid)==900
    class Provider:
        def submit(self,**kwargs):return ProviderOutcome('done',media=(Output(PNG,'result.png','image/png'),))
    assert not GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid+1).run_once(Provider())
    assert GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid).run_once(Provider())
    with store.transaction() as s:assert s.scalar(select(GenerationJob)).status=='done'


def test_native_video_quote_remains_confirm_only(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    page=send(bot,message('/video'))
    page=send(bot,callback(choose(page,'HappyWan · Видео')))
    page=send(bot,message('Панорама города'))
    page=send(bot,callback(choose(page,'Проверить цену')))
    assert 'Стоимость:' in page['text'],page['text']
    with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0
    confirm=send(bot,callback(choose(page,'Запустить')))
    assert 'принята' in confirm['text']
    with store.transaction() as s: row=s.scalar(select(GenerationJob));assert row.model_key=='happywan' and row.payload['provider_route_version']==ctx.runtime.routes['happywan'].version


def test_native_admin_owner_self_credit_idempotent(env):
    store,uid,c,ctx=env;bot=store,uid,c
    home=send(bot,message('/menu'))
    admin=send(bot,callback(choose(home,'👑 Админ-панель')))
    assert 'Панель администратора' in admin['text']
    assert all(b['type']=='callback' for row in admin['attachments'][0]['payload']['buttons'] for b in row)
    credit=send(bot,callback(choose(admin,'💰 Начислить тестовые кредиты')))
    preview=send(bot,callback(choose(credit,'+100 кр.')))
    assert '100.00' in preview['text']
    assert Wallet(store).balance(uid)==0
    confirm=choose(preview,'✅ Подтвердить')
    assert send(bot,callback(confirm,uid=2)) is None
    press=callback(confirm)
    assert 'учтено' in send(bot,press)['text']
    assert send(bot,press) is None
    assert 'учтено' in send(bot,callback(confirm))['text']
    assert Wallet(store).balance(uid)==10000
    assert 'Панель администратора' in send(bot,message('/admin'))['text']


def test_preprod_bank_requires_explicit_opt_in_and_verified_owner(env, monkeypatch):
    from apix_max import test_runtime, preprod_runtime
    from apix_max.db import CreditPlan, PaymentBinding
    from apix_max.tbank_contract import terminal_hash
    store, uid, _, ctx = env
    with store.transaction() as s:
        plan = s.scalar(select(CreditPlan).order_by(CreditPlan.position))
        plan.enabled = True
        s.add(PaymentBinding(plan_key=plan.key, provider="tbank", merchant_ref="synthetic-bank",
                             offer_id=str(uuid4()), product_name="Synthetic service",
                             offer_name="Synthetic offer", enabled=True))
    monkeypatch.setattr(preprod_runtime, "configuration", lambda local_store, environ: ctx)
    for k, v in {
        "APIX_MAX_DATABASE_URL": str(store.engine.url), "MAX_BOT_TOKEN": TOKEN,
        "MAX_BOT_USERNAME": "test_max_bot", "MAX_WEBHOOK_SECRET": SECRET,
        "MAX_DEDICATED_TEST_RUNTIME": "1", "MAX_DEDICATED_PREPROD": "1",
        "MAX_PAYMENT_TBANK_MERCHANT_REF": "synthetic-bank",
        "MAX_PAYMENT_TBANK_CHECKOUT_HOSTS": "checkout.example.test",
        "MAX_PAYMENT_TBANK_TERMINAL_HASH": terminal_hash("synthetic"),
        "MAX_PAYMENT_TBANK_TAXATION": "usn_income", "MAX_PAYMENT_TBANK_TAX": "none",
        "MAX_PAYMENT_TBANK_PAYMENT_OBJECT": "service", "MAX_PAYMENT_TBANK_PAYMENT_METHOD": "full_payment",
        "MAX_PAYMENT_TBANK_FFD": "1.05", "MAX_PAYMENT_TBANK_REVIEWED": "1",
        "MAX_PAYMENT_TBANK_FISCAL_REVIEWED": "1", "MAX_PAYMENT_TBANK_WORKER_ENABLED": "1",
        "MAX_PAYMENT_TBANK_CREATE_ENABLED": "1", "MAX_PAYMENT_TBANK_ADMISSION_ENABLED": "1",
    }.items():
        monkeypatch.setenv(k,v)
    monkeypatch.delenv("MAX_DEDICATED_PREPROD_TBANK", raising=False)
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == []
    monkeypatch.setenv("MAX_DEDICATED_PREPROD_TBANK","1")
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == ["tbank"]
        assert client.get("/api/v1/payment-methods",headers=auth(2)).status_code == 403
        assert client.get("/api/v1/capabilities",headers=auth(1)).json()["payments"] is True
    monkeypatch.setenv("MAX_PAYMENT_TBANK_ADMISSION_ENABLED","0")
    with TestClient(test_runtime.app()) as client:
        assert client.get("/api/v1/payment-methods",headers=auth(1)).json() == []


def test_native_happywan_full_prompt_with_reference_caption_replay(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    def press(page,label):return send(bot,callback(choose(page,label)))
    page=press(send(bot,message('/video')),'HappyWan · Видео')
    page=press(page,'Длинный промпт')
    parts=['@Image 1 '+'a'*3991,'b'*3999+' ', '\n'+'c'*3999,'d'*4000,'е'*4000]
    event=message(parts[0],attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/photo'}}])
    page=send(bot,event)
    assert 'Файлы приняты' in page['text'] and send(bot,event) is None
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG))) as client:
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
    for chunk in parts[1:]:page=send(bot,message(chunk))
    quote=press(page,'Проверить цену')
    assert 'Стоимость:' in quote['text'],quote['text']
    confirm=callback(choose(quote,'Запустить'))
    assert 'принята' in send(bot,confirm)['text'] and send(bot,confirm) is None
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob))
        assert row.payload['prompt']==''.join(parts) and len(row.payload['prompt'])==20000
        assert s.get(MediaObject,row.payload['reference_ids'][0]).data==PNG
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1


def test_native_av_size_config_and_video_token_fallback_are_bounded(env,monkeypatch):
    from apix_max.db import BotMediaImport
    store,uid,c,ctx=env;bot=store,uid,c
    page=send(bot,message('/video'));page=send(bot,callback(choose(page,'HappyWan · Видео')))
    src={'type':'file','payload':{'filename':'reference.mp4','size':21*1024*1024,'url':'https://i.oneme.ru/file'}}
    denied=send(bot,message('',attachments=[src]))
    assert 'вне лимита' in denied['text']
    monkeypatch.setenv('MAX_TEST_NATIVE_AV_REFERENCE_MAX_BYTES',str(32*1024*1024))
    accepted=send(bot,message('',attachments=[src]))
    assert 'Файлы приняты' in accepted['text']
    raw={'type':'video','payload':{'url':'https://unreviewed.invalid/video','token':'valid-token'}}
    accepted=send(bot,message('',attachments=[raw]))
    assert 'Файлы приняты' in accepted['text']
    with store.transaction() as s:
        rows=s.scalars(select(BotMediaImport).order_by(BotMediaImport.ordinal)).all()
        assert len(rows)==2 and rows[1].source['url'] is None and rows[1].source['video_token']=='valid-token'
    too_large={'type':'file','payload':{'filename':'oversized.mp4','size':33*1024*1024,'url':'https://i.oneme.ru/file'}}
    assert 'вне лимита' in send(bot,message('',attachments=[too_large]))['text']


def test_large_video_provider_result_and_native_delivery_without_second_generation(tmp_path,env,monkeypatch):
    import hashlib,struct,shutil,subprocess
    from datetime import datetime,timezone,timedelta
    from apix_max.neironych import NeironychAdapter
    from apix_max.media import MediaStore,MAX_MEDIA_BYTES
    from apix_max.max_results import MaxResultTransport,materialize_once,drain_result_once,result_status
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    source=tmp_path/'result.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1',
                    '-c:v','mpeg4','-y',str(source)],check=True,timeout=10)
    size=MAX_MEDIA_BYTES+1024*1024
    with source.open('ab') as f:
        f.write(struct.pack('>I4s',size,b'free'));f.flush();f.truncate(source.stat().st_size+size-8)
    expected=hashlib.sha256(source.read_bytes()).hexdigest()
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    def press(page,label):return send(bot,callback(choose(page,label)))
    page=press(send(bot,message('/video')),'HappyWan · Видео')
    page=send(bot,message('Нейтральное синтетическое видео'));quote=press(page,'Проверить цену')
    assert 'принята' in press(quote,'Запустить')['text']
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));jid=row.id;cost=row.cost_minor;operation=row.provider_client_id;billed=row.payload['billable_duration_us']/1_000_000
    task=str(uuid4());calls=[];content_reads=0;temporary_paths=[]
    original_create=MediaStore.create_streamed_in
    def capture_create(self,session,user_id,purpose,output):
        temporary_paths.append(output.path)
        return original_create(self,session,user_id,purpose,output)
    monkeypatch.setattr(MediaStore,"create_streamed_in",capture_create)
    class ChunkStream(httpx.SyncByteStream):
        def __iter__(self):
            with source.open('rb') as f:
                while data:=f.read(64*1024):yield data
    def provider(req):
        nonlocal content_reads
        calls.append((req.method,req.url.path))
        if req.method=='POST':return httpx.Response(202,json={'request_id':task,'client_request_id':operation})
        if req.url.path.endswith('/content'):
            content_reads+=1
            extra=1 if content_reads==1 else 0
            return httpx.Response(200,headers={'Content-Type':'video/mp4','Content-Length':str(source.stat().st_size+extra)},stream=ChunkStream())
        return httpx.Response(200,json={'request_id':task,'client_request_id':operation,'status':'done','usage':{'billed_seconds':billed}})
    cap=32*1024*1024
    svc=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid,video_result_max_bytes=cap)
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        value=NeironychAdapter(client,'synthetic',dict(ctx.runtime.routes),MediaStore(store),enabled=True,video_result_max_bytes=cap)
        assert svc.run_once(value)
        assert not svc.poll_once(value,now=datetime.now(timezone.utc)+timedelta(seconds=30))
        with store.transaction() as s:assert s.get(GenerationJob,jid).status=='processing'
        assert svc.poll_once(value,now=datetime.now(timezone.utc)+timedelta(seconds=60))
        assert temporary_paths and all(not p.exists() for p in temporary_paths)
        assert not svc.run_once(value)
    with store.transaction() as s:
        row=s.get(GenerationJob,jid);assert row.status=='done'
        obj=s.get(MediaObject,row.result['media_ids'][0]);assert obj.size_bytes==source.stat().st_size and obj.sha256==expected
    assert content_reads==2 and sum(method=='POST' for method,_ in calls)==1 and Wallet(store).balance(uid)==100000-cost
    exports=[]
    original_export=MediaStore.export_streamed_in
    def capture_export(self,*args,**kwargs):
        output=original_export(self,*args,**kwargs);exports.append(output.path);return output
    monkeypatch.setattr(MediaStore,'export_streamed_in',capture_export)
    response=c.get(f'/api/web/generations/{jid}/download',headers=auth(1))
    assert response.status_code==200 and hashlib.sha256(response.content).hexdigest()==expected
    assert response.headers['x-media-content-type']=='video/mp4'
    assert exports and all(not p.exists() for p in exports)
    assert c.get(f'/api/web/generations/{jid}/download',headers=auth(2)).status_code==403
    assert materialize_once(store,enabled=True)=='materialized'
    delivered=[]
    def max_api(req):
        delivered.append(req.url.path)
        if req.url.path=='/uploads':return httpx.Response(200,json={'url':'https://upload.example.invalid/video','token':'result-token'})
        if req.url.host=='upload.example.invalid':
            assert 'Authorization' not in req.headers and source.read_bytes() in req.content
            return httpx.Response(200,content=b'<retval>1</retval>')
        return httpx.Response(200,json={'message':{'body':{'mid':'sent-result'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(max_api)) as client:
        transport=MaxResultTransport(client,'synthetic',upload_hosts={'video':['upload.example.invalid']},enabled=True,video_result_max_bytes=cap)
        from apix_max import media as media_module
        original_space=media_module.ensure_media_space
        def no_space(*args):raise media_module.MediaTemporaryUnavailable('synthetic low disk')
        monkeypatch.setattr(media_module,'ensure_media_space',no_space)
        assert drain_result_once(store,transport,enabled=True)=='storage_wait' and not delivered
        monkeypatch.setattr(media_module,'ensure_media_space',original_space)
        assert drain_result_once(store,transport,enabled=True,now=datetime.now(timezone.utc)+timedelta(minutes=2))=='ready'
        assert drain_result_once(store,transport,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=10))=='sent'
        assert drain_result_once(store,transport,enabled=True)=='idle'
    with store.transaction() as s:assert result_status(s,uid,jid)=='sent'
    assert delivered==['/uploads','/video','/messages']


def test_large_original_8k_image_uses_native_file_fallback(tmp_path,env):
    import base64,hashlib,struct,shutil
    from datetime import datetime,timezone,timedelta
    from apix_max.neironych import NeironychAdapter
    from apix_max.media import MediaStore
    from apix_max.max_results import MaxResultTransport,materialize_once,drain_result_once,result_status
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    width,height=10880,6120
    size=width*height;offset=14+40+1024
    path=tmp_path/'8k.bmp'
    with path.open('wb') as f:
        f.write(struct.pack('<2sIHHI',b'BM',offset+size,0,0,offset))
        f.write(struct.pack('<IiiHHIIiiII',40,width,height,1,8,0,size,0,0,256,256))
        f.write(bytes(x for i in range(256) for x in (i,i,i,0)));f.truncate(offset+size)
    expected=hashlib.sha256(path.read_bytes()).hexdigest()
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    def press(page,label):return send(bot,callback(choose(page,label)))
    page=send(bot,message('/photo'))
    labels=[b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row]
    page=press(page,next(x for x in labels if 'Nano Banana 3' in x))
    assert 'принята' in send(bot,message('Нейтральное изображение'))['text']
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));jid=row.id;cost=row.cost_minor
    submitted=[]
    def provider(req):
        submitted.append(req.method)
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(path.read_bytes()).decode('ascii')}]})
    cap=80*1024*1024
    svc=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid,image_result_max_bytes=cap)
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        value=NeironychAdapter(client,'synthetic',dict(ctx.runtime.routes),MediaStore(store),enabled=True,image_result_max_bytes=cap,stream_image_results=True)
        assert svc.run_once(value)
        assert not svc.run_once(value)
    with store.transaction() as s:
        row=s.get(GenerationJob,jid);assert row.status=='done'
        obj=s.get(MediaObject,row.result['media_ids'][0]);assert obj.size_bytes==path.stat().st_size and obj.sha256==expected and obj.filename.endswith('.bmp')
    assert submitted==['POST'] and Wallet(store).balance(uid)==100000-cost
    assert materialize_once(store,enabled=True)=='materialized'
    delivered=[]
    def max_api(req):
        delivered.append(req.url.path)
        if req.url.path=='/uploads':
            assert req.url.params['type']=='file'
            return httpx.Response(200,json={'url':'https://upload.example.invalid/file'})
        if req.url.host=='upload.example.invalid':
            assert 'Authorization' not in req.headers and path.read_bytes() in req.content and b'.bmp"' in req.content
            return httpx.Response(200,json={'fileId':1,'token':'image-as-file-token'})
        assert req.url.path=='/messages' and req.url.params['user_id']=='1'
        assert __import__('json').loads(req.content)['attachments']==[{'type':'file','payload':{'token':'image-as-file-token'}}]
        return httpx.Response(200,json={'message':{'body':{'mid':'sent-result'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(max_api)) as client:
        transport=MaxResultTransport(client,'synthetic',upload_hosts={'file':['upload.example.invalid']},enabled=True,image_result_max_bytes=cap)
        assert drain_result_once(store,transport,enabled=True)=='ready'
        assert drain_result_once(store,transport,enabled=True,now=datetime.now(timezone.utc)+timedelta(seconds=10))=='sent'
        assert drain_result_once(store,transport,enabled=True)=='idle'
    with store.transaction() as s:assert result_status(s,uid,jid)=='sent'
    assert delivered==['/uploads','/file','/messages']
    response=c.get(f'/api/web/generations/{jid}/download',headers=auth(1))
    assert response.status_code==200 and hashlib.sha256(response.content).hexdigest()==expected
    assert c.get(f'/api/web/generations/{jid}/download',headers=auth(2)).status_code==403


def test_happywan_all_seven_ratios_native_quote_and_provider_dispatch(env):
    import json
    from apix_max.neironych import NeironychAdapter
    from apix_max.media import MediaStore
    from test_bot_flow import choose
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    def press(page,label):return send(bot,callback(choose(page,label)))
    page=press(send(bot,message('/video')),'HappyWan · Видео')
    choices=press(page,'Формат · 9:16')
    labels={b['text'].removeprefix('✅ ') for row in choices['attachments'][0]['payload']['buttons'] for b in row}
    expected={'adaptive','1:1','16:9','9:16','4:3','3:4','21:9'}
    assert expected<=labels
    page=press(choices,'16:9');page=send(bot,message('Нейтральное видео'))
    quote=press(page,'Проверить цену')
    assert 'Стоимость:' in quote['text']
    assert 'принята' in press(quote,'Запустить')['text']
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));assert row.payload['aspect_ratio']=='16:9' and row.cost_minor==2000
    calls=[]
    def handler(req):
        calls.append(json.loads(req.content))
        return httpx.Response(202,json={'request_id':str(uuid4())})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        value=NeironychAdapter(client,'synthetic',dict(ctx.runtime.routes),MediaStore(store),enabled=True)
        assert GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid).run_once(value)
    assert len(calls)==1 and calls[0]['aspect_ratio']=='16:9'


def _legacy_happywan(store,ctx):
    from dataclasses import replace
    from apix_max.omni_candidates import happywan_candidate
    from apix_max.generation import VerifiedModel
    spec,route=happywan_candidate(legacy=True)
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan')
        old=VerifiedModel.model_validate({**spec.model_dump(),'require_billed_duration':True,
            'resolution_price_minor':{'480p':202,'720p':405,'1080p':609}})
        row.contract={**row.contract,'generation':old.model_dump(),
            'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
            'candidate_evidence':{**row.contract['candidate_evidence'],'route_version':route.version}}
        revision=row.revision
    runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,'happywan':route})
    return replace(ctx,runtime=runtime),revision


def test_happywan_ratio_upgrade_keeps_custom_prices_and_audits_once(env):
    from apix_max.preprod_catalog import upgrade_happywan_ratios
    from apix_max.db import CatalogChange
    store,uid,c,ctx=env
    old,revision=_legacy_happywan(store,ctx)
    balance=Wallet(store).balance(uid)
    assert upgrade_happywan_ratios(store,old)
    assert not upgrade_happywan_ratios(store,old)
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');assert row.revision==revision+1 and row.enabled
        assert row.contract['generation']['resolution_price_minor']=={'480p':202,'720p':405,'1080p':609}
        assert row.contract['generation']['aspect_ratio']==['9:16','adaptive','1:1','16:9','4:3','3:4','21:9']
        change=s.scalar(select(CatalogChange).where(CatalogChange.model_key=='happywan',CatalogChange.revision==revision+1))
        assert change.admin_user_id==uid and change.before['generation']['aspect_ratio']==['9:16']
        assert change.after==row.contract
    assert Wallet(store).balance(uid)==balance


def test_happywan_ratio_upgrade_refuses_unfinished_jobs(env):
    from apix_max.preprod_catalog import upgrade_happywan_ratios
    from apix_max.generation import GenerationInput,SubmitInput
    store,uid,c,ctx=env
    old,revision=_legacy_happywan(store,ctx)
    Wallet(store).credit(uid,'synthetic',10000)
    svc=GenerationService(store,enabled=True,route_scope=old.runtime.scope,owner_scope=uid)
    inp=GenerationInput(model='happywan',mode='text',prompt='test',count=1,duration=5,resolution='720p',aspect_ratio='9:16',generate_audio=False)
    q=svc.quote(uid,'video',inp);job=svc.submit(uid,'video',SubmitInput(**inp.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    balance=Wallet(store).balance(uid)
    with pytest.raises(ValueError,match='Quiesce'):upgrade_happywan_ratios(store,old)
    with store.transaction() as s:
        assert s.get(CatalogModel,'happywan').revision==revision and s.get(GenerationJob,job['id']).status=='pending'
    assert Wallet(store).balance(uid)==balance


def test_happywan_v3_migration_and_native_all_70_typed_refs(tmp_path,env):
    from dataclasses import replace
    from apix_max.preprod_catalog import upgrade_happywan_reference_total
    from apix_max.omni_candidates import happywan_candidate
    from apix_max.db import CatalogChange,BotMediaImport
    from apix_max.generation import GenerationInput,SubmitInput,QuoteChanged
    from test_omni_refs import clip_bytes,audio_bytes
    store,uid,_,ctx=env
    Wallet(store).credit(uid,'synthetic',100000)
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');revision=row.revision
        old_prices=dict(row.contract['generation']['resolution_price_minor'])
    text=GenerationInput(model='happywan',prompt='Synthetic',mode='text',duration=5,resolution='720p',aspect_ratio='9:16')
    old=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid)
    q=old.quote(uid,'video',text)
    assert upgrade_happywan_reference_total(store,ctx)
    assert not upgrade_happywan_reference_total(store,ctx)
    spec,route=happywan_candidate(expanded=True)
    runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,'happywan':route})
    newctx=replace(ctx,runtime=runtime)
    new=GenerationService(store,enabled=True,route_scope=runtime.scope,owner_scope=uid)
    with pytest.raises(QuoteChanged):new.submit(uid,'video',SubmitInput(**text.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');assert row.revision==revision+1 and row.contract['generation']['max_refs']==70
        assert row.contract['generation']['resolution_price_minor']==old_prices
        audit=s.scalar(select(CatalogChange).where(CatalogChange.model_key=='happywan',CatalogChange.revision==revision+1))
        assert audit.before['generation']['max_refs']==50 and audit.after==row.contract
    video=clip_bytes(tmp_path);audio=audio_bytes()
    kinds=['image','video','audio']*10+['image']*40
    source={'image':(PNG,'image/png'),'video':(video,'video/mp4'),'audio':(audio,'audio/wav')}
    def fetch(req):
        kind=req.url.path.split('/')[1];data,mime=source[kind]
        return httpx.Response(200,headers={'Content-Type':mime},content=data)
    url=str(store.engine.url)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               bot_media_enabled=True,bot_delivery_enabled=True,manual_credit_test_enabled=True,
                               preprod_context=newctx,preview_reference_hosts=('i.oneme.ru',))) as c,httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        bot=store,uid,c
        page=send(bot,message('/video'));page=send(bot,callback(choose(page,'HappyWan · Видео')))
        importer=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True)
        for start in range(0,70,10):
            batch=[{'type':kind,'payload':{'url':f'https://i.oneme.ru/{kind}/{i}'}} for i,kind in enumerate(kinds[start:start+10],start)]
            page=send(bot,message('',attachments=batch));assert 'Файлы приняты' in page['text'],page['text']
            for _ in batch:assert import_once(store,importer,enabled=True)=='done'
        rejected=send(bot,message('',attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/image/70'}}]))
        assert 'количество' in rejected['text']
        prompt='@Image 50 @Video 10 @Audio 10'
        page=send(bot,message(prompt))
        ref_page=send(bot,callback(choose(page,'📎 Референсы')))
        assert all(x in ref_page['text'] for x in ('70/70','@Image 50','@Video 10','@Audio 10'))
        page=send(bot,callback(choose(ref_page,'← Назад')))
        qpage=send(bot,callback(choose(page,'Проверить цену')))
        assert 'Стоимость:' in qpage['text'],qpage['text']
        assert 'принята' in send(bot,callback(choose(qpage,'Запустить')))['text']
        with store.transaction() as s:
            job=s.scalar(select(GenerationJob));refs=s.scalars(select(BotMediaImport).order_by(BotMediaImport.ordinal)).all()
            assert job.payload['prompt']==prompt and job.payload['reference_ids']==[r.media_id for kind in ('image','video','audio') for r in refs if r.kind==kind]
            assert [r.kind for r in refs]==kinds and len(refs)==70
            assert job.payload['provider_route_version']==route.version

def test_happywan_v3_upgrade_denies_unfinished_and_wrong_owner(env):
    from dataclasses import replace
    from apix_max.preprod_catalog import upgrade_happywan_reference_total
    from apix_max.generation import GenerationInput,SubmitInput
    store,uid,_,ctx=env;wallet=Wallet(store);wallet.credit(uid,'synthetic',10000)
    with pytest.raises(ValueError,match='Verified tester'):upgrade_happywan_reference_total(store,replace(ctx,owner_max_id=2))
    svc=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=uid)
    p=GenerationInput(model='happywan',prompt='Synthetic',duration=5,resolution='720p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',p);svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    with pytest.raises(ValueError,match='Quiesce'):upgrade_happywan_reference_total(store,ctx)
    assert wallet.balance(uid)==10000-q.cost_minor


def test_happywan_v4_native_edit_requires_video_and_confirms_maximum_reserve(tmp_path,env):
    from dataclasses import replace
    from apix_max.preprod_catalog import upgrade_happywan_reference_total,upgrade_happywan_edit
    from apix_max.omni_candidates import happywan_candidate
    from apix_max.db import CatalogChange
    from test_omni_refs import clip_bytes,RESULT
    store,uid,_,ctx=env;wallet=Wallet(store);wallet.credit(uid,'synthetic',100000)
    assert upgrade_happywan_reference_total(store,ctx)
    _,v3=happywan_candidate(expanded=True)
    mid=replace(ctx,runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,'happywan':v3}))
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');revision=row.revision;prices=row.contract['generation']['resolution_price_minor']
    assert upgrade_happywan_edit(store,mid) and not upgrade_happywan_edit(store,mid)
    _,v4=happywan_candidate(expanded=True,edit=True)
    runtime=replace(mid.runtime,routes={**mid.runtime.routes,'happywan':v4})
    newctx=replace(mid,runtime=runtime)
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan')
        assert row.revision==revision+1 and row.contract['generation']['resolution_price_minor']==prices
        assert 'edit' in row.contract['generation']['modes']
        audit=s.scalar(select(CatalogChange).where(CatalogChange.model_key=='happywan',CatalogChange.revision==revision+1))
        assert 'edit' not in audit.before['generation']['modes'] and audit.after==row.contract
    video=clip_bytes(tmp_path)
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               bot_media_enabled=True,bot_delivery_enabled=True,manual_credit_test_enabled=True,
                               preprod_context=newctx,preview_reference_hosts=('i.oneme.ru',))) as c,httpx.Client(transport=httpx.MockTransport(
                                   lambda r:httpx.Response(200,headers={'Content-Type':'video/mp4'},content=video))) as client:
        bot=store,uid,c
        page=send(bot,message('/video'));page=send(bot,callback(choose(page,'HappyWan · Видео')))
        page=send(bot,callback(choose(page,'PRO · редактирование видео')))
        assert 'Редактирование видео' in page['text'] and 'Резерв:' in page['text']
        buttons=[b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row]
        assert not any(b.startswith(('Длительность ·','Формат ·')) for b in buttons)
        page=send(bot,message('Edit @Video 1'))
        page=send(bot,callback(choose(page,'Проверить цену')))
        assert 'нужен видеореференс' in page['text']
        page=send(bot,message('',attachments=[{'type':'video','payload':{'url':'https://i.oneme.ru/video'}}]))
        assert 'Файлы приняты' in page['text']
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
        page=send(bot,message('/resume'))
        qpage=send(bot,callback(choose(page,'Проверить цену')))
        assert 'Максимальный резерв (остаток вернётся): 47.25 сек' in qpage['text']
        assert wallet.balance(uid)==100000
        submit=callback(choose(qpage,'Зарезервировать и запустить'))
        assert 'принята' in send(bot,submit)['text'] and send(bot,submit) is None
        with store.transaction() as s:
            job=s.scalar(select(GenerationJob));jid=job.id;reserve=job.cost_minor
            assert job.payload['mode']=='edit' and job.payload['duration'] is None and job.payload['aspect_ratio'] is None
        assert wallet.balance(uid)==100000-reserve
        svc=GenerationService(store,enabled=True,route_scope=runtime.scope,owner_scope=uid)
        class Provider:
            def submit(self,**kwargs):return ProviderOutcome('done',media=(Output(RESULT,'result.mp4','video/mp4'),),billed_duration_us=7_250_000)
        assert svc.run_once(Provider())
        assert wallet.balance(uid)==100000-int(prices['720p']*7.25)
        restored=send(bot,callback('apix:ownrecipe:'+str(jid)))
        assert 'Восстановлены' in restored['text'] and 'Редактирование видео' in restored['text']
        assert wallet.balance(uid)==100000-int(prices['720p']*7.25)

def test_happywan_v4_upgrade_denies_old_route_wrong_owner_and_active_jobs(env):
    from dataclasses import replace
    from apix_max.preprod_catalog import upgrade_happywan_reference_total,upgrade_happywan_edit
    from apix_max.omni_candidates import happywan_candidate
    from apix_max.generation import GenerationInput,SubmitInput
    store,uid,_,ctx=env;wallet=Wallet(store);wallet.credit(uid,'synthetic',10000)
    with pytest.raises(ValueError,match='Reviewed v3'):upgrade_happywan_edit(store,ctx)
    assert upgrade_happywan_reference_total(store,ctx)
    _,v3=happywan_candidate(expanded=True)
    mid=replace(ctx,runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,'happywan':v3}))
    with pytest.raises(ValueError,match='Verified tester'):upgrade_happywan_edit(store,replace(mid,owner_max_id=2))
    svc=GenerationService(store,enabled=True,route_scope=mid.runtime.scope,owner_scope=uid)
    p=GenerationInput(model='happywan',prompt='Synthetic',duration=5,resolution='720p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',p);svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    with pytest.raises(ValueError,match='Quiesce'):upgrade_happywan_edit(store,mid)
    assert wallet.balance(uid)==10000-q.cost_minor


def test_seedance25_audio_migration_and_native_audio_only_quote(env):
    from dataclasses import replace
    from io import BytesIO
    import wave
    from apix_max.omni_candidates import advanced_candidates,upgrade_local_references,seedance25_audio_candidate
    from apix_max.preprod_catalog import upgrade_seedance25_audio
    from apix_max.seedance_audio import MODEL_KEY
    from apix_max.catalog import PriceChange
    from apix_max.generation import GenerationInput,SubmitInput,QuoteChanged
    from apix_max.db import CatalogChange,BotMediaImport
    from test_omni_refs import RESULT
    store,uid,_,ctx=env;wallet=Wallet(store);wallet.credit(uid,'synthetic',100000)
    upgrade_local_references(store,1)
    _,_,oldroute=advanced_candidates()[MODEL_KEY]
    old=replace(ctx,runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,MODEL_KEY:oldroute}))
    assert activate_priced(store,old)==1
    with store.transaction() as s:rev=s.get(CatalogModel,MODEL_KEY).revision
    prices={'480p':400,'720p':700,'1080p':1300}
    Catalog(store).change_price(uid,MODEL_KEY,PriceChange(expected_revision=rev,credits_minor=400,resolution_price_minor=prices))
    with store.transaction() as s:rev=s.get(CatalogModel,MODEL_KEY).revision
    p=GenerationInput(model=MODEL_KEY,prompt='Synthetic',duration=5,resolution='720p',aspect_ratio='9:16')
    oldsvc=GenerationService(store,enabled=True,route_scope=old.runtime.scope,owner_scope=uid);q=oldsvc.quote(uid,'video',p)
    assert q.cost_minor==3500
    with pytest.raises(ValueError,match='Verified tester'):upgrade_seedance25_audio(store,replace(old,owner_max_id=2))
    assert upgrade_seedance25_audio(store,old) and not upgrade_seedance25_audio(store,old)
    _,_,route=seedance25_audio_candidate()
    runtime=replace(old.runtime,routes={**old.runtime.routes,MODEL_KEY:route});ctxnew=replace(old,runtime=runtime)
    new=GenerationService(store,enabled=True,route_scope=runtime.scope,owner_scope=uid)
    with pytest.raises(QuoteChanged):new.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    assert new.quote(uid,'video',p).cost_minor==3500
    with store.transaction() as s:
        row=s.get(CatalogModel,MODEL_KEY);assert row.revision==rev+1 and row.contract['generation']['resolution_price_minor']==prices
        audit=s.scalar(select(CatalogChange).where(CatalogChange.model_key==MODEL_KEY,CatalogChange.revision==rev+1))
        assert audit.before['generation']['reference_limits']=={'image':30} and audit.after['generation']['reference_limits']=={'image':30,'audio':10}
    buf=BytesIO()
    with wave.open(buf,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(8000);f.writeframes(b'\x00\x00'*24000)
    audio=buf.getvalue()
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,bot_flows_enabled=True,
                               bot_media_enabled=True,bot_delivery_enabled=True,manual_credit_test_enabled=True,
                               preprod_context=ctxnew,preview_reference_hosts=('i.oneme.ru',))) as c,httpx.Client(transport=httpx.MockTransport(
                                   lambda r:httpx.Response(200,headers={'Content-Type':'audio/wav'},content=audio))) as client:
        bot=store,uid,c
        page=send(bot,message('/video'));page=send(bot,callback(choose(page,'🧠 Все модели вручную')))
        label=next(b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row if 'Seedance 2.5' in b['text'])
        page=send(bot,callback(choose(page,label)))
        assert 'MP3/WAV' in page['text'] and 'Видеореференсы пока недоступны' in page['text']
        page=send(bot,message('',attachments=[{'type':'audio','payload':{'url':f'https://i.oneme.ru/audio/{i}'}} for i in range(10)]))
        assert 'Файлы приняты' in page['text']
        importer=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True)
        for _ in range(10):assert import_once(store,importer,enabled=True)=='done'
        page=send(bot,message('@Audio 10'))
        page=send(bot,callback(choose(page,'Проверить цену')))
        assert 'Стоимость:' in page['text'] and 'К оплате: 5 сек' in page['text'],page['text']
        assert wallet.balance(uid)==100000
        assert 'принята' in send(bot,callback(choose(page,'Запустить')))['text']
        with store.transaction() as s:
            job=s.scalar(select(GenerationJob));refs=s.scalars(select(BotMediaImport).order_by(BotMediaImport.ordinal)).all()
            assert job.payload['mode']=='audio' and job.payload['reference_ids']==[r.media_id for r in refs]
            assert len(refs)==10 and job.cost_minor==3500 and job.payload['billable_duration_us']==5_000_000
            jid=job.id
        assert wallet.balance(uid)==96500
        class Provider:
            def submit(self,**kwargs):return ProviderOutcome('done',media=(Output(RESULT,'result.mp4','video/mp4'),))
        assert new.run_once(Provider())
        restored=send(bot,callback('apix:ownrecipe:'+str(jid)))
        assert 'Восстановлены' in restored['text'] and '@Audio 10' in restored['text']
        assert wallet.balance(uid)==96500

def test_seedance25_audio_upgrade_denies_unfinished_image_route_jobs(env):
    from dataclasses import replace
    from apix_max.omni_candidates import advanced_candidates,upgrade_local_references
    from apix_max.preprod_catalog import upgrade_seedance25_audio
    from apix_max.seedance_audio import MODEL_KEY
    from apix_max.generation import GenerationInput,SubmitInput
    store,uid,_,ctx=env;wallet=Wallet(store);wallet.credit(uid,'synthetic',100000)
    upgrade_local_references(store,1)
    _,_,oldroute=advanced_candidates()[MODEL_KEY]
    old=replace(ctx,runtime=replace(ctx.runtime,routes={**ctx.runtime.routes,MODEL_KEY:oldroute}))
    assert activate_priced(store,old)==1
    svc=GenerationService(store,enabled=True,route_scope=old.runtime.scope,owner_scope=uid)
    p=GenerationInput(model=MODEL_KEY,prompt='Synthetic',duration=5,resolution='720p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',p);svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))
    with pytest.raises(ValueError,match='Quiesce'):upgrade_seedance25_audio(store,old)
    assert wallet.balance(uid)==100000-q.cost_minor


def test_native_video_official_rotating_max_variant_preserves_bytes_and_measured_quote(tmp_path,env,monkeypatch):
    import socket,subprocess,shutil,hashlib
    from apix_max.db import BotMediaImport
    from apix_max.media_probe import duration_us
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    source=tmp_path/'max-playback.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=360x640:r=10:d=4',
        '-c:v','mpeg4','-y',str(source)],check=True,timeout=10)
    data=source.read_bytes();host='maxvd349.okcdn.ru';public='93.184.216.34';calls=[]
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(public,443))])
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',100000)
    page=send(bot,message('/video'));page=send(bot,callback(choose(page,'HappyWan · Видео')))
    page=send(bot,message('@Video 1',attachments=[{'type':'video','payload':{'url':'https://maxvd639.okcdn.ru/raw-direct','token':'video-token'}}]))
    assert 'Файлы приняты' in page['text']
    with store.transaction() as s:
        row=s.scalar(select(BotMediaImport));assert row.source['url'] is None and row.source['video_token']=='video-token'
    def handler(req):
        calls.append(req.url.path)
        if req.url.host=='platform-api2.max.ru':
            assert req.headers['Authorization']=='synthetic'
            return httpx.Response(200,json={'token':'video-token','width':360,'height':640,'duration':4000,'urls':{'mp4_360':f'https://{host}/video.mp4?expires=123&sig=synthetic'}})
        assert req.url.host==public and req.headers['Host']==host and req.extensions['sni_hostname']==host
        assert 'Authorization' not in req.headers and 'Cookie' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'video/mp4','Content-Length':str(len(data))},content=data)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True,av_max_bytes=32*1024*1024)
        assert import_once(store,tr,enabled=True)=='done' and import_once(store,tr,enabled=True)=='idle'
    assert calls==['/videos/video-token','/video.mp4']
    page=send(bot,message('/resume'))
    assert '@Video 1: готов (версия MAX)' in page['text']
    quote=send(bot,callback(choose(page,'Проверить цену')))
    measured=duration_us(data,'video');expected=((5_000_000+measured+9999)//10000)*10000
    assert 'Стоимость:' in quote['text']
    assert 'принята' in send(bot,callback(choose(quote,'Запустить')))['text']
    with store.transaction() as s:
        row=s.scalar(select(BotMediaImport));obj=s.get(MediaObject,row.media_id);job=s.scalar(select(GenerationJob))
        assert row.source=={'variant':'max_mp4'} and obj.data==data and obj.sha256==hashlib.sha256(data).hexdigest()
        assert obj.duration_us==measured and obj.user_id==uid and job.payload['reference_ids']==[obj.id]
        assert job.payload['billable_duration_us']==expected


def _select_native_photo(bot):
    page=send(bot,message('/photo'))
    labels=[b['text'] for row in page['attachments'][0]['payload']['buttons'] for b in row]
    return send(bot,callback(choose(page,next(x for x in labels if 'Nano Banana 3' in x))))


def test_native_photo_prompt_admits_once_with_selected_options(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',1000)
    page=_select_native_photo(bot)
    page=send(bot,callback(choose(page,'📐 Формат')))
    page=send(bot,callback(choose(page,'16:9')))
    event=message('Синтетическое фото')
    result=send(bot,event)
    assert 'принята' in result['text']
    assert send(bot,event) is None
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));assert row.model_key=='nano-banana-3'
        assert row.payload['prompt']=='Синтетическое фото' and row.payload['aspect_ratio']=='16:9'
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
        cost=row.cost_minor
    assert Wallet(store).balance(uid)==1000-cost


def test_native_photo_prompt_insufficient_balance_does_not_admit(env):
    store,uid,c,ctx=env;bot=store,uid,c
    _select_native_photo(bot)
    result=send(bot,message('Нейтральное описание'))
    assert 'Пополнить баланс' in [b['text'] for row in result['attachments'][0]['payload']['buttons'] for b in row]
    with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0
    assert Wallet(store).balance(uid)==0


def test_native_photo_pending_reference_never_submits_then_ready_prompt_launches(env):
    store,uid,c,ctx=env;bot=store,uid,c
    Wallet(store).credit(uid,'synthetic',1000)
    _select_native_photo(bot)
    page=send(bot,message('',attachments=[{'type':'image','payload':{'url':'https://i.oneme.ru/photo'}}]))
    assert 'Файлы приняты' in page['text']
    page=send(bot,message('Добавь цвет'))
    with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG))) as client:
        assert import_once(store,MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True),enabled=True)=='done'
    # Resume or importing a reference never admits a paid job. Explicit new text does.
    page=send(bot,message('/resume'))
    with store.transaction() as s:assert s.scalar(select(func.count()).select_from(GenerationJob))==0
    page=send(bot,callback(choose(page,'✏️ Изменить промпт')))
    page=send(bot,message('Сделай синим'))
    assert 'принята' in page['text']
    with store.transaction() as s:
        row=s.scalar(select(GenerationJob));assert row.payload['prompt']=='Сделай синим'
        assert row.payload['mode']=='image' and len(row.payload['reference_ids'])==1


def test_native_photo_insufficient_balance_opens_payment_without_invoice(env):
    from apix_max.db import BotFlowState,CreditPlan,PaymentBinding,PaymentInvoice
    store,uid,c,ctx=env
    with store.transaction() as s:
        s.add(CreditPlan(key='pay-test',label='15',credits_minor=1500,price_rub_minor=15050,enabled=True,position=1));s.flush()
        s.add(PaymentBinding(plan_key='pay-test',provider='lava',merchant_ref='synthetic',offer_id=str(uuid4()),
            product_name='Synthetic product',offer_name='Synthetic offer',enabled=True))
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,'test_max_bot',SECRET),store,
            generation_enabled=True,bot_flows_enabled=True,bot_media_enabled=True,preprod_context=ctx,
            manual_credit_test_enabled=True,preview_reference_hosts=('i.oneme.ru',),payments_enabled=True,payment_merchant_ref='synthetic')) as pay_client:
        bot=store,uid,pay_client
        _select_native_photo(bot)
        result=send(bot,message('Нейтральное описание'))
        assert 'Недостаточно средств' in result['text'] and 'Выберите пакет' in result['text']
        with store.transaction() as s:
            state=s.get(BotFlowState,uid).data
            assert state['step']=='payment' and state['resume']['prompt']=='Нейтральное описание'
            assert s.scalar(select(func.count()).select_from(PaymentInvoice))==0
            assert s.scalar(select(func.count()).select_from(GenerationJob))==0
        assert Wallet(store).balance(uid)==0
