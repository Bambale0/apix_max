import {useEffect,useRef,useState} from "react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

const names:Record<string,string>={"nano-banana-2":"Nano Banana 2","nano-banana-2.1":"Nano Banana 2.1","nano-banana-3":"Nano Banana 3","nano-banana-pro":"Nano Banana Pro","happywan":"HappyWan","bytedance/seedance-2-5":"Seedance 2.5","muse-image-2":"Muse Image 2","seedream/5-pro-text-to-image":"Seedream 5 Pro","gpt-image-2-text-to-image":"GPT Image 2","gpt-image-2.5-sunburst":"GPT Image 2.5 Sunburst"};
type CatalogChoice={modelKey:string;kind:"image"|"video";catalogRevision:string;variantId:string;maxChars:number;maxBytes:number};
export type CanonicalPhotoIntent={video_ref?:boolean;edit?:boolean;edit_ref_count?:number;source_id?:string|null;source_revision?:number|null;admission_enabled?:boolean;model?:string;kind?:"image"|"video";actual_credits?:string|null;id:string;status:"quoted"|"admitting"|"unknown"|"processing"|"done"|"failed"|"rejected"|"expired"|"cancelled";job_id:string|null;credits:string;expires_at:string;recovery_required:boolean;delivery:string;media_available:boolean;error_code:string|null};
type Intent=CanonicalPhotoIntent;
const activeState=(v:Intent|null)=>!!v&&["quoted","admitting","unknown","processing"].includes(v.status);
const labels:Record<Intent["status"],string>={quoted:"Подтвердите стоимость",admitting:"Проверяем запуск",unknown:"Статус запуска уточняется. Не запускайте повторно.",processing:"Фото готовится",done:"Фото готово",failed:"Генерация не выполнена",rejected:"Запуск отклонён",expired:"Расчёт просрочен",cancelled:"Черновик закрыт"};
const isGPT=(model?:string)=>model==="gpt-image-2-text-to-image"||model==="gpt-image-2.5-sunburst";
const photoQuality=(model?:string)=>isGPT(model)?"2K":"1K";
const isVideo=(model?:string)=>model==="happywan"||model==="bytedance/seedance-2-5";
const label=(v:Intent)=>isVideo(v.model)&&v.status==="processing"?"Видео готовится":isVideo(v.model)&&v.status==="done"?"Видео готово":labels[v.status];
function PhotoResult({id,model}:{id:string;model:string}){
  const video=isVideo(model);
  const [src,setSrc]=useState(""),[filename,setFilename]=useState("canonical-result.png"),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const object=useRef(""),controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>{controller.current?.abort();if(object.current)URL.revokeObjectURL(object.current);},[id]);
  const load=async()=>{
    if(busy||src)return;const raw=readMaxInitData();if(!raw)return;
    const c=new AbortController();controller.current=c;setBusy(true);setError(false);
    try{
      const answer=await fetch("/api/v1/canonical/generations/"+encodeURIComponent(id)+"/media",{headers:{"X-Max-Init-Data":raw},signal:c.signal,redirect:"error",cache:"no-store"});
      if(!answer.ok)throw Error();
      const blob=await answer.blob();if(video?blob.type!=="video/mp4":!blob.type.startsWith("image/"))throw Error();
      if(c.signal.aborted||readMaxInitData()!==raw)return;
      const ext:Record<string,string>={"image/jpeg":"jpg","image/png":"png","image/webp":"webp","image/gif":"gif","image/bmp":"bmp","video/mp4":"mp4"};
      setFilename("canonical-result."+(ext[blob.type]??"bin"));object.current=URL.createObjectURL(blob);setSrc(object.current);
    }catch{if(!c.signal.aborted)setError(true);}finally{if(!c.signal.aborted)setBusy(false);}
  };
  return src?(video?<><video src={src} controls playsInline preload="metadata" className="w-full rounded-lg" aria-label={"Готовое видео "+(names[model]??"")}/><a href={src} download="canonical-result.mp4" className="rounded-lg border p-2 text-center">Скачать видео</a></>:<><img src={src} className="w-full rounded-lg" alt={"Готовое фото "+(names[model]??"")}/>{isGPT(model)&&<a href={src} download={filename} className="rounded-lg border p-2 text-center">Скачать фото</a>}</>):<button className="rounded-lg border p-3" disabled={busy} onClick={()=>void load()}>{busy?"Загрузка…":error?"Повторить просмотр "+(video?"видео":"фото"):"Открыть готовое "+(video?"видео":"фото")}</button>;
}
export function CanonicalPhoto({api,catalogMode=false,externalIntent}:{api:MiniAppApi;catalogMode?:boolean;externalIntent?:CanonicalPhotoIntent|null}){
  const [prompt,setPrompt]=useState(""),[current,setCurrent]=useState<Intent|null>(null),[history,setHistory]=useState<Intent[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(""),[ready,setReady]=useState(false),[choices,setChoices]=useState<CatalogChoice[]>([]),[selected,setSelected]=useState(""),[catalogReady,setCatalogReady]=useState(!catalogMode);
  const choice=choices.find(v=>v.modelKey===selected)??null;
  const panel=useRef<HTMLElement|null>(null);
  const currentRef=useRef<Intent|null>(null),lock=useRef(false),alive=useRef(false),controller=useRef<AbortController|null>(null),auth=useRef("");
  const safe=()=>alive.current&&!!auth.current&&readMaxInitData()===auth.current;
  const adopt=(v:Intent|null)=>{if(safe()){currentRef.current=v;setCurrent(v);}};
  const request=<T,>(path:string,signal:AbortSignal,body?:unknown)=>api.request<T>("/canonical/generations"+path,{method:body===undefined?"GET":"POST",cache:"no-store",redirect:"error",...(body===undefined?{}:{body:JSON.stringify(body)})},signal);
  const run=async(fn:(signal:AbortSignal)=>Promise<void>,quiet=false)=>{
    if(!safe()||lock.current)return;
    lock.current=true;const c=new AbortController();controller.current=c;if(!quiet)setBusy(true);setError("");
    try{await fn(c.signal);}catch{if(safe()&&!c.signal.aborted)setError("Действие недоступно. Проверьте текущий запуск. Новый запрос не отправляется автоматически.");}
    finally{if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const loadCatalog=async(signal:AbortSignal)=>{
    if(!catalogMode)return;
    setChoices([]);setCatalogReady(false);
    try{
      const data=await api.request<{revision:string;items:{model_key:string;kind:string;variants:{variant_id:string;mode:string;settings:{quality?:string;aspect_ratio:string;count:number;resolution?:string;duration?:number;generate_audio?:boolean};max_prompt_bytes:number;max_prompt_chars:number}[]}[]}>("/canonical/catalog",{cache:"no-store",redirect:"error"},signal);
      if(!safe()||signal.aborted)return;
      const approved:CatalogChoice[]=[];
      for(const row of data.items){
        if(!Object.prototype.hasOwnProperty.call(names,row.model_key))continue;
        const video=isVideo(row.model_key);if(row.kind!==(video?"video":"image"))continue;
        const variant=row.variants.find(v=>v.mode==="text"&&v.settings.count===1&&(video?v.settings.resolution==="480p"&&v.settings.duration===4&&v.settings.aspect_ratio==="9:16"&&v.settings.generate_audio===false&&v.settings.quality===undefined:v.settings.quality===(row.model_key==="seedream/5-pro-text-to-image"?"basic":photoQuality(row.model_key))&&v.settings.aspect_ratio==="1:1"&&v.settings.resolution===undefined&&v.settings.duration===undefined&&v.settings.generate_audio===undefined));
        if(variant&&/^[a-f0-9]{64}$/.test(data.revision)&&/^[a-f0-9]{64}$/.test(variant.variant_id)&&Number.isSafeInteger(variant.max_prompt_chars)&&variant.max_prompt_chars>0&&variant.max_prompt_chars<=(row.model_key==="bytedance/seedance-2-5"?40000:video?20000:row.model_key==="seedream/5-pro-text-to-image"?5000:4000)&&Number.isSafeInteger(variant.max_prompt_bytes)&&variant.max_prompt_bytes>0&&variant.max_prompt_bytes<=(row.model_key==="bytedance/seedance-2-5"?40000:video?60000:row.model_key==="seedream/5-pro-text-to-image"?20000:16000))approved.push({modelKey:row.model_key,kind:video?"video":"image",catalogRevision:data.revision,variantId:variant.variant_id,maxChars:variant.max_prompt_chars,maxBytes:variant.max_prompt_bytes});
      }
      setChoices(approved);setSelected(old=>approved.some(v=>v.modelKey===old)?old:approved.length===1?approved[0].modelKey:"");
    }catch{if(safe()&&!signal.aborted)setError("Общий каталог недоступен. Новые запуски закрыты.");}
    finally{if(safe())setCatalogReady(true);}
  };
  const loadHistory=async(signal:AbortSignal)=>{const list=await request<Intent[]>("/history",signal);if(safe()&&!signal.aborted)setHistory(list);};
  const refresh=async(signal:AbortSignal)=>{
    const active=await request<Intent|null>("/active",signal);
    if(signal.aborted)return;
    if(active){const info=active.status==="quoted"?active:await request<Intent>("/"+encodeURIComponent(active.id),signal);if(signal.aborted)return;adopt(info);if(!activeState(info))await loadHistory(signal);}
    else if(activeState(currentRef.current)){const info=await request<Intent>("/"+encodeURIComponent(currentRef.current!.id),signal);if(signal.aborted)return;adopt(info);await loadHistory(signal);}
    else await loadHistory(signal);
    if(safe()&&!signal.aborted)setReady(true);
  };
  useEffect(()=>{
    alive.current=true;auth.current=readMaxInitData();void run(async signal=>{await refresh(signal);await loadCatalog(signal);});
    const timer=window.setInterval(()=>{if(document.visibilityState==="visible")void run(refresh,true);},5000);
    return()=>{alive.current=false;controller.current?.abort();controller.current=null;lock.current=false;window.clearInterval(timer);};
  },[api,catalogMode]);
  useEffect(()=>{
    if(!externalIntent||!safe())return;
    controller.current?.abort();controller.current=null;lock.current=false;setBusy(false);setError("");setReady(true);
    adopt(externalIntent);panel.current?.scrollIntoView({block:"start",behavior:"auto"});
  },[externalIntent]);
  const quote=()=>void run(async signal=>{
    if(activeState(currentRef.current)||!prompt.trim()||catalogMode&&!choice)return;
    if(Array.from(prompt).length>(choice?.maxChars??20000)||choice&&new TextEncoder().encode(prompt).length>choice.maxBytes){setError("Промпт превышает допустимый объём модели.");return;}
    if(new TextEncoder().encode(JSON.stringify({model:choice?.modelKey??"nano-banana-2",prompt,...(choice?.kind==="video"?{resolution:"480p",duration:4,aspect_ratio:"9:16",generate_audio:false,count:1} :{quality:choice?.modelKey==="seedream/5-pro-text-to-image"?"basic":photoQuality(choice?.modelKey),aspect_ratio:"1:1",count:1})})).length>65536){setError("Промпт превышает допустимый объём 64 КиБ.");return;}
    adopt(await request<Intent>("/quote",signal,{prompt,...(catalogMode&&choice?{catalog_revision:choice.catalogRevision,variant_id:choice.variantId,...(choice.modelKey!=="nano-banana-2"?{model_key:choice.modelKey}:{})}:{})}));
  });
  const action=(operation:"admit"|"cancel")=>void run(async signal=>{
    const v=currentRef.current;if(!v||v.status!=="quoted")return;
    adopt(await request<Intent>("/"+encodeURIComponent(v.id)+"/"+operation,signal,{}));
    await loadHistory(signal);
  });
  const shownModel=activeState(current)?current?.model:choice?.modelKey;
  const videoShown=isVideo(shownModel);
  return <section ref={panel} className="rounded-xl border p-4 grid gap-3">
    <h2 className="text-lg font-semibold">{activeState(current)||!catalogMode||choice?(videoShown?"Создать видео · ":"Создать фото · ")+names[shownModel??"nano-banana-2"]:"Модели пилота"}</h2>
    {catalogMode&&!choices.length?<><p>{catalogReady?"Модели пилота сейчас недоступны.":"Проверяем общий каталог…"}</p><button className="rounded-lg border p-2" disabled={busy} onClick={()=>void run(loadCatalog)}>Обновить модели</button></>:<p className="text-sm">Пилот общего аккаунта: {videoShown?"480p · 4 сек · 9:16 · без звука":photoQuality(shownModel)+" · 1:1 · 1 фото"}, {current?.video_ref?"один фото-референс @Image 1":"только текст"}. Кредиты списывает центральный сервис после явного запуска.</p>}
    {!activeState(current)&&catalogMode&&choices.length>0&&<button className="rounded-lg border p-2" disabled={busy} onClick={()=>void run(loadCatalog)}>Обновить модели</button>}
    {!activeState(current)&&catalogMode&&choices.length>1&&<><label htmlFor="canonical-model">{choices.some(v=>v.kind==="video")?"Модель генерации":"Модель фото"}</label><select id="canonical-model" value={selected} disabled={busy} onChange={event=>setSelected(event.target.value)}><option value="" disabled>Выберите модель</option>{choices.map(v=><option key={v.modelKey} value={v.modelKey}>{names[v.modelKey]}</option>)}</select></>}
    {!activeState(current)&&(!catalogMode||choice)&&<><label htmlFor="canonical-photo-prompt">Промпт</label><textarea id="canonical-photo-prompt" className="border rounded-lg p-2 min-h-32" value={prompt} onChange={event=>setPrompt(event.target.value)} disabled={busy||!ready}/><button className="rounded-lg border p-3" disabled={busy||!ready||!prompt.trim()} onClick={quote}>Рассчитать стоимость</button></>}
    {current&&<article className="rounded-lg border p-3 grid gap-2" role="status">
      <h3 className="font-semibold">{label(current)}</h3>
      {current.source_id&&<p>Повтор работы #{current.source_id}</p>}
      {current.video_ref&&<p>Видео по фото · референс @Image 1</p>}
      {current.edit&&<p>Редактирование · референсов: {current.edit_ref_count}</p>}
      {current.status==="quoted"&&<><p>{names[current.model??"nano-banana-2"]} · {isVideo(current.model)?"480p · 4 сек · 9:16 · без звука":photoQuality(current.model)+" · 1:1 · 1 фото"}</p><p>{isVideo(current.model)?"Резерв":"Стоимость"}: {current.credits} кредитов</p>{current.admission_enabled!==false?<button className="rounded-lg border p-3" disabled={busy} onClick={()=>action("admit")}>{current.edit?"Подтвердить редактирование":current.source_id?"Подтвердить повтор":isVideo(current.model)?"Запустить видео":"Запустить фото"}</button>:<p>Режим временно недоступен.</p>}<button className="rounded-lg border p-2" disabled={busy} onClick={()=>action("cancel")}>Отменить черновик</button></>}
      {current.recovery_required&&<p>Запрос сохранён. Проверяем существующую задачу, повторный запуск закрыт.</p>}
      {current.status==="rejected"&&current.error_code==="feed_revision_conflict"&&<p>Исходная работа изменилась или снята с публикации. Повтор не запущен.</p>}
      {current.status==="rejected"&&current.error_code==="video_ref_changed"&&<p>Фото или подготовка изменились. Видео не запущено.</p>}
      {current.status==="rejected"&&current.error_code==="edit_reference_changed"&&<p>Выбранные фото изменились или удалены из выбора. Редактирование не запущено.</p>}
      {current.status==="rejected"&&current.error_code==="insufficient_funds"&&<p>Недостаточно кредитов в общем аккаунте.</p>}
      {isVideo(current.model)&&current.actual_credits!=null&&<p>Итоговое списание: {current.actual_credits} кредитов (резерв {current.credits})</p>}
      {current.status==="done"&&<PhotoResult key={current.id} id={current.id} model={current.model??"nano-banana-2"}/>}
      {current.status==="done"&&<p className="text-xs">Доставка в MAX: {current.delivery==="sent"?"отправлено":current.delivery==="app_only"?"доступно в приложении":current.delivery==="unknown"||current.delivery==="sending"?"проверяется; не отправляем повторно":"ожидает"}. {isVideo(current.model)?"Видео":"Фото"} доступно здесь.</p>}
      {activeState(current)&&current.status!=="quoted"&&<button className="rounded-lg border p-2" disabled={busy} onClick={()=>void run(refresh)}>Проверить статус</button>}
    </article>}
    {!activeState(current)&&history.length>0&&<div className="grid gap-2"><h3 className="font-semibold">Недавние задачи пилота</h3>{history.filter(v=>v.status!=="quoted"&&v.status!=="cancelled").map(v=><button type="button" className="rounded-lg border p-2 text-left" key={v.id} disabled={busy} onClick={()=>adopt(v)}>{label(v)} · {names[v.model??"nano-banana-2"]} · {v.job_id?.slice(0,8)||v.id.slice(0,8)}</button>)}</div>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
