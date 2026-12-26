import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";

type Totals={gross_minor:string;refund_minor:string;net_minor:string;paid_count:number;refund_count:number};
type Report={days:number;timezone:"Europe/Moscow";start_utc:string;end_utc:string;totals:Totals;methods:(Totals&{method:string})[];
  payment_review:{unverified_paid_count:number;unverified_refund_count:number;refund_ledger_mismatch_count:number;pending_created_count:number;unknown_created_count:number;invoice_review_created_count:number;unresolved_notice_received_count:number};
  usage:{captured_count:number;captured_credits_minor:string;sponsored_count:number;unverified_completed_count:number};profit_available:false};
export const minorMoney=(value:string)=>{if(typeof value!=="string"||!/^-?\d{1,40}$/.test(value))return "—";const n=BigInt(value),abs=n<0n?-n:n;return `${n<0n?"−":""}${(abs/100n).toLocaleString("ru-RU")},${(abs%100n).toString().padStart(2,"0")}`;};
const labels:Record<string,string>={lava:"Lava",tbank:"Т-Банк"};
const period=(value:string)=>new Intl.DateTimeFormat("ru-RU",{timeZone:"Europe/Moscow",dateStyle:"short",timeStyle:"short"}).format(new Date(value));
function TotalsView({t}:{t:Totals}){return <div className="grid grid-cols-2 gap-2"><div className="border rounded-lg p-2"><p>Поступления</p><strong>{minorMoney(t.gross_minor)} ₽</strong><p>{t.paid_count} оплат</p></div><div className="border rounded-lg p-2"><p>Возвраты</p><strong>{minorMoney(t.refund_minor)} ₽</strong><p>{t.refund_count} подтверждений</p></div><div className="border rounded-lg p-2 col-span-2"><p>Чистые поступления</p><strong>{minorMoney(t.net_minor)} ₽</strong></div></div>;}

export function NativeFinanceAdmin({api,actor}:{api:MiniAppApi;actor:number}){
  const [days,setDays]=useState(1),[report,setReport]=useState<Report|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const active=useRef(false),auth=useRef(""),ctrl=useRef<AbortController|null>(null);
  const safe=()=>active.current&&readStudioActor()===actor&&!!auth.current&&readMaxInitData()===auth.current;
  const load=(d:number)=>void(async()=>{
    if(!safe()||ctrl.current)return;setDays(d);setReport(null);setBusy(true);setError("");const c=new AbortController();ctrl.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{const r=await api.request<Report>(`/max-admin/finance?days=${d}`,{method:"GET",cache:"no-store",redirect:"error"},c.signal);
      if(!safe()||c.signal.aborted)return;if(r.days!==d||r.timezone!=="Europe/Moscow"||r.profit_available!==false||!r.totals||!Array.isArray(r.methods)||!r.payment_review||!r.usage||!Number.isFinite(Date.parse(r.start_utc))||!Number.isFinite(Date.parse(r.end_utc)))throw Error("Отчёт недоступен.");setReport(r);
    }catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось загрузить отчёт.");}
    finally{window.clearTimeout(timer);if(ctrl.current===c){ctrl.current=null;if(safe())setBusy(false);}}
  })();
  useEffect(()=>{active.current=true;auth.current=readMaxInitData();load(1);return()=>{active.current=false;ctrl.current?.abort();ctrl.current=null;};},[api,actor]);
  return <div className="lilac-page"><header className="lilac-title"><p>Управление APIX MAX</p><h1>Финансы</h1><span>Только подтверждённые денежные поступления и возвраты. МСК.</span></header>
    <section className="lilac-panel grid gap-2"><div className="flex flex-wrap gap-2">{[[1,"Сегодня"],[7,"7 дней"],[30,"30 дней"]].map(([n,label])=><Button key={n} variant={days===n?"default":"outline"} disabled={busy} onClick={()=>load(Number(n))}>{label}</Button>)}<Button variant="outline" disabled={busy} onClick={()=>load(days)}>Обновить</Button></div>
      {report&&<><p className="text-sm">{period(report.start_utc)} – {period(report.end_utc)} МСК</p><TotalsView t={report.totals}/><p className="text-sm">Возвраты учитываются по дате подтверждения, а не дате оплаты. Это не прибыль.</p></>}
    </section>
    {report&&<><section className="lilac-panel grid gap-2"><h2>По способу оплаты</h2>{report.methods.map(t=><div key={t.method}><h3>{labels[t.method]||"Другой способ"}</h3><TotalsView t={t}/></div>)}</section>
      <section className="lilac-panel grid gap-2"><h2>Требуют сверки</h2><p>Неподтверждённые оплаты: {report.payment_review.unverified_paid_count}</p><p>Неподтверждённые возвраты: {report.payment_review.unverified_refund_count} · расхождения учёта по оплатам периода: {report.payment_review.refund_ledger_mismatch_count}</p><p>Созданные в периоде, ожидают: {report.payment_review.pending_created_count} · неизвестный исход: {report.payment_review.unknown_created_count}</p><p>Счета с пометкой сверки (созданы в периоде): {report.payment_review.invoice_review_created_count} · неразрешённые уведомления (получены в периоде): {report.payment_review.unresolved_notice_received_count}</p></section>
      <section className="lilac-panel grid gap-2"><h2>Использование кредитов</h2><p>Подтверждённое списание: {minorMoney(report.usage.captured_credits_minor)} кредитов · {report.usage.captured_count} задач</p><p>Бесплатные: {report.usage.sponsored_count} · без точного учёта: {report.usage.unverified_completed_count}</p><p>Себестоимость поставщиков и прибыль не подтверждены. Бонусы, ручные начисления и обмен кредитов не являются оплатой.</p></section></>}
    {busy&&<p role="status">Загрузка…</p>}{error&&<p role="alert">{error}</p>}
  </div>;
}
