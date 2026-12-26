import test from "node:test";
import assert from "node:assert/strict";
import {boundedPreviewBytes,PRIVATE_PREVIEW_MAX_BYTES} from "../../src/lib/preview-bytes.ts";

test("oversized declared preview cancels without reading a 21 MiB payload",async()=>{
 let cancelled=false;
 const response=new Response(new ReadableStream({cancel(){cancelled=true;}}),{headers:{"Content-Length":String(21*1024*1024)}});
 assert.deepEqual(await boundedPreviewBytes(response,"video/mp4"),{status:"too_large"});
 assert.equal(cancelled,true);
});
test("streamed preview is bounded even when content length is absent or false",async()=>{
 let cancelled=false;
 for(const headers of [{},{"Content-Length":"1"}]){
   const response=new Response(new ReadableStream({pull(c){c.enqueue(new Uint8Array(8));},cancel(){cancelled=true;}}),{headers});
   assert.deepEqual(await boundedPreviewBytes(response,"audio/wav",12),{status:"too_large"});
   assert.equal(cancelled,true);
 }
});
test("small exact preview preserves original bytes and type",async()=>{
 const data=Uint8Array.of(0,1,2,255);
 const result=await boundedPreviewBytes(new Response(data),"audio/wav");
 assert.equal(result.status,"ready");if(result.status!=="ready")throw Error("missing preview");
 assert.equal(result.blob.type,"audio/wav");assert.deepEqual(new Uint8Array(await result.blob.arrayBuffer()),data);
 assert.equal(PRIVATE_PREVIEW_MAX_BYTES,20*1024*1024);
});
