import test from "node:test";
import assert from "node:assert/strict";
import {checkoutLink,claimIntent,clearIntent,readIntent,readInvoice,readQuote,exactMoney} from "../../src/lib/max-payments.ts";
const key="00000000-0000-4000-8000-000000000001";
const q={plan_key:"credits_15",provider:"lava",label:"15",credits_minor:1500,price_rub_minor:15050,currency:"RUB",quote:"a".repeat(64)};
const valid={...q,id:key,status:"awaiting_payment",active:true,can_cancel:false,expires_at:"2027-01-01T00:00:00Z",checkout_url:"https://checkout.example.test/pay"};
test("exact native quote, no legacy/invalid amounts",()=>{
 assert.equal(readQuote(q).price_rub_minor,15050);
 assert.equal(readQuote({...q,provider:"tbank"}).provider,"tbank");
 assert.equal(exactMoney(15050),"150,50");
 for(const bad of [{...q,price_rub_minor:"15050"},{...q,currency:"USD"},{...q,provider:"unknown"},{...q,quote:"invalid"}])assert.throws(()=>readQuote(bad));
});
test("checkout link requires active known status, valid HTTPS and fresh expiry",()=>{
 const now=Date.parse("2026-12-25T00:00:00Z");
 assert.equal(checkoutLink(readInvoice(valid),now),valid.checkout_url);
 assert.equal(checkoutLink(readInvoice({...valid,status:"unknown_payment"}),now),null);
 assert.equal(checkoutLink(readInvoice({...valid,status:"paid",active:false}),now),null);
 assert.equal(checkoutLink(readInvoice(valid),Date.parse("2027-01-01T00:00:00Z")),null);
 for(const url of ["https://buyer@evil.example","http://checkout.example.test","javascript:alert(1)","https://checkout.example.test/#bad"])assert.equal(checkoutLink(readInvoice({...valid,checkout_url:url}),now),null);
 assert.throws(()=>readInvoice({...valid,status:"paid",active:true}));
});
test("write-ahead UUID owner-scoped, reuse until matched terminal, no email",()=>{
 const m=new Map<string,string>();
 const store={getItem:(k:string)=>m.get(k)??null,setItem:(k:string,v:string)=>{m.set(k,v)},removeItem:(k:string)=>{m.delete(k)}} as Storage;
 assert.equal(claimIntent(store,1,()=>key),key);
 assert.equal(claimIntent(store,1,()=>{throw Error("must not create another");}),key);
 assert.equal(readIntent(store,2),null);assert.deepEqual([...m.values()],[key]);
 clearIntent(store,1,"other");assert.equal(readIntent(store,1),key);clearIntent(store,1,key);assert.equal(readIntent(store,1),null);
 assert.throws(()=>claimIntent({...store,setItem(){throw Error("blocked");}} as Storage,3,()=>key));
});
