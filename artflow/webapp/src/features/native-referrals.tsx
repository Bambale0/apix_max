import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import type {MiniAppApi} from "@/lib/api";
import {exactMoney} from "@/lib/max-payments";
import {readStudioActor} from "@/lib/studio-balance";
import {readMaxInitData} from "@/lib/max";
import type {UserProfile} from "@/lib/types";
import {NativeReferralCashouts,NativeReferralReview} from "./native-referral-cashouts";
import {NativeReferralRisk} from "./native-referral-risk";
type Policy={revision:number;enabled:boolean;l1_bps:number;l2_bps:number;l3_bps:number;first_bonus_minor:number;withdraw_min_minor:number;exchange_min_minor:number;exchange_rate_minor:number};
type Stats={enabled:boolean;commissions_enabled:boolean;code:string;bot_link:string|null;miniapp_link:string|null;counts:{l1:number;l2:number;l3:number};policy:Policy|null;balance_minor:number;earned_minor:number;held_minor?:number;available_minor?:number;debt_minor?:number;cashouts_enabled?:boolean;refund_review_hold?:boolean;antifraud_review_hold?:boolean;feed_earned_minor?:number;commission_earned_minor?:number;feed_reward_history?:{root_id:number;amount_minor:number;created_at:string}[];
  ledger:{id:number;invoice_id:string;level:number;rate_bps:number;payment_minor:number;amount_minor:number;event:string;created_at:string}[]};
type Admin={activation_allowed:boolean;policy:Policy};
type RewardPolicy={revision:number;enabled:boolean;reward_minor:number};
type RewardAdmin={activation_allowed:boolean;policy:RewardPolicy};
function bps(value:string){if(!/^\d{1,3}(?:[.,]\d{1,2})?$/.test(value.trim()))throw Error("Введите процент с точностью до 0,01.");const n=Math.round(Number(value.replace(",","."))*100);if(n>10000)throw Error("Процент не может превышать 100.");return n;}
function amount(value:string){if(!/^\d{1,10}(?:[.,]\d{1,2})?$/.test(value.trim()))throw Error("Введите сумму с точностью до 0,01.");const n=Math.round(Number(value.replace(",","."))*100);if(!Number.isSafeInteger(n)||n>1e12)throw Error("Недопустимая сумма.");return n;}
type Draft={l1:string;l2:string;l3:string;bonus:string;withdraw:string;exchange:string;rate:string;enabled:boolean};
function makeDraft(p:Policy):Draft{return {l1:(p.l1_bps/100).toFixed(2),l2:(p.l2_bps/100).toFixed(2),l3:(p.l3_bps/100).toFixed(2),bonus:(p.first_bonus_minor/100).toFixed(2),withdraw:(p.withdraw_min_minor/100).toFixed(2),exchange:(p.exchange_min_minor/100).toFixed(2),rate:(p.exchange_rate_minor/100).toFixed(2),enabled:p.enabled};}
export function NativeReferrals({api,user}:{api:MiniAppApi;user:UserProfile}){
  const actor=user.id; const [stats,setStats]=useState<Stats|null>(null),[admin,setAdmin]=useState<Admin|null>(null),[draft,setDraft]=useState<Draft|null>(null);
  const [rewardAdmin,setRewardAdmin]=useState<RewardAdmin|null>(null),[rewardAmount,setRewardAmount]=useState("5.00"),[rewardActive,setRewardActive]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const life=useRef(false),auth=useRef(""),lock=useRef(false),control=useRef<AbortController|null>(null);
  const safe=()=>life.current&&readStudioActor()===actor&&!!auth.current&&readMaxInitData()===auth.current;
  const request=async<T,>(path:string,signal:AbortSignal,body?:unknown)=>{
    if(!safe())throw Error("Сессия изменена.");
    const result=await api.request<T>(path,{method:body?"PATCH":"GET",cache:"no-store",redirect:"error",...(body?{body:JSON.stringify(body)}:{})},signal);
    if(!safe())throw Error("Сессия изменена.");return result;
  };
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;lock.current=true;setBusy(true);setError("");setNotice("");
    const c=new AbortController();control.current=c;const timer=window.setTimeout(()=>c.abort(),15000);
    try{await fn(c.signal);}catch(e){if(safe())setError(e instanceof Error?e.message:"Не удалось загрузить партнёрский кабинет.");}
    finally{window.clearTimeout(timer);if(control.current===c){control.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const refresh=()=>void run(async signal=>{
    if(user.native_referrals_enabled)setStats(await request<Stats>("/referrals/native",signal));
    if(user.referral_admin){const value=await request<Admin>("/max-admin/referrals",signal);setAdmin(value);setDraft(makeDraft(value.policy));const reward=await request<RewardAdmin>("/max-admin/feed-rewards",signal);setRewardAdmin(reward);setRewardAmount((reward.policy.reward_minor/100).toFixed(2));setRewardActive(reward.policy.enabled);}
  });
  useEffect(()=>{life.current=true;auth.current=readMaxInitData();refresh();return()=>{life.current=false;control.current?.abort();control.current=null;lock.current=false;};},[actor,api,user.native_referrals_enabled,user.referral_admin]);
  const copy=async(url:string|null)=>{
    if(!url||!safe())return;
    if(!/^https:\/\/max\.ru\/[A-Za-z0-9_]{3,64}\?start(?:app)?=ref_[A-Za-z0-9_-]{16}$/.test(url))return;
    try{await navigator.clipboard.writeText(url);if(safe())setNotice("Ссылка скопирована.");}catch{if(safe())setNotice("Скопируйте ссылку из поля.");}
  };
  const save=()=>void run(async signal=>{
    if(!admin||!draft)return;
    const updated=await request<Policy>("/max-admin/referrals",signal,{expected_revision:admin.policy.revision,enabled:draft.enabled,l1_bps:bps(draft.l1),l2_bps:bps(draft.l2),l3_bps:bps(draft.l3),
      first_bonus_minor:amount(draft.bonus),withdraw_min_minor:amount(draft.withdraw),exchange_min_minor:amount(draft.exchange),exchange_rate_minor:amount(draft.rate)});
    setAdmin({...admin,policy:updated});setDraft(makeDraft(updated));setNotice("Условия сохранены; ранее созданные счета не изменены.");
    if(user.native_referrals_enabled)setStats(await request<Stats>("/referrals/native",signal));
  });
  const saveReward=()=>void run(async signal=>{
    if(!rewardAdmin)return;
    const updated=await request<RewardPolicy>("/max-admin/feed-rewards",signal,{expected_revision:rewardAdmin.policy.revision,enabled:rewardActive,reward_minor:amount(rewardAmount)});
    setRewardAdmin({...rewardAdmin,policy:updated});setRewardAmount((updated.reward_minor/100).toFixed(2));setRewardActive(updated.enabled);setNotice("Награда сохранена. Уже принятые повторы не изменятся.");
  });
  const input=(key:keyof Omit<Draft,"enabled">,label:string)=>draft&&<label className="grid gap-1">{label}<input className="rounded-lg border bg-background p-2 text-base" inputMode="decimal" value={draft[key]} onChange={e=>setDraft({...draft,[key]:e.target.value})} disabled={busy}/></label>;
  return <section className="grid gap-3">
    <div className="rounded-xl border p-3 grid gap-2"><h2 className="font-semibold">Партнёрская программа MAX</h2>
      {!user.native_referrals_enabled?<p>Партнёрская программа пока недоступна.</p>:!stats?<p>Загружаем статистику…</p>:<>
        <p>Реферальный баланс: <strong>{exactMoney(stats.available_minor??stats.balance_minor)} ₽</strong></p>{!!stats.held_minor&&<p>В резерве: {exactMoney(stats.held_minor)} ₽</p>}{!!stats.debt_minor&&<p>Задолженность после сверки: {exactMoney(stats.debt_minor)} ₽</p>}
        <div className="grid grid-cols-3 gap-2">{([1,2,3] as const).map(i=><div key={i} className="rounded-lg border p-2 text-center">L{i}<br/><b>{stats.counts[`l${i}`]}</b></div>)}</div>
        <p>Код: {stats.code}</p>
        {([[stats.bot_link,"бота"],[stats.miniapp_link,"студии"]] as const).map(([link,label])=>link&&<div key={label} className="grid gap-1"><label htmlFor={"ref-link-"+label}>Ссылка {label}</label><input id={"ref-link-"+label} className="rounded-lg border bg-background p-2 text-sm" readOnly value={link}/><Button variant="outline" onClick={()=>void copy(link)}>Копировать ссылку {label}</Button></div>)}
        {stats.commissions_enabled&&stats.policy?<p>Комиссии: {exactMoney(stats.policy.l1_bps)}% / {exactMoney(stats.policy.l2_bps)}% / {exactMoney(stats.policy.l3_bps)}%. Бонус первого пополнения: {exactMoney(stats.policy.first_bonus_minor)} 💋.</p>:<p>Начисления пока отключены. Приглашения сохраняются только при первом входе.</p>}
        <h3 className="font-semibold">Начисления</h3>
        <p>Награды за повторы оригинальных работ: <b>{exactMoney(stats.feed_earned_minor??0)} ₽</b></p>
        {(stats.feed_reward_history??[]).map((row,i)=><article key={row.root_id+":"+row.created_at+":"+i} className="rounded-lg border p-2"><b>{exactMoney(row.amount_minor)} ₽</b> · Повтор вашей работы #{row.root_id}<p className="text-xs">{row.created_at}</p></article>)}
        {stats.antifraud_review_hold&&<p role="status">Приглашения, обмен и вывод временно на проверке. Баланс и генерации сохранены.</p>}
        {stats.refund_review_hold&&<p role="status">Обмен и вывод временно недоступны: проверяется возврат партнёрского платежа.</p>}
        {!stats.ledger.length?<p>Начислений пока нет.</p>:stats.ledger.map(row=><article key={row.id} className="rounded-lg border p-2"><b>{exactMoney(row.amount_minor)} ₽</b> · L{row.level} · {exactMoney(row.rate_bps)}%<p className="text-xs">Платёж: {exactMoney(row.payment_minor)} ₽ · {row.created_at}</p></article>)}
        
      </>}
      {(user.native_referrals_enabled||user.referral_admin)&&<Button variant="outline" disabled={busy} onClick={refresh}>Обновить партнёрку</Button>}
    </div>
    {user.native_referrals_enabled&&stats&&<NativeReferralCashouts api={api} actor={actor} enabled={!!stats.cashouts_enabled} onChanged={refresh}/>}
    {user.referral_payout_reviewer&&<NativeReferralReview api={api} actor={actor}/>}
    {(user.referral_admin||user.referral_risk_reviewer)&&<NativeReferralRisk api={api} user={user}/>}
    {user.referral_admin&&admin&&draft&&<div className="rounded-xl border p-3 grid gap-2"><h2 className="font-semibold">Условия партнёрки</h2><p>{admin.activation_allowed?"Начисления разрешены конфигурацией":"Активация пока закрыта"} · версия {admin.policy.revision}</p>
      {input("l1","Первая линия, %")}{input("l2","Вторая линия, %")}{input("l3","Третья линия, %")}{input("bonus","Бонус первого пополнения, кредитов")}{input("withdraw","Минимум вывода, ₽")}{input("exchange","Минимум обмена, ₽")}{input("rate","Рублей за кредит")}
      <label className="flex items-center gap-2"><input type="checkbox" checked={draft.enabled} disabled={busy||(!admin.activation_allowed&&!draft.enabled)} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/> Включить начисления</label>
      <Button disabled={busy||(draft.enabled&&!admin.activation_allowed)} onClick={save}>Сохранить условия</Button>
    </div>}
    {user.referral_admin&&rewardAdmin&&<div className="rounded-xl border p-3 grid gap-2"><h2 className="font-semibold">Награда автору оригинальной работы</h2>
      <p>{rewardAdmin.activation_allowed?"Доступна настройка начислений":"Начисления закрыты до проверки антифрода и финансирования"} · версия {rewardAdmin.policy.revision}</p>
      <label className="grid gap-1">Фиксированная награда за завершённый повтор, ₽<input className="rounded-lg border bg-background p-2" inputMode="decimal" value={rewardAmount} disabled={busy} onChange={e=>setRewardAmount(e.target.value)}/></label>
      <label className="flex items-center gap-2"><input type="checkbox" checked={rewardActive} disabled={busy||(!rewardAdmin.activation_allowed&&!rewardActive)} onChange={e=>setRewardActive(e.target.checked)}/> Включить для новых повторов</label>
      <Button disabled={busy||(rewardActive&&!rewardAdmin.activation_allowed)} onClick={saveReward}>Сохранить награду</Button>
    </div>}
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  </section>;
}
