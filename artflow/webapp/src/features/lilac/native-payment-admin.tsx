import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {exactMoney} from "@/lib/max-payments";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";

type Plan={plan_key:string;label:string;credits_minor:number;price_rub_minor:number;plan_revision:number;binding_revision:number;plan_enabled:boolean;binding_enabled:boolean;offer_id:string|null;product_name:string|null;offer_name:string|null;merchant_ref:string|null};
type Listing={merchant_ref:string;activation_allowed:boolean;plans:Plan[]};
type Draft={credits:string;rubles:string;offer:string;product:string;name:string;enabled:boolean};
function amount(minor:number){return (minor/100).toFixed(2);}
function minor(value:string) {
  const match=/^(\d{1,10})(?:[.,](\d{1,2}))?$/.exec(value.trim());
  if(!match)throw Error("Введите сумму с точностью до двух знаков.");
  const n=Number(match[1])*100+Number((match[2]||"").padEnd(2,"0"));
  if(!Number.isSafeInteger(n)||n<1||n>1e12)throw Error("Недопустимая сумма.");
  return n;
}
export function NativePaymentAdmin({api,actor,provider="lava"}:{api:MiniAppApi;actor:number;provider?:"lava"|"tbank"}){
  const path=provider==="tbank"?"/max-admin/tbank":"/max-admin/payments";
  const [listing,setListing]=useState<Listing|null>(null),[selected,setSelected]=useState<Plan|null>(null),[draft,setDraft]=useState<Draft|null>(null);
  const [error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false),[audit,setAudit]=useState<{revision:number;created_at:string}[]>([]);
  const lock=useRef(false),active=useRef(false),auth=useRef(""),controller=useRef<AbortController|null>(null);
  const safe=()=>active.current&&readStudioActor()===actor&&auth.current===readMaxInitData()&&!!auth.current;
  const request=async<T,>(path:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>(path,{method:body?"PATCH":"GET",redirect:"error",cache:"no-store",...(body?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось сохранить настройки.");}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const load=()=>void run(async signal=>{const data=await request<Listing>(path,signal);if(!Array.isArray(data.plans))throw Error("Настройки недоступны.");setListing(data);setSelected(null);setDraft(null);setAudit([]);});
  useEffect(()=>{active.current=true;auth.current=readMaxInitData();load();return()=>{active.current=false;controller.current?.abort();controller.current=null;lock.current=false;};},[api,actor,provider]);
  const choose=(row:Plan)=>{setSelected(row);setDraft({credits:amount(row.credits_minor),rubles:amount(row.price_rub_minor),offer:row.offer_id||"",product:row.product_name||"",name:row.offer_name||"",enabled:row.plan_enabled&&row.binding_enabled});setAudit([]);setError("");setNotice("");};
  const save=()=>void run(async signal=>{
    if(!draft||!selected||!listing)return;
    const updated=await request<Plan>(path+"/"+encodeURIComponent(selected.plan_key),signal,{
      expected_plan_revision:selected.plan_revision,expected_binding_revision:selected.binding_revision,credits_minor:minor(draft.credits),price_rub_minor:minor(draft.rubles),
      offer_id:draft.offer.trim(),product_name:draft.product.trim(),offer_name:draft.name.trim(),enabled:draft.enabled,
    });
    setListing({...listing,plans:listing.plans.map(row=>row.plan_key===updated.plan_key?updated:row)});choose(updated);setNotice("Настройки сохранены. Уже созданные счета не изменены.");
  });
  const input=(key:keyof Omit<Draft,"enabled">,label:string)=>draft&&<label className="grid gap-1 text-sm">{label}<input className="rounded-lg border bg-background p-2 text-base" value={draft[key]} onChange={e=>setDraft({...draft,[key]:e.target.value})} disabled={busy}/></label>;
  return <section className="lilac-panel grid gap-3"><h2>{provider==="tbank"?"Настройки Т-Банка":"Настройки пополнений MAX"}</h2>
    <p>Пакеты и привязка предложения. Ключи и данные покупателей здесь не отображаются.</p>
    {listing&&<><p>Мерчант: {listing.merchant_ref} · {listing.activation_allowed?"Активация разрешена конфигурацией":"Активация закрыта"}</p>
      <div className="grid gap-2 min-[430px]:grid-cols-2">{listing.plans.map(row=><Button variant="outline" key={row.plan_key} disabled={busy} onClick={()=>choose(row)} className="whitespace-normal h-auto">{row.label} · {exactMoney(row.price_rub_minor)} ₽ · {row.plan_enabled&&row.binding_enabled?"Вкл":"Выкл"}</Button>)}</div></>}
    {selected&&draft&&<div className="grid gap-2 border rounded-lg p-3"><h3 className="font-semibold">{selected.label}</h3>
      {input("credits","Кредиты")}{input("rubles","Цена, ₽")}{input("offer",provider==="tbank"?"Локальный UUID привязки":"UUID предложения Lava.TOP")}{input("product",provider==="tbank"?"Наименование в чеке":"Название продукта")}{input("name",provider==="tbank"?"Название пакета в привязке":"Название предложения")}
      <label className="flex items-center gap-2"><input type="checkbox" checked={draft.enabled} disabled={busy||(!listing?.activation_allowed&&!draft.enabled)} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/> Разрешить эту оплату</label>
      <Button disabled={busy||!draft.offer||!draft.product||!draft.name||(draft.enabled&&!listing?.activation_allowed)} onClick={save}>Сохранить настройки</Button>
      <Button variant="outline" disabled={busy} onClick={()=>void run(async signal=>{const rows=await request<{revision:number;created_at:string}[]>(path+"/"+encodeURIComponent(selected.plan_key)+"/audit",signal);setAudit(rows);})}>История изменений</Button>
      {audit.map(row=><p className="text-xs" key={row.revision}>Версия {row.revision} · {row.created_at}</p>)}
    </div>}
    <Button variant="outline" disabled={busy} onClick={load}>Обновить настройки</Button>
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
  </section>;
}
