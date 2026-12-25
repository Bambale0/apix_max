"""Provider media tickets and byte-preserving PUT, with no credential to storage."""
from datetime import datetime,timezone,timedelta
from ipaddress import ip_address
from urllib.parse import urlsplit
import httpx

class UploadTicketError(ValueError):pass

def secure_storage_url(url,allowed_hosts):
    if not isinstance(url,str) or len(url)>8192 or any(ord(c)<33 for c in url) or '\\' in url:raise UploadTicketError('Invalid storage URL')
    try:
        parts=urlsplit(url)
        host=parts.hostname
        if parts.scheme!='https' or not host or parts.username or parts.password or parts.fragment or parts.port not in (None,443) or host not in allowed_hosts:
            raise UploadTicketError('Storage endpoint not approved')
        try:ip_address(host)
        except ValueError:pass
        else:raise UploadTicketError('IP literal not allowed')
    except ValueError as exc:raise UploadTicketError('Storage endpoint not approved') from exc
    if '.' not in host or host.endswith(('.local','.internal','.localhost')):raise UploadTicketError('Invalid storage host')
    return url

def expires(value,now):
    try:
        moment=datetime.fromisoformat(value.replace('Z','+00:00'))
        if moment.tzinfo is None or moment<=now+timedelta(seconds=5):raise ValueError()
        return moment
    except (ValueError,TypeError,AttributeError):raise UploadTicketError('Upload ticket expired') from None

class UploadTicketTransport:
    def __init__(self,client:httpx.Client,allowed_hosts):
        self.client=client
        self.allowed_hosts=frozenset(allowed_hosts)
        if not self.allowed_hosts:raise UploadTicketError('Explicit storage hostname allowlist required')

    def upload(self,ticket,*,data:bytes,content_type:str,now=None):
        now=now or datetime.now(timezone.utc)
        try:
            upload=secure_storage_url(ticket.get('upload_url'),self.allowed_hosts)
            media=secure_storage_url(ticket.get('media_url'),self.allowed_hosts)
            expires(ticket.get('upload_expires_at'),now)
            expires(ticket.get('expires_at'),now)
        except AttributeError:raise UploadTicketError('Malformed ticket') from None
        # Construct raw Request: no client Authorization, cookies, or default
        # headers are merged. Explicitly suppress client auth and redirects.
        request=httpx.Request('PUT',upload,headers={'Content-Type':content_type,'Content-Length':str(len(data))},content=data,extensions={'timeout':{'connect':5.0,'read':30.0,'write':30.0,'pool':5.0}})
        try:
            response=self.client.send(request,stream=True,auth=None,follow_redirects=False)
            try:
                if not 200<=response.status_code<300:raise UploadTicketError('Storage did not confirm upload')
            finally:response.close()
        except httpx.HTTPError:raise UploadTicketError('Storage upload unconfirmed') from None
        return media
