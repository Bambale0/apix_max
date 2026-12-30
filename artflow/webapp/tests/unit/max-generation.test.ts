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
  modes:["text","image","video","audio"],aspect_ratios:["9:16","adaptive","1:1","16:9","4:3","3:4","21:9"],resolution_options:["720p"],duration_options:[5],max_refs:5,
  reference_limits:{image:3,video:2,audio:2}};
 const d=nativeHappyWanDefaults(model);assert.equal(d.aspect_ratio,"9:16");
 const b="00000000-0000-4000-8000-000000000002",c="00000000-0000-4000-8000-000000000003";
 const options={...d,scenario:"reference",image_urls:["/api/v1/media/"+key,"/api/v1/media/"+key],video_urls:["/api/v1/media/"+b],audio_urls:["/api/v1/media/"+c],generate_audio:false};
 const result=nativeHappyWanInput(options,"@Image 2 @Video 1 @Audio 1",model,"https://app.example");
 assert.deepEqual(result,{model:"happywan",prompt:"@Image 2 @Video 1 @Audio 1",mode:"video",count:1,duration:5,aspect_ratio:"9:16",resolution:"720p",generate_audio:false,reference_ids:[key,key,b,c]});
 for(const aspect_ratio of model.aspect_ratios)assert.equal(nativeHappyWanInput({...options,aspect_ratio},"test",model,"https://app.example").aspect_ratio,aspect_ratio);
 assert.throws(()=>nativeHappyWanInput({...options,aspect_ratio:"2:1"},"test",model,"https://app.example"));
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

test("native typed Wan and Kling keep exact numbered owned references and billed output",async()=>{
 const {nativeInput,nativeVideoDisplayQuote}=await import("../../src/lib/max-generation.ts");
 const {typedRemovalAllowed,typedReferenceIssue}=await import("../../src/lib/typed-video-references.ts");
 const {switchDraftModel,inspectDraftMedia}=await import("../../src/lib/draft-media.ts");
 const {selectGenerationInputs}=await import("../../src/lib/reference-selection.ts");
 const {hasDraftInput,readUserDrafts,saveUserDrafts}=await import("../../src/lib/draft-storage.ts");
 const audio="00000000-0000-4000-8000-000000000002",photo="/api/v1/media/"+key,sound="/api/v1/media/"+audio;
 const draft={kind:"video",model:"wan/3-0-video",prompt:"Animate @Image 2 to @Audio 1",promptId:null,mode:"image",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:false,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1,typedVideoRefs:{image:[photo,photo],audio:[sound]}} as import("../../src/lib/types.ts").GenerationDraft;
 const model={key:draft.model,display_name:"Wan",credits:4,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,modes:["text","image"],reference_limits:{image:10,audio:5},resolution_options:["720p"],duration_options:[5],max_refs:15,generate_audio_option:true};
 const input=nativeInput("video",draft,model,"https://app.example");assert.deepEqual(input.reference_ids,[key,key,audio]);assert.equal(input.generate_audio,false);
 assert.equal(nativeVideoDisplayQuote(input,{...quote,billable_duration_us:5000000},model).reference_seconds,0);
 assert.throws(()=>nativeVideoDisplayQuote(input,{...quote,billable_duration_us:6000000},model));
 assert.equal(typedRemovalAllowed(draft.prompt,"image",0),false);assert.equal(typedRemovalAllowed(draft.prompt,"audio",0),false);
 assert.equal(typedRemovalAllowed("@Image 1","image",1),true);
 assert.equal(typedReferenceIssue({...draft,prompt:"@Audio 2"},model),"Промпт ссылается на отсутствующий референс.");
 const kling={...model,key:"kling-4.0/reference-to-video",reference_limits:{image:10},max_refs:10};
 const next=switchDraftModel(draft,kling);assert.deepEqual(next.typedVideoRefs,draft.typedVideoRefs);
 assert.ok(inspectDraftMedia(next,kling).issues.length);assert.throws(()=>nativeInput("video",next,kling,"https://app.example"));
 const valid={...next,prompt:"@Image 2",typedVideoRefs:{image:[photo,photo],audio:[]}};
 assert.equal(inspectDraftMedia(valid,kling).issues.length,0);assert.deepEqual(nativeInput("video",selectGenerationInputs(valid,true),kling,"https://app.example").reference_ids,[key,key]);
 const legacy={...valid,referenceUrls:[photo]};assert.throws(()=>nativeInput("video",selectGenerationInputs(legacy,true),kling,"https://app.example"),/Прежние материалы/);
 const failedUpload={...valid,referenceMaterials:[{id:"old",url:"",included:true,upload:{operationId:"old-operation",status:"error",name:"old.png",size:1,contentType:"image/png",error:"source_required"}}]} as typeof valid;
 const {legacyVideoMaterials}=await import("../../src/lib/typed-video-references.ts");
 assert.equal(legacyVideoMaterials(failedUpload),true);
 assert.ok(inspectDraftMedia(failedUpload,kling).issues.some(i=>i.code==="typed_reference_upload"));
 assert.ok(inspectDraftMedia(failedUpload,kling).issues.some(i=>i.code==="typed_reference_conflict"&&i.message.includes("Прежние материалы")));
 const other={...model,key:"other",native_typed_references:false};assert.throws(()=>nativeInput("video",switchDraftModel(draft,other),other,"https://app.example"));
 const store=fixture().deps.storage;assert.equal(hasDraftInput({...draft,prompt:""}),true);saveUserDrafts(store,7,{video:draft});
 assert.deepEqual(readUserDrafts(store,7).video?.typedVideoRefs,draft.typedVideoRefs);assert.deepEqual(readUserDrafts(store,8),{});
});

test("Seedance typed editor retains all 30 source photo slots, not legacy inputs",async()=>{
 const {decodeTypedRefs,typedReferenceIssue}=await import("../../src/lib/typed-video-references.ts");
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const photo="/api/v1/media/"+key,refs={image:Array(30).fill(photo),audio:[]};
 assert.deepEqual(decodeTypedRefs(refs),refs);assert.equal(decodeTypedRefs({...refs,image:Array(31).fill(photo)}),null);
 const draft={kind:"video",model:"bytedance/seedance-2-5",prompt:"Animate @Image 30",promptId:null,mode:"image",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:false,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1,typedVideoRefs:refs} as import("../../src/lib/types.ts").GenerationDraft;
 const model={key:draft.model,display_name:"Seedance",credits:7,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,modes:["text","image"],reference_limits:{image:30},resolution_options:["720p"],duration_options:[5],aspect_ratios:["16:9"],max_refs:30,generate_audio_option:true};
 assert.equal(typedReferenceIssue(draft,model),null);assert.equal(nativeInput("video",draft,model,"https://app.example").reference_ids.length,30);
 assert.throws(()=>nativeInput("video",{...draft,seedanceControlIds:["__apix_seedance25:duration=-1"]},model,"https://app.example"));
});

test("owner recipe restores exact ordered private refs and own photo starts an empty typed video draft",async()=>{
 const {ownRecipeDraft,ownPhotoVideoDraft}=await import("../../src/lib/own-recipe.ts");
 const photo="/api/v1/media/"+key;
 const base={kind:"video",model:"",prompt:"",promptId:null,mode:"text",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 const model={key:"bytedance/seedance-2-5",display_name:"Seedance",credits:7,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,modes:["text","image"],counts:[1],reference_limits:{image:30},resolution_options:["720p"],duration_options:[5],aspect_ratios:["16:9"],max_refs:30,generate_audio_option:true};
 const recipe={job_id:1,kind:"video",model:model.key,prompt:"Animate @Image 2",mode:"image",count:1,duration:5,aspect_ratio:"16:9",quality:null,resolution:"720p",generate_audio:false,references:[{url:photo,kind:"image"},{url:photo,kind:"image"}]} as import("../../src/lib/own-recipe.ts").OwnRecipe;
 const restored=ownRecipeDraft(recipe,base,model,"https://app.example");assert.deepEqual(restored.typedVideoRefs,{image:[photo,photo],audio:[]});assert.equal(restored.wanAudio,false);assert.equal(restored.prompt,recipe.prompt);
 assert.throws(()=>ownRecipeDraft({...recipe,duration:10},base,model,"https://app.example"));
 assert.throws(()=>ownRecipeDraft({...recipe,references:[{url:"https://evil.example"+photo,kind:"image"}]},base,model,"https://app.example"));
 const clone=ownPhotoVideoDraft(photo,base,model,"https://app.example");assert.deepEqual(clone.typedVideoRefs,{image:[photo],audio:[]});assert.equal(clone.prompt,"");assert.equal(clone.mode,"image");
});

test("native fixed two-output bundle quotes one task price without weakening ordinary per-output prices",async()=>{
 const {nativeImageEstimateMinor}=await import("../../src/lib/max-generation.ts");
 const m:any={key:"grok-imagine/text-to-image",credits:2.25,counts:[2],fixed_bundle_outputs:2,price_per_output:false};
 assert.equal(nativeImageEstimateMinor(m,"",2),225);
 assert.equal(nativeImageEstimateMinor(m,"",1),null);
 assert.equal(nativeImageEstimateMinor({...m,price_per_output:true},"",2),null);
 assert.equal(nativeImageEstimateMinor({...m,fixed_bundle_outputs:null,price_per_output:true},"",2),450);
});

test("legacy native Grok image-to-video uses source aspect for one photo and explicit ratio for multiple",async()=>{
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const {effectiveVideoAspectRatio}=await import("../../src/lib/draft-media.ts");
 const {ownRecipeDraft}=await import("../../src/lib/own-recipe.ts");
 const photo="/api/v1/media/"+key;
 const base={kind:"video",model:"grok-imagine/image-to-video",prompt:"Animate @Image 1",promptId:null,mode:"image",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,wanNsfwChecker:true,taskCount:1,duration:6,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1,typedVideoRefs:{image:[photo],audio:[]}} as import("../../src/lib/types.ts").GenerationDraft;
 const m={key:base.model,display_name:"Grok Animate",credits:1,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,modes:["image"],counts:[1],reference_limits:{image:7},resolution_options:["720p"],duration_options:[6],aspect_ratios:["16:9","9:16"],aspect_ratio_min_refs:2,max_refs:7};
 assert.equal(effectiveVideoAspectRatio(base,m),null);assert.equal(nativeInput("video",base,m,"https://app.example").aspect_ratio,undefined);
 const multi={...base,typedVideoRefs:{image:[photo,photo],audio:[]},prompt:"@Image 2"};
 assert.equal(effectiveVideoAspectRatio(multi,m),"16:9");assert.equal(nativeInput("video",multi,m,"https://app.example").aspect_ratio,"16:9");
 const recipe={job_id:1,kind:"video",model:m.key,prompt:base.prompt,mode:"image",count:1,duration:6,aspect_ratio:null,quality:null,resolution:"720p",generate_audio:null,references:[{url:photo,kind:"image"}]} as import("../../src/lib/own-recipe.ts").OwnRecipe;
 const restored=ownRecipeDraft(recipe,base,m,"https://app.example");assert.equal(nativeInput("video",restored,m,"https://app.example").aspect_ratio,undefined);
 assert.throws(()=>ownRecipeDraft({...recipe,aspect_ratio:"16:9"},base,m,"https://app.example"));
});

test("Kling Turbo native single-photo recipe uses original framing and no audio switch",async()=>{
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const {inspectDraftMedia}=await import("../../src/lib/draft-media.ts");
 const photo="/api/v1/media/"+key;
 const model={key:"kling/v3-turbo-image-to-video",display_name:"Kling Turbo",credits:3,native_generation:true,modes:["image"],aspect_ratios:[],duration_options:[3,5,8,10,15],resolution_options:["720p","1080p"],max_refs:1};
 const draft={kind:"video",model:model.key,prompt:"Animate the photo",promptId:null,mode:"image",referenceUrls:[photo],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,taskCount:1,duration:3,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 assert.equal(inspectDraftMedia(draft,model).issues.length,0);
 assert.deepEqual(nativeInput("video",draft,model,"https://app.example"),{model:model.key,prompt:draft.prompt,mode:"image",count:1,duration:3,resolution:"720p",reference_ids:[key]});
 assert.throws(()=>nativeInput("video",{...draft,referenceUrls:[photo,photo]},model,"https://app.example"));
 assert.throws(()=>nativeInput("video",{...draft,wanAudio:false},model,"https://app.example"));
});

test("WAN variable output task uses source flat charge and rejects unsupported counts",async()=>{
 const {nativeImageEstimateMinor}=await import("../../src/lib/max-generation.ts");
 const m={key:"wan/2-7-image",display_name:"WAN",credits:1.5,modes:["text"],counts:[1,2,4],quality_prices:{"1K":1.5,"2K":2},task_price_for_counts:true,price_per_output:false};
 assert.equal(nativeImageEstimateMinor(m,"1K",1),150);
 assert.equal(nativeImageEstimateMinor(m,"1K",4),150);
 assert.equal(nativeImageEstimateMinor(m,"2K",2),200);
 assert.equal(nativeImageEstimateMinor(m,"1K",3),null);
 assert.equal(nativeImageEstimateMinor({...m,price_per_output:true},"1K",4),null);
});

test("WAN photo edit omits ratio, requires explicit supported quality and keeps ordering",async()=>{
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const model={key:"wan/2-7-image-pro",display_name:"WAN Pro",native_generation:true,credits:1.5,modes:["text","image"],max_refs:9,counts:[1,2,4],quality_prices:{"1K":1.5,"2K":2,"4K":2.5},quality_options:[{value:"1K"},{value:"2K"},{value:"4K"}],quality_by_mode:{text:["1K","2K","4K"],image:["1K","2K"]},aspect_ratios:["1:1"],aspect_ratio_modes:["text"],price_per_output:false,task_price_for_counts:true};
 const a="11111111-1111-4111-8111-111111111111",b="22222222-2222-4222-8222-222222222222";
 const draft={kind:"image",model:model.key,prompt:"Synthetic edit",promptId:null,mode:"image",referenceUrls:[a,b,a].map(id=>"/api/v1/media/"+id),videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,taskCount:1,duration:3,aspectRatio:"1:1",resolution:"720p",quality:"2K",count:4} as import("../../src/lib/types.ts").GenerationDraft;
 assert.deepEqual(nativeInput("image",draft,model,"https://app.example"),{model:model.key,prompt:draft.prompt,mode:"image",count:4,quality:"2K",reference_ids:[a,b,a]});
 assert.throws(()=>nativeInput("image",{...draft,quality:"4K"},model,"https://app.example"),/качество/);
 assert.throws(()=>nativeInput("image",{...draft,mode:"text"},model,"https://app.example"),/режим/);
 assert.deepEqual(nativeInput("image",{...draft,mode:"text",referenceUrls:[],quality:"4K"},model,"https://app.example"),{model:model.key,prompt:draft.prompt,mode:"text",count:4,quality:"4K",aspect_ratio:"1:1",reference_ids:[]});
});

test("HappyHorse image route retains source frame, no ratio or audio/seed override",async()=>{
 const {nativeInput}=await import("../../src/lib/max-generation.ts");
 const m={key:"happyhorse/image-to-video",display_name:"HappyHorse Animate",native_generation:true,credits:5,modes:["image"],max_refs:1,counts:[1],aspect_ratios:[],resolution_options:["720p","1080p"],duration_options:[3,5,8,10,12,15],is_per_second:true,resolution_credits_per_sec:{"720p":5,"1080p":10}};
 const id="00000000-0000-4000-8000-000000000075",url="/api/v1/media/"+id;
 const draft={kind:"video",model:m.key,prompt:"Synthetic scene",promptId:null,mode:"image",referenceUrls:[url],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,taskCount:1,duration:3,aspectRatio:"16:9",resolution:"1080p",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 assert.deepEqual(nativeInput("video",draft,m,"https://app.example"),{model:m.key,prompt:draft.prompt,mode:"image",count:1,duration:3,resolution:"1080p",reference_ids:[id]});
 assert.throws(()=>nativeInput("video",{...draft,referenceUrls:[url,url]},m,"https://app.example"));
 assert.throws(()=>nativeInput("video",{...draft,seed:42},m,"https://app.example"));
 assert.throws(()=>nativeInput("video",{...draft,wanAudio:false},m,"https://app.example"));
});

test("Kling 3 single shot keeps ordered first and last frames, sound, and no explicit reference ratio",async()=>{
 const {nativeInput,nativeVideoDisplayQuote}=await import("../../src/lib/max-generation.ts");
 const m={key:"kling-3.0/video",display_name:"Kling 3.0",native_generation:true,credits:6,modes:["text","image"],max_refs:2,counts:[1],aspect_ratios:["16:9","9:16","1:1"],aspect_ratio_modes:["text"],resolution_options:["std","pro","4K"],duration_options:[3,4,5],is_per_second:true,generate_audio_option:true,require_billed_duration:true,resolution_credits_per_sec:{std:6,pro:8,"4K":10}};
 const a="00000000-0000-4000-8000-000000000075",b="00000000-0000-4000-8000-000000000076";
 const draft={kind:"video",model:m.key,prompt:"Synthetic scene",promptId:null,mode:"image",referenceUrls:[a,b].map(id=>"/api/v1/media/"+id),videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:false,taskCount:1,duration:3,aspectRatio:"16:9",resolution:"pro",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 const input=nativeInput("video",draft,m,"https://app.example");
 assert.deepEqual(input,{model:m.key,prompt:draft.prompt,mode:"image",count:1,duration:3,resolution:"pro",reference_ids:[a,b],generate_audio:false});
 assert.equal(nativeVideoDisplayQuote(input,{quote_revision:1,cost_minor:2400,cost_credits:24,balance_credits:100,can_run:true,billable_duration_us:3000000},m).cost_credits,24);
 assert.deepEqual(nativeInput("video",{...draft,mode:"text",referenceUrls:[],wanAudio:true},m,"https://app.example"),{model:m.key,prompt:draft.prompt,mode:"text",count:1,duration:3,aspect_ratio:"16:9",resolution:"pro",reference_ids:[],generate_audio:true});
});

test("native HappyWan v3 retains all 70 ordered private references; v2 and per-kind caps still reject",async()=>{
 const {nativeHappyWanInput,nativeHappyWanDefaults}=await import("../../src/lib/max-generation.ts");
 const model={key:"happywan",display_name:"HappyWan",credits:1,native_generation:true,native_omni:true,generate_audio_option:true,
  modes:["text","image","video","audio"],aspect_ratios:["9:16","16:9"],resolution_options:["720p"],duration_options:[5],max_refs:70,
  reference_limits:{image:50,video:10,audio:10}};
 const ids=Array.from({length:70},(_,i)=>"00000000-0000-4000-8000-"+String(i+1).padStart(12,"0"));
 const refs=ids.map(id=>"/api/v1/media/"+id);
 const options={...nativeHappyWanDefaults(model),scenario:"reference",image_urls:refs.slice(0,50),video_urls:refs.slice(50,60),audio_urls:refs.slice(60)};
 const prompt="@Image 50 @Video 10 @Audio 10";
 const result=nativeHappyWanInput(options,prompt,model,"https://app.example");
 assert.deepEqual(result.reference_ids,ids);assert.equal(result.prompt,prompt);
 const {ownRecipeDraft}=await import("../../src/lib/own-recipe.ts");
 const base={kind:"video",model:"",prompt:"",promptId:null,mode:"text",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 const recipe={job_id:1,kind:"video",model:"happywan",prompt,mode:"video",count:1,duration:5,aspect_ratio:options.aspect_ratio,quality:null,resolution:"720p",generate_audio:true,references:refs.map((url,i)=>({url,kind:i<50?"image":i<60?"video":"audio"}))} as import("../../src/lib/own-recipe.ts").OwnRecipe;
 const restored=ownRecipeDraft(recipe,base,model,"https://app.example");
 assert.deepEqual(nativeHappyWanInput(restored.happywan,prompt,model,"https://app.example").reference_ids,ids);
 assert.throws(()=>ownRecipeDraft(recipe,base,{...model,max_refs:50},"https://app.example"));

 assert.throws(()=>nativeHappyWanInput(options,prompt,{...model,max_refs:50},"https://app.example"));
 assert.throws(()=>nativeHappyWanInput({...options,audio_urls:[...options.audio_urls,refs[0]]},prompt,model,"https://app.example"));
});

test("HappyWan v4 edit inherits source duration and ratio, confirms a bounded reserve and restores own recipe",async()=>{
 const {nativeHappyWanInput,nativeHappyWanDefaults,nativeVideoDisplayQuote}=await import("../../src/lib/max-generation.ts");
 const {ownRecipeDraft}=await import("../../src/lib/own-recipe.ts");
 const model={key:"happywan",display_name:"HappyWan",credits:1,native_generation:true,native_omni:true,generate_audio_option:true,
  modes:["text","image","video","audio","edit"],aspect_ratios:["9:16","16:9"],resolution_options:["720p"],duration_options:[5],max_refs:70,
  reference_limits:{image:50,video:10,audio:10}};
 const url="/api/v1/media/"+key;
 const options={...nativeHappyWanDefaults(model),scenario:"edit",video_urls:[url],generate_audio:false};
 const result=nativeHappyWanInput(options,"Edit @Video 1",model,"https://app.example");
 assert.deepEqual(result,{model:"happywan",mode:"edit",prompt:"Edit @Video 1",count:1,resolution:"720p",generate_audio:false,reference_ids:[key]});
 const display=nativeVideoDisplayQuote(result,{...quote,billable_duration_us:47_250_000},model);
 assert.equal(display.is_reserve,true);assert.equal(display.output_seconds,null);assert.equal(display.reference_seconds,2.25);assert.equal(display.billable_seconds,47.25);
 assert.throws(()=>nativeHappyWanInput({...options,video_urls:[]},"Edit",model,"https://app.example"));
 assert.throws(()=>nativeHappyWanInput(options,"Edit",{...model,modes:["text","video"]},"https://app.example"));
 assert.throws(()=>nativeVideoDisplayQuote(result,{...quote,billable_duration_us:90_010_000},model));
 const base={kind:"video",model:"",prompt:"",promptId:null,mode:"text",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:true,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1} as import("../../src/lib/types.ts").GenerationDraft;
 const recipe={job_id:1,kind:"video",model:"happywan",prompt:"Edit @Video 1",mode:"edit",count:1,duration:null,aspect_ratio:null,quality:null,resolution:"720p",generate_audio:false,references:[{url,kind:"video"}]} as import("../../src/lib/own-recipe.ts").OwnRecipe;
 assert.deepEqual(nativeHappyWanInput(ownRecipeDraft(recipe,base,model,"https://app.example").happywan,recipe.prompt,model,"https://app.example"),result);
});

test("Seedance 2.5 scoped audio v3 keeps 30 photo / 10 audio and audio-only; old routes stay closed",async()=>{
 const {nativeInput,nativeVideoDisplayQuote}=await import("../../src/lib/max-generation.ts");
 const {decodeTypedRefs,typedReferenceIssue}=await import("../../src/lib/typed-video-references.ts");
 const model={key:"bytedance/seedance-2-5",display_name:"Seedance",credits:7,native_generation:true,native_omni:true,native_typed_references:true,require_billed_duration:true,
  modes:["text","image","audio"],counts:[1],reference_limits:{image:30,audio:10},resolution_options:["720p"],duration_options:[5],aspect_ratios:["16:9"],max_refs:40,generate_audio_option:true};
 const ids=Array.from({length:40},(_,i)=>"00000000-0000-4000-8000-"+String(i+1).padStart(12,"0"));
 const refs=ids.map(id=>"/api/v1/media/"+id);
 const draft={kind:"video",model:model.key,prompt:"@Image 30 @Audio 10",promptId:null,mode:"image",referenceUrls:[],videoUrl:"",videoStart:0,videoEnd:null,audioIds:[],characterIds:[],seed:null,grokMode:"normal",wanAudio:false,wanNsfwChecker:true,taskCount:1,duration:5,aspectRatio:"16:9",resolution:"720p",quality:"basic",count:1,typedVideoRefs:{image:refs.slice(0,30),audio:refs.slice(30)}} as import("../../src/lib/types.ts").GenerationDraft;
 const input=nativeInput("video",draft,model,"https://app.example");assert.deepEqual(input.reference_ids,ids);assert.equal(input.mode,"image");
 assert.ok(decodeTypedRefs(draft.typedVideoRefs));assert.equal(decodeTypedRefs({image:[],audio:[...refs.slice(30),refs[0]]}),null);
 const audio={...draft,mode:"audio",prompt:"@Audio 10",typedVideoRefs:{image:[],audio:refs.slice(30)}};
 assert.deepEqual(nativeInput("video",audio,model,"https://app.example").reference_ids,ids.slice(30));
 assert.equal(nativeInput("video",audio,model,"https://app.example").mode,"audio");
 assert.equal(nativeVideoDisplayQuote(input,{...quote,billable_duration_us:5000000},model).reference_seconds,0);
 assert.throws(()=>nativeVideoDisplayQuote(input,{...quote,billable_duration_us:6000000},model));
 assert.ok(typedReferenceIssue(audio,{...model,modes:["text","image"],reference_limits:{image:30},max_refs:30}));
 assert.ok(typedReferenceIssue({...audio,model:"wan/3-0-video"},{...model,key:"wan/3-0-video",modes:["text","image"],reference_limits:{image:10,audio:5},max_refs:15}));
});
