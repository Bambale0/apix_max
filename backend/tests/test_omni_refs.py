from datetime import datetime,timedelta,timezone
from io import BytesIO
import json
import shutil
import subprocess
import wave
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.db import CatalogModel,GenerationJob,Store
from apix_max.generation import GenerationService,GenerationError,GenerationInput,SubmitInput
from apix_max.media import MediaStore,Output
from apix_max.media_probe import duration_us
from apix_max.neironych import NeironychAdapter,ORIGIN
from apix_max.omni_candidates import happywan_candidate,seedance25_transport_candidate
from apix_max.upload_tickets import UploadTicketTransport,UploadTicketError
from apix_max.wallet import Wallet

PNG=b'\x89PNG\r\n\x1a\nsynthetic image'
RESULT=b'\x00\x00\x00\x18ftypisomsynthetic video'
KEY='synthetic-provider-only'

@pytest.fixture
def local(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'omni.db'));store.initialize_local_schema()
    spec,route=happywan_candidate()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        s.add(CatalogModel(key='happywan',kind='video',enabled=True,revision=1,contract={
            'display_name':'Synthetic HappyWan','credits_minor':200,'credits':2,'generation':spec.model_dump()}))
    wallet=Wallet(store);wallet.credit(uid,'synthetic',10000)
    return store,MediaStore(store),GenerationService(store,enabled=True),wallet,uid,other,route

def audio_bytes():
    buf=BytesIO()
    with wave.open(buf,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(8000);f.writeframes(b'\x00\x00'*12000)
    return buf.getvalue()

def clip_bytes(tmp_path):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg and probe required for synthetic duration verification')
    path=tmp_path/'synthetic.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=black:s=16x16:r=4:d=2.25','-c:v','libx264','-pix_fmt','yuv420p','-y',str(path)],check=True,timeout=15)
    return path.read_bytes()

def make_ticket(index,host='upload.example.test',expired=False):
    now=datetime.now(timezone.utc)
    exp=(now+timedelta(minutes=-1 if expired else 5)).isoformat()
    return {'upload_url':f'https://{host}/put/{index}?signed=synthetic','media_url':f'https://media.example.test/ref/{index}?signed=synthetic',
            'upload_expires_at':exp,'expires_at':(now+timedelta(minutes=10)).isoformat()}

def test_probe_exact_original_duration_and_omni_upload_billing(tmp_path,local):
    store,media,svc,w,uid,other,route=local
    clip=clip_bytes(tmp_path);wav=audio_bytes()
    assert duration_us(clip,'video')==2250000 and duration_us(wav,'audio')==1500000
    assert duration_us(PNG,'video') is None
    ids=[media.create_reference(uid,Output(data,name,kind))['id'] for data,name,kind in [
        (clip,'movie.mp4','video/mp4'),(wav,'voice.wav','audio/wav'),(PNG,'photo.png','image/png')]]
    assert media.get(uid,ids[0]).duration_us==2250000 and media.get(uid,ids[0]).data==clip
    foreign=media.create_reference(other,Output(PNG,'foreign.png','image/png'))['id']
    params=GenerationInput(model='happywan',prompt='Use @Video 1 and @Video 2 with @Audio 1 and @Image 1',
         mode='video',reference_ids=[ids[0],ids[1],ids[2],ids[0]],duration=5,resolution='720p',aspect_ratio='9:16',generate_audio=False)
    quote=svc.quote(uid,'video',params)
    assert quote.billable_duration_us==9500000 and quote.cost_minor==3800
    with pytest.raises(GenerationError):svc.quote(uid,'video',params.model_copy(update={'reference_ids':[foreign,ids[0]]}))
    invalid=media.create_reference(uid,Output(b'invalid','fake.mp4','video/mp4'))['id']
    with pytest.raises(GenerationError):svc.quote(uid,'video',params.model_copy(update={'reference_ids':[invalid]}))
    job=svc.submit(uid,'video',SubmitInput(**params.model_dump(),request_key='synthetic',quote_revision=quote.revision,quoted_minor=quote.cost_minor))
    assert w.balance(uid)==6200
    tickets=[];puts=[];posts=[];task=str(uuid4());usage=[9.51]
    def provider(req):
        assert req.headers['Authorization']=='Bearer '+KEY
        if req.url.path=='/v1/media/uploads':
            body=json.loads(req.content);tickets.append(body);return httpx.Response(200,json=make_ticket(len(tickets)))
        if req.url.path=='/v1/videos/generations':
            body=json.loads(req.content);posts.append(body)
            assert body['generate_audio'] is False
            assert [r['url'] for r in body['reference_videos']]==['https://media.example.test/ref/1?signed=synthetic','https://media.example.test/ref/4?signed=synthetic']
            assert body['reference_audios'][0]['url'].endswith('/ref/2?signed=synthetic')
            assert body['reference_images'][0]['url'].endswith('/ref/3?signed=synthetic')
            assert 'reference_ids' not in body and 'billable_duration_us' not in body
            return httpx.Response(202,json={'request_id':task})
        if req.url.path.startswith('/api/v1/generations/by-client-request-id/'):
            return httpx.Response(200,json={'id':task,'client_request_id':req.url.path.rsplit('/',1)[1],'model_slug':'happywan','status':'done'})
        if req.url.path.endswith('/content'):return httpx.Response(200,content=RESULT)
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':usage[0]}})
    def storage(req):
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        assert int(req.headers['content-length'])==len(req.content)
        puts.append(req.content);return httpx.Response(200)
    with httpx.Client(transport=httpx.MockTransport(provider)) as api,httpx.Client(transport=httpx.MockTransport(storage),
            headers={'Authorization':'Bearer must-not-leak'},cookies={'must-not-leak':'synthetic'}) as storage_client:
        adapter=NeironychAdapter(api,KEY,{'happywan':route},media,enabled=True,upload_transport=UploadTicketTransport(storage_client,{'upload.example.test','media.example.test'}))
        assert svc.run_once(adapter) and puts==[clip,wav,PNG,clip]
        assert [x['type'] for x in tickets]==['video','audio','image','video'] and len(posts)==1
        assert svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=15))
        assert svc.get(uid,job['id'])['recovery_required'] and w.balance(uid)==6200
        # The same provider job is read only, never another paid submit.
        assert svc.reconcile_unknown_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=30))
        usage[0]=9.49
        assert svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=45))
        assert svc.get(uid,job['id'])['status']=='done' and w.balance(uid)==6204 and len(posts)==1
        assert svc.get(uid,job['id'])['cost_minor']==3796
        assert not svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=60))
        assert w.balance(uid)==6204

def test_ticket_validation_and_no_redirects():
    calls=[]
    def storage(req):calls.append(req);return httpx.Response(307,headers={'Location':'https://external.invalid/steal'})
    with httpx.Client(transport=httpx.MockTransport(storage),follow_redirects=True) as client:
        uploader=UploadTicketTransport(client,{'upload.example.test','media.example.test'})
        for ticket in [make_ticket(1,'127.0.0.1'),make_ticket(1,'external.invalid'),make_ticket(1,expired=True)]:
            with pytest.raises(UploadTicketError):uploader.upload(ticket,data=b'x',content_type='image/png')
        assert not calls
        with pytest.raises(UploadTicketError):uploader.upload(make_ticket(1),data=b'x',content_type='image/png')
        assert len(calls)==1

def test_seedance_transport_is_separate_and_preflight_failure_never_submits(local):
    store,media,svc,w,uid,_,route=local
    seed=seedance25_transport_candidate();assert seed.omni_refs and not seed.require_billed_duration
    ref=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id'];calls=[]
    def upstream(req):
        calls.append(req.url.path)
        return httpx.Response(200,json=make_ticket(1,'external.invalid'))
    with httpx.Client(transport=httpx.MockTransport(upstream)) as client,httpx.Client(transport=httpx.MockTransport(lambda r:pytest.fail('No external PUT'))) as storage:
        adapter=NeironychAdapter(client,KEY,{'seedance':seed},media,enabled=True,upload_transport=UploadTicketTransport(storage,{'upload.example.test','media.example.test'}))
        out=adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={'model':'seedance','prompt':'Synthetic','count':1,'mode':'image',
            'reference_ids':[ref],'duration':5,'resolution':'720p','provider_route_version':seed.version})
        assert out.state=='rejected' and calls==['/v1/media/uploads']

def test_fractional_quote_rounds_up_to_hundredths(tmp_path,local):
    from apix_max.db import MediaObject
    store,media,svc,w,uid,_,route=local
    mid=media.create_reference(uid,Output(clip_bytes(tmp_path),'movie.mp4','video/mp4'))['id']
    with store.transaction() as s:s.get(MediaObject,mid).duration_us=2_253_001
    params=GenerationInput(model='happywan',prompt='Synthetic',mode='video',reference_ids=[mid],
        duration=5,resolution='720p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',params)
    assert (q.billable_duration_us,q.cost_minor)==(7_260_000,2904)

@pytest.mark.parametrize('bad',[None,True,False,'NaN','Infinity','1e999999','7.240000000000000000000000000000000001',3.99,9.491,90.01])
def test_bad_public_usage_fails_closed(bad):
    from apix_max.happywan_billing import parse_usage
    assert parse_usage(bad) is None

def test_capture_actual_is_idempotent_and_conflicting_replay_refused(local):
    from apix_max.wallet import WalletConflict
    store,_,_,wallet,uid,_,_=local
    wallet.reserve(uid,'partial-synthetic',100)
    for _ in range(2):
        with store.transaction() as s:wallet.capture_actual_in(s,uid,'partial-synthetic',91)
    assert wallet.balance(uid)==9909
    with pytest.raises(WalletConflict):
        with store.transaction() as s:wallet.capture_actual_in(s,uid,'partial-synthetic',92)
    assert wallet.balance(uid)==9909

def test_partial_capture_financial_evidence_and_legacy_strict(tmp_path,local):
    from apix_max.operations_admin import OperationsAdmin
    from apix_max.finance_admin import FinanceAdmin
    from apix_max.funding_audit import FundingAudit
    from apix_max.generation import ProviderOutcome
    from apix_max.db import WalletReservation,WalletEntry
    store,media,svc,w,uid,_,route=local
    mid=media.create_reference(uid,Output(clip_bytes(tmp_path),'movie.mp4','video/mp4'))['id']
    p=GenerationInput(model='happywan',prompt='Synthetic',mode='video',reference_ids=[mid],
        duration=5,resolution='720p',aspect_ratio='9:16')
    q=svc.quote(uid,'video',p)
    jid=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key='partial',quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    with store.transaction() as s:s.get(GenerationJob,jid).status='processing'
    out=ProviderOutcome('done',media=(Output(RESULT,'result.mp4','video/mp4'),),billed_duration_us=7_240_000)
    assert svc._settle(jid,'processing',out)
    assert not svc._settle(jid,'processing',out)
    assert w.balance(uid)==7104
    ops=OperationsAdmin(store,enabled=True);ops.grant_local(1)
    fin=FinanceAdmin(store,enabled=True);fin.grant_local(1)
    card=ops.listing(uid,job_id=jid)['items'][0]
    assert card['ledger_evidence']=='matched' and card['reservation_minor']==2900 and card['cost_minor']==2896 and card['refund_minor']==4
    assert fin.report(uid,1)['usage']['captured_credits_minor']=='2896'
    with store.transaction() as s:
        evidence=FundingAudit(store).audit_in(s,jid)
        assert evidence['capture_verified'] and evidence['cost_minor']==2896
        row=s.get(GenerationJob,jid)
        assert row.payload['reserved_cost_minor']==2900 and row.payload['actual_billable_duration_us']==7_240_000
        # A corrupt residual refund must not match the evidence.
        e=s.scalar(select(WalletEntry).where(WalletEntry.operation_key==f'generation:{jid}',WalletEntry.kind=='refund'))
        e.amount_minor=3
    assert ops.listing(uid,job_id=jid)['items'][0]['ledger_evidence']=='mismatch'
    # Existing immutable jobs have no policy snapshot and keep the exact usage check.
    old={'model':'happywan','provider_route_version':route.version,'billable_duration_us':7250000}
    task=str(uuid4()); op=str(uuid4())
    def provider(req):
        if req.url.path.endswith('/content'):pytest.fail('Legacy mismatch must not download')
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':7.24}})
    with httpx.Client(transport=httpx.MockTransport(provider)) as api:
        adapter=NeironychAdapter(api,KEY,{'happywan':route},media,enabled=True)
        assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=old).result=={'reason':'billing_mismatch'}

def test_happywan_v3_accepts_70_ordered_owner_refs_but_preserves_all_bounds(tmp_path,local):
    from apix_max.generation import VerifiedModel
    from pydantic import ValidationError
    store,media,svc,w,uid,other,_=local
    spec,route=happywan_candidate(expanded=True)
    assert spec.max_refs==70 and spec.reference_limits=={'image':50,'video':10,'audio':10} and spec.max_reference_bytes==96*1024*1024
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');row.contract={**row.contract,'generation':spec.model_dump()}
    img=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id']
    clip=media.create_reference(uid,Output(clip_bytes(tmp_path),'x.mp4','video/mp4'))['id']
    aud=media.create_reference(uid,Output(audio_bytes(),'x.wav','audio/wav'))['id']
    foreign=media.create_reference(other,Output(PNG,'foreign.png','image/png'))['id']
    ids=[img,clip,aud]*10+[img]*40
    p=GenerationInput(model='happywan',prompt='@Image 50 @Video 10 @Audio 10',mode='video',reference_ids=ids,duration=5,resolution='720p',aspect_ratio='16:9')
    q=svc.quote(uid,'video',p);assert q.billable_duration_us==27_500_000
    with pytest.raises(ValidationError):GenerationInput(**{**p.model_dump(),'model':'other'})
    with pytest.raises(ValidationError):GenerationInput(**{**p.model_dump(),'reference_ids':ids+[img]})
    with pytest.raises(ValidationError):VerifiedModel.model_validate({**spec.model_dump(),'provider_route_version':'unreviewed'})
    for invalid in [ids[:-1]+[clip],ids[:-1]+[aud],ids[:-1]+[foreign],[img]*51+[clip]+[aud]*10]:
        with pytest.raises(GenerationError):svc.quote(uid,'video',p.model_copy(update={'reference_ids':invalid}))
    from apix_max.db import MediaObject
    with store.transaction() as s:
        image=s.get(MediaObject,img);old_size=image.size_bytes;image.size_bytes=3*1024*1024
    with pytest.raises(GenerationError,match='Общий размер'):svc.quote(uid,'video',p)
    with store.transaction() as s:
        s.get(MediaObject,img).size_bytes=old_size
        obj=s.get(MediaObject,clip);old_us=obj.duration_us;obj.duration_us=4_600_000
    with pytest.raises(GenerationError,match='длительность'):svc.quote(uid,'video',p)
    with store.transaction() as s:s.get(MediaObject,clip).duration_us=old_us
    tickets=[];posts=[];uploads=[]
    def api(req):
        body=json.loads(req.content)
        if req.url.path=='/v1/media/uploads':
            tickets.append(body);return httpx.Response(200,json=make_ticket(len(tickets)))
        posts.append(body);return httpx.Response(202,json={'request_id':str(uuid4())})
    def storage(req):
        uploads.append(req.content);return httpx.Response(200)
    payload={**p.model_dump(),'provider_route_version':route.version,'billable_duration_us':q.billable_duration_us}
    with httpx.Client(transport=httpx.MockTransport(api)) as client,httpx.Client(transport=httpx.MockTransport(storage)) as storage_client:
        adapter=NeironychAdapter(client,KEY,{'happywan':route},media,enabled=True,upload_transport=UploadTicketTransport(storage_client,{'upload.example.test','media.example.test'}))
        # Invalid count/type and foreign media fail before even a ticket request.
        for invalid in [ids+[img],ids[:-1]+[clip],ids[:-1]+[foreign]]:
            out=adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,'reference_ids':invalid})
            assert out.state=='rejected' and not tickets and not posts
        out=adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload=payload)
        assert out.state=='accepted' and len(tickets)==70 and len(uploads)==70 and len(posts)==1
        kinds=['image','video','audio']*10+['image']*40
        assert [x['type'] for x in tickets]==kinds
        for kind,field in [('image','reference_images'),('video','reference_videos'),('audio','reference_audios')]:
            assert [x['url'] for x in posts[0][field]]==[f'https://media.example.test/ref/{i+1}?signed=synthetic' for i,k in enumerate(kinds) if k==kind]

def test_happywan_v4_edit_reserves_cap_then_settles_exact_provider_usage(tmp_path,local):
    store,media,svc,w,uid,_,_=local
    w.credit(uid,'edit-synthetic',50000)
    mid=media.create_reference(uid,Output(clip_bytes(tmp_path),'movie.mp4','video/mp4'))['id']
    from apix_max.db import MediaObject
    with store.transaction() as s:s.get(MediaObject,mid).duration_us=2_253_001
    p=GenerationInput(model='happywan',prompt='Edit @Video 1',mode='edit',resolution='720p',
        reference_ids=[mid],generate_audio=False)
    with pytest.raises(GenerationError):svc.quote(uid,'video',p)
    spec,route=happywan_candidate(expanded=True,edit=True)
    with store.transaction() as s:
        row=s.get(CatalogModel,'happywan');row.contract={**row.contract,'generation':spec.model_dump()}
    q=svc.quote(uid,'video',p);assert (q.billable_duration_us,q.cost_minor)==(47_260_000,18904)
    for invalid in [p.model_copy(update={'duration':5}),p.model_copy(update={'aspect_ratio':'9:16'}),p.model_copy(update={'reference_ids':[]})]:
        with pytest.raises(GenerationError):svc.quote(uid,'video',invalid)
    job=svc.submit(uid,'video',SubmitInput(**p.model_dump(),request_key='edit',quote_revision=q.revision,quoted_minor=q.cost_minor))
    assert w.balance(uid)==41096
    posts=[];task=str(uuid4());usage=['47.27']
    def provider(req):
        if req.url.path=='/v1/media/uploads':return httpx.Response(200,json=make_ticket(1))
        if req.url.path=='/v1/videos/generations':
            body=json.loads(req.content);posts.append(body)
            assert body['omni_reference_task_type']=='edit' and 'duration' not in body and 'aspect_ratio' not in body
            assert body['generate_audio'] is False
            return httpx.Response(202,json={'request_id':task})
        if req.url.path.startswith('/api/v1/generations/by-client-request-id/'):
            return httpx.Response(200,json={'id':task,'client_request_id':req.url.path.rsplit('/',1)[1],'model_slug':'happywan','status':'done'})
        if req.url.path.endswith('/content'):return httpx.Response(200,content=RESULT)
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':usage[0]}})
    with httpx.Client(transport=httpx.MockTransport(provider)) as client,httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200))) as storage:
        adapter=NeironychAdapter(client,KEY,{'happywan':route},media,enabled=True,upload_transport=UploadTicketTransport(storage,{'upload.example.test','media.example.test'}))
        assert svc.run_once(adapter)
        assert svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=15))
        assert svc.get(uid,job['id'])['recovery_required'] and w.balance(uid)==41096
        assert svc.reconcile_unknown_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=30))
        usage[0]='7.25'
        assert svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=45))
        assert svc.get(uid,job['id'])['status']=='done' and svc.get(uid,job['id'])['cost_minor']==2900
        assert w.balance(uid)==57100 and len(posts)==1

def test_seedance25_audio_subset_only_exact_output_price_and_bounded_receipt(tmp_path,local):
    from apix_max.omni_candidates import seedance25_audio_candidate
    from apix_max.db import MediaObject
    from apix_max.neironych import NeironychAdapter
    store,media,svc,w,uid,other,_=local
    base,spec,route=seedance25_audio_candidate()
    key=base['key']
    assert spec.max_refs==40 and spec.reference_limits=={'image':30,'audio':10} and spec.modes==['text','image','audio']
    with store.transaction() as s:s.add(CatalogModel(key=key,kind='video',enabled=True,revision=1,contract={
        'display_name':'Synthetic Seedance25','credits_minor':400,'generation':spec.model_dump()}))
    buf=BytesIO()
    with wave.open(buf,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(8000);f.writeframes(b'\x00\x00'*24000)
    data=buf.getvalue()
    audio=media.create_reference(uid,Output(data,'a.wav','audio/wav'))['id']
    photo=media.create_reference(uid,Output(PNG,'x.png','image/png'))['id']
    short=media.create_reference(uid,Output(audio_bytes(),'short.wav','audio/wav'))['id']
    clip=media.create_reference(uid,Output(clip_bytes(tmp_path),'video.mp4','video/mp4'))['id']
    foreign=media.create_reference(other,Output(data,'foreign.wav','audio/wav'))['id']
    p=GenerationInput(model=key,prompt='Use @Image 30 @Audio 10',mode='image',reference_ids=[photo]*30+[audio]*10,
        duration=5,resolution='720p',aspect_ratio='9:16',generate_audio=False)
    q=svc.quote(uid,'video',p);assert q.billable_duration_us==5_000_000 and q.cost_minor==5*spec.resolution_price_minor['720p']
    a=p.model_copy(update={'mode':'audio','prompt':'@Audio 1','reference_ids':[audio]})
    assert svc.quote(uid,'video',a).cost_minor==q.cost_minor
    for invalid in [a.model_copy(update={'reference_ids':[clip]}),a.model_copy(update={'reference_ids':[short]}),
                    a.model_copy(update={'reference_ids':[foreign]}),a.model_copy(update={'reference_ids':[audio]*11}),
                    a.model_copy(update={'mode':'video','reference_ids':[clip]})]:
        with pytest.raises(GenerationError):svc.quote(uid,'video',invalid)
    with store.transaction() as s:row=s.get(MediaObject,audio);row.duration_us=3_000_001
    with pytest.raises(GenerationError):svc.quote(uid,'video',p)
    with store.transaction() as s:
        row=s.get(MediaObject,audio);row.duration_us=3_000_000;oldsize=row.size_bytes;row.size_bytes=15_000_001
    with pytest.raises(GenerationError):svc.quote(uid,'video',a)
    with store.transaction() as s:
        row=s.get(MediaObject,audio);row.size_bytes=oldsize;oldmime=row.content_type;row.content_type='audio/ogg'
    with pytest.raises(GenerationError):svc.quote(uid,'video',a)
    with store.transaction() as s:s.get(MediaObject,audio).content_type=oldmime
    tickets=[];posts=[];task=str(uuid4());usage=[6]
    def provider(req):
        if req.url.path=='/v1/media/uploads':tickets.append(json.loads(req.content));return httpx.Response(200,json=make_ticket(len(tickets)))
        if req.url.path=='/v1/videos/generations':
            body=json.loads(req.content);posts.append(body);assert 'reference_videos' not in body and len(body['reference_audios'])==10 and len(body['reference_images'])==30
            assert 'omni_reference_task_type' not in body and body['duration']==5 and body['generate_audio'] is False
            return httpx.Response(202,json={'request_id':task})
        if req.url.path.endswith('/content'):return httpx.Response(200,content=RESULT)
        return httpx.Response(200,json={'request_id':task,'status':'done','usage':{'billed_seconds':usage[0]}})
    with httpx.Client(transport=httpx.MockTransport(provider)) as client,httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200))) as storage:
        adapter=NeironychAdapter(client,KEY,{key:route},media,enabled=True,upload_transport=UploadTicketTransport(storage,{'upload.example.test','media.example.test'}))
        payload={**p.model_dump(),'provider_route_version':route.version,'billable_duration_us':q.billable_duration_us}
        for invalid in ([clip],[short],[foreign]):
            out=adapter.submit(request_key=str(uuid4()),actor_id=uid,kind='video',payload={**payload,'reference_ids':invalid,'mode':'audio','prompt':'Synthetic'})
            assert out.state=='rejected' and not tickets and not posts
        op=str(uuid4());out=adapter.submit(request_key=op,actor_id=uid,kind='video',payload=payload)
        assert out.state=='accepted' and [r['type'] for r in tickets]==['image']*30+['audio']*10 and len(posts)==1
        assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).result=={'reason':'billing_mismatch'}
        usage[0]=5;assert adapter.poll(task_id=task,request_key=op,actor_id=uid,payload=payload).state=='done' and len(posts)==1
