import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import {exactMoney} from "@/lib/max-payments";

type Intent={id:string;request_key:string;target_max_id:string;target_id:number;target_name:string;delta_minor:number;reason:string;funding:"manual_non_cash";before_balance:number;before_debt:number;after_balance:number;after_debt:number;status:"prepared"|"applied"|"expired"|"stale";expires_at:string;applied_at:string|null};
type Pending={key:string;attempted:boolean};
const REASONS={correction:"Корректировка",support:"Поддержка",promotional:"Промо",reversal:"Отмена ручного начисления"};
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
function parseAmount(value:string){const m=/^([+-]?)(\d{1,11})(?:[.,](\d{1,2}))?$/.exec(value.trim());if(!m)throw Error("Введите сумму с точностью до двух знаков.");const n=(Number(m[2])*100+Number((m[3]||"").padEnd(2,"0")))*(m[1]==="-"? -1:1);if(!Number.isSafeInteger(n)||!n||Math.abs(n)>1e12)throw Error("Недопустимая сумма.");return n;}
export function NativeManualCredit({api,actor,preprodOwnerId}:{api:MiniAppApi;actor:number;preprodOwnerId?:string}){
  const [target,setTarget]=useState(preprodOwnerId||""),[delta,setDelta]=useState(""),[reason,setReason]=useState("correction"),[intent,setIntent]=useState<Intent|null>(null),[pending,setPending]=useState<Pending|null>(null),[rows,setRows]=useState<Intent[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const ref=useRef<Pending|null>(null),active=useRef(false),auth=useRef(""),controller=useRef<AbortController|null>(null),lock=useRef(false);
  const storageKey="apix:max:manual-credit:"+actor;
  const safe=()=>active.current&&readStudioActor()===actor&&!!auth.current&&auth.current===readMaxInitData();
  const persist=(p:Pending|null)=>{if(!safe())throw Error("Сессия изменена.");if(p)localStorage.setItem(storageKey,JSON.stringify(p));else localStorage.removeItem(storageKey);ref.current=p;setPending(p);};
  const request=async<T,>(path:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const value=await api.request<T>("/max-admin/manual-credits"+path,{method:body?"POST":"GET",cache:"no-store",redirect:"error",...(body?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return value;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось выполнить операцию.");}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const history=async(signal:AbortSignal)=>{const data=await request<Intent[]>("?limit=30",signal);if(!Array.isArray(data))throw Error("История недоступна.");setRows(data);};
  const accept=(v:Intent,key:string)=>{if(v.request_key!==key||!UUID.test(v.id)||v.funding!=="manual_non_cash"||!["prepared","applied","expired","stale"].includes(v.status))throw Error("Сервер не подтвердил корректировку.");setIntent(v);};
  const lookup=()=>void run(async signal=>{if(!ref.current)return;accept(await request<Intent>("/by-request/"+ref.current.key,signal),ref.current.key);await history(signal);});
  useEffect(()=>{
    active.current=true;auth.current=readMaxInitData();
    try{const raw=localStorage.getItem(storageKey);if(raw){const p=JSON.parse(raw);if(!UUID.test(p.key)||typeof p.attempted!=="boolean")throw Error("Не удалось восстановить ключ корректировки.");ref.current=p;setPending(p);lookup();}else void run(history);}
    catch(e){setError(e instanceof Error?e.message:"Не удалось восстановить корректировку.");}
    return()=>{active.current=false;controller.current?.abort();controller.current=null;lock.current=false;};
  },[api,actor]);
  const preview=()=>void run(async signal=>{
    if(ref.current)return;
    const uid=target.trim();if(!/^[1-9]\d{0,18}$/.test(uid))throw Error("Введите точный MAX ID.");
    const amount=parseAmount(delta),key=crypto.randomUUID();persist({key,attempted:false});
    accept(await request<Intent>("/preview",signal,{target_max_id:uid,delta_minor:amount,reason,request_key:key}),key);
  });
  const confirm=()=>void run(async signal=>{
    if(!intent||intent.status!=="prepared"||!ref.current||intent.request_key!==ref.current.key)return;
    persist({...ref.current,attempted:true});
    const v=await request<Intent>("/"+intent.id+"/confirm",signal,{confirmed:true});accept(v,ref.current.key);
    if(v.status==="applied")setNotice("Корректировка учтена один раз. Не является оплатой.");
    await history(signal);
  });
  const clear=()=>{if(ref.current?.attempted&&(!intent||intent.status==="prepared"))return;persist(null);setIntent(null);setTarget(preprodOwnerId||"");setDelta("");setReason("correction");setNotice("");setError("");};
  return <div className="lilac-page"><header className="lilac-title"><p>Управление APIX MAX · тестовый контур</p><h1>Ручная корректировка кредитов</h1><span>Ручные кредиты не являются оплатой.{preprodOwnerId?" Реальная генерация расходует средства отдельного API-ключа.":""}</span></header>
    {!pending&&<section className="lilac-panel grid gap-2"><form onSubmit={e=>{e.preventDefault();preview();}} className="grid gap-2">
      <label>Точный MAX ID<input aria-label="MAX ID получателя" inputMode="numeric" className="block rounded-lg border p-2 w-full bg-background" value={target} disabled={busy||!!preprodOwnerId} onChange={e=>setTarget(e.target.value)}/></label>
      <label>Изменение кредитов (+ или −)<input aria-label="Сумма корректировки" inputMode="decimal" className="block rounded-lg border p-2 w-full bg-background" value={delta} disabled={busy} onChange={e=>setDelta(e.target.value)} placeholder="10 или -10"/></label>
      <label>Причина<select aria-label="Причина корректировки" className="block rounded-lg border p-2 w-full bg-background" value={reason} disabled={busy} onChange={e=>setReason(e.target.value)}>{Object.entries(REASONS).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label>
      <Button type="submit" disabled={busy||!target.trim()||!delta.trim()}>Рассчитать корректировку</Button>
    </form></section>}
    {pending&&<section className="lilac-panel grid gap-2"><h2>Проверка корректировки</h2>{intent?<><p>{intent.target_name||"Учётная запись"} · MAX ID {intent.target_max_id}</p><p>Изменение: {exactMoney(intent.delta_minor)} кредитов</p><p>Баланс: {exactMoney(intent.before_balance)} → {exactMoney(intent.after_balance)}</p><p>Долг: {exactMoney(intent.before_debt)} → {exactMoney(intent.after_debt)}</p><p>Статус: {intent.status==="applied"?"Учтено":intent.status==="expired"?"Истекло":intent.status==="stale"?"Расчёт устарел — не применён":"Ожидает подтверждения"}</p>{intent.status==="prepared"&&<Button disabled={busy} onClick={confirm}>{pending.attempted?"Проверить и подтвердить ту же операцию":"Подтвердить корректировку"}</Button>}</>:<p>Проверьте ранее рассчитанную корректировку.</p>}
      <Button variant="outline" disabled={busy} onClick={lookup}>Проверить статус корректировки</Button>
      {(!pending.attempted||intent?.status==="applied"||intent?.status==="expired"||intent?.status==="stale")&&<Button variant="outline" disabled={busy} onClick={clear}>{intent?.status==="applied"||intent?.status==="expired"||intent?.status==="stale"?"Новая корректировка":"Отменить расчёт"}</Button>}
    </section>}
    <section className="lilac-panel grid gap-2"><h2>Мои корректировки</h2>{rows.map(row=><p key={row.id}>MAX {row.target_max_id} · {exactMoney(row.delta_minor)} кредитов · {row.status==="applied"?"Учтено":row.status==="expired"?"Истекло":"Расчёт"}</p>)}{!rows.length&&<p>Нет операций.</p>}</section>
    {busy&&<p role="status">Загрузка…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
  </div>;
}
