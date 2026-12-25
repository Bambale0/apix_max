import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {privateMediaId,submitNativeIntent,recoverNativeIntent,type NativeInput,type NativeQuote} from "../../src/lib/max-generation.ts";
import type {GenerationTask} from "../../src/lib/types.ts";
const key="00000000-0000-4000-8000-000000000001";
const input:NativeInput={model:"synthetic",prompt:"test",mode:"text",count:1,reference_ids:[]};
const quote:NativeQuote={quote_revision:1,cost_minor:100,cost_credits:1,balance_credits:10,can_run:true};
const task={id:1,status:"pending"} as GenerationTask;
function fixture(){
 const values=new Map<string,string>();
 const deps={storage:{getItem:(k:string)=>values.get(k)??null,setItem:(k:string,v:string)=>{values.set(k,v);},removeItem:(k:string)=>{values.delete(k);}},
   lock:async<T>(_name:string,work:()=>Promise<T>)=>work(),uuid:()=>key,digest:async(s:string)=>createHash("sha256").update(s).digest("hex")};
 return {values,deps};
}
test("owner scoped private reference paths only",()=>{
 const origin="https://app.example";
 assert.equal(privateMediaId("/api/v1/media/"+key,origin),key);
 for(const u of ["https://evil.example/api/v1/media/"+key,"/api/v1/media/"+key+"?x=1","/api/v1/media/"+key+"#x","/api/v1/media/not-uuid"])assert.equal(privateMediaId(u,origin),null);
});
test("write-ahead key, then recover a lost successful response without duplicate POST",async()=>{
 const {values,deps}=fixture();let calls=0;
 await assert.rejects(submitNativeIntent(1,"image",input,quote,{lookup:async()=>null,submit:async(body)=>{calls++;assert.equal(body.request_key,key);assert.ok(values.size===1);assert.ok(![...values.values()][0].includes("test"));throw new Error("timeout");}},deps));
 assert.equal(values.size,1);
 assert.equal(await recoverNativeIntent(2,"image",async()=>task,deps),null);
 assert.equal(await recoverNativeIntent(1,"image",async k=>{assert.equal(k,key);return task;},deps),task);
 assert.equal(calls,1);assert.equal(values.size,0);
});
test("unknown intent blocks changed input; exact retry keeps original key",async()=>{
 const {values,deps}=fixture();
 const uncertain={lookup:async()=>null,submit:async()=>{throw new Error("timeout");}};
 await assert.rejects(submitNativeIntent(1,"image",input,quote,uncertain,deps));
 let posts=0;const transport={lookup:async()=>null,submit:async(body:any)=>{posts++;assert.equal(body.request_key,key);return task;}};
 await assert.rejects(submitNativeIntent(1,"image",{...input,prompt:"changed"},quote,transport,deps));
 assert.equal(posts,0);assert.equal(values.size,1);
 assert.equal(await submitNativeIntent(1,"image",input,quote,transport,deps),task);
 assert.equal(posts,1);assert.equal(values.size,0);
});
test("definitive admission refusal requires owner lookup and permits a fresh intent",async()=>{
 const {values,deps}=fixture();let lookups=0;
 const refused=Object.assign(new Error("not admitted"),{details:{admission:"not_admitted"}});
 await assert.rejects(submitNativeIntent(1,"image",input,quote,{lookup:async()=>{lookups++;return null;},submit:async()=>{throw refused;}},deps),refused);
 assert.equal(lookups,1);assert.equal(values.size,0);
 const accepted=await submitNativeIntent(1,"image",input,quote,{lookup:async()=>task,submit:async()=>{throw refused;}},deps);
 assert.equal(accepted,task);assert.equal(values.size,0);
});
test("storage failure prevents admission",async()=>{
 const {deps}=fixture();deps.storage.setItem=()=>{throw Error("storage");};
 let calls=0;
 await assert.rejects(submitNativeIntent(1,"image",input,quote,{lookup:async()=>null,submit:async()=>{calls++;return task;}},deps));
 assert.equal(calls,0);
});
test("repeat idempotency is distinct from direct generation and binds ordered slots",async()=>{
 const {values,deps}=fixture();
 const repeat={source_id:101,recipe_key:key,reference_ids:["a","b"]};
 await assert.rejects(submitNativeIntent(1,"repeat",repeat,quote,{lookup:async()=>null,submit:async()=>{throw new Error("timeout");}},deps));
 let calls=0;
 const transport={lookup:async()=>null,submit:async()=>{calls++;return task;}};
 await assert.rejects(submitNativeIntent(1,"repeat",{...repeat,reference_ids:["b","a"]},quote,transport,deps));
 assert.equal(calls,0);
 assert.equal(await recoverNativeIntent(1,"image",async()=>task,deps),null);
 assert.equal(await submitNativeIntent(1,"repeat",repeat,quote,transport,deps),task);
 assert.equal(calls,1);assert.equal(values.size,0);
});
