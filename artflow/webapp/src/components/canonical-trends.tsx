import {useEffect,useRef,useState,type ReactNode} from "react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

type Preview={type:"image"|"video";handle:string};
type Trend={id:string;kind:"image"|"video";category:string;category_title:string;title:string;description:string;created_at:string;likes:number;uses_count:number;preview:Preview|null;can_run:false};
type Page={items:Trend[];next_cursor:string|null};
const idPattern=/^[1-9][0-9]{0,18}$/;

export function CanonicalTrends({api,preview}:{api:MiniAppApi;preview:(p:Preview)=>ReactNode}){
  const [items,setItems]=useState<Trend[]>([]),[next,setNext]=useState<string|null>(null),[detail,setDetail]=useState<Trend|null>(null);
  const [opened,setOpened]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const actor=useRef(readMaxInitData()),active=useRef(false),ab=useRef<AbortController|null>(null);
  useEffect(()=>{
    active.current=true;actor.current=readMaxInitData();setItems([]);setNext(null);setDetail(null);setOpened(false);setError("");setBusy(false);
    return()=>{active.current=false;ab.current?.abort();ab.current=null;};
  },[api]);
  const run=async(fn:(c:AbortController,safe:()=>boolean)=>Promise<void>)=>{
    const auth=actor.current;
    if(!active.current||!auth||auth!==readMaxInitData()||ab.current)return;
    const c=new AbortController();ab.current=c;setBusy(true);setError("");
    const safe=()=>active.current&&!c.signal.aborted&&readMaxInitData()===auth;
    try{await fn(c,safe);}catch{if(safe()){setDetail(null);setError("Тренды временно недоступны. Обновите список.");}}
    finally{if(ab.current===c){ab.current=null;if(safe())setBusy(false);}}
  };
  const page=(cursor?:string)=>void run(async(c,safe)=>{
    setDetail(null);
    if(!cursor){setItems([]);setNext(null);}
    const v=await api.request<Page>("/canonical/trends?limit=20"+(cursor?"&cursor="+encodeURIComponent(cursor):""),{cache:"no-store",redirect:"error"},c.signal);
    if(!safe())return;
    if(!Array.isArray(v.items)||v.items.some(i=>!idPattern.test(i.id)||i.can_run!==false))throw Error();
    setItems(old=>cursor?[...old,...v.items.filter(i=>!old.some(x=>x.id===i.id))]:v.items);setNext(v.next_cursor);setOpened(true);
  });
  const open=(id:string)=>void run(async(c,safe)=>{
    if(!idPattern.test(id))return;
    setDetail(null);
    const v=await api.request<Trend>("/canonical/trends/"+id,{cache:"no-store",redirect:"error"},c.signal);
    if(!safe())return;
    if(v.id!==id||v.can_run!==false)throw Error();
    setDetail(v);
  });
  return <section className="grid gap-3" aria-label="Тренды">
    <h2 className="font-semibold">Тренды — только просмотр</h2>
    <button className="rounded-lg border p-3" disabled={busy} onClick={()=>page()}>{busy?"Загрузка…":opened?"Обновить тренды":"Показать тренды"}</button>
    {opened&&!items.length&&!busy&&!error&&<p>Пока нет доступных трендов.</p>}
    {items.map(item=><article key={item.id} className="rounded-xl border p-3 grid gap-2">
      <p className="font-semibold">{item.title}</p>
      <p>{item.category_title} · {item.kind==="video"?"Видео":"Фото"}</p>
      {detail?.id===item.id?<div className="grid gap-2">
        <p>{detail.description}</p><p>♡ {detail.likes} · Использований: {detail.uses_count}</p>
        {detail.preview?preview(detail.preview):<p>Превью недоступно.</p>}
        <button className="rounded-lg border p-2" onClick={()=>setDetail(null)}>Закрыть описание</button>
      </div>:<button className="rounded-lg border p-2" disabled={busy} onClick={()=>open(item.id)}>Подробнее</button>}
    </article>)}
    {next&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>page(next)}>Ещё тренды</button>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
