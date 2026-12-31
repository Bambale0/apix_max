import {useEffect,useRef,useState} from "react";
import {ApiError,type MiniAppApi} from "@/lib/api";
import {maxBridge,openExternalUrl,readMaxInitData} from "@/lib/max";

type Plan={plan_key:string;label:string;price_rub_minor:number;credits:string};
type Invoice={id:string;invoice_id:string|null;state:string;plan_key:string;price_rub_minor:number;credits:string;refunded_rub_minor:number;expires_at_unix:number;checkout_url:string|null;error_code:string|null};
const active=(v:Invoice|null)=>!!v&&["quoted","admitting","pending","creating","unknown","awaiting","review"].includes(v.state);
const labels:Record<string,string>={quoted:"Оплата",admitting:"Создаём счёт",pending:"Счёт в очереди",creating:"Создаём счёт",unknown:"Статус платежа проверяется. Не оплачивайте повторно.",awaiting:"Ожидает оплаты",paid:"Оплата подтверждена",refunded:"Возврат подтверждён",failed:"Оплата не прошла",review:"Платёж требует сверки",rejected:"Не удалось создать счёт",expired:"Срок счёта истёк",cancelled:"Сумма изменена"};
const rub=(minor:number)=>(minor/100).toLocaleString("ru-RU",{minimumFractionDigits:minor%100?2:0,maximumFractionDigits:2});
function safeLink(v:Invoice|null){
  if(v?.state!=="awaiting"||!v.checkout_url)return null;
  try{const u=new URL(v.checkout_url);return u.protocol==="https:"&&!u.username&&!u.password&&!u.port&&!u.hash?u.href:null;}catch{return null;}
}
export function CanonicalPayment({api,onPaid}:{api:MiniAppApi;onPaid:()=>void}){
  const [plans,setPlans]=useState<Plan[]>([]),[invoice,setInvoice]=useState<Invoice|null>(null),[history,setHistory]=useState<Invoice[]>([]);
  const [email,setEmail]=useState(""),[busy,setBusy]=useState(false),[ready,setReady]=useState(false),[choose,setChoose]=useState(false),[error,setError]=useState("");
  const invoiceRef=useRef<Invoice|null>(null),auth=useRef(""),alive=useRef(false),lock=useRef(false),controller=useRef<AbortController|null>(null),autoIntent=useRef(""),paid=useRef(""),initialized=useRef(false),plansLoaded=useRef(false);
  const safe=()=>alive.current&&!!auth.current&&readMaxInitData()===auth.current;
  const adopt=(v:Invoice|null)=>{
    if(!safe())return;invoiceRef.current=v;setInvoice(v);
    if(v&&v.state!=="quoted"){setEmail("");setChoose(false);}
    if(v&&autoIntent.current===v.id){
      const link=safeLink(v);
      if(!active(v))autoIntent.current="";
      else if(link&&document.visibilityState==="visible"&&maxBridge()?.openLink){
        autoIntent.current="";
        try{void Promise.resolve(maxBridge()?.openLink?.(link)).catch(()=>undefined);}catch{/* Explicit same-invoice link remains. */}
      }
    }
    if(v?.state==="paid"&&paid.current!==v.id){paid.current=v.id;onPaid();}
  };
  const request=<T,>(path:string,signal:AbortSignal,body?:unknown)=>api.request<T>("/canonical/payments"+path,{method:body===undefined?"GET":"POST",cache:"no-store",redirect:"error",...(body===undefined?{}:{body:JSON.stringify(body)})},signal);
  const run=async(fn:(signal:AbortSignal)=>Promise<void>,quiet=false)=>{
    if(!safe()||lock.current)return;lock.current=true;const c=new AbortController();controller.current=c;if(!quiet)setBusy(true);setError("");
    try{await fn(c.signal);}catch(cause){if(safe()&&!c.signal.aborted){if(invoiceRef.current?.checkout_url)adopt({...invoiceRef.current,checkout_url:null});setError(cause instanceof ApiError&&cause.status===409?"Есть незавершённый счёт или изменились условия. Новый счёт не создаётся.":"Пополнение пока недоступно. Статус проверяется без повторного создания счёта.");}}
    finally{if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const loadHistory=async(signal:AbortSignal)=>{const list=await request<Invoice[]>("/history",signal);if(safe())setHistory(list);};
  const loadPlans=async(signal:AbortSignal)=>{const available=(await request<{items:Plan[]}>("/plans",signal)).items;if(safe()){setPlans(available);plansLoaded.current=true;}return available;};
  const refresh=async(signal:AbortSignal)=>{
    const current=await request<Invoice|null>("/active",signal);
    if(current)adopt(current);
    else if(active(invoiceRef.current))adopt(await request<Invoice>("/"+encodeURIComponent(invoiceRef.current!.id),signal));
    else if(invoiceRef.current?.state==="paid")adopt(await request<Invoice>("/"+encodeURIComponent(invoiceRef.current.id),signal));
    if(!active(invoiceRef.current)){await loadHistory(signal);if(initialized.current&&!plansLoaded.current)await loadPlans(signal);}
  };
  const selectPlan=async(plan:Plan,signal:AbortSignal)=>{
    if(active(invoiceRef.current)&&invoiceRef.current!.state!=="quoted")return;
    const value=await request<Invoice>("/quote",signal,{plan_key:plan.plan_key});
    if(!safe())return;
    adopt(value);setChoose(false);
    if(value.price_rub_minor!==plan.price_rub_minor||value.credits!==plan.credits)setError("Условия изменились. Проверьте сумму перед оплатой.");
  };
  useEffect(()=>{
    alive.current=true;auth.current=readMaxInitData();initialized.current=false;plansLoaded.current=false;setReady(false);
    const initialize=async(signal:AbortSignal)=>{
      await refresh(signal);
      // An existing unresolved invoice always wins over a fresh native plan.
      if(!active(invoiceRef.current)||invoiceRef.current?.state==="quoted"){
        const available=await loadPlans(signal);if(!safe())return;
        const start=new URLSearchParams(auth.current).get("start_param")||"";
        if(start.startsWith("canonical_pay_")&&!active(invoiceRef.current)){
          const plan=available.find(p=>p.plan_key===start.slice("canonical_pay_".length));if(plan)await selectPlan(plan,signal);
        }
      }
      initialized.current=true;setReady(true);
    };
    void run(initialize);
    const timer=window.setInterval(()=>{if(document.visibilityState==="visible")void run(initialized.current?refresh:initialize,true);},5000);
    return()=>{alive.current=false;controller.current?.abort();controller.current=null;lock.current=false;autoIntent.current="";window.clearInterval(timer);};
  },[api]);
  const confirm=()=>void run(async signal=>{
    const v=invoiceRef.current;if(!v||v.state!=="quoted")return;
    const address=email.trim();
    if(address.length>64||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address)||!/^[\x21-\x7e]+$/.test(address)){setError("Укажите корректный email для чека.");return;}
    autoIntent.current=v.id;
    try{adopt(await request<Invoice>("/"+encodeURIComponent(v.id)+"/admit",signal,{receipt_email:address}));}
    catch{if(safe())await refresh(signal);}
  });
  const link=safeLink(invoice),showPlans=!active(invoice)||invoice?.state==="quoted"&&choose;
  return <section className="rounded-xl border p-4 grid gap-3">
    <h2 className="font-semibold">Пополнить общий баланс</h2>
    {showPlans&&<>{!ready?<p>Проверяем доступность пополнения…</p>:plans.length===0?<p>Пополнение пока недоступно.</p>:<div className="grid gap-2 min-[430px]:grid-cols-2">{plans.map(plan=><button type="button" className="rounded-lg border p-3 text-left" key={plan.plan_key} disabled={busy} onClick={()=>void run(signal=>selectPlan(plan,signal))}><b>{plan.credits} кр.</b><br/>{rub(plan.price_rub_minor)} ₽</button>)}</div>}</>}
    {invoice?.state==="quoted"&&!choose&&<section className="grid gap-2"><h3 className="font-semibold">Оплата {rub(invoice.price_rub_minor)} ₽</h3><p>{invoice.credits} кредитов · Карта / СБП</p><label htmlFor="canonical-receipt-email">Email для чека</label><input id="canonical-receipt-email" className="rounded-lg border p-2" type="email" autoComplete="email" maxLength={64} value={email} onChange={event=>setEmail(event.target.value)} disabled={busy}/><button className="rounded-lg border p-3" disabled={busy||!email.trim()} onClick={confirm}>Оплатить {rub(invoice.price_rub_minor)} ₽</button><button className="text-sm underline" disabled={busy} onClick={()=>setChoose(true)}>Выбрать другой пакет</button></section>}
    {invoice&&invoice.state!=="quoted"&&<section className="rounded-lg border p-3 grid gap-2" role="status"><h3>{labels[invoice.state]||"Статус проверяется"}</h3><p>{invoice.credits} кредитов · {rub(invoice.price_rub_minor)} ₽</p>
      {link&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>{if(safe()){const fresh=safeLink(invoiceRef.current);if(fresh)openExternalUrl(fresh);}}}>Перейти к оплате</button>}
      {invoice.refunded_rub_minor>0&&<p>Возвращено: {rub(invoice.refunded_rub_minor)} ₽</p>}
    </section>}
    {!active(invoice)&&history.length>0&&<details><summary>История пополнений</summary>{history.map(row=><p key={row.id}>{labels[row.state]||"Статус проверяется"} · {rub(row.price_rub_minor)} ₽</p>)}</details>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
