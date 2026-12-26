import { useEffect,useState } from "react";
import { privateMediaId } from "./max-generation";
import { readMaxInitData } from "./max";
import { saveDownload, attachmentName } from "./download";
import {boundedPreviewBytes} from "./preview-bytes";

const SAFE_PREVIEW=new Set(["image/jpeg","image/png","image/webp","image/gif","image/bmp","video/mp4","video/webm","video/quicktime","audio/mpeg","audio/wav","audio/ogg","audio/mp4"]);
async function readPrivateMedia(source:string,signal:AbortSignal){
  const id=privateMediaId(source);if(!id)throw new Error("Файл недоступен");
  const auth=readMaxInitData();if(!auth)throw new Error("Откройте приложение через MAX");
  const response=await fetch(`/api/v1/media/${id}`,{signal,credentials:"same-origin",headers:{"X-Max-Init-Data":auth},redirect:"error",cache:"no-store"});
  if(!response.ok)throw new Error("Файл недоступен");return response;
}
type Preview={status:"idle"|"loading"|"ready"|"too_large"|"unavailable";url:string};
/** Authenticated own-media blob; public sources remain unchanged, no key sent externally. */
export function usePrivateMediaPreview(source:string,enabled=true):Preview {
  const own=typeof window!=="undefined"&&Boolean(privateMediaId(source));
  const [resolved,setResolved]=useState<(Preview&{source:string})|null>(null);
  useEffect(()=>{
    if(!own||!enabled)return;
    const controller=new AbortController();let blobUrl="";
    const settle=(status:Preview["status"])=>{if(!controller.signal.aborted)setResolved({source,status,url:blobUrl});};
    settle("loading");
    void readPrivateMedia(source,controller.signal).then(async response=>{
      const type=response.headers.get("X-Media-Content-Type")||"";
      if(!SAFE_PREVIEW.has(type)){await response.body?.cancel().catch(()=>undefined);settle("unavailable");return;}
      const result=await boundedPreviewBytes(response,type);
      if(controller.signal.aborted)return;
      if(result.status==="ready")blobUrl=URL.createObjectURL(result.blob);
      settle(result.status);
    }).catch(()=>settle("unavailable"));
    return()=>{controller.abort();if(blobUrl)URL.revokeObjectURL(blobUrl);setResolved(null);};
  },[source,own,enabled]);
  if(!own)return {status:source?"ready":"idle",url:source};
  if(!enabled)return {status:"idle",url:""};
  return resolved?.source===source?resolved:{status:"loading",url:""};
}
export function usePrivateMediaSource(source:string,enabled=true):string {
  return usePrivateMediaPreview(source,enabled).url;
}
export async function savePrivateMedia(source:string,index:number){
  const response=await readPrivateMedia(source,new AbortController().signal);
  saveDownload({blob:await response.blob(),filename:attachmentName(response.headers.get("Content-Disposition"),index)});
}
