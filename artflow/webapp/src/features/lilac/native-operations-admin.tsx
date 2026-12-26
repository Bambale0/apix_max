import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import {exactMoney} from "@/lib/max-payments";

type Job={id:number;model:string;kind:string;status:string;catalog_revision:number;created_at:string;claimed_at:string|null;completed_at:string|null;poll_after:string|null;error_code:string|null;has_provider_task:boolean;has_operation:boolean;cost_minor:number;reservation_status:string|null;reservation_minor:number|null;debit_minor:number|null;refund_minor:number|null;ledger_evidence:string;attention:string|null;review_required:boolean};
type Overview={scope:"recent_jobs";sample_limit:number;sample_count:number;status_counts:Record<string,number>;review_count:number;ledger_issue_count:number;matched_held_minor:number;as_of:string};
type Page={items:Job[];next_before:number|null;as_of:string};
type Filters={status:string;kind:string;model:string;job:string};
type Funding={job_id:number;state:string;reason:string;minimum_cash_funded_minor:number|null;cost_minor:number|null;ledger_rows_checked:number;capture_verified:boolean;forward_evidence?:string;payout_authorized:false};
const INITIAL:Filters={status:"",kind:"",model:"",job:""};
const states:Record<string,string>={pending:"В очереди",submitting:"Отправляется",processing:"Обрабатывается",unknown:"Требует сверки",done:"Готово",failed:"Не принято"};
const kinds:Record<string,string>={image:"Фото",video:"Видео",music:"Музыка",analysis:"Анализ",assistant:"Ассистент"};
const attention:Record<string,string>={reconciliation_required:"Неопределённый исход, нужна сверка",submission_overdue:"Отправка дольше контрольного срока",queued_over_5m:"Ожидание более 5 минут",poll_overdue:"Проверка результата просрочена"};
const errors:Record<string,string>={invalid_result:"Некорректный результат",not_accepted:"Не принято",billing_mismatch:"Расхождение подтверждения оплаты",terminal_unverified:"Нет подтверждения окончательного расчёта",outcome_unknown:"Исход неизвестен",submission_interrupted:"Отправка прервана",provider_task_conflict:"Конфликт привязки задачи",unclassified:"Не классифицировано"};
const evidence:Record<string,string>={matched:"Локальный учёт совпадает",not_applicable:"Без денежного списания",missing:"Нет резерва",mismatch:"Расхождение локального учёта"};
const reserves:Record<string,string>={held:"Удержано",captured:"Списано",refunded:"Возвращено"};
const amount=(n:number|null)=>n===null?"—":exactMoney(n);
const fundingLabels:Record<string,string>={review:"Нужна дополнительная проверка",not_applicable:"Не применяется",fully_cash_lower_bound:"Вся стоимость подтверждается консервативной нижней границей",partial_cash_lower_bound:"Подтверждена только часть стоимости",cash_not_proven:"Денежное происхождение не доказано"};
const forwardLabels:Record<string,string>={no_admission_evidence:"Нет доказательства при принятии повтора",capture_pending:"Доказательство при принятии есть, списание не подтверждено",captured_candidate_only:"Доказательство при принятии и списание подтверждены; только кандидат",review:"Доказательство при принятии требует повторной сверки"};
const fundingReasons:Record<string,string>={debt_history_requires_review:"История долга",refund_or_dispute_requires_review:"Возврат или спор",ledger_bound_exceeded:"История превышает предел проверки",invoice_bound_exceeded:"Слишком много счетов для проверки",payment_credit_unverified:"Нет точного подтверждения платежной записи",ledger_balance_mismatch:"История баланса не совпадает",reserve_evidence_mismatch:"Расхождение резерва",capture_not_verified:"Списание не подтверждено",sponsored_zero:"Бесплатная задача",reservation_released:"Резерв возвращён",reserve_evidence_missing:"Отсутствует запись резерва",conservative_shadow:"Консервативная проверка истории"};


export function NativeOperationsAdmin({api,actor}:{api:MiniAppApi;actor:number}){
  const [filters,setFilters]=useState(INITIAL),[applied,setApplied]=useState(INITIAL),[overview,setOverview]=useState<Overview|null>(null),[page,setPage]=useState<Page|null>(null),[selected,setSelected]=useState<Job|null>(null),[funding,setFunding]=useState<Funding|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const active=useRef(false),auth=useRef(""),lock=useRef(false),controller=useRef<AbortController|null>(null);
  const safe=()=>active.current&&readStudioActor()===actor&&!!auth.current&&auth.current===readMaxInitData();
  const request=async<T,>(path:string,signal:AbortSignal)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>("/max-admin/operations"+path,{method:"GET",cache:"no-store",redirect:"error"},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const load=(f:Filters,before?:number)=>void (async()=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setSelected(null);setFunding(null);
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{
      const q=new URLSearchParams({limit:"30"});
      if(f.status)q.set("status",f.status);if(f.kind)q.set("kind",f.kind);if(f.model.trim())q.set("model",f.model.trim());
      if(f.job.trim()){if(!/^\d{1,10}$/.test(f.job.trim())||Number(f.job.trim())<1||Number(f.job.trim())>=2**31)throw Error("Введите номер задачи.");q.set("job_id",f.job.trim());}
      if(before)q.set("before",String(before));
      const [summary,listing]=await Promise.all([request<Overview>("/overview",c.signal),request<Page>("/jobs?"+q.toString(),c.signal)]);
      if(summary.scope!=="recent_jobs"||!Array.isArray(listing.items))throw Error("Очередь недоступна.");
      setOverview(summary);setPage(listing);setApplied(f);
    }catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось загрузить очередь.");}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  })();
  const checkFunding=()=>void (async()=>{
    if(!selected||!safe()||lock.current)return;const id=selected.id;lock.current=true;setBusy(true);setError("");setFunding(null);
    const c=new AbortController();controller.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{const data=await request<Funding>("/jobs/"+id+"/funding",c.signal);if(data.job_id!==id||data.payout_authorized!==false)throw Error("Проверка недоступна.");setFunding(data);}
    catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось проверить источник кредитов.");}
    finally{window.clearTimeout(timer);if(controller.current===c){controller.current=null;lock.current=false;if(safe())setBusy(false);}}
  })();
  useEffect(()=>{active.current=true;auth.current=readMaxInitData();load(INITIAL);return()=>{active.current=false;controller.current?.abort();controller.current=null;lock.current=false;};},[api,actor]);
  return <div className="lilac-page"><header className="lilac-title"><p>Управление APIX MAX</p><h1>Очередь генераций</h1><span>Только чтение. Никаких повторных запросов, списаний или возвратов.</span></header>
    {overview&&<section className="lilac-panel grid gap-2"><h2>Последние {overview.sample_count} задач (до {overview.sample_limit})</h2>
      <div className="grid grid-cols-2 gap-2">{Object.entries(states).map(([key,label])=><div key={key} className="border rounded-lg p-2"><p>{label}</p><strong>{overview.status_counts[key]||0}</strong></div>)}</div>
      <p>Требуют внимания: {overview.review_count} · расхождения учёта: {overview.ledger_issue_count}</p><p>Подтверждённый локальный резерв: {exactMoney(overview.matched_held_minor)} кредитов.</p>
    </section>}
    <section className="lilac-panel grid gap-2"><form onSubmit={e=>{e.preventDefault();load(filters);}} className="grid gap-2">
      <label>Статус задачи<select aria-label="Статус задачи" className="block rounded-lg border p-2 bg-background w-full" disabled={busy} value={filters.status} onChange={e=>setFilters({...filters,status:e.target.value})}><option value="">Все статусы</option>{Object.entries(states).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
      <label>Тип<select aria-label="Тип задачи" className="block rounded-lg border p-2 bg-background w-full" disabled={busy} value={filters.kind} onChange={e=>setFilters({...filters,kind:e.target.value})}><option value="">Все типы</option>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
      <label>Точный ключ модели<input className="block rounded-lg border p-2 bg-background w-full" aria-label="Ключ модели" maxLength={128} disabled={busy} value={filters.model} onChange={e=>setFilters({...filters,model:e.target.value})}/></label>
      <label>Номер задачи<input className="block rounded-lg border p-2 bg-background w-full" aria-label="Номер задачи" inputMode="numeric" maxLength={10} disabled={busy} value={filters.job} onChange={e=>setFilters({...filters,job:e.target.value})}/></label>
      <Button type="submit" disabled={busy}>Найти задачи</Button></form>
      {page?.items.map(row=><Button variant="outline" className="whitespace-normal h-auto text-left" key={row.id} disabled={busy} onClick={()=>{setSelected(row);setFunding(null);}}>#{row.id} · {row.model} · {states[row.status]||row.status}{row.review_required?" · ⚠ Сверка":""}</Button>)}
      {page&&!page.items.length&&<p>Задачи не найдены.</p>}
      <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={()=>load(applied)}>Обновить очередь</Button>{!!page?.next_before&&<Button variant="outline" disabled={busy} onClick={()=>load(applied,page.next_before!)}>Следующая страница</Button>}</div>
    </section>
    {selected&&<section className="lilac-panel grid gap-2"><h2>Задача #{selected.id}</h2><p>{selected.model} · {kinds[selected.kind]||selected.kind} · {states[selected.status]||selected.status}</p>
      <p>Стоимость: {exactMoney(selected.cost_minor)} кредитов · версия каталога {selected.catalog_revision}</p>
      <p>{evidence[selected.ledger_evidence]||"Неизвестный учёт"} · {selected.reservation_status?reserves[selected.reservation_status]:"Нет резерва"}</p>
      <p>Резерв: {amount(selected.reservation_minor)} · дебет: {amount(selected.debit_minor)} · возврат: {amount(selected.refund_minor)}</p>
      <p>Создано: {selected.created_at}{selected.completed_at?" · Завершено: "+selected.completed_at:""}</p>
      <p>Идентификатор операции: {selected.has_operation?"есть":"нет"} · ID задачи провайдера: {selected.has_provider_task?"есть":"нет"}</p>
      {selected.poll_after&&<p>Следующая проверка: {selected.poll_after}</p>}
      {selected.attention&&<p role="status">{attention[selected.attention]||"Нужна сверка"}</p>}
      {selected.error_code&&<p>{errors[selected.error_code]||"Ошибка не классифицирована"}</p>}
      <p className="text-sm">Локальная сверка не подтверждает окончательное списание поставщиком.</p><Button variant="outline" disabled={busy} onClick={checkFunding}>Проверить происхождение кредитов</Button>
      {funding&&<div className="border rounded-lg p-2"><p>{fundingLabels[funding.state]||"Нужна сверка"}</p><p>{fundingReasons[funding.reason]||"Нет подтверждения"} · проверено записей: {funding.ledger_rows_checked}</p><p>Минимум оплаченных кредитов: {amount(funding.minimum_cash_funded_minor)} из {amount(funding.cost_minor)}</p><p>{forwardLabels[funding.forward_evidence||""]||"Нет подтверждения при принятии повтора"}</p><p>Только предварительная проверка. Выплата не разрешена.</p></div>}
    </section>}
    {busy&&<p role="status">Загрузка…</p>}{error&&<p role="alert">{error}</p>}
  </div>;
}
