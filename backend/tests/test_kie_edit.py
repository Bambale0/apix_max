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
