/** MAX-only authenticated durable upload. Retain no client bytes or credentials. */
const MIB=1024*1024;
const CHUNK=2*MIB;
const MAX=100*MIB;
const ID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
type Json=Record<string,unknown>;
type Request=(path:string,init?:RequestInit)=>Promise<Json>;
function object(v:unknown):Json {if(!v||typeof v!=="object"||Array.isArray(v))throw new Error("Сервер не подтвердил загрузку.");return v as Json;}
async function sha(data:ArrayBuffer):Promise<string>{
  if(!globalThis.crypto?.subtle)throw new Error("Безопасная загрузка недоступна в этой версии MAX.");
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",data)),b=>b.toString(16).padStart(2,"0")).join("");
}
function check(signal?:AbortSignal){if(signal?.aborted)throw new DOMException("Загрузка отменена","AbortError");}
export function useResumableMedia(file:File):boolean{return /^(audio|video)\//i.test(file.type)&&file.size>8*MIB;}

export async function uploadResumable(file:File,request:Request,signal?:AbortSignal):Promise<{url:string;kind:string;content_type:string;size:number}>{
  check(signal);
  const policy=await request("/policy");
  if(policy.chunk_bytes!==CHUNK||typeof policy.max_bytes!=="number"||!Number.isSafeInteger(policy.max_bytes)||policy.max_bytes<20*MIB||policy.max_bytes>MAX||file.size<1||file.size>policy.max_bytes)throw new Error("Файл слишком большой или загрузка недоступна.");
  const hashes:string[]=[];
  for(let offset=0;offset<file.size;offset+=CHUNK){check(signal);hashes.push(await sha(await file.slice(offset,offset+CHUNK).arrayBuffer()));}
  const manifest=await sha(new TextEncoder().encode(hashes.join("")).buffer);
  const contentType=file.type.toLowerCase()||"application/octet-stream";
  const requestKey=await sha(new TextEncoder().encode(JSON.stringify([file.name,contentType,file.size,manifest])).buffer);
  check(signal);
  const session=await request("",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({request_key:requestKey,filename:file.name,content_type:contentType,size_bytes:file.size,manifest_sha256:manifest})});
  const result=(value:unknown)=>{
    const media=object(value);const kind=contentType.split("/")[0];
    if(typeof media.id!=="string"||!ID.test(media.id)||media.purpose!=="reference"||media.size!==file.size||media.kind!==kind||media.content_type!==contentType)throw new Error("Сервер не подтвердил файл.");
    return {url:"/api/v1/media/"+media.id,kind,content_type:contentType,size:file.size};
  };
  if(session.status==="complete")return result(session.media);
  if(session.status!=="active"||typeof session.id!=="string"||!ID.test(session.id)||session.chunk_bytes!==CHUNK||session.size_bytes!==file.size||!Array.isArray(session.received))throw new Error("Сервер не подтвердил сессию загрузки.");
  const id=session.id,received=new Set<number>();
  for(const entry of session.received){
    const row=object(entry);
    if(typeof row.index!=="number"||!Number.isInteger(row.index)||row.index<0||row.index>=hashes.length||row.sha256!==hashes[row.index]||received.has(row.index))throw new Error("Загруженные части не совпадают с файлом.");
    received.add(row.index);
  }
  for(let i=0;i<hashes.length;i++){
    check(signal);if(received.has(i))continue;
    const receipt=await request("/"+id+"/chunks/"+i,{method:"PUT",headers:{"X-Chunk-SHA256":hashes[i],"Content-Type":"application/octet-stream"},body:file.slice(i*CHUNK,(i+1)*CHUNK)});
    if(receipt.index!==i||receipt.sha256!==hashes[i])throw new Error("Сервер не подтвердил часть файла.");
  }
  check(signal);
  const done=await request("/"+id+"/finalize",{method:"POST"});
  if(done.status!=="complete"||done.id!==id)throw new Error("Сервер не подтвердил завершение загрузки.");
  return result(done.media);
}
