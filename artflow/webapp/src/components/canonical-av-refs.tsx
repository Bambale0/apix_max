import {useEffect,useRef,useState} from "react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

type Kind="video"|"audio";
type Source={id:string;filename:string;kind:Kind;size_bytes:number;mime:string};
type Transfer={id:string;source_id:string;kind:Kind;state:"pending"|"active"|"held"|"complete"|"expired"|"rejected";selected:boolean;size_bytes:number;mime:string;received_count:number;chunk_count:number|null;error_code:string|null;media:null|{media_id:string;kind:Kind;mime:string;duration_ms:number;width:number|null;height:number|null;size_bytes:number;metadata_version:2;sha256:string}};
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const root="/canonical/av-refs";
const labels:Record<Transfer["state"],string>={pending:"Готово к переносу",active:"Перенос продолжается",held:"Продолжите перенос вручную",complete:"Оригинал перенесён",expired:"Срок загрузки истёк. Выберите файл снова",rejected:"Файл или настройки не подтверждены"};

function Original({value}:{value:Transfer}){
  const [src,setSrc]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const c=useRef<AbortController|null>(null),object=useRef("");
  useEffect(()=>()=>{c.current?.abort();if(object.current)URL.revokeObjectURL(object.current);},[value.id,value.media?.media_id]);
  const load=async()=>{
    if(!value.media||!uuid.test(value.id)||c.current||src)return;
    const raw=readMaxInitData();if(!raw)return;
    const abort=new AbortController();c.current=abort;setBusy(true);setError(false);
    try{
      const answer=await fetch("/api/v1"+root+"/"+value.id+"/download",{headers:{"X-Max-Init-Data":raw},signal:abort.signal,cache:"no-store",redirect:"error"});
      if(!answer.ok)throw Error();
      const blob=await answer.blob();
      if(abort.signal.aborted||readMaxInitData()!==raw)return;
      if(blob.type!==value.media.mime||blob.size!==value.media.size_bytes||!blob.type.startsWith(value.kind+"/"))throw Error();
      object.current=URL.createObjectURL(blob);setSrc(object.current);
    }catch{if(!abort.signal.aborted)setError(true);}
    finally{if(c.current===abort){c.current=null;if(!abort.signal.aborted)setBusy(false);}}
  };
  return src?<>{value.kind==="video"?<video className="w-full rounded-lg" aria-label="Перенесённое видео" src={src} controls playsInline preload="metadata"/>:<audio className="w-full" aria-label="Перенесённое аудио" src={src} controls preload="metadata"/>}
    <a className="rounded border p-2 text-center" href={src} download>Скачать оригинал</a></>:<button className="rounded-lg border p-2 min-h-11" disabled={busy} onClick={()=>void load()}>{busy?"Загрузка…":error?"Повторить просмотр":"Открыть оригинал"}</button>;
}

export function CanonicalAVRefs({api,kinds}:{api:MiniAppApi;kinds:Kind[]}){
  const [sources,setSources]=useState<Source[]>([]),[selected,setSelected]=useState<Transfer[]>([]),[opened,setOpened]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const actor=useRef(readMaxInitData()),mounted=useRef(false),controller=useRef<AbortController|null>(null);
  const gate=kinds.join(",");
  useEffect(()=>{mounted.current=true;actor.current=readMaxInitData();setSources([]);setSelected([]);setOpened(false);setError("");return()=>{mounted.current=false;controller.current?.abort();controller.current=null;};},[api,gate]);
  const request=<T,>(path:string,signal:AbortSignal,body?:object)=>api.request<T>(root+path,{method:body?"POST":"GET",...(body?{body:JSON.stringify(body)}:{}),redirect:"error",cache:"no-store"},signal);
  const run=async(fn:(signal:AbortSignal,safe:()=>boolean)=>Promise<void>)=>{
    const auth=actor.current;if(!mounted.current||!auth||readMaxInitData()!==auth||controller.current)return;
    const c=new AbortController();controller.current=c;setBusy(true);setError("");
    const safe=()=>mounted.current&&!c.signal.aborted&&readMaxInitData()===auth;
    try{await fn(c.signal,safe);}catch{if(safe())setError("Файл или перенос не подтверждён. Проверьте формат, размер и длительность либо продолжите существующую загрузку.");}
    finally{if(controller.current===c){controller.current=null;if(safe())setBusy(false);}}
  };
  const refresh=async(signal:AbortSignal,safe:()=>boolean)=>{
    const [s,r]=await Promise.all([request<{items:Source[]}>("/sources",signal),request<{items:Transfer[]}>("",signal)]);
    if(safe()){setSources(s.items.filter(x=>kinds.includes(x.kind)));setSelected(r.items.filter(x=>kinds.includes(x.kind)));setOpened(true);}
  };
  const upload=(kind:Kind,file:File)=>void run(async(signal,safe)=>{
    if(!kinds.includes(kind)||file.size<=0||file.size>96*1024*1024){setError("Файл должен быть не больше 96 МиБ.");return;}
    const form=new FormData();form.append("file",file,file.name);
    await api.request<{source_id:string}>(root+"/"+kind+"/upload",{method:"POST",body:form,redirect:"error",cache:"no-store"},signal);
    if(safe())await refresh(signal,safe);
  });
  const put=(value:Transfer)=>{
    if(!uuid.test(value.id)||!uuid.test(value.source_id)||!kinds.includes(value.kind)||!Object.prototype.hasOwnProperty.call(labels,value.state))throw Error();
    setSelected(old=>value.selected?[...old.filter(x=>x.id!==value.id),value]:old.filter(x=>x.id!==value.id));
  };
  const advance=async(value:Transfer,signal:AbortSignal,safe:()=>boolean)=>{
    if(!safe()||!["pending","active","held"].includes(value.state))return;
    const next=await request<Transfer>("/"+value.id+"/advance",signal,{});
    if(safe()){if(next.id!==value.id||next.kind!==value.kind)throw Error();put(next);}
  };
  const choose=(source:Source)=>void run(async(signal,safe)=>{
    if(!uuid.test(source.id))return;
    const value=await request<Transfer>("/select",signal,{source_id:source.id});
    if(safe()){if(value.source_id!==source.id||value.kind!==source.kind)throw Error();put(value);await advance(value,signal,safe);}
  });
  const clear=()=>void run(async(signal,safe)=>{await request<{selected:[]}>("/clear",signal,{});if(safe())setSelected([]);});
  return <section className="rounded-xl border p-4 grid gap-3" aria-label="Видео и аудио референсы">
    <h2 className="font-semibold">Видео/аудио-рефы</h2>
    <p className="text-sm">Только перенос оригиналов, пока без генерации. До 96 МиБ и 120 минут. MP4/MOV/WebM, WAV/MP3/FLAC/M4A/Ogg-Opus.</p>
    {kinds.map(kind=><label key={kind} className="rounded-lg border p-3">{kind==="video"?"Загрузить видео":"Загрузить аудио"}<input type="file" accept={kind+"/*"} disabled={busy} className="block w-full mt-2" onChange={e=>{const file=e.currentTarget.files?.[0];e.currentTarget.value="";if(file)upload(kind,file);}}/></label>)}
    <button className="rounded-lg border p-3" disabled={busy} onClick={()=>void run(refresh)}>{opened?"Обновить видео/аудио":"Показать мои видео/аудио"}</button>
    {opened&&!sources.length&&<p>Нет доступных файлов.</p>}
    {opened&&sources.map(source=><button key={source.id} className="rounded border p-2 min-h-11 text-left" disabled={busy} onClick={()=>choose(source)}>Выбрать {source.filename} · {Math.ceil(source.size_bytes/1024)} КБ</button>)}
    {selected.map(value=><article key={value.id} className="rounded-lg border p-3 grid gap-2">
      <p className="font-medium">{sources.find(source=>source.id===value.source_id)?.filename??"Файл "+value.source_id.slice(0,8)}</p><p>{labels[value.state]}</p>
      {value.chunk_count!==null&&value.state!=="complete"&&<p>Передано частей: {value.received_count}/{value.chunk_count}</p>}
      {(["pending","active","held"].includes(value.state))&&<button className="rounded-lg border p-2" disabled={busy} onClick={()=>void run((signal,safe)=>advance(value,signal,safe))}>Продолжить перенос</button>}
      {value.state==="complete"&&value.media?.metadata_version===2&&<><p>{(value.media.duration_ms/1000).toFixed(3)} сек{value.kind==="video"?` · ${value.media.width} × ${value.media.height}`:""} · оригинал</p><Original key={value.id} value={value}/></>}
    </article>)}
    {selected.length>0&&<button className="rounded-lg border p-2" disabled={busy} onClick={clear}>Очистить выбор видео/аудио</button>}
    {busy&&<p role="status">Проверяем перенос…</p>}{error&&<p role="alert">{error}</p>}
  </section>;
}
