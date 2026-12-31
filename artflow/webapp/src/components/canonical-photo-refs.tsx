import {useEffect,useRef,useState} from "react";
import type {MiniAppApi} from "@/lib/api";
import type {CanonicalPhotoIntent} from "./canonical-photo";
import {readMaxInitData} from "@/lib/max";

type Source={id:string;filename:string;mime:string;size_bytes:number};
type Transfer={id:string;source_id:string;state:"pending"|"active"|"held"|"complete"|"expired"|"rejected";selected:boolean;size_bytes:number;mime:string;received_count:number;chunk_count:number|null;error_code:string|null;media:null|{media_id:string;mime:string;width:number;height:number;size_bytes:number;sha256:string}};
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const labels:Record<Transfer["state"],string>={pending:"Готово к переносу",active:"Перенос продолжается",held:"Перенос нужно продолжить вручную",complete:"Фото перенесено",expired:"Срок загрузки истёк. Выберите исходник снова",rejected:"Не удалось перенести фото"};

function OriginalPreview({value}:{value:Transfer}){
  const [src,setSrc]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const c=useRef<AbortController|null>(null),object=useRef("");
  useEffect(()=>()=>{c.current?.abort();if(object.current)URL.revokeObjectURL(object.current);},[value.id,value.media?.media_id]);
  const load=async()=>{
    if(!value.media||!uuid.test(value.id)||c.current||src)return;
    const raw=readMaxInitData();if(!raw)return;
    const abort=new AbortController();c.current=abort;setBusy(true);setError(false);
    try{
      const answer=await fetch("/api/v1/canonical/photo-refs/"+value.id+"/download",{headers:{"X-Max-Init-Data":raw},signal:abort.signal,cache:"no-store",redirect:"error"});
      if(!answer.ok)throw Error();
      const blob=await answer.blob();
      if(abort.signal.aborted||readMaxInitData()!==raw)return;
      if(blob.type!==value.media.mime||blob.size!==value.media.size_bytes||!blob.type.startsWith("image/"))throw Error();
      object.current=URL.createObjectURL(blob);setSrc(object.current);
    }catch{if(!abort.signal.aborted)setError(true);}
    finally{if(c.current===abort){c.current=null;if(!abort.signal.aborted)setBusy(false);}}
  };
  return src?<img src={src} className="w-full rounded-lg" alt="Перенесённый фото-референс"/>:<button className="rounded-lg border p-2 min-h-11" disabled={busy} onClick={()=>void load()}>{busy?"Загрузка…":error?"Повторить просмотр":"Открыть перенесённое фото"}</button>;
}

export function CanonicalPhotoRefs({api,ingress=false,edit=false,videoRef=false,onQuote}:{api:MiniAppApi;ingress?:boolean;edit?:boolean;videoRef?:boolean;onQuote?:(v:CanonicalPhotoIntent)=>void}){
  const [sources,setSources]=useState<Source[]>([]),[selected,setSelected]=useState<Transfer[]>([]),[opened,setOpened]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const [slots,setSlots]=useState<string[]>([]),[prompt,setPrompt]=useState("");
  const actor=useRef(readMaxInitData()),mounted=useRef(false),controller=useRef<AbortController|null>(null);
  useEffect(()=>{mounted.current=true;actor.current=readMaxInitData();setSources([]);setSelected([]);setSlots([]);setPrompt("");setOpened(false);setError("");return()=>{mounted.current=false;controller.current?.abort();controller.current=null;};},[api]);
  const request=<T,>(path:string,signal:AbortSignal,body?:object)=>api.request<T>("/canonical/photo-refs"+path,{method:body?"POST":"GET",...(body?{body:JSON.stringify(body)}:{}),redirect:"error",cache:"no-store"},signal);
  const run=async(fn:(signal:AbortSignal,safe:()=>boolean)=>Promise<void>)=>{
    const auth=actor.current;
    if(!mounted.current||!auth||readMaxInitData()!==auth||controller.current)return;
    const c=new AbortController();controller.current=c;setBusy(true);setError("");
    const safe=()=>mounted.current&&!c.signal.aborted&&readMaxInitData()===auth;
    try{await fn(c.signal,safe);}catch{if(safe())setError("Не удалось выполнить перенос. Обновите список или продолжите существующую загрузку.");}
    finally{if(controller.current===c){controller.current=null;if(safe())setBusy(false);}}
  };
  const refresh=()=>void run(async(signal,safe)=>{
    const [s,r]=await Promise.all([request<{items:Source[]}>("/sources",signal),request<{items:Transfer[]}>("",signal)]);
    if(!safe())return;
    if(!Array.isArray(s.items)||!Array.isArray(r.items))throw Error();
    setSources(s.items);setSelected(r.items);setSlots(old=>old.filter(id=>r.items.some(t=>t.id===id&&t.state==="complete")));setOpened(true);
  });
  const put=(value:Transfer)=>{
    if(!uuid.test(value.id)||!uuid.test(value.source_id)||!Object.prototype.hasOwnProperty.call(labels,value.state))throw Error();
    setSelected(old=>value.selected?[...old.filter(x=>x.id!==value.id),value]:old.filter(x=>x.id!==value.id));
  };
  const advance=async(value:Transfer,signal:AbortSignal,safe:()=>boolean,manual=false)=>{
    // Only keep sending while the explicit transfer is making confirmed progress.
    // Unknown outcomes never auto-retry; fresh manual continuation uses signed GET.
    for(let i=0;i<6&&safe();i++){
      if(!["pending","active"].includes(value.state)&&!(manual&&i===0&&value.state==="held"))return;
      const next=await request<Transfer>("/"+value.id+"/advance",signal,{});
      if(!safe())return;
      if(next.id!==value.id)throw Error();
      put(next);
      if(next.state!=="active"||(value.state==="active"&&next.received_count===value.received_count))return;
      value=next;
    }
  };
  const choose=(source:Source)=>void run(async(signal,safe)=>{
    if(!uuid.test(source.id))return;
    const value=await request<Transfer>("/select",signal,{source_id:source.id});
    if(!safe())return;
    if(value.source_id!==source.id)throw Error();
    put(value);await advance(value,signal,safe,true);
  });
  const upload=(file:File)=>void run(async(signal,safe)=>{
    const form=new FormData();form.append("file",file,file.name);
    await api.request<{source_id:string}>("/canonical/photo-refs/upload",{method:"POST",body:form,redirect:"error",cache:"no-store"},signal);
    if(!safe())return;
    const [s,r]=await Promise.all([request<{items:Source[]}>("/sources",signal),request<{items:Transfer[]}>("",signal)]);
    if(safe()){setSources(s.items);setSelected(r.items);setSlots(old=>old.filter(id=>r.items.some(t=>t.id===id&&t.state==="complete")));setOpened(true);}
  });
  const clear=()=>void run(async(signal,safe)=>{
    await request<{selected:[]} >("/clear",signal,{});
    if(safe()){setSelected([]);setSlots([]);setPrompt("");}
  });
  const quoteEdit=()=>void run(async(signal,safe)=>{
    if(!edit||!onQuote||!slots.length||slots.length>3||!prompt.trim()||Array.from(prompt).length>4000||new TextEncoder().encode(prompt).length>16000)return;
    const value=await api.request<CanonicalPhotoIntent>("/canonical/generations/photo-edit/quote",{method:"POST",body:JSON.stringify({prompt,transfer_ids:slots}),redirect:"error",cache:"no-store"},signal);
    if(safe()&&value.edit===true)onQuote(value);
  });
  return <section className="rounded-xl border p-4 grid gap-3" aria-label="Фото-рефы">
    <h2 className="font-semibold">Фото-рефы</h2>
    <p className="text-sm">Выберите ранее загруженное своё фото MAX и перенесите оригинал в общий аккаунт. {edit?"Готовые фото добавляйте в слоты редактирования Nano Banana 2.":videoRef?"Перенесённое фото можно выбрать для видео @Image 1.":ingress?"Генерация с референсами пока недоступна.":"Новая загрузка и генерация с референсами пока недоступны."}</p>
    {ingress&&<label className="rounded-lg border p-3">Загрузить фото<input type="file" accept="image/*" disabled={busy} className="block w-full mt-2" onChange={e=>{const file=e.currentTarget.files?.[0];e.currentTarget.value="";if(file)upload(file);}}/></label>}
    <button className="rounded-lg border p-3" disabled={busy} onClick={refresh}>{opened?"Обновить фото":"Показать мои фото-рефы"}</button>
    {opened&&!sources.length&&<p>Нет доступных ранее загруженных фото.</p>}
    {opened&&sources.map(source=><button key={source.id} className="rounded-lg border p-2 min-h-11 text-left" disabled={busy} onClick={()=>choose(source)}>Выбрать {source.filename} · {Math.ceil(source.size_bytes/1024)} КБ</button>)}
    {selected.map(value=><article key={value.id} className="rounded-lg border p-3 grid gap-2">
      <p className="font-medium">{sources.find(source=>source.id===value.source_id)?.filename??"Фото "+value.source_id.slice(0,8)}</p>
      <p>{labels[value.state]}</p>
      {value.chunk_count!==null&&value.state!=="complete"&&<p>Передано частей: {value.received_count}/{value.chunk_count}</p>}
      {(["pending","active","held"].includes(value.state))&&<button className="rounded-lg border p-2" disabled={busy} onClick={()=>void run((signal,safe)=>advance(value,signal,safe,true))}>Продолжить перенос</button>}
      {value.state==="complete"&&value.media&&<><p>{value.media.width} × {value.media.height} · оригинал</p><OriginalPreview value={value}/>{edit&&<button className="rounded-lg border p-2" disabled={busy||slots.length>=3} onClick={()=>setSlots(old=>old.length<3?[...old,value.id]:old)}>Добавить фото в слот</button>}</>}
    </article>)}
    {edit&&<section aria-label="Слоты редактирования" className="grid gap-2">
      <h3 className="font-semibold">Редактирование Nano Banana 2 · 1K · 1:1</h3>
      <p>Слоты: {slots.length}/3. Одно фото можно использовать несколько раз.</p>
      <ol>{slots.map((id,index)=><li className="flex items-center gap-2" key={index}><span>Фото {index+1} · {sources.find(s=>s.id===selected.find(t=>t.id===id)?.source_id)?.filename??id.slice(0,8)}</span><button disabled={busy} className="rounded border p-1" onClick={()=>setSlots(old=>old.filter((_,i)=>i!==index))}>Убрать слот {index+1}</button></li>)}</ol>
      <button disabled={busy||!slots.length} className="rounded border p-2" onClick={()=>setSlots([])}>Очистить слоты</button>
      <label htmlFor="edit-prompt">Промпт редактирования</label><textarea id="edit-prompt" className="border rounded p-2 min-h-24" value={prompt} disabled={busy} onChange={event=>setPrompt(event.target.value)}/>
      <button className="rounded border p-2" disabled={busy||!slots.length||!prompt.trim()||Array.from(prompt).length>4000||new TextEncoder().encode(prompt).length>16000} onClick={quoteEdit}>Рассчитать редактирование</button>
    </section>}
    {selected.length>0&&<button className="rounded-lg border p-2" disabled={busy} onClick={clear}>Очистить выбор фото-рефов</button>}
    {busy&&<p role="status">Проверяем перенос…</p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
