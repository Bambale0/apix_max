"""Signed canonical checkout pilot. No direct bank API or local credit."""
import json
import re
import time
from decimal import Decimal
import httpx
from .canonical_client import CanonicalClient,CanonicalError,MAX_RESPONSE
from .canonical_pilot_client import valid_uuid
from .payment_runtime import reviewed_host,checkout_url

PLAN=re.compile(r"[A-Za-z0-9_-]{1,64}")
REQUEST=re.compile(r"[A-Za-z0-9_-]{16,128}")
TOKEN=re.compile(r"[A-Za-z0-9_-]{1,950}\.[a-f0-9]{64}")
CREDITS=re.compile(r"(?:0|[1-9][0-9]{0,20})(?:\.[0-9]{1,6})?")
STATES={"pending","creating","unknown","awaiting","paid","refunded","failed","review"}
class CheckoutError(CanonicalError):
    def __init__(self,status=503,code="unavailable"):
        super().__init__(status);self.code=code
        self.definite=status==422 and code=="invalid_body"

def email_address(value):
    if (not isinstance(value,str) or len(value)>64 or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+",value)
        or ".." in value or value.split("@")[0].startswith(".") or value.split("@")[0].endswith(".")
        or any(part.startswith("-") or part.endswith("-") for part in value.split("@")[1].split("."))):raise CheckoutError(422,"invalid_email")
    return value

def plan_key(value):
    if not isinstance(value,str) or not PLAN.fullmatch(value):raise CheckoutError(422,"invalid_body")
    return value

def token_value(value):
    if not isinstance(value,str) or len(value)>1024 or not TOKEN.fullmatch(value):raise CheckoutError()
    return value

def amounts(v):
    price=v.get("price_rub_minor");credits=v.get("credits")
    if type(price) is not int or not 1<=price<=10**12 or not isinstance(credits,str) or not CREDITS.fullmatch(credits) or Decimal(credits)<=0:raise CheckoutError()
    return price,credits

class CanonicalPaymentClient(CanonicalClient):
    def __init__(self,config,client=None,*,checkout_hosts):
        super().__init__(config,client)
        self.checkout_hosts=frozenset(checkout_hosts)
        if not self.checkout_hosts or not all(reviewed_host(h) for h in self.checkout_hosts):raise ValueError("Reviewed checkout origins required")
    def _payment_call(self,actor,method,target,data=None):
        body=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode() if method=="POST" else b""
        headers=self._headers(actor,method,target,body)
        try:
            with self.client.stream(method,self.config.origin+target,headers=headers,content=body,follow_redirects=False) as response:
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>MAX_RESPONSE:raise CheckoutError()
                status=response.status_code
            v=json.loads(raw)
            if not isinstance(v,dict):raise CheckoutError()
            if status not in (200,201,202):
                detail=v.get("detail")
                code=detail.get("code") if isinstance(detail,dict) and set(detail)=={"code"} else None
                if status in (401,403,404,409,422,429) and isinstance(code,str) and re.fullmatch(r"[a-z0-9_]{1,64}",code):raise CheckoutError(status,code)
                raise CheckoutError()
            return v
        except (httpx.HTTPError,ValueError,TypeError):raise CheckoutError() from None
    def plans(self,actor):
        v=self._payment_call(actor,"GET","/internal/v1/payments/plans")
        items=v.get("items")
        if not isinstance(items,list) or len(items)>100:raise CheckoutError()
        result=[];seen=set()
        for row in items:
            if not isinstance(row,dict) or not isinstance(row.get("label"),str) or not 1<=len(row["label"])<=128:raise CheckoutError()
            key=plan_key(row.get("plan_key"));price,credits=amounts(row)
            if key in seen:raise CheckoutError()
            seen.add(key);result.append({"plan_key":key,"label":row["label"],"price_rub_minor":price,"credits":credits})
        return result
    def quote(self,actor,key):
        key=plan_key(key);v=self._payment_call(actor,"POST","/internal/v1/payments/quote",{"plan_key":key})
        price,credits=amounts(v);expiry=v.get("expires_at_unix")
        if v.get("plan_key")!=key or type(expiry) is not int or not int(time.time())<expiry<=int(time.time())+600 or v.get("receipt_email_required") is not True:raise CheckoutError()
        return {"quote_token":token_value(v.get("quote_token")),"plan_key":key,"price_rub_minor":price,"credits":credits,"expires_at_unix":expiry}
    def _invoice(self,v):
        if "checkout_url" not in v:raise CheckoutError()
        price,credits=amounts(v);state=v.get("state");refunded=v.get("refunded_rub_minor");url=v.get("checkout_url")
        if not valid_uuid(v.get("invoice_id")) or state not in STATES or type(refunded) is not int or not 0<=refunded<=price:raise CheckoutError()
        verified=checkout_url(url,self.checkout_hosts) if url is not None else None
        if url is not None and (state!="awaiting" or not verified):raise CheckoutError()
        return {"invoice_id":v["invoice_id"],"state":state,"plan_key":plan_key(v.get("plan_key")),"price_rub_minor":price,"credits":credits,
            "refunded_rub_minor":refunded,"checkout_url":verified}
    def admit(self,actor,quote_token,request_key,email):
        if not isinstance(request_key,str) or not REQUEST.fullmatch(request_key):raise CheckoutError(422,"invalid_body")
        return self._invoice(self._payment_call(actor,"POST","/internal/v1/payments/admit",{"quote_token":token_value(quote_token),"request_key":request_key,"receipt_email":email_address(email)}))
    def status(self,actor,*,invoice_id=None,request_key=None):
        if invoice_id is not None and valid_uuid(invoice_id):path=invoice_id
        elif invoice_id is None and isinstance(request_key,str) and REQUEST.fullmatch(request_key):path="by-request/"+request_key
        else:raise CheckoutError(404,"not_found")
        result=self._invoice(self._payment_call(actor,"GET","/internal/v1/payments/"+path))
        if invoice_id is not None and result["invoice_id"]!=invoice_id:raise CheckoutError()
        return result
