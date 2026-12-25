import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import {ApiError,type MiniAppApi} from "@/lib/api";
import {exactMoney} from "@/lib/max-payments";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";

type Kind="exchange"|"withdrawal";
type Quote={kind:Kind;amount_minor:number;credits_minor:number;rate_minor:number;revision:number;minimum_minor:number;available_minor:number;can_submit:boolean};
type Operation={id:string;kind:Kind;status:string;active:boolean;version:number;amount_minor:number;credits_minor:number;rate_minor:number;destination_method?:string;destination_tail?:string;user_id?:number;created_at:string};
const status:Record<string,string>={requested:"Ожидает рассмотрения",approved:"Одобрено к ручной проверке, не выплачено",cancelled:"Отменено",rejected:"Отклонено",exchanged:"Кредиты начислены"};
function amount(value:string){const m=/^(\d{1,10})(?:[.,](\d{1,2}))?$/.exec(value.trim());if(!m)throw Error("Введите сумму с точностью до двух знаков.");const n=Number(m[1])*100+Number((m[2]||"").padEnd(2,"0"));if(!Number.isSafeInteger(n)||n<1||n>1e12)throw Error("Недопустимая сумма.");return n;}
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const path="/referrals/operations";
function useScoped(api:MiniAppApi,actor:number){
  const alive=useRef(false),auth=useRef(""),lock=useRef(false),control=useRef<AbortController|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const safe=()=>alive.current&&readStudioActor()===actor&&!!auth.current&&auth.current===readMaxInitData();
  useEffect(()=>{alive.current=true;auth.current=readMaxInitData();return()=>{alive.current=false;control.current?.abort();control.current=null;lock.current=false;};},[api,actor]);
  const request=async<T,>(url:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>(url,{method:body!==undefined?"POST":"GET",cache:"no-store",redirect:"error",...(body!==undefined?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;
    lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();control.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось проверить операцию.");}
    finally{window.clearTimeout(timer);if(control.current===c){control.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  return {busy,error,notice,setNotice,request,run};
}

export function NativeReferralCashouts({api,actor,enabled,onChanged}:{api:MiniAppApi;actor:number;enabled:boolean;onChanged:()=>void}){
  const c=useScoped(api,actor);
  const [rows,setRows]=useState<Operation[]>([]),[kind,setKind]=useState<Kind>("exchange"),[sum,setSum]=useState(""),[quote,setQuote]=useState<Quote|null>(null);
  const [method,setMethod]=useState<"sbp"|"bank">("sbp"),[tail,setTail]=useState("");
  const keyName="apix:max:referral-operation:"+actor;
  const key=()=>{const v=localStorage.getItem(keyName);if(v&&!uuid.test(v))throw Error("Номер прошлой операции неверен.");return v;};
  const known=async(signal:AbortSignal)=>{
    const persisted=key();if(!persisted)return null;
    try{const item=await c.request<Operation>(path+"/intents/"+persisted,signal);if(!item||!uuid.test(item.id)||!Object.prototype.hasOwnProperty.call(status,item.status))throw Error("Операция не подтверждена.");if(localStorage.getItem(keyName)===persisted)localStorage.removeItem(keyName);return item;}
    catch(e){if(e instanceof ApiError&&e.status===404)return null;throw e;}
  };
  const load=async(signal:AbortSignal)=>{
    const data=await c.request<Operation[]>(path+"/history",signal);if(!Array.isArray(data))throw Error("История операций недоступна.");setRows(data);
    // A missing attempt is never treated as proof of no mutation.
    const found=await known(signal);if(found){setQuote(null);c.setNotice(status[found.status]||"Операция найдена");onChanged();}
    else if(key())c.setNotice("Прошлая попытка не найдена. При подтверждении будет использован тот же номер.");
  };
  useEffect(()=>{void c.run(load);},[api,actor]);
  const fresh=()=>void c.run(async signal=>{
    const value=await c.request<Quote>(path+"/quote",signal,{kind,amount_minor:amount(sum)});
    setQuote(value);
  });
  const submit=()=>void c.run(async signal=>{
    if(!quote?.can_submit)return;
    if(quote.kind==="withdrawal"&&!/^\d{4}$/.test(tail))throw Error("Введите только последние четыре цифры.");
    const old=key(),id=old||crypto.randomUUID();
    if(!old){localStorage.setItem(keyName,id);if(key()!==id)throw Error("Операция уже открыта в другом окне.");}
    try{
      const data=await c.request<Operation>(path,signal,{kind:quote.kind,amount_minor:quote.amount_minor,request_key:id,expected_revision:quote.revision,
        quoted_credits_minor:quote.credits_minor,...(quote.kind==="withdrawal"?{destination_method:method,destination_tail:tail}:{})});
      if(!data||!uuid.test(data.id)||!Object.prototype.hasOwnProperty.call(status,data.status))throw Error("Номер операции не подтверждён.");
      if(key()===id)localStorage.removeItem(keyName);
      setQuote(null);setTail("");setRows(items=>[data,...items.filter(row=>row.id!==data.id)]);c.setNotice(status[data.status]||"Операция принята");onChanged();
    }catch(e){const found=await known(signal);if(found){setQuote(null);setRows(items=>[found,...items.filter(row=>row.id!==found.id)]);c.setNotice(status[found.status]||"Операция найдена");onChanged();return;}throw e;}
  });
  const cancel=(row:Operation)=>void c.run(async signal=>{
    const result=await c.request<Operation>(path+"/"+row.id+"/cancel",signal,{});
    setRows(items=>items.map(item=>item.id===result.id?result:item));onChanged();c.setNotice("Резерв снят.");
  });
  return <section className="rounded-xl border p-3 grid gap-2"><h3 className="font-semibold">Обмен и вывод</h3>
    {!enabled?<p>Вывод и обмен пока закрыты.</p>:<>
      <div className="grid grid-cols-2 gap-2"><Button variant={kind==="exchange"?"default":"outline"} disabled={c.busy} onClick={()=>{setKind("exchange");setQuote(null);}}>Обмен на кредиты</Button><Button variant={kind==="withdrawal"?"default":"outline"} disabled={c.busy} onClick={()=>{setKind("withdrawal");setQuote(null);}}>Заявка на вывод</Button></div>
      <label className="grid gap-1">Сумма, ₽<input className="rounded-lg border bg-background p-2 text-base" inputMode="decimal" value={sum} onChange={e=>{setSum(e.target.value);setQuote(null);}} disabled={c.busy}/></label>
      <Button variant="outline" disabled={c.busy||!sum.trim()} onClick={fresh}>Проверить условия</Button>
      {quote&&<div className="border rounded-lg p-2 grid gap-2"><p>{exactMoney(quote.amount_minor)} ₽{quote.kind==="exchange"?" → "+exactMoney(quote.credits_minor)+" 💋":" в резерв на рассмотрение"}</p><p>Минимум {exactMoney(quote.minimum_minor)} ₽ · доступно {exactMoney(quote.available_minor)} ₽</p>
        {quote.kind==="withdrawal"&&<><label>Способ <select value={method} onChange={e=>setMethod(e.target.value==="bank"?"bank":"sbp")}><option value="sbp">СБП</option><option value="bank">Банк</option></select></label><label>Только последние 4 цифры<input className="rounded-lg border bg-background p-2" value={tail} inputMode="numeric" maxLength={4} onChange={e=>setTail(e.target.value.replace(/\D/g,""))}/></label><p className="text-xs">Полные реквизиты не вводите. Это заявка, не перевод денег.</p></>}
        <Button disabled={c.busy||!quote.can_submit||(quote.kind==="withdrawal"&&tail.length!==4)} onClick={submit}>{quote.kind==="exchange"?"Подтвердить обмен":"Подтвердить резерв"}</Button>
      </div>}
    </>}
    {rows.map(row=><article key={row.id} className="rounded-lg border p-2 grid gap-1"><b>{exactMoney(row.amount_minor)} ₽ · {status[row.status]||row.status}</b><p className="text-xs">{row.kind==="exchange"?exactMoney(row.credits_minor)+" 💋":row.destination_method+" · ••••"+row.destination_tail}</p>{row.status==="requested"&&<Button variant="outline" disabled={c.busy} onClick={()=>cancel(row)}>Отменить заявку</Button>}</article>)}
    <Button variant="outline" disabled={c.busy} onClick={()=>void c.run(load)}>Обновить операции</Button>
    {c.notice&&<p role="status">{c.notice}</p>}{c.error&&<p role="alert">{c.error}</p>}
  </section>;
}

export function NativeReferralReview({api,actor}:{api:MiniAppApi;actor:number}){
  const c=useScoped(api,actor),[rows,setRows]=useState<Operation[]>([]),[selection,setSelection]=useState<{row:Operation;action:"approve"|"reject"}|null>(null);
  const load=async(signal:AbortSignal)=>{const data=await c.request<Operation[]>("/max-admin/referral-withdrawals",signal);if(!Array.isArray(data))throw Error("Заявки недоступны.");setRows(data);};
  useEffect(()=>{void c.run(load);},[api,actor]);
  const review=()=>void c.run(async signal=>{
    if(!selection)return;
    await c.request("/max-admin/referral-withdrawals/"+selection.row.id+"/review",signal,{action:selection.action,expected_version:selection.row.version});
    setSelection(null);await load(signal);c.setNotice("Решение сохранено. Денежный перевод не выполнялся.");
  });
  return <section className="rounded-xl border p-3 grid gap-2"><h2 className="font-semibold">Рассмотрение заявок на вывод</h2><p className="text-xs">Решение не является перечислением средств.</p>
    {rows.length===0&&<p>Заявок пока нет.</p>}
    {rows.map(row=><article key={row.id} className="rounded-lg border p-2 grid gap-1"><strong>{exactMoney(row.amount_minor)} ₽ · {status[row.status]||row.status}</strong><p className="text-xs">{row.id} · пользователь {row.user_id} · {row.destination_method} ••••{row.destination_tail}</p>
      {row.active&&row.user_id!==actor&&<div className="grid gap-1">{row.status==="requested"&&<Button variant="outline" disabled={c.busy} onClick={()=>setSelection({row,action:"approve"})}>Одобрить проверку</Button>}<Button variant="outline" disabled={c.busy} onClick={()=>setSelection({row,action:"reject"})}>Отклонить и снять резерв</Button></div>}</article>)}
    {selection&&<div className="border rounded-lg p-2"><p>Подтвердите: {selection.action==="approve"?"одобрение проверки":"отклонение и снятие резерва"} {exactMoney(selection.row.amount_minor)} ₽.</p><Button disabled={c.busy} onClick={review}>Подтвердить решение</Button><Button variant="outline" onClick={()=>setSelection(null)}>Назад</Button></div>}
    <Button variant="outline" disabled={c.busy} onClick={()=>void c.run(load)}>Обновить заявки</Button>{c.notice&&<p role="status">{c.notice}</p>}{c.error&&<p role="alert">{c.error}</p>}
  </section>;
}
