import test from "node:test";
import assert from "node:assert/strict";
import { uploadResumable,useResumableMedia } from "../../src/lib/resumable-media.ts";

const MiB=1024*1024,CHUNK=2*MiB,ID="12345678-1234-1234-1234-123456789abc",MEDIA="a2345678-1234-1234-1234-123456789abc";
const file=new File([new Uint8Array(2*CHUNK+3)],"clip.mp4",{type:"video/mp4"});
const policy={max_bytes:20*MiB,chunk_bytes:CHUNK};
const media={id:MEDIA,purpose:"reference",size:file.size,kind:"video",content_type:"video/mp4"};
test("resumes exact parts; deterministic init key and completed upload reuse",async()=>{
  const byIndex=new Map<number,string>();let key="",starts=0,finals=0;let interrupted=false;
  async function request(path:string,init?:RequestInit):Promise<Record<string,unknown>>{
    if(path==="/policy")return policy;
    if(path===""){
      const body=JSON.parse(String(init?.body));if(key)assert.equal(body.request_key,key);else key=body.request_key;starts++;
      if(finals)return {id:ID,status:"complete",media};
      return {id:ID,status:"active",chunk_bytes:CHUNK,size_bytes:file.size,received:[...byIndex].map(([index,sha256])=>({index,sha256}))};
    }
    if(path.includes("/chunks/")){
      const index=Number(path.split("/").pop()),hash=new Headers(init?.headers).get("X-Chunk-SHA256")!;
      assert(!byIndex.has(index));byIndex.set(index,hash);
      assert.equal((init?.body as Blob).size,Math.min(CHUNK,file.size-index*CHUNK));
      if(!interrupted){interrupted=true;throw new Error("lost response");}
      return {index,sha256:hash};
    }
    assert.equal(path,"/"+ID+"/finalize");finals++;return {id:ID,status:"complete",media};
  }
  await assert.rejects(uploadResumable(file,request),/lost response/);
  assert.equal(byIndex.size,1);
  assert.deepEqual(await uploadResumable(file,request),{url:"/api/v1/media/"+MEDIA,kind:"video",content_type:"video/mp4",size:file.size});
  await uploadResumable(file,request);assert.equal(starts,3);assert.equal(finals,1);assert.equal(byIndex.size,3);
});
test("rejects foreign/mismatched parts and cap before upload",async()=>{
  let called=0;
  await assert.rejects(uploadResumable(file,async path=>{called++;return path==="/policy"?policy:{id:ID,status:"active",chunk_bytes:CHUNK,size_bytes:file.size,received:[{index:0,sha256:"bad"}]};}),/не совпадают/);
  assert.equal(called,2);
  assert.equal(useResumableMedia(new File([new Uint8Array(9*MiB)],"a.wav",{type:"audio/wav"})),true);
  assert.equal(useResumableMedia(new File([new Uint8Array(9*MiB)],"a.png",{type:"image/png"})),false);
  const c=new AbortController();c.abort();
  await assert.rejects(uploadResumable(file,async()=>{throw new Error("no request");},c.signal),{name:"AbortError"});
});
