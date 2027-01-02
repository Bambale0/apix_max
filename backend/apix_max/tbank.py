"""T-Bank signed one-stage checkout. Read-only CheckOrder/GetState reconciliation."""
import hashlib
import json
import logging
from datetime import datetime,timedelta,timezone
import httpx
from urllib.parse import urlsplit
from .payment_runtime import checkout_url,TBANK_CHECKOUT_HOSTS
from .tbank_contract import context_valid,terminal_hash,payment_id,order_id,identity,amount_matches,OrderNotFound,redirect_deadline,InitDeadlineExpired

BASE="https://securepay.tinkoff.ru"
LOG=logging.getLogger(__name__)


def make_token(payload,password):
    fields={key:("true" if value else "false") if type(value) is bool else str(value)
        for key,value in payload.items() if key!="Token" and type(value) in (str,int,bool)}
    fields["Password"]=password
    return hashlib.sha256("".join(fields[key] for key in sorted(fields)).encode("utf-8")).hexdigest()


class TbankAdapter:
    provider="tbank"
    def __init__(self,client,*,terminal_key,password,merchant_ref,context,checkout_hosts=(),enabled=False,bearer=None,notification_url=None):
        self.client=client;self.terminal_key=terminal_key;self.password=password;self.merchant_ref=merchant_ref
        self.hosts=frozenset(checkout_hosts);self.context=context;self.bearer=bearer
        self.notification_url=checkout_url(notification_url) if notification_url else None
        if self.notification_url and (urlsplit(self.notification_url).path!="/api/v1/max-payments/tbank/events" or urlsplit(self.notification_url).query):
            self.notification_url=None
        self.enabled=bool(enabled and password and merchant_ref and self.hosts and context_valid(context)
            and terminal_hash(terminal_key)==context["terminal_hash"] and (not notification_url or self.notification_url))

    def _request(self,path,body):
        if not self.enabled:return None
        payload={"TerminalKey":self.terminal_key,**body}
        payload["Token"]=make_token(payload,self.password)
        headers={"Accept":"application/json","Content-Type":"application/json"}
        if self.bearer:headers["Authorization"]="Bearer "+self.bearer
        try:
            with self.client.stream("POST",BASE+path,json=payload,headers=headers,follow_redirects=False,timeout=httpx.Timeout(10,connect=3)) as response:
                if response.status_code!=200:return None
                raw=bytearray()
                for part in response.iter_bytes():
                    raw.extend(part)
                    if len(raw)>1024*1024:return None
            value=json.loads(raw)
            return value if isinstance(value,dict) else None
        except (httpx.HTTPError,ValueError,TypeError):return None

    def _route(self,row):
        return self.enabled and row.merchant_ref==self.merchant_ref and context_valid(row.provider_context) and row.provider_context["terminal_hash"]==self.context["terminal_hash"]

    def create(self,row):
        if not self._route(row) or not row.email or len(row.email)>64:return None,None
        deadline=redirect_deadline(row.expires_at)
        if deadline<datetime.now(timezone.utc)+timedelta(minutes=1):raise InitDeadlineExpired()
        context=row.provider_context
        item={"Name":row.product_name,"Price":row.price_rub_minor,"Quantity":1,"Amount":row.price_rub_minor,
            "Tax":context["tax"],"PaymentMethod":context["payment_method"],"PaymentObject":context["payment_object"]}
        body={"Amount":row.price_rub_minor,"OrderId":order_id(row),"PayType":"O","Language":"ru",
            "Description":row.product_name,"RedirectDueDate":deadline.isoformat(timespec="seconds"),"Receipt":{"Email":row.email,
            "Taxation":context["taxation"],"Items":[item],"Payments":{"Electronic":row.price_rub_minor}}}
        if self.notification_url:body["NotificationURL"]=self.notification_url
        result=self._request("/v2/Init",body)
        if not result:return None,None
        external=payment_id(result.get("PaymentId"))
        if not external or not identity(row,result,external) or not amount_matches(row,result):return None,None
        raw_checkout=result.get("PaymentURL")
        link=checkout_url(raw_checkout,self.hosts) if result.get("Status")=="NEW" else None
        if not link:
            # Only a bank hostname (no path/query/credentials) or a short hash
            # of an unrelated origin. Never emit response bodies or payment IDs.
            valid_url=checkout_url(raw_checkout)
            reason=("status_not_new" if result.get("Status")!="NEW" else
                "missing" if not raw_checkout else
                "host_not_allowlisted" if valid_url else "invalid_url")
            hostname=urlsplit(valid_url).hostname if valid_url else None
            if hostname and not (hostname in TBANK_CHECKOUT_HOSTS or hostname.endswith((".tbank.ru",".tinkoff.ru"))):
                hostname="unreviewed-"+hashlib.sha256(hostname.encode()).hexdigest()[:12]
            LOG.warning("MAX acquiring Init accepted without checkout: %s checkout_host=%s",reason,hostname or "none")
        # A known bank form URL may be retained as a *private candidate* if
        # this merchant's explicit runtime subset excludes it. The service
        # publishes only an allowlisted, exact-state verified checkout.
        candidate=checkout_url(raw_checkout,TBANK_CHECKOUT_HOSTS) if result.get("Status")=="NEW" else None
        return external,link or candidate

    def read(self,external_id):
        if not payment_id(external_id):return None
        return self._request("/v2/GetState",{"PaymentId":external_id})

    def recover(self,row):
        if not self._route(row):return None
        result=self._request("/v2/CheckOrder",{"OrderId":order_id(row)})
        # Published code 335 is order-not-found for the exact terminal. Do
        # not treat generic failures, an unmatched message or a payment
        # identity/checkout hint as authoritative absence.
        if (result and result.get("Success") is False and str(result.get("ErrorCode"))=="335"
                and result.get("Message")==f"OrderId {order_id(row)} не найден для TerminalKey {self.terminal_key}"
                and result.get("TerminalKey",self.terminal_key)==self.terminal_key
                and result.get("OrderId",order_id(row))==order_id(row)
                and result.get("Payments") in (None,[]) and result.get("PaymentId") is None
                and result.get("PaymentURL") is None and result.get("Status") is None):
            return OrderNotFound(order_id(row),self.context["terminal_hash"])
        if not result or result.get("Success") is not True or str(result.get("ErrorCode"))!="0" or result.get("TerminalKey")!=self.terminal_key or result.get("OrderId")!=order_id(row):return None
        payments=result.get("Payments")
        # No guessing if the bank returned more than one attempt for this order.
        if not isinstance(payments,list) or len(payments)!=1 or not isinstance(payments[0],dict):return None
        item=payments[0];external=payment_id(item.get("PaymentId"))
        if not external or not amount_matches(row,item):return None
        # Recovery is only identity adoption. Independently query GetState later.
        return {"Success":True,"ErrorCode":"0","TerminalKey":result["TerminalKey"],"OrderId":result["OrderId"],
                "PaymentId":external,"Amount":item["Amount"],"Status":item.get("Status")}
