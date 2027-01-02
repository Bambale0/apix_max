"""Opt-in MAX attachment transport. No credentials sent to storage or redirects.
The operator must review exact download hosts; no implicit public URL trust.
"""
from datetime import datetime,timedelta,timezone
from contextlib import closing,contextmanager
from pathlib import PurePath,Path
import tempfile
import ipaddress
import os
import time
import json
import re
import socket
from urllib.parse import urlsplit
from uuid import uuid4
import httpx
from sqlalchemy import select,update,or_,and_
from .db import BotMediaImport,BotFlowState,User
from .media import MediaStore,Output,StreamedOutput,safe_filename,MAX_MEDIA_BYTES,native_av_reference_limit,spill_http_response
from .media_probe import duration_us,duration_us_path
from .neironych import image_type

MAX_ORIGIN='https://platform-api2.max.ru'
EXTENSIONS={'jpg':('image','image/jpeg'),'jpeg':('image','image/jpeg'),'png':('image','image/png'),'webp':('image','image/webp'),'gif':('image','image/gif'),'bmp':('image','image/bmp'),
 'mp4':('video','video/mp4'),'mov':('video','video/quicktime'),'webm':('video','video/webm'),
 'mp3':('audio','audio/mpeg'),'wav':('audio','audio/wav'),'m4a':('audio','audio/mp4'),'aac':('audio','audio/aac'),'ogg':('audio','audio/ogg'),'opus':('audio','audio/ogg'),'flac':('audio','audio/flac')}
MIME_EXT={mime:ext for ext,(_,mime) in EXTENSIONS.items()}
TOKEN=re.compile(r'[A-Za-z0-9_-]{1,512}')
# Observed only in authenticated MAX GET /videos/{token} MP4 metadata.
# Never add this rotating service to the direct attachment host allowlist.
MAX_VIDEO_CDN=re.compile(r'maxvd[0-9]{1,6}\.okcdn\.ru')
def attachment_source(raw,*,av_max_bytes=MAX_MEDIA_BYTES):
    if not isinstance(raw,dict) or not isinstance(raw.get('payload'),dict):raise ValueError('Недопустимое вложение')
    typ=raw.get('type');p=raw['payload'];name=p.get('filename')
    if typ=='file':
        if not isinstance(name,str):raise ValueError('У файла нет имени')
        name=safe_filename(name);ext=PurePath(name).suffix.lower().lstrip('.')
        if ext not in EXTENSIONS:raise ValueError('Тип файла пока недоступен')
        kind,mime=EXTENSIONS[ext]
        size=p.get('size')
        cap=native_av_reference_limit(av_max_bytes) if kind in ('audio','video') else MAX_MEDIA_BYTES
        if type(size) is not int or not 0<size<=cap:raise ValueError('Размер файла вне лимита '+str(cap//(1024*1024))+' МиБ')
    elif typ in ('image','video','audio'):kind=typ;mime=None;name=None
    else:raise ValueError('Тип вложения пока не поддерживается')
    url=p.get('url');token=p.get('token')
    if url is not None and (not isinstance(url,str) or not 1<=len(url)<=8192):raise ValueError('Некорректная ссылка MAX')
    if not url and not (kind=='video' and isinstance(token,str) and TOKEN.fullmatch(token)):raise ValueError('MAX не предоставил файл')
    return {'kind':kind,'url':url,'video_token':token if kind=='video' and isinstance(token,str) and TOKEN.fullmatch(token) else None,'filename':name,'mime':mime}

class MaxMediaTransport:
    def __init__(self,client:httpx.Client,token:str,*,download_hosts=(),enabled=False,av_max_bytes=MAX_MEDIA_BYTES):
        self.client=client;self._token=token;self.download_hosts=self._hosts(download_hosts);self.enabled=enabled
        self._direct_download_hosts=frozenset(h for h in self.download_hosts if not MAX_VIDEO_CDN.fullmatch(h))
        self.av_max_bytes=native_av_reference_limit(av_max_bytes)
        if enabled and (not token or '\r' in token or '\n' in token):raise ValueError('Separate MAX credential required')
    @staticmethod
    def _hosts(hosts):
        out=set()
        for host in hosts:
            if not isinstance(host,str) or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?',host) or '.' not in host or '..' in host:raise ValueError('Exact reviewed host required')
            try:ipaddress.ip_address(host)
            except ValueError:pass
            else:raise ValueError('IP literal not allowed')
            out.add(host)
        return frozenset(out)
    @staticmethod
    def _url(url,hosts):
        if not isinstance(url,str) or len(url)>8192 or any(ord(c)<33 or ord(c)>126 for c in url):raise ValueError('Invalid media URL')
        p=urlsplit(url)
        if p.scheme!='https' or p.hostname not in hosts or p.netloc!=p.hostname or p.fragment or p.username or p.password:raise ValueError('Unreviewed media host')
        return url
    def normalized_source(self,source):
        if not isinstance(source,dict):raise ValueError('Malformed media source')
        # A video with an unreviewed direct playback URL can be resolved
        # through the original attachment token instead. Never fetch the URL.
        if source.get('kind')=='video' and source.get('url') and isinstance(source.get('video_token'),str) and TOKEN.fullmatch(source['video_token']):
            try:self._url(source['url'],self._direct_download_hosts)
            except ValueError:return {**source,'url':None}
        return source

    def _video_variant_url(self,body,token):
        if not isinstance(body,dict) or body.get('token')!=token or not isinstance(body.get('urls'),dict):
            raise ValueError('Video not confirmed')
        # Choose the highest *reviewed* official MP4, never an HLS playlist.
        for key in ('mp4_1080','mp4_720','mp4_480','mp4_360','mp4_240','mp4_144'):
            value=body['urls'].get(key)
            if not isinstance(value,str) or not value or chr(92) in value:continue
            try:return self._url(value,self._direct_download_hosts),None
            except ValueError:pass
            try:
                host=urlsplit(value).hostname
                if host and MAX_VIDEO_CDN.fullmatch(host):
                    return self._url(value,{host}),host
            except ValueError:pass
        raise ValueError('Unreviewed media host')

    @staticmethod
    def _public_video_ip(host):
        # The hostname is already anchored to the observed MAX video CDN
        # service. All resolved A/AAAA endpoints must still be public unicast.
        try:
            rows=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
            ips=[]
            for row in rows:
                ip=ipaddress.ip_address(row[4][0])
                if isinstance(ip,ipaddress.IPv6Address) and ip.ipv4_mapped:ip=ip.ipv4_mapped
                if not ip.is_global or ip.is_private or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
                    raise ValueError('Unreviewed video CDN address')
                ips.append(ip)
            if not ips:raise ValueError('Unreviewed video CDN address')
            return str(next((ip for ip in ips if ip.version==4),ips[0]))
        except (OSError,ValueError,TypeError,IndexError) as exc:raise ValueError('Unreviewed video CDN address') from exc

    def _request_pinned_video(self,url,host):
        # Pin the TCP destination to a verified public address to prevent
        # a second DNS lookup/rebinding; the HTTPS identity remains the
        # official hostname (Host and TLS SNI). No MAX secret or cookie.
        if not MAX_VIDEO_CDN.fullmatch(host):raise ValueError('Unreviewed media host')
        self._url(url,{host})
        ip=self._public_video_ip(host)
        pinned=httpx.URL(url).copy_with(host=ip)
        request=httpx.Request('GET',pinned,headers={'Host':host,'Accept-Encoding':'identity','Accept':'*/*','Connection':'close'},
            extensions={'sni_hostname':host,'timeout':{'connect':5.,'read':20.,'write':20.,'pool':5.}})
        return self.client.send(request,stream=True,auth=None,follow_redirects=False)

    def _request(self,method,url,*,api=False,body=None,files=None):
        headers={'Accept-Encoding':'identity','Accept':'application/json' if api else '*/*'}
        if api:
            if not url.startswith(MAX_ORIGIN+'/'):raise ValueError('Wrong API origin')
            headers['Authorization']=self._token
        request=httpx.Request(method,url,headers=headers,json=body,files=files,extensions={'timeout':{'connect':5.,'read':20.,'write':20.,'pool':5.}})
        # Construct requests directly: do not inherit client auth, cookies, or default headers.
        return self.client.send(request,stream=True,auth=None,follow_redirects=False)
    @staticmethod
    def _read(response,bound):
        if response.status_code!=200 or response.headers.get('Content-Encoding','identity').lower()!='identity':raise ValueError('Media request not confirmed')
        length=response.headers.get('Content-Length')
        if length is not None and (not length.isdecimal() or not 0<int(length)<=bound):raise ValueError('Media size outside bound')
        data=bytearray();deadline=time.monotonic()+45
        for chunk in response.iter_bytes():
            if time.monotonic()>deadline:raise ValueError('Media request deadline exceeded')
            if len(data)+len(chunk)>bound:raise ValueError('Media size outside bound')
            data.extend(chunk)
        if not data or (length is not None and len(data)!=int(length)):raise ValueError('Incomplete media')
        return bytes(data)
    @contextmanager
    def fetch_streamed(self,source,*,strict_av=None):
        if not self.enabled or not self.download_hosts:raise ValueError('MAX media transport disabled')
        source=self.normalized_source(source)
        kind=source['kind'];url=source.get('url');fallback=False;pinned_host=None
        if not url and kind=='video':
            token=source.get('video_token')
            if not isinstance(token,str) or not TOKEN.fullmatch(token):raise ValueError('Invalid video token')
            with closing(self._request('GET',MAX_ORIGIN+'/videos/'+token,api=True)) as r:
                body=json.loads(self._read(r,512*1024))
            url,pinned_host=self._video_variant_url(body,token)
            fallback=True
        url=self._url(url,{pinned_host} if pinned_host else self._direct_download_hosts)
        bound=self.av_max_bytes if kind in ('audio','video') else MAX_MEDIA_BYTES
        with tempfile.TemporaryDirectory(prefix='apix-max-reference-') as name:
            path=Path(name)/'input'
            with closing(self._request_pinned_video(url,pinned_host) if pinned_host else self._request('GET',url)) as r:
                if pinned_host and r.headers.get('Content-Length') is None:raise ValueError('Incomplete video length')
                mime=r.headers.get('Content-Type','').split(';',1)[0].lower()
                size,digest=spill_http_response(r,path,bound)
            duration=None
            if kind=='image':
                with path.open('rb') as f:fmt=image_type(f.read(12))
                if not fmt or mime not in (fmt[0],'application/octet-stream'):raise ValueError('Image bytes not confirmed')
                mime=fmt[0]
            elif kind in ('video','audio'):
                if strict_av is not None:
                    declared=mime or "application/octet-stream"
                    info=strict_av(path,kind,declared)
                    mime=info.mime;duration=info.duration_ms*1000
                else:
                    if mime=='application/octet-stream':mime=source.get('mime') or ('video/mp4' if fallback else '')
                    duration=duration_us_path(path,kind)
                if not mime.startswith(kind+'/') or (mime not in MIME_EXT and not (strict_av and mime=='audio/webm')) or duration is None:raise ValueError('Media kind not confirmed')
                if fallback:
                    with path.open('rb') as f:header=f.read(12)
                    if mime!='video/mp4' or len(header)<12 or header[4:8]!=b'ftyp' or header[8:12]==b'qt  ':raise ValueError('MAX MP4 variant not confirmed')
            else:raise ValueError('Unknown media kind')
            if source.get('mime') and source['mime']!=mime:
                if strict_av is None:raise ValueError('Source file type mismatch')
                from .canonical_av_media_client import ALIASES
                if ALIASES.get(source['mime'],source['mime'])!=mime:raise ValueError('Source file type mismatch')
            filename=source.get('filename') or f'{kind}.{MIME_EXT.get(mime,"webm")}'
            yield StreamedOutput(path,filename,mime,size,digest,duration)

    def fetch(self,source):
        # Compatibility for the explicitly bounded non-SQLite path and tests.
        with self.fetch_streamed(source) as output:
            return Output(output.path.read_bytes(),output.filename,output.content_type)

def import_once(store,transport:MaxMediaTransport,*,enabled=False,now=None):
    if not enabled or not transport.enabled or not transport.download_hosts:return 'disabled'
    now=now or datetime.now(timezone.utc);lease=now-timedelta(seconds=90);expiry=now-timedelta(minutes=10)
    with store.transaction() as s:
        row=s.scalar(select(BotMediaImport).where(or_(BotMediaImport.status=='pending',and_(BotMediaImport.status=='fetching',BotMediaImport.claimed_at<=lease))).order_by(BotMediaImport.id).limit(1))
        if row is None:return 'idle'
        claimed_at=row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc)
        if row.attempts>=3 or claimed_at<expiry:
            row.status='failed';row.source={};return 'expired'
        claim=str(uuid4())
        selected=s.scalar(update(BotMediaImport).where(BotMediaImport.id==row.id,or_(BotMediaImport.status=='pending',and_(BotMediaImport.status=='fetching',BotMediaImport.claimed_at<=lease))).values(status='fetching',claim_token=claim,claimed_at=now,attempts=BotMediaImport.attempts+1).returning(BotMediaImport.id))
        if selected is None:return 'busy'
        rid,uid,did,source=row.id,row.user_id,row.draft_id,row.source
    from contextlib import ExitStack
    with ExitStack() as stack:
        streamed=store.engine.dialect.name=='sqlite'
        try:
            source=transport.normalized_source(source)
            if streamed:output=stack.enter_context(transport.fetch_streamed(source))
            else:
                if transport.av_max_bytes>MAX_MEDIA_BYTES:raise ValueError('Streaming storage required')
                output=transport.fetch(source)
        except (ValueError,httpx.HTTPError,OSError,TypeError,KeyError):output=None
        with store.transaction() as s:
            draft=s.scalar(select(BotFlowState).where(BotFlowState.user_id==uid).with_for_update())
            row=s.scalar(select(BotMediaImport).where(BotMediaImport.id==rid).with_for_update())
            if row is None or row.status!='fetching' or row.claim_token!=claim:return 'superseded'
            user=s.get(User,uid)
            if not draft or draft.data.get('draft_id')!=did or not user or user.is_blocked:
                row.status='cancelled';row.source={};return 'superseded'
            if output is None:row.status='failed';return 'failed'
            media=MediaStore(store,transport.av_max_bytes)
            obj=media.create_streamed_in(s,uid,'reference',output) if streamed else media.create_in(s,uid,'reference',output)
            if obj.kind!=row.kind:raise ValueError('Verified kind changed')
            row.media_id=obj.id;row.source={'variant':'max_mp4'} if source.get('kind')=='video' and not source.get('url') else {};row.status='done';return 'done'


def main():
    if os.environ.get('MAX_ENABLE_MEDIA_IMPORTS')!='1':
        print('MAX media importing disabled');return
    from .app import Settings
    from .db import Store
    hosts=tuple(h.strip() for h in os.environ.get('MAX_MEDIA_DOWNLOAD_HOSTS','').split(',') if h.strip())
    if not hosts:raise ValueError('Explicit reviewed MAX download hosts required')
    settings=Settings.from_env()
    store=Store(settings.database_url)
    with httpx.Client(timeout=httpx.Timeout(20,connect=5),trust_env=False,follow_redirects=False) as client:
        print(import_once(store,MaxMediaTransport(client,settings.bot_token,download_hosts=hosts,enabled=True),enabled=True))

if __name__=='__main__':main()
