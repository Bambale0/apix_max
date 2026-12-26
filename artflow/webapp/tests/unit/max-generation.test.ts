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

test("native HappyWan uses ordered private typed material groups and exact measured quote",async()=>{
 const {nativeHappyWanInput,nativeHappyWanDefaults,nativeVideoDisplayQuote}=await import("../../src/lib/max-generation.ts");
 const model={key:"happywan",display_name:"HappyWan",credits:1,native_generation:true,native_omni:true,generate_audio_option:true,
  modes:["text","image","video","audio"],aspect_ratios:["9:16"],resolution_options:["720p"],duration_options:[5],max_refs:5,
  reference_limits:{image:3,video:2,audio:2}};
 const d=nativeHappyWanDefaults(model);assert.equal(d.aspect_ratio,"9:16");
 const b="00000000-0000-4000-8000-000000000002",c="00000000-0000-4000-8000-000000000003";
 const options={...d,scenario:"reference",image_urls:["/api/v1/media/"+key,"/api/v1/media/"+key],video_urls:["/api/v1/media/"+b],audio_urls:["/api/v1/media/"+c],generate_audio:false};
 const result=nativeHappyWanInput(options,"@Image 2 @Video 1 @Audio 1",model,"https://app.example");
 assert.deepEqual(result,{model:"happywan",prompt:"@Image 2 @Video 1 @Audio 1",mode:"video",count:1,duration:5,aspect_ratio:"9:16",resolution:"720p",generate_audio:false,reference_ids:[key,key,b,c]});
 const displayed=nativeVideoDisplayQuote(result,{...quote,billable_duration_us:7250000},model);
 assert.equal(displayed.billable_seconds,7.25);assert.equal(displayed.reference_seconds,2.25);
 assert.throws(()=>nativeVideoDisplayQuote(result,quote,model));
 assert.throws(()=>nativeHappyWanInput({...options,scenario:"edit"},"edit",model,"https://app.example"),/недоступно/);
 assert.throws(()=>nativeHappyWanInput({...options,image_urls:["https://evil.example/api/v1/media/"+key]},"test",model,"https://app.example"),/Загрузите/);
 assert.throws(()=>nativeHappyWanInput(options,"test",{...model,max_refs:2},"https://app.example"),/число/);
 assert.deepEqual(nativeHappyWanInput({...options,scenario:"text"},"test",model,"https://app.example").reference_ids,[]);
});

test("zero credit intent allowed only for sponsored assistant or analysis",async()=>{
 const {deps}=fixture();const free={...quote,cost_minor:0,cost_credits:0,balance_credits:0};
 let posts=0;const transport={lookup:async()=>null,submit:async(body:any)=>{posts++;assert.equal(body.quoted_minor,0);return task;}};
 await assert.rejects(submitNativeIntent(1,"image",input,free,transport,deps));
 assert.equal(posts,0);
 assert.equal(await submitNativeIntent(1,"assistant",input,free,transport,deps),task);
 assert.equal(await submitNativeIntent(1,"analysis",input,free,transport,deps),task);
 assert.equal(posts,2);
});

test("native Wan 3 sends verified audio switch and never silently drops Kling4 materials",async()=>{
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const draft={model:"wan/3-0-video",prompt:"Synthetic",promptId:null,mode:"text",referenceUrls:[],videoUrl:null,audioIds:[],characterIds:[],
  seed:null,grokMode:"normal",wanAudio:false,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"1K",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 const model={key:draft.model,display_name:"Wan 3",credits:2,native_generation:true,modes:["text"],resolution_options:["480p","720p"],duration_options:[5],max_refs:0,generate_audio_option:true};
 const input=nativeInput("video",draft,model,"https://app.example");
 assert.deepEqual(input,{model:draft.model,prompt:"Synthetic",mode:"text",count:1,reference_ids:[],resolution:"720p",duration:5,generate_audio:false});
 assert.throws(()=>nativeInput("video",draft,{...model,generate_audio_option:false},"https://app.example"),/Расширенные/);
 const kling={...draft,model:"kling-4.0/reference-to-video",wanAudio:true,kling4:{image_urls:["/api/v1/media/"+key]}};
 assert.throws(()=>nativeInput("video",kling,{...model,key:kling.model,generate_audio_option:false},"https://app.example"),/Именованные/);
});
