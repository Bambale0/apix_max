import test from "node:test";
import assert from "node:assert/strict";
import {serviceInput,validServiceQuote} from "../../src/lib/native-text-services.ts";
import type {GenerationTask,ModelInfo} from "../../src/lib/types.ts";
const model={key:"max-assistant",display_name:"Assistant",credits:0,native_generation:true,modes:["text"]};
const job=(id:number,prompt:string,text:string,extra:Partial<GenerationTask>={})=>({id,model:model.key,gen_type:"assistant",native_generation:true,status:"done",prompt,result:{text},...extra} as GenerationTask);
test("assistant history is bounded, ordered and excludes other models or unfinished jobs",()=>{
 const jobs=Array.from({length:8},(_,i)=>job(i+1,"question".repeat(500),"answer".repeat(666)));
 const input=serviceInput("assistant",model,"new question",null,[...jobs,job(20,"foreign","wrong",{model:"other"}),job(21,"pending","wrong",{status:"processing"})]);
 assert.ok(input.conversation!.length<=10);
 assert.ok(input.conversation!.reduce((sum,t)=>sum+Array.from(t.content).length,Array.from(input.prompt).length)<=20000);
 assert.ok(input.conversation!.every(t=>!t.content.includes("wrong")));
 assert.equal(input.conversation![0].role,"user");
 assert.equal(input.conversation!.at(-1)?.role,"assistant");
});
test("analysis uses only private opaque reference and exact service model",()=>{
 const photo:ModelInfo={...model,key:"max-photo-prompt",modes:["image"]};
 assert.throws(()=>serviceInput("photo",photo,"describe",null,[]));
 assert.throws(()=>serviceInput("video",photo,"describe","abc",[]));
 const ref="00000000-0000-4000-8000-000000000001";
 assert.throws(()=>serviceInput("photo",photo,"describe","abc",[]));
 assert.deepEqual(serviceInput("photo",photo,"describe",ref,[]),{model:"max-photo-prompt",mode:"image",prompt:"describe",count:1,reference_ids:[ref]});
 assert.equal(validServiceQuote({quote_revision:1,cost_minor:300,cost_credits:3,balance_credits:10,can_run:true}),true);
 assert.equal(validServiceQuote({quote_revision:1,cost_minor:300,cost_credits:2,balance_credits:10,can_run:true}),false);
});
