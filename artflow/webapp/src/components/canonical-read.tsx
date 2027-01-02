import {useEffect,useRef,useState} from "react";
import {CanonicalPhoto,type CanonicalPhotoIntent} from "@/components/canonical-photo";
import {CanonicalRepeat} from "./canonical-repeat";
import {CanonicalPhotoRefs} from "./canonical-photo-refs";
import {CanonicalVideoRef} from "./canonical-video-ref";
import {CanonicalAVRefs} from "./canonical-av-refs";
import {CanonicalPayment} from "@/components/canonical-payment";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";
import {CanonicalLike,CanonicalPublication,type Work,type WorksPage} from "./canonical-feed-actions";
import {CanonicalTrends} from "./canonical-trends";

type Account={linked:boolean;account_id?:string;registration_pilot_enabled?:boolean;account_mode_read_enabled?:boolean;registration_mode?:"none"|"telegram_linked"|"max_only"|null;credits?:string;referral_balance_rub?:string;legacy_max_credits_minor:number;legacy_max_debt_minor:number;feed_write_enabled?:boolean;works_read_enabled?:boolean;photo_pilot_enabled?:boolean;trends_read_enabled?:boolean;payment_pilot_enabled?:boolean;catalog_read_enabled?:boolean;repeat_pilot_enabled?:boolean;photo_refs_enabled?:boolean;photo_ingress_enabled?:boolean;photo_edit_enabled?:boolean;video_ref_enabled?:boolean;av_ref_kinds?:("video"|"audio")[]};
type Registration={challenge_id:string;state:"pending"|"confirmed"|"expired"|"cancelled";expires_at:string;account_id?:string};
type Challenge={challenge_id:string;state:"pending_tg"|"pending_max"|"linked"|"expired"|"cancelled";expires_at:string;code?:string};
type Item={id:string;kind:"image"|"video";model:string;likes:number;shares:number;repeat_count:number;can_repeat:false;media:{handle:string;type:"image"|"video"}[]};
type Page={items:Item[];next_cursor:string|null};
const labels={pending_tg:"Ожидаем подтверждение в Telegram",pending_max:"Подтвердите привязку в MAX",linked:"Аккаунты связаны",expired:"Срок привязки истёк",cancelled:"Привязка отменена"};
const legacy=(v:number)=>Number.isSafeInteger(v)?(v/100).toLocaleString("ru-RU",{minimumFractionDigits:2}):"—";
function PublicMedia({media,privateMedia=false,trendMedia=false}:{media:Item["media"][number];privateMedia?:boolean;trendMedia?:boolean}){
  const [src,setSrc]=useState(""),[failed,setFailed]=useState(false),[busy,setBusy]=useState(false);
  const object=useRef(""),abort=useRef<AbortController|null>(null);
  useEffect(()=>()=>{abort.current?.abort();if(object.current)URL.revokeObjectURL(object.current);},[media.handle]);
  const load=async()=>{
    if(busy||src||!/^[A-Za-z0-9_.-]{1,4096}$/.test(media.handle))return;
    const raw=readMaxInitData();if(!raw)return;
    const c=new AbortController();abort.current=c;setBusy(true);setFailed(false);
    try{
      const answer=await fetch(trendMedia?"/api/v1/canonical/trends/media":privateMedia?"/api/v1/canonical/works/media":"/api/v1/canonical/media",{method:"POST",body:JSON.stringify({handle:media.handle}),headers:{"X-Max-Init-Data":raw,"Content-Type":"application/json"},signal:c.signal,redirect:"error",cache:"no-store"});
      if(!answer.ok)throw Error();
      const blob=await answer.blob();if(c.signal.aborted||readMaxInitData()!==raw)return;
      if(!blob.type.startsWith(media.type+"/"))throw Error();
      object.current=URL.createObjectURL(blob);setSrc(object.current);
    }catch{if(!c.signal.aborted)setFailed(true);}
    finally{if(!c.signal.aborted)setBusy(false);}
  };
  if(src)return media.type==="video"?<video src={src} controls playsInline preload="none" className="w-full"/>:<img src={src} alt={trendMedia?"Превью тренда":privateMedia?"Моя работа":"Работа из общей ленты"} className="w-full"/>;
  return <button className="w-full p-3 border-b" disabled={busy} onClick={()=>void load()}>{busy?"Загрузка…":failed?"Не удалось открыть. Повторить":media.type==="video"?"Смотреть видео":"Показать фото"}</button>;
}
export function CanonicalRead({api,onBack,embedded=false}:{api:MiniAppApi;onBack?:()=>void;embedded?:boolean}){
  const [repeatIntent,setRepeatIntent]=useState<CanonicalPhotoIntent|null>(null);
  const [account,setAccount]=useState<Account|null>(null),[challenge,setChallenge]=useState<Challenge|null>(null);
  const [registration,setRegistration]=useState<Registration|null>(null);
  const [items,setItems]=useState<Item[]>([]),[cursor,setCursor]=useState<string|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(""),[expired,setExpired]=useState(false);
  const [works,setWorks]=useState<Work[]>([]),[worksCursor,setWorksCursor]=useState<string|null>(null),[showWorks,setShowWorks]=useState(false),[refreshKey,setRefreshKey]=useState(0);
  const auth=useRef(readMaxInitData()),mounted=useRef(false),lock=useRef(false),abort=useRef<AbortController|null>(null);
  const safe=()=>mounted.current&&!!auth.current&&readMaxInitData()===auth.current;
  const run=async(fn:(signal:AbortSignal)=>Promise<void>)=>{
    if(!safe()||lock.current)return;
    const c=new AbortController();abort.current=c;lock.current=true;setBusy(true);setError("");
    try{await fn(c.signal);}catch{if(safe()&&!c.signal.aborted)setError("Общий сервис временно недоступен. Повторите вручную.");}
    finally{if(abort.current===c){abort.current=null;lock.current=false;if(safe())setBusy(false);}}
  };
  const request=<T,>(path:string,signal:AbortSignal,post=false,body="{}")=>api.request<T>("/canonical"+path,{method:post?"POST":"GET",cache:"no-store",redirect:"error",...(post?{body}:{})},signal);
  const loadAccount=async(signal:AbortSignal)=>{const a=await request<Account>("/me",signal);if(safe()&&!signal.aborted){setAccount(a);if(!a.linked||!a.works_read_enabled){setWorks([]);setWorksCursor(null);setShowWorks(false);}}};
  const loadFeed=async(signal:AbortSignal,next?:string)=>{
    const data=await request<Page>("/feed?limit=20"+(next?"&cursor="+encodeURIComponent(next):""),signal);
    if(!safe()||signal.aborted)return;if(!next)setRefreshKey(v=>v+1);setItems(old=>next?[...old,...data.items.filter(item=>!old.some(existing=>existing.id===item.id))]:data.items);setCursor(data.next_cursor);
  };
  const loadWorks=async(signal:AbortSignal,next?:string)=>{
    const data=await request<WorksPage>("/works?limit=20"+(next?"&cursor="+encodeURIComponent(next):""),signal);
    if(!safe()||signal.aborted)return;setWorks(old=>next?[...old,...data.items.filter(item=>!old.some(existing=>existing.work_id===item.work_id))]:data.items);setWorksCursor(data.next_cursor);
  };
  const refresh=()=>void run(async signal=>{await Promise.all([loadAccount(signal),loadFeed(signal),...(showWorks&&account?.works_read_enabled?[loadWorks(signal)]:[])]);});
  const toggleWorks=()=>void run(async signal=>{await loadWorks(signal);if(safe()&&!signal.aborted)setShowWorks(true);});
  const changedPublication=(id:string,published:boolean)=>{
    if(!safe())return;
    // Confirmed central state only; remove any now-revoked public preview immediately.
    setWorks(old=>old.map(w=>w.work_id===id?{...w,is_public:published}:w));
    if(!published)setItems(old=>old.filter(item=>item.id!==id));
    // Fence any older refresh so its eventual response cannot restore a revoked card.
    abort.current?.abort();abort.current=null;lock.current=false;
    refresh();
  };
  useEffect(()=>{
    mounted.current=true;auth.current=readMaxInitData();setExpired(false);refresh();
    const timer=window.setInterval(()=>{if(!safe()){abort.current?.abort();setAccount(null);setChallenge(null);setRegistration(null);setItems([]);setCursor(null);setWorks([]);setWorksCursor(null);setShowWorks(false);setRepeatIntent(null);setExpired(true);}},1000);
    return()=>{window.clearInterval(timer);mounted.current=false;abort.current?.abort();abort.current=null;lock.current=false;};
  },[api]);
  const link=(action:"create"|"status"|"confirm"|"cancel")=>void run(async signal=>{
    const route="/links/challenges"+(action==="create"?"":"/"+encodeURIComponent(challenge!.challenge_id)+(action==="status"?"":"/"+action));
    const data=await request<Challenge>(route,signal,action!=="status");
    if(!safe()||signal.aborted)return;
    setChallenge(data);
    if(data.state==="linked")await loadAccount(signal);
  });
  const register=(action:"create"|"status"|"confirm"|"cancel")=>void run(async signal=>{
    const path="/accounts/registration/challenges"+(action==="create"?"":"/"+encodeURIComponent(registration!.challenge_id)+(action==="status"?"":"/"+action));
    const result=await request<Registration>(path,signal,action!=="status",action==="confirm"?'{"confirm":true}':"{}");
    if(!safe()||signal.aborted)return;
    if(result.state==="confirmed"){
      const a=await request<Account>("/me",signal);
      if(!safe()||signal.aborted)return;
      if(!a.linked||a.account_id!==result.account_id||a.registration_mode!=="max_only")throw Error("Unverified account");
      setAccount(a);
    }
    setRegistration(result);
  });
  if(expired)return <main className="p-4">MAX-сессия изменилась. Откройте приложение заново из бота.</main>;
  const registrationPending=registration?.state==="pending";
  const pending=challenge?.state==="pending_tg"||challenge?.state==="pending_max";
  const Wrapper=embedded?"div":"main";
  return <Wrapper className="mx-auto max-w-3xl grid gap-4 p-4 pb-12">
    {onBack&&<button type="button" className="rounded-lg border p-3" onClick={onBack}>← Назад в MAX</button>}
    <h1 className="text-2xl font-bold">{embedded?"Общая лента":"APIX · общий аккаунт"}</h1>
    {embedded?<p className="text-sm">Фото и видео из общей ленты APIX. Привязка Telegram доступна ниже.</p>:onBack?<p className="text-sm">Общая лента Telegram — просмотр. Оплаты, генерации и остальные функции MAX доступны после возврата.</p>:<p className="text-sm">{account?.feed_write_enabled?"Общая лента: реакции доступны для связанного тестового аккаунта.":"Режим просмотра."} {account?.payment_pilot_enabled?"Пополнение доступно в тестовом контуре.":"Покупки пока недоступны."} {account?.repeat_pilot_enabled?"Доступен повтор подходящих работ.":"Повторы закрыты."} Админка пока недоступна. {account?.photo_pilot_enabled?(account.catalog_read_enabled?"Доступность моделей проверяется в общем каталоге.":"Открыт пилот фото Nano Banana 2."):"Генерации закрыты."} Старые MAX работы и баланс не перенесены.</p>}
    <section className="rounded-xl border p-4 grid gap-2">
      <h2 className="font-semibold">Общий баланс</h2>
      {account?account.linked?<><p>{account.credits} кредитов</p><p>Реферальный баланс: {account.referral_balance_rub} ₽</p></>:<p>{account.account_mode_read_enabled?"Аккаунт APIX не подключён.":"Аккаунт Telegram не связан."}</p>:<p>Баланс пока недоступен.</p>}
      {account&&<p className="text-xs">Старый баланс MAX (отдельно, не перенесён): {legacy(account.legacy_max_credits_minor)} кредитов. Только просмотр.{account.legacy_max_debt_minor>0?" Есть локальный долг: "+legacy(account.legacy_max_debt_minor)+".":""}</p>}
      {account?.account_mode_read_enabled&&account.registration_mode==="max_only"&&<p>Аккаунт APIX подключён.</p>}
      {account?.account_mode_read_enabled&&account.registration_mode===null&&<p role="status">Тип аккаунта пока не подтверждён. Обновите данные.</p>}
      {!account?.linked&&!pending&&!registrationPending&&(!account?.account_mode_read_enabled||account.registration_mode==="none")&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>link("create")}>{account?.registration_pilot_enabled?"Связать Telegram":"Связать аккаунт"}</button>}
      {account?.registration_pilot_enabled&&account.registration_mode==="none"&&!pending&&!registrationPending&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>register("create")}>Создать аккаунт APIX</button>}
      {account?.registration_pilot_enabled&&registration&&<section className="grid gap-2" aria-label="Создание аккаунта APIX">
       {registrationPending?<><p>Создать отдельный аккаунт APIX с нулевым балансом? Старый MAX баланс и Telegram аккаунт не переносятся. Если у вас есть APIX в Telegram, отмените запрос и выберите привязку.</p>
        <button className="rounded-lg border p-2" disabled={busy} onClick={()=>register("confirm")}>Подтвердить создание</button>
        <button className="rounded-lg border p-2" disabled={busy} onClick={()=>register("status")}>Проверить статус создания</button>
        <button className="rounded-lg border p-2" disabled={busy} onClick={()=>register("cancel")}>Отменить создание</button></>:<p role="status">{registration.state==="confirmed"?"Создание подтверждено.":registration.state==="expired"?"Срок запроса истёк.":"Создание отменено."}</p>}
      </section>}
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
    {account?.linked&&account.photo_refs_enabled&&<CanonicalPhotoRefs api={api} ingress={account.photo_ingress_enabled===true} edit={account.photo_edit_enabled===true} videoRef={account.video_ref_enabled===true} onQuote={v=>{if(safe())setRepeatIntent(v);}}/>}
    {account?.linked&&account.av_ref_kinds&&account.av_ref_kinds.length>0&&<CanonicalAVRefs api={api} kinds={account.av_ref_kinds.filter(kind=>kind==="video"||kind==="audio")}/>}
    {account?.linked&&account.video_ref_enabled&&<CanonicalVideoRef api={api} onQuote={v=>{if(safe())setRepeatIntent(v);}}/>}
    {account?.linked&&account.photo_pilot_enabled&&<CanonicalPhoto api={api} catalogMode={account.catalog_read_enabled===true} externalIntent={repeatIntent}/>}
    {account?.linked&&account.works_read_enabled&&<section className="grid gap-3">
      <h2 className="font-semibold">Мои работы</h2>
      <button className="rounded-lg border p-3" disabled={busy} onClick={toggleWorks}> {showWorks?"Обновить мои работы":"Показать мои работы"}</button>
      {showWorks&&!works.length&&<p>Пока нет работ.</p>}
      {showWorks&&works.map(work=><article key={work.work_id+":"+work.publication_revision} className="rounded-xl border p-3 grid gap-2">
        <p>{work.model} · # {work.work_id} · {{pending:"В очереди",processing:"В работе",done:"Готово",failed:"Ошибка"}[work.status]}</p>
        <p>Кредиты: {work.credits}</p>
        {work.media.map((media,i)=><PublicMedia key={media.handle+":"+i} media={media} privateMedia/>)}
        {account.feed_write_enabled?<CanonicalPublication api={api} work={work} onChange={changedPublication}/>:<p>{work.is_public?"В общей ленте":"Не опубликована"}</p>}
      </article>)}
      {showWorks&&worksCursor&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>void run(signal=>loadWorks(signal,worksCursor))}>Загрузить ещё свои работы</button>}
    </section>}
    <section className="grid gap-3"><h2 className="font-semibold">{account?.feed_write_enabled||account?.repeat_pilot_enabled?"Общая лента":"Общая лента — только просмотр"}</h2>
      <button className="rounded-lg border p-2" disabled={busy} onClick={refresh}>Обновить</button>
      {items.map(item=><article key={item.id} className="rounded-xl border overflow-hidden">
        {item.media.map((media,i)=><PublicMedia key={media.handle+":"+i} media={media}/>)}
        <p className="p-3">{item.model} · ♡ {item.likes} · Повторы: {item.repeat_count}</p>
        {account?.linked&&account.repeat_pilot_enabled&&item.kind==="image"&&item.model==="nano-banana-2"&&<CanonicalRepeat key={"repeat:"+item.id+":"+refreshKey} api={api} id={item.id} onQuote={v=>{if(safe())setRepeatIntent(v);}}/>}
        {account?.linked&&account.feed_write_enabled&&<CanonicalLike key={item.id+":"+refreshKey} api={api} id={item.id} onCount={n=>{if(safe())setItems(old=>old.map(row=>row.id===item.id?{...row,likes:n}:row));}}/>}
      </article>)}
      {cursor&&<button className="rounded-lg border p-3" disabled={busy} onClick={()=>void run(signal=>loadFeed(signal,cursor))}>Ещё работы</button>}
    </section>
    {account?.trends_read_enabled&&<CanonicalTrends api={api} preview={p=><PublicMedia key={p.handle} media={p} trendMedia/>}/>}
    {error&&<p role="alert">{error}</p>}
  </Wrapper>;
}
