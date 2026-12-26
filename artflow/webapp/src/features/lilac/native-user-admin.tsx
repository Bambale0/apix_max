import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import {exactMoney} from "@/lib/max-payments";

type Account={id:number;max_user_id:string;username:string|null;name:string;blocked:boolean;access_revision:number;protected:boolean;registered_at:string|null;credits_minor:number;credit_debt_minor:number;generation_counts:Record<string,number>;held_minor:number;net_paid_rub_minor:number};
type Page={items:Account[];next_before:number|null};
type Event={revision:number;actor_id:number;before_blocked:boolean;after_blocked:boolean;reason:string;created_at:string};
const reasons:Record<string,string>={abuse:"Злоупотребление",security:"Безопасность",policy:"Нарушение правил",manual_review:"Ручная проверка",resolved:"Причина устранена"};

export function NativeUserAdmin({api,actor}:{api:MiniAppApi;actor:number}){
  const [query,setQuery]=useState(""),[applied,setApplied]=useState(""),[listing,setListing]=useState<Page|null>(null);
  const [selected,setSelected]=useState<Account|null>(null),[reason,setReason]=useState(""),[confirm,setConfirm]=useState(false),[audit,setAudit]=useState<Event[]|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const active=useRef(false),auth=useRef(""),lock=useRef(false),controller=useRef<AbortController|null>(null);
  const safe=()=>active.current&&readStudioActor()===actor&&!!auth.current&&auth.current===readMaxInitData();
  const request=async<T,>(path:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>("/max-admin/users"+path,{method:body?"PATCH":"GET",cache:"no-store",redirect:"error",...(body?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось выполнить операцию.");}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const reset=()=>{setSelected(null);setReason("");setConfirm(false);setAudit(null);};
  const load=(q:string,before?:number)=>void run(async signal=>{
    const params=new URLSearchParams({q,limit:"30"});if(before)params.set("before",String(before));
    const page=await request<Page>("?"+params.toString(),signal);
    if(!Array.isArray(page.items))throw Error("Список недоступен.");
    setListing(page);setApplied(q);reset();
  });
  useEffect(()=>{active.current=true;auth.current=readMaxInitData();load("");return()=>{active.current=false;controller.current?.abort();controller.current=null;lock.current=false;};},[api,actor]);
  const choose=(row:Account)=>{setSelected(row);setReason(row.blocked?"resolved":"");setConfirm(false);setAudit(null);setNotice("");setError("");};
  const save=()=>void run(async signal=>{
    if(!selected||!confirm||!reason||selected.protected||selected.id===actor)return;
    const updated=await request<{id:number;blocked:boolean;access_revision:number}>("/"+selected.id+"/access",signal,{blocked:!selected.blocked,expected_revision:selected.access_revision,reason});
    if(updated.id!==selected.id||updated.blocked===selected.blocked||updated.access_revision!==selected.access_revision+1)throw Error("Обновите список для сверки статуса.");
    const row={...selected,...updated};setListing(current=>current?{...current,items:current.items.map(item=>item.id===row.id?row:item)}:current);choose(row);setNotice("Статус доступа изменён. Баланс и ранее принятые задачи не изменены.");
  });
  return <div className="lilac-page"><header className="lilac-title"><p>Управление APIX MAX</p><h1>Пользователи MAX</h1><span>Только учётные записи отдельного MAX-бота.</span></header>
    <section className="lilac-panel grid gap-2"><form onSubmit={e=>{e.preventDefault();load(query.trim());}} className="grid gap-2"><label>Поиск по ID, имени или @username<input className="block rounded-lg border bg-background p-2 w-full" aria-label="Поиск пользователей MAX" value={query} maxLength={128} disabled={busy} onChange={e=>setQuery(e.target.value)}/></label>
      <Button type="submit" disabled={busy}>Найти пользователей</Button></form>
      {listing?.items.map(row=><Button variant="outline" className="whitespace-normal h-auto text-left" key={row.id} disabled={busy} onClick={()=>choose(row)}>{row.name||row.username||"Пользователь"} · ID {row.max_user_id} · {row.blocked?"Ограничен":"Активен"}</Button>)}
      {listing&&!listing.items.length&&<p>Пользователи не найдены.</p>}
      <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={()=>load(applied)}>К началу списка</Button>{!!listing?.next_before&&<Button variant="outline" disabled={busy} onClick={()=>load(applied,listing.next_before!)}>Следующая страница</Button>}</div>
    </section>
    {selected&&<section className="lilac-panel grid gap-2"><h2>{selected.name||"Пользователь"} · {selected.max_user_id}</h2><p>{selected.username?"@"+selected.username:"Без username"} · {selected.blocked?"Доступ ограничен":"Доступ открыт"} · версия {selected.access_revision}</p>
      <p>Баланс {exactMoney(selected.credits_minor)} кредитов · резерв {exactMoney(selected.held_minor)} · долг {exactMoney(selected.credit_debt_minor)}</p>
      <p>Подтверждённые пополнения за вычетом возвратов: {exactMoney(selected.net_paid_rub_minor)} ₽</p>
      <p>Задач: {Object.values(selected.generation_counts||{}).reduce((a,b)=>a+b,0)} · готово: {selected.generation_counts?.done||0} · на сверке: {selected.generation_counts?.unknown||0}</p>
      {selected.protected||selected.id===actor?<p>Служебную учётную запись нельзя ограничить здесь.</p>:<>
        <label>Причина<select className="block rounded-lg border bg-background p-2 w-full" aria-label="Причина изменения доступа" value={reason} disabled={busy||confirm} onChange={e=>setReason(e.target.value)}><option value="">Выберите причину</option>{Object.entries(reasons).filter(([key])=>selected.blocked?key==="resolved":key!=="resolved").map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
        {!confirm?<Button variant="outline" disabled={busy||!reason} onClick={()=>setConfirm(true)}>{selected.blocked?"Снять ограничение":"Ограничить доступ"}</Button>:<div className="grid gap-2 border rounded-lg p-2"><p>{selected.blocked?"Снять ограничение":"Ограничить доступ"} пользователя {selected.max_user_id}? Ранее принятые задачи и деньги не изменятся.</p><Button disabled={busy} onClick={save}>Подтвердить изменение доступа</Button><Button variant="outline" disabled={busy} onClick={()=>setConfirm(false)}>Отмена</Button></div>}
      </>}
      <Button variant="outline" disabled={busy} onClick={()=>void run(async signal=>{const rows=await request<Event[]>("/"+selected.id+"/audit",signal);if(!Array.isArray(rows))throw Error("История недоступна.");setAudit(rows);})}>История доступа</Button>
      {audit&&(!audit.length?<p>Изменений нет.</p>:audit.map(row=><p key={row.revision} className="text-sm">Версия {row.revision}: {row.after_blocked?"Ограничен":"Разблокирован"} · {reasons[row.reason]||row.reason} · админ #{row.actor_id} · {row.created_at}</p>))}
    </section>}
    {busy&&<p role="status">Загрузка…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
  </div>;
}
