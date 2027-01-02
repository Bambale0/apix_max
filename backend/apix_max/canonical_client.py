"""Canonical APIX transport; never forwards platform credentials."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import tempfile
from datetime import datetime
from dataclasses import dataclass,field
from urllib.parse import urlsplit, urlencode
import httpx

UUID=re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
ID=re.compile(r"[A-Za-z0-9_-]{1,128}")
DECIMAL=re.compile(r"-?(?:0|[1-9][0-9]{0,20})(?:\.[0-9]{1,12})?")
STATES={"pending_tg","pending_max","linked","expired","cancelled"}
MAX_RESPONSE=2*1024*1024
PUBLIC_VIDEO_CAP=100*1024*1024
class CanonicalError(RuntimeError):
    def __init__(self,status=503):self.status=status;super().__init__("Общий сервис временно недоступен.")

def enabled(env=os.environ):return env.get("APIX_MAX_CANONICAL_READ_ENABLED")=="1"

def signature(key,method,target,key_id,actor,stamp,nonce,body):
    if (method not in ("GET","POST","PUT") or not target.startswith("/internal/v1/") or
        not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",key_id) or type(actor) is not int or not 1<=actor<2**63 or
        type(stamp) is not int or stamp<1 or not re.fullmatch(r"[a-f0-9]{32}",nonce) or
        any(x in target for x in ("\r","\n","#"))):raise ValueError("Invalid signing input")
    raw="\n".join(("apix-internal-v1",method,target,key_id,str(actor),str(stamp),nonce,hashlib.sha256(body).hexdigest())).encode("utf-8")
    return hmac.new(key,raw,hashlib.sha256).hexdigest()

@dataclass(frozen=True)
class Config:
    origin:str
    key_id:str
    secret:bytes=field(repr=False)
    @classmethod
    def from_env(cls,env):
        origin=env.get("APIX_MAX_CANONICAL_ORIGIN","").rstrip("/")
        key_id=env.get("APIX_MAX_CANONICAL_KEY_ID","")
        secret=env.get("APIX_MAX_CANONICAL_SECRET","").encode()
        return cls(origin,key_id,secret)
    def __post_init__(self):
        try:u=urlsplit(self.origin)
        except ValueError:raise ValueError("Invalid canonical configuration") from None
        if (u.scheme!="https" or not u.hostname or u.netloc!=u.hostname or u.path or u.query or u.fragment or
            not re.fullmatch(r"[a-z0-9.-]+",u.hostname) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",self.key_id) or
            len(self.secret)<32 or any(x in self.secret for x in (b"\r",b"\n"))):
            raise ValueError("Invalid canonical configuration")

class CanonicalClient:
    def __init__(self,config,client=None):
        self.config=config
        self.client=client or httpx.Client(timeout=httpx.Timeout(8,connect=3),follow_redirects=False,trust_env=False)
    def close(self):self.client.close()
    def _headers(self,actor,method,target,body):
        stamp=int(time.time());nonce=secrets.token_hex(16)
        headers={"X-APIX-Key-Id":self.config.key_id,"X-APIX-Actor":str(actor),"X-APIX-Timestamp":str(stamp),"X-APIX-Nonce":nonce,
                 "X-APIX-Signature":signature(self.config.secret,method,target,self.config.key_id,actor,stamp,nonce,body),"Accept":"application/json"}
        if method in ("POST","PUT"):headers["Content-Type"]="application/json"
        return headers
    def _call(self,actor,method,path,query=None,*,payload=None):
        target="/internal/v1"+path
        if query:target+="?"+urlencode(query)
        body=json.dumps(payload if payload is not None else {},separators=(",",":"),ensure_ascii=False).encode("utf-8") if method in ("POST","PUT") else b""
        headers=self._headers(actor,method,target,body)
        try:
            with self.client.stream(method,self.config.origin+target,headers=headers,content=body,follow_redirects=False) as response:
                if response.status_code not in (200,201):
                    raise CanonicalError(response.status_code if response.status_code in (403,404,409,413,422,429) else 503)
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>MAX_RESPONSE:raise CanonicalError()
            value=json.loads(raw)
            if not isinstance(value,dict):raise CanonicalError()
            return value
        except (httpx.HTTPError,ValueError,TypeError):raise CanonicalError() from None
    def me(self,actor):
        v=self._call(actor,"GET","/me")
        if v.get("linked") is False:return {"linked":False}
        if (v.get("linked") is not True or not isinstance(v.get("account_id"),str) or not UUID.fullmatch(v["account_id"]) or
            any(not isinstance(v.get(k),str) or not DECIMAL.fullmatch(v[k]) for k in ("credits","referral_balance_rub"))):raise CanonicalError()
        return {k:v[k] for k in ("linked","account_id","credits","referral_balance_rub")}
    def link(self,actor,action="create",ident=None):
        if action=="create":v=self._call(actor,"POST","/links/challenges")
        else:
            if not isinstance(ident,str) or not UUID.fullmatch(ident) or action not in ("status","confirm","cancel"):raise CanonicalError(404)
            v=self._call(actor,"GET" if action=="status" else "POST","/links/challenges/"+ident+("" if action=="status" else "/"+action))
        if (not isinstance(v.get("challenge_id"),str) or not UUID.fullmatch(v["challenge_id"]) or (ident and v["challenge_id"]!=ident)
            or v.get("state") not in STATES or not isinstance(v.get("expires_at"),str) or len(v["expires_at"])>80):raise CanonicalError()
        try:
            if datetime.fromisoformat(v["expires_at"].replace("Z","+00:00")).tzinfo is None:raise ValueError()
        except ValueError:raise CanonicalError() from None
        result={k:v[k] for k in ("challenge_id","state","expires_at")}
        if action=="create" and v.get("code") is not None:
            code=v["code"]
            if not isinstance(code,str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}",code) or v["state"]!="pending_tg":raise CanonicalError()
            result["code"]=code
        return result
    def account_mode(self,actor):
        v=self._call(actor,"GET","/accounts/registration/account")
        if set(v)!={"mode","payment_eligible"} or v["mode"] not in ("none","telegram_linked","max_only") or v["payment_eligible"] is not (v["mode"]=="telegram_linked"):
            raise CanonicalError()
        return v
    def registration(self,actor,action="create",ident=None):
        path="/accounts/registration/challenges"
        if action=="create" and ident is None:v=self._call(actor,"POST",path)
        else:
            if not isinstance(ident,str) or not UUID.fullmatch(ident) or action not in ("status","confirm","cancel"):raise CanonicalError(404)
            v=self._call(actor,"GET" if action=="status" else "POST",path+"/"+ident+("" if action=="status" else "/"+action),payload={"confirm":True} if action=="confirm" else None)
        if (not isinstance(v.get("challenge_id"),str) or not UUID.fullmatch(v["challenge_id"]) or (ident and v["challenge_id"]!=ident)
            or v.get("state") not in ("pending","confirmed","expired","cancelled") or not isinstance(v.get("expires_at"),str) or len(v["expires_at"])>80):raise CanonicalError()
        expected={"challenge_id","state","expires_at"}
        if v["state"]=="confirmed":
            expected.add("account_id")
            if not isinstance(v.get("account_id"),str) or not UUID.fullmatch(v["account_id"]):raise CanonicalError()
        if set(v)!=expected:raise CanonicalError()
        try:
            if datetime.fromisoformat(v["expires_at"].replace("Z","+00:00")).tzinfo is None:raise ValueError()
        except ValueError:raise CanonicalError() from None
        return v
    def media_url(self,v,private=False,trend=False):
        if not isinstance(v,str) or len(v)>2048 or any(ord(x)<33 for x in v) or "\\" in v:raise CanonicalError()
        if v.startswith("/") and not v.startswith("//"):v=self.config.origin+v
        try:u=urlsplit(v)
        except ValueError:raise CanonicalError() from None
        namespace="works" if private else "feed"
        pattern=r"/internal/v1/trends/[1-9][0-9]{0,18}/preview" if trend else r"/internal/v1/"+namespace+r"/[1-9][0-9]{0,18}/media/[0-5]"
        if private and trend or u.scheme+"://"+u.netloc!=self.config.origin or u.fragment or u.query or not re.fullmatch(pattern,u.path):raise CanonicalError()
        return v
    def media_handle(self,actor,url,kind,private=False,trend=False):
        raw=json.dumps([self.media_url(url,private,trend),kind,int(time.time())+600],separators=(",",":")).encode()
        encoded=base64.urlsafe_b64encode(raw).decode().rstrip("=")
        scope=b"apix-max-trend-media-v1" if trend else b"apix-max-private-media-v1" if private else b"apix-max-public-media-v1"
        mac=hmac.new(self.config.secret,scope+b"\x00"+str(actor).encode()+b"\x00"+raw,hashlib.sha256).hexdigest()
        return encoded+"."+mac
    def _decode_media_handle(self,actor,handle,private=False,trend=False):
        try:
            if len(handle)>4096:raise ValueError()
            encoded,supplied=handle.split(".",1)
            raw=base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4))
            scope=b"apix-max-trend-media-v1" if trend else b"apix-max-private-media-v1" if private else b"apix-max-public-media-v1"
            mac=hmac.new(self.config.secret,scope+b"\x00"+str(actor).encode()+b"\x00"+raw,hashlib.sha256).hexdigest()
            if not hmac.compare_digest(mac,supplied):raise ValueError()
            url,kind,expiry=json.loads(raw)
            if type(expiry) is not int or expiry<int(time.time()) or kind not in ("image","video"):raise ValueError()
            url=self.media_url(url,private,trend)
        except (ValueError,TypeError,UnicodeError):raise CanonicalError(404) from None
        return url,kind
    def public_feed_slot(self,actor,card_id,handle,kind):
        url,actual=self._decode_media_handle(actor,handle)
        match=re.fullmatch(r"/internal/v1/feed/([1-9][0-9]{0,18})/media/([0-5])",urlsplit(url).path)
        if not match or match[1]!=card_id or actual!=kind:raise CanonicalError(404)
        return int(match[2])
    def public_feed_handle(self,actor,card_id,slot,kind):
        if (not isinstance(card_id,str) or not re.fullmatch(r"[1-9][0-9]{0,18}",card_id) or
            type(slot) is not int or not 0<=slot<=5 or kind not in ("image","video")):
            raise CanonicalError(404)
        return self.media_handle(actor,f"/internal/v1/feed/{card_id}/media/{slot}",kind)
    def public_feed_available(self,actor,card_id,slot,kind):
        """Check exact publication at send-time without downloading it again."""
        handle=self.public_feed_handle(actor,card_id,slot,kind)
        url,_=self._decode_media_handle(actor,handle)
        headers=self._headers(actor,"GET",urlsplit(url).path,b"")
        headers["Accept"]="image/*" if kind=="image" else "video/*"
        headers["Range"]="bytes=0-0"
        try:
            with self.client.stream("GET",url,follow_redirects=False,headers=headers) as response:
                return (response.status_code in (200,206) and response.headers.get("Content-Type","").lower().startswith(kind+"/")
                        and (response.status_code==200 or re.fullmatch(r"bytes 0-0/[1-9][0-9]*",response.headers.get("Content-Range","")) is not None))
        except (httpx.HTTPError,ValueError,TypeError):
            return False
    def media(self,actor,handle,private=False,trend=False):
        url,kind=self._decode_media_handle(actor,handle,private,trend)
        # Revalidate live publication on every access using signed central
        # media endpoint. Neither redirects nor alternate paths are permitted.
        cap=20*1024*1024 if kind=="image" else PUBLIC_VIDEO_CAP
        file=tempfile.TemporaryFile()
        try:
            headers=self._headers(actor,"GET",urlsplit(url).path,b"")
            headers["Accept"]="image/*" if kind=="image" else "video/*"
            with self.client.stream("GET",url,follow_redirects=False,headers=headers) as response:
                if response.status_code!=200:raise CanonicalError(response.status_code if response.status_code in (403,404,429) else 503)
                mime=response.headers.get("Content-Type","").split(";",1)[0].lower()
                allowed=("image/jpeg","image/jpg","image/png","image/webp","image/gif","image/bmp") if kind=="image" else ("video/mp4","video/webm","video/quicktime","video/mov")
                if mime not in allowed:raise CanonicalError()
                size=response.headers.get("Content-Length")
                if size is not None and (not size.isdecimal() or int(size)>cap):raise CanonicalError(413)
                total=0
                for part in response.iter_bytes():
                    total+=len(part)
                    if total>cap:raise CanonicalError(413)
                    file.write(part)
                if not total:raise CanonicalError()
            file.seek(0)
            return file,mime,total
        except CanonicalError:
            file.close();raise
        except (httpx.HTTPError,ValueError,TypeError,OSError):
            file.close();raise CanonicalError() from None
    def feed(self,actor,limit=20,cursor=None):
        if type(limit) is not int or not 1<=limit<=50 or cursor is not None and (not isinstance(cursor,str) or len(cursor)>2048 or not re.fullmatch(r"[A-Za-z0-9_.=-]+",cursor)):raise CanonicalError(400)
        query=[("limit",str(limit))]
        if cursor:query.append(("cursor",cursor))
        v=self._call(actor,"GET","/feed",query)
        rows=v.get("items");next_cursor=v.get("next_cursor")
        if not isinstance(rows,list) or len(rows)>limit or next_cursor is not None and (not isinstance(next_cursor,str) or not re.fullmatch(r"[A-Za-z0-9_.=-]{1,2048}",next_cursor)):raise CanonicalError()
        items=[]
        for row in rows:
            if (not isinstance(row,dict) or not isinstance(row.get("id"),str) or not re.fullmatch(r"[1-9][0-9]{0,18}",row["id"]) or int(row["id"])>=2**63 or row.get("kind") not in ("image","video")
                or not isinstance(row.get("model"),str) or not 1<=len(row["model"])<=128 or not isinstance(row.get("created_at"),str) or len(row["created_at"])>80
                or row.get("can_repeat") is not False or any(type(row.get(k)) is not int or not 0<=row[k]<2**63 for k in ("likes","shares","repeat_count"))):raise CanonicalError()
            media=row.get("media")
            if not isinstance(media,list) or not 1<=len(media)<=6:raise CanonicalError()
            files=[];seen=set()
            for item in media:
                if not isinstance(item,dict) or item.get("type") not in ("image","video"):raise CanonicalError()
                url=self.media_url(item.get("url"));path=urlsplit(url).path
                if not path.startswith("/internal/v1/feed/"+row["id"]+"/media/") or path in seen:raise CanonicalError()
                seen.add(path)
                files.append({"handle":self.media_handle(actor,url,item["type"]),"type":item["type"]})
            items.append({**{k:row[k] for k in ("id","kind","model","created_at","likes","shares","repeat_count","can_repeat")},"media":files})
        return {"items":items,"next_cursor":next_cursor}
