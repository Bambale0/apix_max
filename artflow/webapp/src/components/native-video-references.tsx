import {useEffect,useRef,useState} from "react";
import {usePrivateMediaPreview} from "@/lib/private-media";
import {PrivatePreviewStatus} from "./private-preview-status";
import {typedCount,typedRemovalAllowed,seedanceAudioOnly,type TypedVideoRefs} from "@/lib/typed-video-references";
import type {ModelInfo} from "@/lib/types";
import {privateMediaId} from "@/lib/max-generation";

function Preview({url,kind}:{url:string;kind:keyof TypedVideoRefs}){
  const [open,setOpen]=useState(false);const preview=usePrivateMediaPreview(url,open),source=preview.url;
  return <div className="min-w-0"><button type="button" className="underline" onClick={()=>setOpen(!open)}>{open?"Скрыть":"Просмотреть"}</button>
    {open&&(source?kind==="image"?<img src={source} alt="Фотореференс" className="max-h-28 rounded"/>:<audio src={source} controls className="max-w-full"/>:<PrivatePreviewStatus source={url} status={preview.status}/>)}</div>;
}
export function NativeVideoReferences({value,model,mode,prompt,busy,onBusy,onChange,onUpload}:{value:TypedVideoRefs;model?:ModelInfo;mode:string;prompt:string;busy:boolean;onBusy:(busy:boolean)=>void;onChange:(value:TypedVideoRefs)=>void;onUpload:(file:File,signal:AbortSignal)=>Promise<{url:string;kind:string}>}){
  const transfer=useRef<AbortController|null>(null),[notice,setNotice]=useState("");
  useEffect(()=>()=>{transfer.current?.abort();onBusy(false);},[onBusy]);
  const caps=model?.native_typed_references?model.reference_limits??{}:{};
  const audioOnly=seedanceAudioOnly(model);
  const permits=(kind:keyof TypedVideoRefs)=>mode==="image"||(audioOnly&&mode==="audio"&&kind==="audio");
  async function upload(kind:keyof TypedVideoRefs,files:File[]){
    if(!files.length||busy||transfer.current||!permits(kind))return;
    if(files.length+value[kind].length>(caps[kind]??0)||files.length+typedCount(value)>(model?.max_refs??0)){setNotice("Выберите меньше файлов.");return;}
    const controller=new AbortController();transfer.current=controller;onBusy(true);setNotice("");let next=value;
    try{
      for(const file of files){
        const timer=window.setTimeout(()=>controller.abort(),30000);
        try{
          const asset=await onUpload(file,controller.signal);
          if(controller.signal.aborted)return;
          const id=privateMediaId(asset.url);
          if(!id||asset.kind!==kind)throw new Error("Сервер не подтвердил нужный тип файла.");
          next={...next,[kind]:[...next[kind],`/api/v1/media/${id}`]};onChange(next);
        }finally{window.clearTimeout(timer);}
      }
    }catch(e){if(!controller.signal.aborted)setNotice(e instanceof Error?e.message:"Не удалось загрузить файл.");}
    finally{if(transfer.current===controller){transfer.current=null;onBusy(false);}}
  }
  function remove(kind:keyof TypedVideoRefs,index:number){
    if(!typedRemovalAllowed(prompt,kind,index)){setNotice("Сначала удалите из промпта ярлык этого или последующих референсов, чтобы не перепутать материалы.");return;}
    onChange({...value,[kind]:value[kind].filter((_,i)=>i!==index)});setNotice("");
  }
  return <section aria-label="Референсы MAX" className="grid gap-3 rounded-xl border border-border p-3">
    <p className="text-xs text-muted-foreground">Файлы приватные. Используйте указанные ярлыки в промпте. Видеореференсы в этих режимах пока недоступны.</p>
    {mode!=="image"&&!(audioOnly&&mode==="audio")&&<p className="text-xs">Для загрузки выберите режим {audioOnly?"«Фото» или «Аудио»":"«Фото»"}.</p>}
    {(["image","audio"] as const).map(kind=>{const cap=caps[kind]??0,label=kind==="image"?"Фото":"Аудио",token=kind==="image"?"Image":"Audio";
      if(!cap&&!value[kind].length)return null;
      return <div key={kind} className="grid gap-1 rounded-lg border border-border p-2 text-xs">
        <label className="grid gap-1">{label} · {value[kind].length}/{cap}
          <input type="file" aria-label={`Загрузить ${label.toLowerCase()} MAX`} accept={kind==="image"?"image/*":audioOnly?"audio/mpeg,audio/wav,.mp3,.wav":"audio/*,.wav,.mp3,.m4a,.ogg,.flac"} multiple disabled={busy||!permits(kind)||value[kind].length>=cap||typedCount(value)>=(model?.max_refs??0)||(kind==="audio"&&!audioOnly&&!value.image.length)}
            onChange={event=>{const files=Array.from(event.currentTarget.files??[]);event.currentTarget.value="";void upload(kind,files);}}/>
        </label>
        {kind==="audio"&&<p>{audioOnly?"MP3/WAV, до 15 МБ и 2–30 секунд на файл, суммарно до 30 секунд; можно без фото.":"Аудио только вместе с фото, суммарно до 15 секунд."}</p>}
        {value[kind].map((url,index)=><div key={`${url}:${index}`} className="flex flex-wrap justify-between gap-2"><code>@{token} {index+1}</code><Preview url={url} kind={kind}/><button type="button" disabled={busy} aria-label={`Убрать @${token} ${index+1}`} onClick={()=>remove(kind,index)}>Убрать</button></div>)}
        {kind==="audio"&&value.audio.length>0&&<button type="button" disabled={busy} onClick={()=>{if(!typedRemovalAllowed(prompt,"audio",0)){setNotice("Сначала удалите ярлыки @Audio из промпта.");return;}onChange({...value,audio:[]});setNotice("");}}>Обнулить аудиореференсы</button>}
      </div>;
    })}
    {busy&&transfer.current&&<button type="button" onClick={()=>{transfer.current?.abort();setNotice("Загрузка отменена; принятые файлы сохранены.");}}>Отменить загрузку</button>}
    {notice&&<p role="status" className="text-xs">{notice}</p>}
  </section>;
}
