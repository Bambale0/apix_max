import base64
import json
from uuid import uuid4
import httpx
import pytest
from apix_max.auth import Identity
from apix_max.db import Store
from apix_max.generation import ProviderOutcome
from apix_max.media import MediaStore, Output
from apix_max.neironych import NeironychAdapter, Route, ORIGIN

PNG=b'\x89PNG\r\n\x1a\nsynthetic-byte-fixture'
JPEG=b'\xff\xd8\xffsynthetic-jpeg-fixture'
VIDEO=b'\x00\x00\x00\x18ftypisomsynthetic-video-fixture'
KEY='synthetic-key-not-a-real-credential'

@pytest.fixture
def media(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'adapter.db'));store.initialize_local_schema()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'OTHER','',None,'ru')).id
    return MediaStore(store),a,b


def params(model='muse',**kw): return {'model':model,'prompt':'Synthetic QA prompt','count':1,'mode':'text','reference_ids':[],'provider_route_version':'v1'}|kw

def adapter(handler,media,enabled=True,routes=None):
    client=httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=True)
    return NeironychAdapter(client,KEY,routes or {'muse':Route('muse-image-2','image','image',('aspect_ratio','resolution'),True,'1k'),
         'video':Route('happywan','video','video',('duration','resolution','aspect_ratio'),False,'720p'),
         'chat':Route('qwen4-max','assistant','chat',max_output_tokens=512,chat_token_field='max_tokens'),
         'responses':Route('gpt-6.2-sol','assistant','responses',max_output_tokens=512)},media,enabled=enabled)


def test_default_disabled_no_requests(media):
    store,a,_=media
    def no_call(_):pytest.fail('No network transport expected')
    value=adapter(no_call,store,enabled=False)
    assert value.submit(request_key=str(uuid4()),actor_id=a,kind='image',payload=params()).state=='unknown'
    assert value.poll(task_id=str(uuid4()),request_key=str(uuid4()),actor_id=a).state=='unknown'


def test_image_exact_payload_headers_and_original_bytes(media):
    store,a,_=media;op=str(uuid4());calls=[]
    def handler(r):
        calls.append(r)
        assert str(r.url)==ORIGIN+'/v1/images/generations'
        assert r.headers['Authorization']=='Bearer '+KEY
        assert r.headers['Idempotency-Key']==r.headers['X-Client-Request-Id']==op
        assert json.loads(r.content)=={'model':'muse-image-2','prompt':'Synthetic QA prompt','n':2,'aspect_ratio':'1:1','resolution':'1k','response_format':'b64_json'}
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()},{'b64_json':base64.b64encode(JPEG).decode()}]})
    result=adapter(handler,store).submit(request_key=op,actor_id=a,kind='image',payload=params(count=2,aspect_ratio='1:1'))
    assert result.state=='done' and [r.data for r in result.media]==[PNG,JPEG]
    assert [r.content_type for r in result.media]==['image/png','image/jpeg'] and len(calls)==1


def test_image_edit_owner_and_multipart_reference(media):
    store,a,b=media;ref=store.create_reference(a,Output(PNG,'original.png','image/png'))['id'];calls=[];op=str(uuid4())
    def handler(r):
        calls.append(r)
        assert str(r.url)==ORIGIN+'/v1/images/edits' and r.headers['Idempotency-Key']==op
        assert b'name="image[]"' in r.content and PNG in r.content and b'muse-image-2' in r.content
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
    value=adapter(handler,store)
    inputs=params(mode='image',reference_ids=[ref])
    assert value.submit(request_key=op,actor_id=b,kind='image',payload=inputs).state=='rejected' and not calls
    assert value.submit(request_key=op,actor_id=a,kind='image',payload=inputs).state=='done' and len(calls)==1


def test_timeout_and_redirect_never_paid_retry_or_key_leak(media):
    store,a,_=media;calls=[];op=str(uuid4())
    def timeout(r):calls.append(str(r.url));raise httpx.ReadTimeout('synthetic',request=r)
    value=adapter(timeout,store)
    assert value.submit(request_key=op,actor_id=a,kind='image',payload=params()).state=='unknown'
    assert calls==[ORIGIN+'/v1/images/generations']
    calls=[]
    def redirect(r):
        calls.append(str(r.url));return httpx.Response(302,headers={'Location':'https://external.invalid/steal'})
    assert adapter(redirect,store).submit(request_key=op,actor_id=a,kind='image',payload=params()).state=='unknown'
    assert calls==[ORIGIN+'/v1/images/generations',ORIGIN+'/api/v1/generations/by-client-request-id/'+op]


@pytest.mark.parametrize('receipt,expected',[(None,'unknown'),({'status':'failed','actual_charge_rub':None},'unknown'),({'status':'failed','billing_status':'not_chargeable','actual_charge_rub':None},'rejected')])
def test_only_explicit_same_operation_billing_finality_refunds(media,receipt,expected):
    store,a,_=media;op=str(uuid4());calls=[]
    def handler(r):
        calls.append(r.method)
        if r.method=='POST':return httpx.Response(503,json={'error':{'code':'provider_temporarily_unavailable'}})
        assert r.url.path.endswith(op)
        return httpx.Response(200,json={'idempotency_key':op,'model_slug':'muse-image-2',**receipt}) if receipt else httpx.Response(404,json={'detail':'not_found'})
    assert adapter(handler,store).submit(request_key=op,actor_id=a,kind='image',payload=params()).state==expected
    assert calls==['POST','GET']


def test_video_accept_poll_same_origin_and_original_content(media):
    store,a,_=media;op=str(uuid4());task=str(uuid4());calls=[]
    def handler(r):
        calls.append((r.method,str(r.url)))
        if r.method=='POST':
            assert json.loads(r.content)=={'model':'happywan','prompt':'Synthetic QA prompt','duration':5,'resolution':'720p'}
            return httpx.Response(202,json={'request_id':task,'client_request_id':op})
        if r.url.path.endswith('/content'):return httpx.Response(200,content=VIDEO,headers={'Content-Type':'video/mp4'})
        return httpx.Response(200,json={'request_id':task,'status':'done','video':{'url':'https://external.invalid/ignore','authenticated_url':ORIGIN+'/v1/videos/'+task+'/content'}})
    value=adapter(handler,store)
    first=value.submit(request_key=op,actor_id=a,kind='video',payload=params('video',duration=5));assert first.state=='accepted' and first.task_id==task
    result=value.poll(task_id=task,request_key=op,actor_id=a);assert result.state=='done' and result.media[0].data==VIDEO
    assert calls==[('POST',ORIGIN+'/v1/videos/generations'),('GET',ORIGIN+'/v1/videos/'+task),('GET',ORIGIN+'/v1/videos/'+task+'/content')]


def test_text_endpoints_not_mixed_and_recovery_only_get(media):
    store,a,_=media;op=str(uuid4());task=str(uuid4());calls=[]
    def handler(r):
        calls.append(r.method)
        if r.method=='GET':return httpx.Response(200,json={'id':task,'client_request_id':op,'model_slug':'happywan','status':'processing'})
        body=json.loads(r.content)
        if r.url.path=='/v1/chat/completions':
            assert 'messages' in body and 'input' not in body and body['max_tokens']==512
            return httpx.Response(200,json={'choices':[{'message':{'content':'synthetic text'}}]})
        assert r.url.path=='/v1/responses' and 'input' in body and 'messages' not in body
        return httpx.Response(200,json={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'synthetic response'}]}]})
    value=adapter(handler,store)
    assert value.submit(request_key=op,actor_id=a,kind='assistant',payload=params('chat')).result=={'text':'synthetic text'}
    assert value.submit(request_key=str(uuid4()),actor_id=a,kind='assistant',payload=params('responses')).result=={'text':'synthetic response'}
    assert value.recover(request_key=op,actor_id=a,kind='video',payload=params('video')).task_id==task
    assert calls==['POST','POST','GET']


def test_changed_route_version_refuses_before_post(media):
    store,a,_=media
    def no_call(_):pytest.fail('Unverified route must not dispatch')
    assert adapter(no_call,store).submit(request_key=str(uuid4()),actor_id=a,kind='image',payload=params(provider_route_version='old')).state=='rejected'


def test_streamed_image_batch_rejects_bad_second_and_cleans_first(media,tmp_path,monkeypatch):
    import struct,zlib,shutil,tempfile
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    def png_chunk(tag,data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    real_png=b'\x89PNG\r\n\x1a\n'+png_chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+png_chunk(b'IDAT',zlib.compress(b'\x00\x00\x00\x00'))+png_chunk(b'IEND',b'')
    temps=[];original=tempfile.TemporaryDirectory
    def track(*args,**kwargs):
        item=original(*args,**kwargs);temps.append(item.name);return item
    monkeypatch.setattr(tempfile,'TemporaryDirectory',track)
    calls=[];store,a,_=media
    def handler(req):
        calls.append(req.method)
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(real_png).decode()},{'b64_json':base64.b64encode(PNG).decode()}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        value=NeironychAdapter(client,KEY,{'muse':Route('muse-image-2','image','image',('aspect_ratio','resolution'),True,'1k')},store,
                              enabled=True,stream_image_results=True)
        result=value.submit(request_key=str(uuid4()),actor_id=a,kind='image',payload=params(count=2,aspect_ratio='1:1'))
    assert result.state=='unknown' and not result.media and calls==['POST']
    from pathlib import Path
    assert len(temps)==2 and all(not Path(p).exists() for p in temps)
