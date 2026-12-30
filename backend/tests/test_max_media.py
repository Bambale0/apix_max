import httpx
import pytest
import shutil
import subprocess
from datetime import datetime,timezone
from sqlalchemy import select
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,BotMediaImport,GenerationJob,MediaObject
from apix_max.wallet import Wallet
from apix_max.max_media import MaxMediaTransport,attachment_source,import_once
from test_foundation import TOKEN,SECRET
from test_bot_flow import callback,message,send,choose

PNG=b'\x89PNG\r\n\x1a\nsynthetic-image'
HOST='media.example.invalid'
def item(kind,name=None):
    raw={'type':kind,'payload':{'url':f'https://{HOST}/{kind}'}}
    if name:raw['payload'].update(filename=name,size=10)
    return raw

def test_transport_exact_host_no_cookie_no_credential_and_original_bytes():
    calls=[]
    def handler(req):
        calls.append(req);assert req.url.host==HOST
        assert 'authorization' not in req.headers and 'cookie' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    with httpx.Client(transport=httpx.MockTransport(handler),headers={'Authorization':'unrelated'},cookies={'secret':'bad'}) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True)
        assert tr.fetch(attachment_source(item('image'))).data==PNG
        assert tr.fetch(attachment_source({'type':'file','payload':{'url':f'https://{HOST}/file','filename':'test.png','size':10}})).data==PNG
        for url in ('http://'+HOST+'/photo','https://'+HOST+'.evil.invalid/photo','https://'+HOST+'@evil.invalid/photo','https://127.0.0.1/photo'):
            with pytest.raises(ValueError):tr.fetch({'kind':'image','url':url})
    assert len(calls)==2

@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'media.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        s.add(CatalogModel(key='qa-omni',kind='video',enabled=True,revision=1,contract={
            'display_name':'QA Omni','credits_minor':100,'credits':1,'generation':{'verified':True,'modes':['text','image','video','audio'],
            'counts':[1],'max_prompt':10000,'max_refs':5,'reference_kinds':['image','video','audio'],'reference_limits':{'image':3,'video':2,'audio':2},
            'pricing':'per_second_with_video_refs','duration':[5],'resolution':['720p'],'aspect_ratio':['9:16'],'generate_audio_option':True}}))
    Wallet(store).credit(uid,'seed',2000)
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),store,generation_enabled=True,synthetic_model_catalog=True,bot_flows_enabled=True,bot_media_enabled=True)) as c:
        yield store,uid,c

def enter_reference(env):
    start=send(env,message('/video'))
    model=send(env,callback(choose(start,'QA Omni')))
    mode=send(env,callback(choose(model,'С референсами')))
    return send(env,callback(choose(mode,'Без звука')))

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_mixed_reference_flow_private_ordered_exact_duration_and_duplicate_event(tmp_path,env):
    store,uid,c=env;prompt=enter_reference(env)
    mp4=tmp_path/'clip.mp4';wav=tmp_path/'audio.wav'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=10:d=2','-c:v','mpeg4','-y',str(mp4)],check=True,timeout=10)
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','anullsrc=r=8000:cl=mono','-t','1','-y',str(wav)],check=True,timeout=10)
    contents={'/image':('image/png',PNG),'/video':('video/mp4',mp4.read_bytes()),'/audio':('audio/wav',wav.read_bytes())}
    event=message('Сцена @Image 1 @Video 1 @Audio 1',attachments=[item('video'),item('image'),item('audio')])
    accepted=send(env,event);assert 'приняты в очередь' in accepted['text'] and send(env,event) is None
    blocked=send(env,callback(choose(accepted,'Проверить цену')));assert 'Дождитесь загрузки' in blocked['text']
    calls=[]
    def h(r):
        calls.append(r.url.path);assert 'authorization' not in r.headers
        mime,data=contents[r.url.path];return httpx.Response(200,headers={'Content-Type':mime},content=data)
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(h)),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr)=='disabled'
    assert [import_once(store,tr,enabled=True) for _ in range(4)]==['done','done','done','idle']
    assert calls==['/video','/image','/audio']
    current=send(env,callback(choose(blocked,'Проверить файлы')))
    assert '@Image 1: готов' in current['text']
    quote=send(env,callback(choose(current,'Проверить цену')))
    assert '7.00 кр.' in quote['text'] and '7 сек' in quote['text'] and Wallet(store).balance(uid)==2000
    confirm=send(env,callback(choose(quote,'Запустить')));assert 'принята' in confirm['text']
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob));refs=[s.get(MediaObject,r) for r in job.payload['reference_ids']]
        assert [x.kind for x in refs]==['image','video','audio'];assert [x.data for x in refs]==[PNG,mp4.read_bytes(),wav.read_bytes()]
        assert all(x.user_id==uid for x in refs) and job.payload['generate_audio'] is False
        assert job.payload['billable_duration_us']==7000000
    assert Wallet(store).balance(uid)==1300

def test_unreviewed_host_never_calls_transport_and_clear_preserves_prompt(env):
    store,uid,c=env;prompt=enter_reference(env)
    raw={'type':'image','payload':{'url':'https://external.invalid/no'}}
    msg=send(env,message('keep this caption',attachments=[raw]))
    calls=[]
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r))),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr,enabled=True)=='failed' and not calls
    status=send(env,callback(choose(msg,'Проверить файлы')))
    assert 'ошибка' in status['text']
    cleared=send(env,callback(choose(status,'Сбросить референсы')))
    assert '17/10000' in cleared['text'] and 'Пока нет референсов' in cleared['text']
    with store.transaction() as s:
        row=s.scalar(select(BotMediaImport));assert row.status=='cancelled' and row.source=={}

def test_cancel_while_downloading_never_links_to_new_draft(env):
    store,uid,c=env;enter_reference(env)
    send(env,message('old draft',attachments=[item('image')]))
    def handler(req):
        assert send(env,message('/cancel'))
        assert send(env,message('/video'))
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
    transport=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(handler)),'mock',download_hosts=[HOST],enabled=True)
    assert import_once(store,transport,enabled=True)=='superseded'
    with store.transaction() as s:
        assert s.scalar(select(MediaObject)) is None
        row=s.scalar(select(BotMediaImport));assert row.status=='cancelled' and row.source=={}

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_video_token_lookup_uses_only_official_api_and_highest_reviewed_mp4(tmp_path):
    path=tmp_path/'clip.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1','-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    calls=[]
    def handler(req):
        calls.append((req.url.host,req.url.path))
        if req.url.host=='platform-api2.max.ru':
            assert req.headers['Authorization']=='synthetic'
            return httpx.Response(200,json={'token':'video-token','urls':{'mp4_720':f'https://{HOST}/720','mp4_480':f'https://{HOST}/480','hls':'https://external.invalid/no'}})
        assert req.url.host==HOST and 'Authorization' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'video/mp4'},content=path.read_bytes())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True)
        assert tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}})).data==path.read_bytes()
    assert calls==[('platform-api2.max.ru','/videos/video-token'),(HOST,'/720')]


def test_audio_reset_preserves_other_originals_and_invalidates_only_confirmed_change(env):
    from test_omni_refs import audio_bytes
    from apix_max.db import BotFlowState
    store,uid,c=env;enter_reference(env)
    accepted=send(env,message('Сцена @Image 1@Audio 1',attachments=[item('image'),item('audio')]))
    def h(r):
        mime,data=('image/png',PNG) if r.url.path=='/image' else ('audio/wav',audio_bytes())
        return httpx.Response(200,headers={'Content-Type':mime},content=data)
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(h)),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr,enabled=True)=='done' and import_once(store,tr,enabled=True)=='done'
    quoted=send(env,callback(choose(accepted,'Проверить цену')))
    assert '@Image 1: готов' in quoted['text'] and '@Audio 1: готов' in quoted['text']
    blocked=send(env,callback(choose(quoted,'Обнулить аудиореференсы')))
    assert 'Сначала уберите' in blocked['text'] and choose(blocked,'Запустить')==choose(quoted,'Запустить')
    blocked_all=send(env,callback(choose(blocked,'Сбросить референсы')))
    assert 'Сначала уберите' in blocked_all['text']
    edit=send(env,callback(choose(blocked_all,'Изменить промпт')))
    clear=send(env,callback(choose(edit,'Очистить промпт')))
    new=send(env,message('Сцена @Image 1'));fresh=send(env,callback(choose(new,'Проверить цену')))
    assert '@Audio 1: готов' in fresh['text']
    reset_event=callback(choose(fresh,'Обнулить аудиореференсы'))
    reset=send(env,reset_event);assert 'Остальные материалы сохранены' in reset['text'] and '@Image 1: готов' in reset['text'] and '@Audio 1:' not in reset['text']
    assert send(env,reset_event) is None
    assert 'устарела' in send(env,callback(choose(fresh,'Запустить')))['text']
    with store.transaction() as s:
        draft=s.get(BotFlowState,uid).data;assert draft['prompt']=='Сцена @Image 1' and draft['quote'] is None
        rows={r.kind:r for r in s.scalars(select(BotMediaImport))};assert rows['image'].status=='done' and rows['audio'].status=='cancelled'
        assert s.get(MediaObject,rows['audio'].media_id).data==audio_bytes() and s.get(MediaObject,rows['image'].media_id).data==PNG
        assert s.scalar(select(GenerationJob)) is None
    q=send(env,callback(choose(reset,'Проверить цену')));assert '5.00 кр.' in q['text']
    assert 'принята' in send(env,callback(choose(q,'Запустить')))['text'] and Wallet(store).balance(uid)==1500
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob));assert job.payload['prompt']=='Сцена @Image 1'
        assert len(job.payload['reference_ids'])==1 and s.get(MediaObject,job.payload['reference_ids'][0]).kind=='image'


def test_audio_reset_during_download_cancels_claim_without_losing_photo(env):
    from test_omni_refs import audio_bytes
    store,uid,c=env;enter_reference(env)
    accepted=send(env,message('Сцена @Image 1',attachments=[item('image'),item('audio')]))
    def h(r):
        if r.url.path=='/image':return httpx.Response(200,headers={'Content-Type':'image/png'},content=PNG)
        reset=send(env,callback(choose(accepted,'Обнулить аудиореференсы')));assert 'Остальные материалы сохранены' in reset['text']
        return httpx.Response(200,headers={'Content-Type':'audio/wav'},content=audio_bytes())
    tr=MaxMediaTransport(httpx.Client(transport=httpx.MockTransport(h)),'synthetic',download_hosts=[HOST],enabled=True)
    assert import_once(store,tr,enabled=True)=='done';assert import_once(store,tr,enabled=True)=='superseded'
    with store.transaction() as s:
        rows={r.kind:r for r in s.scalars(select(BotMediaImport))}
        assert rows['image'].status=='done' and s.get(MediaObject,rows['image'].media_id).data==PNG
        assert rows['audio'].status=='cancelled' and rows['audio'].claim_token is None and rows['audio'].media_id is None
        assert len(s.scalars(select(MediaObject)).all())==1


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_large_video_reference_streams_to_sqlite_without_reading_whole_body(tmp_path,env):
    import hashlib,struct
    from apix_max.media import MAX_MEDIA_BYTES
    path=tmp_path/'big.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1',
                    '-c:v','mpeg4','-y',str(path)],check=True,timeout=10)
    # Valid ISO BMFF free atom preserves clip duration, but exercises >20 MiB.
    size=MAX_MEDIA_BYTES+1024*1024
    with path.open('ab') as f:
        f.write(struct.pack('>I4s',size,b'free'));f.truncate(path.stat().st_size+size-8)
    expected=hashlib.sha256(path.read_bytes()).hexdigest()
    store,uid,c=env;enter_reference(env)
    send(env,message('Сцена',attachments=[item('video')]))
    class ChunkStream(httpx.SyncByteStream):
        def __iter__(self):
            with path.open('rb') as f:
                while data:=f.read(64*1024):yield data
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(200,headers={'Content-Type':'video/mp4','Content-Length':str(path.stat().st_size)},stream=ChunkStream())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=[HOST],enabled=True,av_max_bytes=32*1024*1024)
        assert import_once(store,tr,enabled=True)=='done'
    with store.transaction() as s:
        row=s.scalar(select(MediaObject));assert row.size_bytes==path.stat().st_size and row.sha256==expected and row.duration_us==1000000
        assert hashlib.sha256(row.data).hexdigest()==expected
    assert calls==[HOST]


def test_streamed_digest_mismatch_rolls_back_private_media(tmp_path,env):
    from apix_max.media import StreamedOutput,MediaStore,MediaError
    store,uid,c=env
    path=tmp_path/'tampered';path.write_bytes(b'changed')
    with pytest.raises(MediaError):
        with store.transaction() as s:
            MediaStore(store).create_streamed_in(s,uid,'reference',StreamedOutput(path,'a.png','image/png',7,'0'*64,None))
    with store.transaction() as s:assert s.scalar(select(MediaObject)) is None

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_official_rotating_video_cdn_is_pinned_only_after_token_lookup(tmp_path,monkeypatch):
    import socket
    host='maxvd238.okcdn.ru';public='93.184.216.34';clip=tmp_path/'clip.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=360x640:r=10:d=4','-c:v','mpeg4','-y',str(clip)],check=True,timeout=10)
    data=clip.read_bytes();calls=[];dns=[]
    def resolve(name,port,**kwargs):
        dns.append((name,port));assert name==host and port==443
        return [(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(public,443))]
    monkeypatch.setattr(socket,'getaddrinfo',resolve)
    def handler(req):
        calls.append(req)
        if req.url.host=='platform-api2.max.ru':
            assert req.headers['Authorization']=='synthetic' and req.url.path=='/videos/video-token'
            return httpx.Response(200,json={'token':'video-token','width':360,'height':640,'duration':4000,
                'urls':{'mp4_720':'https://evil.invalid/not-reviewed','mp4_360':f'https://{host}/video.mp4?expires=123&sig=synthetic','hls':'https://evil.invalid/playlist'}})
        assert req.url.host==public and req.headers['Host']==host and req.extensions['sni_hostname']==host
        assert 'Authorization' not in req.headers and 'Cookie' not in req.headers
        assert req.url.path=='/video.mp4' and req.url.params['sig']=='synthetic'
        return httpx.Response(200,headers={'Content-Type':'video/mp4','Content-Length':str(len(data))},content=data)
    raw={'type':'video','payload':{'url':'https://maxvd639.okcdn.ru/untrusted-direct','token':'video-token'}}
    with httpx.Client(transport=httpx.MockTransport(handler),headers={'Authorization':'unrelated'},cookies={'secret':'bad'}) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru','maxvd238.okcdn.ru','maxvd639.okcdn.ru'],enabled=True)
        assert tr.fetch(attachment_source(raw)).data==data
    assert len(calls)==2 and dns==[(host,443)]


@pytest.mark.parametrize('bad_url',[
    'https://evil.invalid/video.mp4','http://maxvd238.okcdn.ru/video.mp4',
    'https://maxvd238.okcdn.ru.evil.invalid/video.mp4','https://maxvd238.okcdn.ru@evil.invalid/video.mp4',
    'https://maxvd238.okcdn.ru:443/video.mp4','https://maxvd238.okcdn.ru/video.mp4#frag',
    'https://maxvd238.okcdn.ru./video.mp4','https://maxvdx.okcdn.ru/video.mp4',
    'https://127.0.0.1/video.mp4','https://maxvd238.okcdn.ru\\evil.invalid/video.mp4',
])
def test_untrusted_video_metadata_host_never_downloaded(monkeypatch,bad_url):
    import socket
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:pytest.fail('Unreviewed metadata must not resolve DNS'))
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=='platform-api2.max.ru'
        return httpx.Response(200,json={'token':'video-token','urls':{'mp4_360':bad_url}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True)
        with pytest.raises(ValueError):tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}}))
    assert len(calls)==1


@pytest.mark.parametrize('addresses',[['127.0.0.1'],['93.184.216.34','10.0.0.1'],['169.254.169.254'],['::1']])
def test_official_video_cdn_refuses_nonpublic_dns(monkeypatch,addresses):
    import socket
    calls=[]
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET6 if ':' in ip else socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(ip,443)) for ip in addresses])
    def handler(req):
        calls.append(req)
        assert req.url.host=='platform-api2.max.ru'
        return httpx.Response(200,json={'token':'video-token','urls':{'mp4_360':'https://maxvd238.okcdn.ru/video.mp4'}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True)
        with pytest.raises(ValueError):tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}}))
    assert len(calls)==1


def test_dynamic_video_cdn_raw_url_without_token_and_wrong_token_never_download(monkeypatch):
    import socket
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:pytest.fail('Untrusted URL or mismatched token must not resolve'))
    calls=[]
    def handler(req):
        calls.append(req);assert req.url.host=='platform-api2.max.ru'
        return httpx.Response(200,json={'token':'wrong-token','urls':{'mp4_360':'https://maxvd238.okcdn.ru/video.mp4'}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru','maxvd238.okcdn.ru'],enabled=True)
        for kind in ('video','image','audio'):
            with pytest.raises(ValueError):tr.fetch(attachment_source({'type':kind,'payload':{'url':'https://maxvd238.okcdn.ru/direct'}}))
        assert not calls
        with pytest.raises(ValueError):tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}}))
        assert len(calls)==1


@pytest.mark.parametrize('status,length,content',[(302,'4',b'xxxx'),(200,'33554433',b'x'),(200,'100',b'xxxx'),(200,None,b'xxxx'),(200,'4',b'xxxx')])
def test_official_video_cdn_rejects_redirect_unbounded_truncated_or_nonvideo(monkeypatch,status,length,content):
    import socket
    public='93.184.216.34';calls=[]
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(public,443))])
    def handler(req):
        calls.append(req)
        if req.url.host=='platform-api2.max.ru':
            return httpx.Response(200,json={'token':'video-token','urls':{'mp4_360':'https://maxvd238.okcdn.ru/video.mp4'}})
        assert req.url.host==public and req.headers['Host']=='maxvd238.okcdn.ru'
        headers={'Content-Type':'video/mp4'}
        if length is not None:headers['Content-Length']=length
        if status==302:headers['Location']='https://evil.invalid/redirect'
        class Chunks(httpx.SyncByteStream):
            def __iter__(self):yield content
        return httpx.Response(status,headers=headers,stream=Chunks())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True,av_max_bytes=32*1024*1024)
        with pytest.raises(ValueError):tr.fetch(attachment_source({'type':'video','payload':{'token':'video-token'}}))
    assert len(calls)==2

@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='ffmpeg required')
def test_reviewed_direct_video_attachment_with_token_stays_original(tmp_path,monkeypatch):
    import socket
    clip=tmp_path/'original.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=64x64:r=10:d=1',
        '-c:v','mpeg4','-y',str(clip)],check=True,timeout=10)
    calls=[];data=clip.read_bytes()
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:pytest.fail('Existing exact host must use established direct path'))
    def handler(req):
        calls.append(req.url.path);assert req.url.host=='i.oneme.ru'
        assert 'Authorization' not in req.headers and 'Cookie' not in req.headers
        return httpx.Response(200,headers={'Content-Type':'video/mp4'},content=data)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        tr=MaxMediaTransport(client,'synthetic',download_hosts=['i.oneme.ru'],enabled=True)
        assert tr.fetch(attachment_source({'type':'video','payload':{'url':'https://i.oneme.ru/original.mp4','token':'video-token'}})).data==data
    assert calls==['/original.mp4']
