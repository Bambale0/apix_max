export const PRIVATE_PREVIEW_MAX_BYTES = 20 * 1024 * 1024;
export type PreviewBytes = {status:"ready";blob:Blob}|{status:"too_large"|"unavailable"};

/** Refuse oversized previews before reading known-length responses, and bound
 * the streaming fallback even when the response has no trustworthy length. */
export async function boundedPreviewBytes(response:Response,type:string,limit=PRIVATE_PREVIEW_MAX_BYTES):Promise<PreviewBytes>{
  const length=response.headers.get("Content-Length");
  if(length!==null&&/^\d+$/.test(length)&&Number(length)>limit){
    await response.body?.cancel().catch(()=>undefined);
    return {status:"too_large"};
  }
  if(!response.body)return {status:"unavailable"};
  const reader=response.body.getReader(),parts:Uint8Array<ArrayBuffer>[]=[];
  let size=0;
  try{
    while(true){
      const {done,value}=await reader.read();
      if(done)break;
      size+=value.byteLength;
      if(size>limit){await reader.cancel().catch(()=>undefined);return {status:"too_large"};}
      parts.push(new Uint8Array(value));
    }
    return size?{status:"ready",blob:new Blob(parts,{type})}:{status:"unavailable"};
  }finally{reader.releaseLock();}
}
