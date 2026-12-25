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
    tickets=[];puts=[];posts=[];task=str(uuid4());usage=[9.25]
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
        usage[0]=9.5
        assert svc.poll_once(adapter,now=datetime.now(timezone.utc)+timedelta(seconds=45))
        assert svc.get(uid,job['id'])['status']=='done' and w.balance(uid)==6200 and len(posts)==1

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
