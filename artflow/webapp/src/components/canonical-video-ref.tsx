import {useEffect,useRef,useState} from "react";
import {ApiError,type MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";
import type {CanonicalPhotoIntent} from "./canonical-photo";

type Model="happywan"|"bytedance/seedance-2-5";
const names:Record<Model,string>={"happywan":"HappyWan","bytedance/seedance-2-5":"Seedance 2.5"};
type Preparation={id:string;model:Model;transfer_id:string;state:"unknown"|"pending"|"preparing"|"held"|"prepared"|"failed"|"expired"|"cancelled"|"consumed";ready:boolean;expires_at:string|null;recovery_required:boolean;can_cancel:boolean;error_code:string|null};
type Transfer={id:string;source_id:string;state:string;selected:boolean;media:null|{media_id:string;sha256:string}};
const terminal=new Set(["failed","expired","cancelled","consumed"]);
const labels:Record<Preparation["state"],string>={unknown:"Подготовка не подтверждена",pending:"Фото ожидает подготовки",preparing:"Фото готовится",held:"Статус подготовки уточняется",prepared:"Подготовка фото",failed:"Не удалось подготовить фото",expired:"Срок подготовки истёк",cancelled:"Подготовка отменена",consumed:"Фото использовано в запуске"};
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const exactLabel=/(?<![\w@])@Image 1(?!\w)/u;
const otherLabels=/(?:@(?:image|video|audio)\b|(?:image|video|audio)\s*\d)/iu;
export function CanonicalVideoRef({api,onQuote}:{api:MiniAppApi;onQuote:(value:CanonicalPhotoIntent)=>void}){
  const [sourceNames,setSourceNames]=useState<Record<string,string>>({});
  const [prep,setPrep]=useState<Preparation|null>(null),[models,setModels]=useState<Model[]>([]),[transfers,setTransfers]=useState<Transfer[]>([]),[model,setModel]=useState<Model|"">(""),[transfer,setTransfer]=useState(""),[prompt,setPrompt]=useState(""),[opened,setOpened]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(""),[quoted,setQuoted]=useState(false);
  const mounted=useRef(false),auth=useRef(""),controller=useRef<AbortController|null>(null);
  useEffect(()=>{mounted.current=true;auth.current=readMaxInitData();setOpened(false);setPrep(null);setTransfers([]);setSourceNames({});setModels([]);setPrompt("");setQuoted(false);return()=>{mounted.current=false;controller.current?.abort();controller.current=null;};},[api]);
  const request=<T,>(path:string,signal:AbortSignal,body?:object)=>api.request<T>("/canonical/video-ref"+path,{method:body===undefined?"GET":"POST",...(body===undefined?{}:{body:JSON.stringify(body)}),redirect:"error",cache:"no-store"},signal);
  const run=async(fn:(signal:AbortSignal,safe:()=>boolean)=>Promise<void>)=>{
    const actor=auth.current;if(!mounted.current||!actor||readMaxInitData()!==actor||controller.current)return;
    const c=new AbortController();controller.current=c;setBusy(true);setError("");
    const safe=()=>mounted.current&&!c.signal.aborted&&readMaxInitData()===actor;
    try{await fn(c.signal,safe);}catch(cause){if(safe())setError(cause instanceof ApiError&&cause.status===429?"Слишком много запросов. Подождите минуту и проверьте существующую подготовку.":"Действие недоступно. Проверьте уже созданную подготовку; новый запрос автоматически не отправляется.");}
    finally{if(controller.current===c){controller.current=null;if(safe())setBusy(false);}}
  };
  const refresh=()=>void run(async(signal,safe)=>{
    const current=await request<Preparation|null>("/active",signal);if(!safe())return;setPrep(current);setOpened(true);setQuoted(false);
    if(current&&!terminal.has(current.state))return;
    const [r,c,sources]=await Promise.all([
      api.request<{items:Transfer[]}>("/canonical/photo-refs",{cache:"no-store",redirect:"error"},signal),
      api.request<{items:{model_key:string;kind:string;variants:{mode:string;settings:{resolution?:string;duration?:number;aspect_ratio?:string;generate_audio?:boolean;count?:number}}[]}[]}>("/canonical/catalog",{cache:"no-store",redirect:"error"},signal),
      api.request<{items:{id:string;filename:string}[]}>("/canonical/photo-refs/sources",{cache:"no-store",redirect:"error"},signal)
    ]);
    if(!safe())return;
    const allowed=c.items.filter(v=>Object.prototype.hasOwnProperty.call(names,v.model_key)&&v.kind==="video"&&v.variants.some(x=>x.mode==="text"&&x.settings.resolution==="480p"&&x.settings.duration===4&&x.settings.aspect_ratio==="9:16"&&x.settings.generate_audio===false&&x.settings.count===1)).map(x=>x.model_key as Model);
    const photos=r.items.filter(v=>v.selected&&v.state==="complete"&&v.media&&uuid.test(v.id));
    setSourceNames(Object.fromEntries(sources.items.map(item=>[item.id,item.filename])));setModels(allowed);setTransfers(photos);setModel(old=>allowed.includes(old as Model)?old:allowed.length===1?allowed[0]:"");setTransfer(old=>photos.some(t=>t.id===old)?old:photos.length===1?photos[0].id:"");
  });
  const start=()=>void run(async(signal,safe)=>{
    if(!model||!transfer||prep&&!terminal.has(prep.state))return;
    const v=await request<Preparation>("/preparations",signal,{model,transfer_id:transfer});
    if(safe()){setPrep(v);setPrompt("");setQuoted(false);}
  });
  const control=(cancel:boolean)=>void run(async(signal,safe)=>{
    if(!prep||!uuid.test(prep.id))return;
    const v=await request<Preparation>("/preparations/"+prep.id+(cancel?"/cancel":""),signal,cancel?{}:undefined);
    if(safe()){if(v.id!==prep.id)throw Error();setPrep(v);}
  });
  const validPrompt=!!prep&&exactLabel.test(prompt)&&!otherLabels.test(prompt.replace(new RegExp(exactLabel.source,"gu"),""))&&Array.from(prompt).length<=(prep.model==="happywan"?20000:40000)&&new TextEncoder().encode(prompt).length<=(prep.model==="happywan"?60000:40000);
  const quote=()=>void run(async(signal,safe)=>{
    if(!prep?.ready||!validPrompt||quoted)return;
    const value=await request<CanonicalPhotoIntent>("/preparations/"+prep.id+"/quote",signal,{prompt});
    if(safe()){if(!value.video_ref||value.model!==prep.model||value.status!=="quoted")throw Error();setQuoted(true);onQuote(value);}
  });
  const ongoing=prep&&!terminal.has(prep.state);
  return <section className="rounded-xl border p-4 grid gap-3" aria-label="Видео по одному фото">
    <h2 className="font-semibold">Видео по фото · HappyWan / Seedance 2.5</h2>
    <p>Один выбранный оригинальный фото-референс. 480p · 4 сек · 9:16 · без звука. Подготовка не списывает кредиты. Запуск только после отдельного подтверждения.</p>
    <button className="rounded-lg border p-3" disabled={busy} onClick={refresh}>{opened?"Обновить подготовку и фото":"Показать подготовку и фото"}</button>
    {opened&&!ongoing&&<><label htmlFor="video-ref-model">Модель видео</label><select id="video-ref-model" className="border rounded p-2" value={model} disabled={busy} onChange={e=>setModel(e.target.value as Model)}><option value="">Выберите модель</option>{models.map(m=><option key={m} value={m}>{names[m]}</option>)}</select>
      <label htmlFor="video-ref-source">Оригинальное перенесённое фото</label><select id="video-ref-source" className="border rounded p-2" value={transfer} disabled={busy} onChange={e=>setTransfer(e.target.value)}><option value="">Выберите фото</option>{transfers.map(t=><option key={t.id} value={t.id}>{sourceNames[t.source_id]??("Фото "+t.source_id.slice(0,8))}</option>)}</select>
      {!transfers.length&&<p>Сначала перенесите своё фото в разделе «Фото-рефы».</p>}
      <button className="rounded border p-3" disabled={busy||!model||!transfer} onClick={start}>Подготовить одно фото</button></>}
    {prep&&<article className="rounded border p-3 grid gap-2" role="status"><p>{names[prep.model]} · {prep.ready?"Фото готово: @Image 1":labels[prep.state]}</p>
      {prep.recovery_required&&<p>Проверяйте существующую подготовку. Повторный запрос закрыт.</p>}
      {ongoing&&<button className="rounded border p-2" disabled={busy} onClick={()=>control(false)}>Проверить подготовку</button>}
      {prep.can_cancel&&!quoted&&<button className="rounded border p-2" disabled={busy} onClick={()=>control(true)}>Отменить подготовку</button>}
      {prep.ready&&!quoted&&<><label htmlFor="video-ref-prompt">Промпт с точным @Image 1</label><textarea id="video-ref-prompt" className="border rounded p-2 min-h-32" disabled={busy} value={prompt} onChange={e=>setPrompt(e.target.value)}/>
      <p className="text-sm">Укажите @Image 1. Другие фото, видео и аудио-слоты недоступны.</p><button className="rounded border p-3" disabled={busy||!validPrompt} onClick={quote}>Рассчитать видео по фото</button></>}
      {quoted&&<p>Расчёт готов. Подтвердите запуск в разделе генерации.</p>}
    </article>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
