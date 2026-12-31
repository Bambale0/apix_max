import {useEffect,useRef,useState} from "react";
import {CanonicalPhoto} from "@/components/canonical-photo";
import {CanonicalPayment} from "@/components/canonical-payment";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

type Account={linked:boolean;credits?:string;referral_balance_rub?:string;legacy_max_credits_minor:number;legacy_max_debt_minor:number;photo_pilot_enabled?:boolean;payment_pilot_enabled?:boolean};
type Challenge={challenge_id:string;state:"pending_tg"|"pending_max"|"linked"|"expired"|"cancelled";expires_at:string;code?:string};
type Item={id:string;kind:"image"|"video";model:string;likes:number;shares:number;repeat_count:number;can_repeat:false;media:{handle:string;type:"image"|"video"}[]};
type Page={items:Item[];next_cursor:string|null};
const labels={pending_tg:"Ожидаем подтверждение в Telegram",pending_max:"Подтвердите привязку в MAX",linked:"Аккаунты связаны",expired:"Срок привязки истёк",cancelled:"Привязка отменена"};
const legacy=(v:number)=>Number.isSafeInteger(v)?(v/100).toLocaleString("ru-RU",{minimumFractionDigits:2}):"—";
function PublicMedia({media}:{media:Item["media"][number]}){
  const [src,setSrc]=useState(""),[failed,setFailed]=useState(false),[busy,setBusy]=useState(false);
  const object=useRef(""),abort=useRef<AbortController|null>(null);
  useEffect(()=>()=>{abort.current?.abort();if(object.current)URL.revokeObjectURL(object.current);},[media.handle]);
  const load=async()=>{
    if(busy||src||!/^[A-Za-z0-9_.-]{1,4096}$/.test(media.handle))return;
    const raw=readMaxInitData();if(!raw)return;
    const c=new AbortController();abort.current=c;setBusy(true);setFailed(false);
    try{
      const answer=await fetch("/api/v1/canonical/media",{method:"POST",body:JSON.stringify({handle:media.handle}),headers:{"X-Max-Init-Data":raw,"Content-Type":"application/json"},signal:c.signal,redirect:"error",cache:"no-store"});
      if(!answer.ok)throw Error();
      const blob=await answer.blob();if(c.signal.aborted||readMaxInitData()!==raw)return;
      if(!blob.type.startsWith(media.type+"/"))throw Error();
      object.current=URL.createObjectURL(blob);setSrc(object.current);
    }catch{if(!c.signal.aborted)setFailed(true);}
    finally{if(!c.signal.aborted)setBusy(false);}
  };
  if(src)return media.type==="video"?<video src={src} controls playsInline preload="none" className="w-full"/>:<img src={src} alt="Работа из общей ленты" className="w-full"/>;
  return <button className="w-full p-3 border-b" disabled={busy} onClick={()=>void load()}>{busy?"Загрузка…":failed?"Не удалось открыть. Повторить":media.type==="video"?"Смотреть видео":"Показать фото"}</button>;
}
export function CanonicalRead({api}:{api:MiniAppApi}){
  const [account,setAccount]=useState<Account|null>(null),[challenge,setChallenge]=useState<Challenge|null>(null);
  const [items,setItems]=useState<Item[]>([]),[cursor,setCursor]=useState<string|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(""),[expired,setExpired]=useState(false);
  const auth=useRef(readMaxInitData()),mounted=useRef(false),lock=useRef(false),abort=useRef<AbortController|null>(null);
  const safe=()=>mounted.current&&!!auth.current&&readMaxInitData()===auth.current;
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;
    const c=new AbortController();abort.current=c;lock.current=true;setBusy(true);setError("");
    try{await fn(c.signal);}catch{if(safe()&&!c.signal.aborted)setError("Общий сервис временно недоступен. Повторите вручную.");}
    finally{if(abort.current===c){abort.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const request=<T,>(path:string,signal:AbortSignal,post=false)=>api.request<T>("/canonical"+path,{method:post?"POST":"GET",cache:"no-store",redirect:"error",...(post?{body:"{}"}:{})},signal);
  const loadAccount=async(signal:AbortSignal)=>{const a=await request<Account>("/me",signal);if(safe())setAccount(a);};
  const loadFeed=async(signal:AbortSignal,next?:string)=>{
    const data=await request<Page>("/feed?limit=20"+(next?"&cursor="+encodeURIComponent(next):""),signal);
    if(!safe())return;setItems(old=>next?[...old,...data.items.filter(item=>!old.some(existing=>existing.id===item.id))]:data.items);setCursor(data.next_cursor);
  };
  const refresh=()=>void run(async signal=>{await Promise.all([loadAccount(signal),loadFeed(signal)]);});
  useEffect(()=>{
    mounted.current=true;auth.current=readMaxInitData();setExpired(false);refresh();
    const timer=window.setInterval(()=>{if(!safe()){abort.current?.abort();setAccount(null);setChallenge(null);setItems([]);setCursor(null);setExpired(true);}},1000);
    return()=>{window.clearInterval(timer);mounted.current=false;abort.current?.abort();abort.current=null;lock.current=false;};
  },[api]);
  const link=(action:"create"|"status"|"confirm"|"cancel")=>void run(async signal=>{
    const route="/links/challenges"+(action==="create"?"":"/"+encodeURIComponent(challenge!.challenge_id)+(action==="status"?"":"/"+action));
    const data=await request<Challenge>(route,signal,action!=="status");
    if(!safe())return;
    setChallenge(data);
    if(data.state==="linked")await loadAccount(signal);
  });
  if(expired)return <main className="p-4">MAX-сессия изменилась. Откройте приложение заново из бота.</main>;
  const pending=challenge?.state==="pending_tg"||challenge?.state==="pending_max";
  return <main className="mx-auto max-w-3xl grid gap-4 p-4 pb-12">
    <h1 className="text-2xl font-bold">APIX · общий аккаунт</h1>
    <p className="text-sm">Общий аккаунт. {account?.payment_pilot_enabled?"Пополнение доступно в тестовом контуре.":"Покупки пока недоступны."} Публикации, реакции, повторы и админка пока недоступны. {account?.photo_pilot_enabled?"Открыт пилот фото Nano Banana 2.":"Генерации закрыты."} Старые MAX работы и баланс не перенесены.</p>
    <section className="rounded-xl border p-4 grid gap-2">
      <h2 className="font-semibold">Общий баланс</h2>
      {account?account.linked?<><p>{account.credits} кредитов</p><p>Реферальный баланс: {account.referral_balance_rub} ₽</p></>:<p>Аккаунт Telegram не связан.</p>:<p>Баланс пока недоступен.</p>}
      {account&&<p className="text-xs">Старый баланс MAX (отдельно, не перенесён): {legacy(account.legacy_max_credits_minor)} кредитов. Только просмотр.{account.legacy_max_debt_minor>0?" Есть локальный долг: "+legacy(account.legacy_max_debt_minor)+".":""}</p>}
      {!account?.linked&&!pending&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>link("create")}>Связать аккаунт</button>}
      {challenge&&<section className="grid gap-2" aria-label="Привязка аккаунта">
       <p role="status">{labels[challenge.state]}</p>
       {challenge.code&&<p>В личном чате с ботом APIX Telegram отправьте <code>/link {challenge.code}</code>. Не передавайте код другим людям.</p>}
       {challenge.state==="pending_tg"&&!challenge.code&&<p>Если код потерян, отмените запрос и начните заново.</p>}
       {pending&&<><button className="rounded-lg border p-2" disabled={busy} onClick={()=>link("status")}>Проверить статус привязки</button>
       {challenge.state==="pending_max"&&<button className="rounded-lg border p-2" disabled={busy} onClick={()=>link("confirm")}>Подтвердить привязку в MAX</button>}
       <button className="rounded-lg border p-2" disabled={busy} onClick={()=>link("cancel")}>Отменить привязку</button></>}
      </section>}
    </section>
    {account?.linked&&account.payment_pilot_enabled&&<CanonicalPayment api={api} onPaid={()=>void run(loadAccount)}/>}
    {account?.linked&&account.photo_pilot_enabled&&<CanonicalPhoto api={api}/>}
    <section className="grid gap-3"><h2 className="font-semibold">Общая лента — только просмотр</h2>
      <button className="rounded-lg border p-2" disabled={busy} onClick={refresh}>Обновить</button>
      {items.map(item=><article key={item.id} className="rounded-xl border overflow-hidden">
        {item.media.map((media,i)=><PublicMedia key={media.handle+":"+i} media={media}/>)}
        <p className="p-3">{item.model} · ♡ {item.likes} · Повторы: {item.repeat_count}</p>
      </article>)}
      {cursor&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>void run(signal=>loadFeed(signal,cursor))}>Ещё работы</button>}
    </section>
    {error&&<p role="alert">{error}</p>}
  </main>;
}
