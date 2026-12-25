"""Lava.TOP dynamic ONE_TIME invoice transport. Disabled by default."""
from datetime import timedelta
from decimal import Decimal
import json
from urllib.parse import urlsplit
import httpx
from .payments import exact_amount, receipt_identity, uuid_string, utc, now

BASE="https://gate.lava.top"


class LavaAdapter:
    def __init__(self,client,*,api_key,merchant_ref,checkout_hosts=(),enabled=False):
        self.client=client
        self.api_key=api_key
        self.merchant_ref=merchant_ref
        self.hosts=frozenset(checkout_hosts)
        self.enabled=bool(enabled and api_key and merchant_ref and self.hosts)

    def _request(self,method,path,expected,*,content=None,params=None):
        if not self.enabled:return None
        try:
            with self.client.stream(method,BASE+path,headers={"X-Api-Key":self.api_key,"Content-Type":"application/json","Accept":"application/json"},
                content=content,params=params,follow_redirects=False,timeout=httpx.Timeout(10,connect=3)) as response:
                if response.status_code!=expected:return None
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>1024*1024:return None
            value=json.loads(raw,parse_float=Decimal)
            return value if isinstance(value,dict) else None
        except (httpx.HTTPError,ValueError,TypeError):
            return None

    def _checkout(self,value):
        if not isinstance(value,str) or len(value)>2048 or any(ord(c)<33 for c in value) or "\\" in value:return None
        try:
            url=urlsplit(value)
            if url.scheme=="https" and url.hostname in self.hosts and url.netloc==url.hostname and url.path and not url.fragment:
                return value
        except ValueError:pass
        return None

    def create(self,row):
        if not self.enabled or row.merchant_ref!=self.merchant_ref:return None,None
        body={"email":row.email,"offerId":row.offer_id,"currency":"RUB","periodicity":"ONE_TIME","buyerLanguage":"RU",
            "clientUtm":{"utm_source":"apix_max","utm_campaign":row.plan_key,"utm_content":row.id}}
        # Render the exact amount as a JSON number from integer kopecks.
        content=(json.dumps(body,ensure_ascii=False)[:-1]+',"amount":'+f"{row.price_rub_minor//100}.{row.price_rub_minor%100:02d}"+'}').encode()
        response=self._request("POST","/api/v3/invoice",201,content=content)
        if not response:return None,None
        external_id=uuid_string(response.get("id"))
        total=response.get("amountTotal")
        # A create response is never proof of payment. Don't open mismatched checkout.
        safe_total=isinstance(total,dict) and exact_amount(row,{"receipt":total})
        url=self._checkout(response.get("paymentUrl")) if external_id and safe_total and response.get("status") in ("new","in-progress") else None
        return external_id,url

    def read(self,external_id):
        if not uuid_string(external_id):return None
        return self._request("GET","/api/v2/invoices/"+external_id,200)

    def recover(self,row):
        if not self.enabled or row.merchant_ref!=self.merchant_ref or not row.email:return None
        # Narrow, bounded search only for the original buyer and order. No repeat POST.
        start=utc(row.created_at)-timedelta(minutes=2)
        end=min(now()+timedelta(minutes=1),utc(row.created_at)+timedelta(hours=24))
        response=self._request("GET","/api/v2/invoices",200,params=[("beginDate",start.isoformat()),("endDate",end.isoformat()),
            ("buyerEmail",row.email),("currencies","RUB"),("invoiceTypes","INVOICE"),
            *[("invoiceStatuses",status) for status in ("NEW","IN_PROGRESS","COMPLETED","FAILED")],("page","1"),("size","50")])
        if not response:return None
        items=response.get("items");total=response.get("total")
        if not isinstance(items,list) or type(total) is not int or total!=len(items) or total>50:return None
        matches=[item for item in items if isinstance(item,dict) and uuid_string(item.get("id")) and receipt_identity(row,item,item["id"])]
        if len(matches)!=1:return None
        candidate=matches[0]
        if not exact_amount(row,candidate) and not (candidate.get("status")=="FAILED" and candidate.get("receipt") is None):return None
        return candidate
