import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import type {UserProfile} from "@/lib/types";
type Policy={revision:number;enabled:boolean;window_minutes:number;min_l1:number;inactive_bps:number};
type Admin={activation_allowed:boolean;policy:Policy};
type RiskCase={id:string;referrer_id:number;status:"open"|"released";version:number;policy_revision:number;total_refs:number;generation_refs:number;paid_refs:number;inactive_bps:number;observed_at:string};
function count(value:string,max:number){if(!/^\d+$/.test(value)||!Number.isSafeInteger(Number(value))||Number(value)<1||Number(value)>max)throw Error("Укажите допустимое целое число.");return Number(value);}
function percent(value:string){if(!/^\d{1,3}(?:[.,]\d{1,2})?$/.test(value))throw Error("Укажите процент с точностью до 0,01.");const n=Math.round(Number(value.replace(",","."))*100);if(n<1||n>10000)throw Error("Недопустимый процент.");return n;}
export function NativeReferralRisk({api,user}:{api:MiniAppApi;user:UserProfile}){
  const [admin,setAdmin]=useState<Admin|null>(null),[cases,setCases]=useState<RiskCase[]>([]),[enabled,setEnabled]=useState(false),[windowMinutes,setWindow]=useState("60"),[minimum,setMinimum]=useState("25"),[inactive,setInactive]=useState("95.00");
  const [pending,setPending]=useState<{row:RiskCase;action:"release"|"keep"}|null>(null),[reason,setReason]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const life=useRef(false),auth=useRef(""),lock=useRef(false),control=useRef<AbortController|null>(null);
  const safe=()=>life.current&&readStudioActor()===user.id&&readMaxInitData()===auth.current&&!!auth.current;
  const request=async<T,>(path:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>(path,{method:body?"PATCH":"GET",cache:"no-store",redirect:"error",...(body?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();control.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось загрузить проверки.");}
    finally{window.clearTimeout(timer);if(control.current===c){control.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const adopt=(value:Admin)=>{if(!value||!value.policy||typeof value.policy.revision!=="number")throw Error("Настройки недоступны.");
    setAdmin(value);setEnabled(value.policy.enabled);setWindow(String(value.policy.window_minutes));setMinimum(String(value.policy.min_l1));setInactive((value.policy.inactive_bps/100).toFixed(2));};
  const refresh=()=>void run(async signal=>{
    if(user.referral_admin)adopt(await request<Admin>("/max-admin/referral-risk",signal));
    if(user.referral_risk_reviewer){const result=await request<RiskCase[]>("/max-admin/referral-risk/cases",signal);if(!Array.isArray(result))throw Error("Проверки недоступны.");setCases(result);}
  });
  useEffect(()=>{life.current=true;auth.current=readMaxInitData();refresh();return()=>{life.current=false;control.current?.abort();control.current=null;lock.current=false;};},[user.id,api,user.referral_admin,user.referral_risk_reviewer]);
  const save=()=>void run(async signal=>{
    if(!admin)return;
    const updated=await request<Policy>("/max-admin/referral-risk",signal,{expected_revision:admin.policy.revision,enabled,window_minutes:count(windowMinutes,1440),min_l1:count(minimum,10000),inactive_bps:percent(inactive)});
    adopt({...admin,policy:updated});setNotice("Условия контроля сохранены.");
  });
  const review=()=>void run(async signal=>{
    if(!pending||!reason)return;
    const updated=await request<RiskCase>("/max-admin/referral-risk/cases/"+encodeURIComponent(pending.row.id),signal,{expected_version:pending.row.version,action:pending.action,reason});
    setCases(rows=>rows.map(row=>row.id===updated.id?updated:row));setPending(null);setReason("");setNotice("Решение сохранено. Баланс пользователя не изменён.");
  });
  return <section className="rounded-xl border p-3 grid gap-2">
    <h2 className="font-semibold">Контроль партнёрской программы</h2>
    {admin&&<><p>{admin.activation_allowed?"Детектор доступен":"Детектор пока выключен"} · версия {admin.policy.revision}</p>
      <label className="grid gap-1">Окно наблюдения, мин<input className="rounded-lg border bg-background p-2" value={windowMinutes} onChange={e=>setWindow(e.target.value)} inputMode="numeric" disabled={busy}/></label>
      <label className="grid gap-1">Минимум новых L1<input className="rounded-lg border bg-background p-2" value={minimum} onChange={e=>setMinimum(e.target.value)} inputMode="numeric" disabled={busy}/></label>
      <label className="grid gap-1">Неактивных, %<input className="rounded-lg border bg-background p-2" value={inactive} onChange={e=>setInactive(e.target.value)} inputMode="decimal" disabled={busy}/></label>
      <label className="flex items-center gap-2"><input type="checkbox" checked={enabled} disabled={busy||(!admin.activation_allowed&&!enabled)} onChange={e=>setEnabled(e.target.checked)}/> Включить контроль новых приглашений</label>
      <Button disabled={busy||(enabled&&!admin.activation_allowed)} onClick={save}>Сохранить контроль</Button></>}
    {user.referral_risk_reviewer&&<><h3 className="font-semibold">Проверки приглашений</h3>{cases.length===0?<p>Нет проверок.</p>:cases.map(row=><article key={row.id} className="rounded-lg border p-2 grid gap-1">
      <b>Пользователь #{row.referrer_id} · {row.status==="open"?"На проверке":"Снята"}</b>
      <span>{row.total_refs} новых L1 · {row.generation_refs} с работами · {row.paid_refs} с оплатой · {(row.inactive_bps/100).toFixed(2)}% неактивных</span>
      {row.status==="open"&&row.referrer_id!==user.id&&<div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={()=>{setPending({row,action:"release"});setReason("");}}>Снять проверку</Button><Button variant="outline" disabled={busy} onClick={()=>{setPending({row,action:"keep"});setReason("");}}>Оставить проверку</Button></div>}
    </article>)}</>}
    {pending&&<div className="rounded-lg border p-2 grid gap-2"><b>{pending.action==="release"?"Снять ограничение":"Оставить ограничение"} для #{pending.row.referrer_id}?</b>
      <label className="grid gap-1">Основание<select className="rounded-lg border bg-background p-2" value={reason} onChange={e=>setReason(e.target.value)}><option value="">Выберите</option>{pending.action==="release"?<><option value="legitimate_activity">Подтверждена активность</option><option value="insufficient_evidence">Недостаточно оснований</option></>:<><option value="suspicious_activity">Подозрительная активность</option><option value="manual_review">Нужна ручная проверка</option></>}</select></label>
      <Button disabled={busy||!reason} onClick={review}>Подтвердить решение</Button><Button variant="outline" disabled={busy} onClick={()=>setPending(null)}>Отмена</Button></div>}
    <Button variant="outline" disabled={busy} onClick={refresh}>Обновить проверки</Button>
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  </section>;
}
