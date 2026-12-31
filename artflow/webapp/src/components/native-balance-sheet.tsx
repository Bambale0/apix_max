import {useEffect,useRef,useState} from "react";
import {Sheet} from "@/components/ui/sheet";
import {Button} from "@/components/ui/button";
import {ApiError,type MiniAppApi} from "@/lib/api";
import {maxBridge,openExternalUrl,readMaxInitData} from "@/lib/max";
import {revokePaymentAccess} from "@/lib/topup-recovery";
import {readStudioActor} from "@/lib/studio-balance";
import {checkoutLink,claimIntent,clearIntent,exactMoney,readIntent,readInvoice,readQuote,type PaymentInvoice,type PaymentQuote} from "@/lib/max-payments";
import type {UserProfile} from "@/lib/types";
const labels:Record<PaymentInvoice["status"],string>={pending_create:"Счёт в очереди на создание",creating:"Создаём счёт",awaiting_payment:"Ожидает оплаты",unknown_create:"Создание счёта проверяется. Не оплачивайте повторно.",unknown_payment:"Статус платежа проверяется. Не оплачивайте повторно.",paid:"Оплата подтверждена",refunded:"Платёж полностью возвращён",failed:"Оплата не прошла",cancelled:"Счёт отменён",expired:"Неотправленный счёт просрочен"};
type Props={open:boolean;user:UserProfile;api:MiniAppApi;launchSelection?:string;onOpenChange:(open:boolean)=>void;onPaid:()=>void;onHistory:()=>void};
export function NativeBalanceSheet({open,user,api,launchSelection,onOpenChange,onPaid,onHistory}:Props){
  const actor=user.id;
  const [plans,setPlans]=useState<PaymentQuote[]>([]),[invoice,setInvoice]=useState<PaymentInvoice|null>(null);
  const [quote,setQuote]=useState<PaymentQuote|null>(null),[email,setEmail]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false),[ready,setReady]=useState(false);
  const alive=useRef(false),initialized=useRef(false),lock=useRef(false),controller=useRef<AbortController|null>(null),paid=useRef("");
  const auth=useRef("");const invoiceRef=useRef<PaymentInvoice|null>(null),autoCheckout=useRef(""),resumeCheckout=useRef("");
  const safe=()=>alive.current&&readStudioActor()===actor&&!!auth.current&&readMaxInitData()===auth.current;
  const adopt=(value:PaymentInvoice)=>{
    if(!safe())return;invoiceRef.current=value;setInvoice(value);setQuote(null);setEmail("");
    // Automatic handoff is scoped to the invoice just explicitly confirmed in
    // this live sheet; never open a historical/recovered/foreign invoice.
    if(autoCheckout.current===value.id){
      const verified=checkoutLink(value);
      if(!value.active)autoCheckout.current="";
      else if(verified&&document.visibilityState==="visible"&&maxBridge()?.openLink){
        autoCheckout.current="";
        try{void Promise.resolve(maxBridge()?.openLink?.(verified)).catch(()=>undefined);}catch{/* The explicit payment button remains available. */}
      }
    }
    if(value.status==="paid"&&paid.current!==value.id){paid.current=value.id;onPaid();}
  };
  const request=async<T,>(path:string,method="GET",body?:unknown,signal?:AbortSignal)=>{
    if(!safe())throw Error("Сессия MAX изменилась.");
    const result=await api.request<T>(path,{method,redirect:"error",cache:"no-store",...(body===undefined?{}:{body:JSON.stringify(body)})},signal);
    if(!safe())throw Error("Сессия MAX изменилась.");
    return result;
  };
  const lookup=async(key:string,signal:AbortSignal)=>{
    try{return readInvoice(await request("/payments/intents/"+encodeURIComponent(key),"GET",undefined,signal));}
    catch(e){if(e instanceof ApiError&&e.status===404)return null;throw e;}
  };
  const refresh=async(signal:AbortSignal)=>{
    const storage=window.localStorage; const key=readIntent(storage,actor);
    const active=await request<unknown>("/payments/active","GET",undefined,signal);
    if(active!==null){const value=readInvoice(active);if(resumeCheckout.current===value.id){resumeCheckout.current="";autoCheckout.current=value.id;}else resumeCheckout.current="";adopt(value);return;}
    if(key){
      const known=await lookup(key,signal);
      if(known){adopt(known);if(!known.active)clearIntent(storage,actor,key);return;}
      // A missing lookup is NOT proof that the original POST did not reach the server.
      // Keep the key and reuse only on an explicit confirmation.
      setError("Предыдущая попытка не найдена. При подтверждении будет использован тот же номер счёта.");
    }
    const current=invoiceRef.current;
    if(current?.active)adopt(readInvoice(await request("/payments/invoices/"+current.id,"GET",undefined,signal)));
  };
  const operation=async(fn:(signal:AbortSignal)=>Promise<void>,quiet=false)=>{
    if(!safe()||lock.current)return;
    lock.current=true;if(!quiet)setBusy(true);
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}
    catch(e){if(safe()){if(e instanceof ApiError&&[401,403].includes(e.status)){revokePaymentAccess(actor);return;}setError(e instanceof Error&&e.name!=="AbortError"?e.message:"Не удалось проверить счёт. Проверка продолжится автоматически.");}}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  useEffect(()=>{
    if(!open)return;
    alive.current=true;initialized.current=false;auth.current=readMaxInitData();setReady(false);setError("");setQuote(null);setEmail("");setBusy(false);
    // Only an explicit native continue-payment launch can resume an existing
    // checkout automatically. A regular balance sheet never auto-opens it.
    resumeCheckout.current=launchSelection?.startsWith("checkout_")&&new URLSearchParams(auth.current).get("start_param")===launchSelection?launchSelection.slice(9):"";
    const initialize=async(signal:AbortSignal)=>{
      const list=await request<unknown>("/plans","GET",undefined,signal);
      if(!Array.isArray(list))throw Error("Пакеты недоступны.");
      const available=list.map(readQuote);setPlans(available);await refresh(signal);
      if(!safe())return;
      if(launchSelection&&!launchSelection.startsWith("checkout_")&&!invoiceRef.current?.active){
        const selected=available.find(p=>p.provider+"_"+p.plan_key===launchSelection);
        if(selected){
          const fresh=readQuote(await request("/payments/quote","POST",{plan_key:selected.plan_key,provider:selected.provider},signal));
          if(fresh.provider!==selected.provider||fresh.plan_key!==selected.plan_key)throw Error("Пакет недоступен.");
          setQuote(fresh);
          if(fresh.quote!==selected.quote)setError("Условия изменились. Проверьте обновлённую цену.");
        }else setError("Выбранный пакет недоступен. Выберите другой.");
      }
      initialized.current=true;setReady(true);
    };
    void operation(initialize);
    const timer=window.setInterval(()=>{if(document.visibilityState==="visible")void operation(initialized.current?refresh:initialize,true);},5000);
    return()=>{alive.current=false;autoCheckout.current="";resumeCheckout.current="";controller.current?.abort();controller.current=null;lock.current=false;window.clearInterval(timer);};
  },[open,actor,api,launchSelection]);
  const selectPlan=(p:PaymentQuote)=>void operation(async signal=>{
    setError("");const fresh=readQuote(await request("/payments/quote","POST",{plan_key:p.plan_key,provider:p.provider},signal));
    if(fresh.provider!==p.provider||fresh.plan_key!==p.plan_key)throw Error("Пакет недоступен.");
    if(fresh.quote!==p.quote){setPlans(rows=>rows.map(row=>row.plan_key===p.plan_key&&row.provider===p.provider?fresh:row));setError("Условия изменились. Проверьте обновлённую цену.");}
    setQuote(fresh);
  });
  const confirm=()=>void operation(async signal=>{
    if(!quote||invoiceRef.current?.active)return;
    if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())||email.length>(quote.provider==="tbank"?64:254)){setError("Укажите корректный email.");return;}
    setError("");const storage=window.localStorage,key=claimIntent(storage,actor);
    try{
      const data=readInvoice(await request("/payments/invoices","POST",{plan_key:quote.plan_key,provider:quote.provider,quote:quote.quote,price_rub_minor:quote.price_rub_minor,credits_minor:quote.credits_minor,email:email.trim(),request_key:key},signal));
      if(safe()&&data.active)autoCheckout.current=data.id;
      adopt(data);if(!data.active)clearIntent(storage,actor,key);
    }catch(e){
      if(safe()){await refresh(signal);if(invoiceRef.current?.active)return;}
      throw e;
    }
  });
  const link=invoice?checkoutLink(invoice):null;
  return <Sheet balanceSheet title="Баланс" description={exactMoney(Math.round(user.credits*100))+" 💋"} open={open} onOpenChange={onOpenChange}>
    <div className="grid gap-3">
      {!!user.credit_debt_minor&&<p role="status">Долг после возврата: {exactMoney(user.credit_debt_minor)} 💋. Новые начисления сначала погасят его.</p>}
      {invoice&&<section className="rounded-xl border p-3 grid gap-2" role="status"><h3 className="font-semibold">{labels[invoice.status]}</h3><p>{exactMoney(invoice.credits_minor)} 💋 · {exactMoney(invoice.price_rub_minor)} ₽</p>
      {!!invoice.refunded_minor&&<p>Возвращено: {exactMoney(invoice.refunded_minor)} ₽</p>}
      {invoice.refund_review&&<p className="text-xs">Возврат требует сверки.</p>}
      {link&&<Button disabled={busy} onClick={()=>{if(safe()&&invoiceRef.current){const verified=checkoutLink(invoiceRef.current);if(verified)openExternalUrl(verified);}}}>Перейти к оплате</Button>}
      {invoice.active&&!link&&invoice.status!=="pending_create"&&<p className="text-xs">Новый счёт недоступен до подтверждения текущего.</p>}
      </section>}
      {(!invoice?.active)&&<>{!quote&&<><h3 className="font-semibold">Пополнить баланс</h3>{!ready?<p>Проверяем доступность пополнения…</p>:plans.length===0?<p>Пополнение пока недоступно.</p>:<div className="grid gap-2 min-[430px]:grid-cols-2">{plans.map(p=><button type="button" className="rounded-xl border p-3 text-left" key={p.provider+":"+p.plan_key} disabled={busy} onClick={()=>selectPlan(p)}><b>{exactMoney(p.credits_minor)} 💋</b><br/>{exactMoney(p.price_rub_minor)} ₽<br/><span className="text-xs">{new Set(plans.map(row=>row.provider)).size>1?`Карта / СБП · Способ ${p.provider==="lava"?1:2}`:"Карта / СБП"}</span></button>)}</div>}</>}
      {quote&&<section className="rounded-xl border p-3 grid gap-2"><h3 className="font-semibold">Оплата</h3><p>{exactMoney(quote.credits_minor)} 💋 за {exactMoney(quote.price_rub_minor)} ₽ · Карта / СБП</p><label htmlFor="max-payment-email">Email для чека</label><input id="max-payment-email" className="rounded-lg border bg-background p-2 text-base" type="email" autoComplete="email" value={email} onChange={e=>setEmail(e.target.value)} maxLength={quote.provider==="tbank"?64:254} disabled={busy}/><Button disabled={busy||!ready||!email.trim()} onClick={confirm}>Оплатить {exactMoney(quote.price_rub_minor)} ₽</Button><p className="text-xs text-muted-foreground">После подготовки счёта перейдите к защищённой форме оплаты. Баланс пополнится автоматически после подтверждения.</p></section>}
      </>}
       {!invoice?.active&&!quote&&<Button variant="outline" disabled={busy} onClick={()=>{if(safe())onHistory();}}>{(user.payment_admin||user.tbank_payment_admin)?"История платежей и настройки":"История платежей"}</Button>}
      {error&&<p role="alert" className="text-sm break-words">{error}</p>}
    </div>
  </Sheet>;
}
