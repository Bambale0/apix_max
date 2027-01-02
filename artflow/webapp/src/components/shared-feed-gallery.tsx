import {useEffect,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {ArrowRight,Film,Heart,ImageIcon,Images,LoaderCircle,Maximize2,RefreshCw,Repeat2,Share2,X} from "lucide-react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

type Media={handle:string;type:"image"|"video"};
type Item={id:string;kind:"image"|"video";model:string;likes:number;shares:number;repeat_count:number;media:Media[]};
type Page={items:Item[];next_cursor:string|null};

function SharedMedia({media,open=false}:{media:Media;open?:boolean}){
  const node=useRef<HTMLDivElement>(null),[visible,setVisible]=useState(open),[src,setSrc]=useState(""),[failed,setFailed]=useState(false),[attempt,setAttempt]=useState(0);
  useEffect(()=>{
    if(open){setVisible(true);return;}
    if(media.type==="video")return;
    if(!node.current)return;
    if(typeof IntersectionObserver!=="function"){setVisible(true);return;}
    const observer=new IntersectionObserver(entries=>{
      if(entries.some(entry=>entry.isIntersecting)){setVisible(true);observer.disconnect();}
    },{rootMargin:"80px"});
    observer.observe(node.current);
    return()=>observer.disconnect();
  },[open,media.type]);
  useEffect(()=>{
    if(!visible||(!open&&media.type==="video"))return;
    const raw=readMaxInitData();
    if(!raw||!/^[A-Za-z0-9_.-]{1,4096}$/.test(media.handle)){setFailed(true);return;}
    const controller=new AbortController();let object="";
    setFailed(false);setSrc("");
    // Never expose handles as public URLs, and only fetch visible images or a video explicitly opened by a viewer.
    void (async()=>{
      try{
        const response=await fetch("/api/v1/canonical/media",{method:"POST",headers:{"X-Max-Init-Data":raw,"Content-Type":"application/json"},body:JSON.stringify({handle:media.handle}),signal:controller.signal,redirect:"error",cache:"no-store"});
        if(!response.ok)throw Error();
        const blob=await response.blob();
        if(controller.signal.aborted||readMaxInitData()!==raw)return;
        if(!blob.type.startsWith(media.type+"/"))throw Error();
        object=URL.createObjectURL(blob);setSrc(object);
      }catch{if(!controller.signal.aborted)setFailed(true);}
    })();
    const timer=window.setInterval(()=>{if(readMaxInitData()!==raw){controller.abort();if(object)URL.revokeObjectURL(object);object="";setSrc("");setFailed(true);}},1000);
    return()=>{window.clearInterval(timer);controller.abort();if(object)URL.revokeObjectURL(object);};
  },[visible,open,media.handle,media.type,attempt]);
  return <div ref={node} className="w-full h-full min-h-0 relative">
    {src&&!failed?(media.type==="video"?<video src={src} controls playsInline preload="none" className="block w-full h-full object-contain" onError={()=>setFailed(true)}/>:<img src={src} alt="Работа из общей ленты" decoding="async" className={"block w-full h-full "+(open?"object-contain":"object-cover")} onError={()=>setFailed(true)}/>)
    :<div className="feed-media-fallback">{failed?<span>Медиа недоступно</span>:media.type==="video"&&!open?<><Film/><span>Видео</span></>:<><LoaderCircle className="animate-spin"/><span>Загрузка…</span></>}
      {failed&&open&&<button type="button" className="rounded-lg border p-2" onClick={()=>setAttempt(n=>n+1)}>Повторить загрузку</button>}</div>}
  </div>;
}
function useSharedFeed(api:MiniAppApi,limit=20){
  const [items,setItems]=useState<Item[]>([]),[cursor,setCursor]=useState<string|null>(null),[busy,setBusy]=useState(true),[error,setError]=useState(false),[attempt,setAttempt]=useState(0);
  const pending=useRef<AbortController|null>(null);
  const fetchPage=async(next?:string)=>{
    if(next&&pending.current)return;
    pending.current?.abort();const controller=new AbortController();pending.current=controller;
    const auth=readMaxInitData();setBusy(true);setError(false);
    try{
      const data=await api.request<Page>("/canonical/feed?limit="+limit+(next?"&cursor="+encodeURIComponent(next):""),{method:"GET",cache:"no-store",redirect:"error"},controller.signal);
      if(controller.signal.aborted||readMaxInitData()!==auth)return;
      setItems(old=>next?[...old,...data.items.filter(item=>!old.some(existing=>existing.id===item.id))]:data.items);
      setCursor(data.next_cursor);
    }catch{if(!controller.signal.aborted)setError(true);}
    finally{if(pending.current===controller){pending.current=null;setBusy(false);}}
  };
  useEffect(()=>{
    const raw=readMaxInitData();void fetchPage();
    const timer=window.setInterval(()=>{if(readMaxInitData()!==raw){pending.current?.abort();setItems([]);setCursor(null);setBusy(false);setError(true);}},1000);
    return()=>{clearInterval(timer);pending.current?.abort();pending.current=null;};
  },[api,limit,attempt]);
  return {items,cursor,busy,error,refresh:()=>setAttempt(n=>n+1),more:()=>{if(cursor)void fetchPage(cursor);}};
}
function SharedViewer({item,onClose}:{item:Item;onClose:()=>void}){
  const [index,setIndex]=useState(0),dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=dialog.current;if(!el)return;el.showModal();return()=>{if(el.open)el.close();};},[]);
  const media=item.media[index];
  return createPortal(<dialog ref={dialog} aria-label="Просмотр работы" className="fixed inset-0 w-full max-w-none h-full max-h-none m-0 bg-black text-white p-3 z-[1100]" onCancel={event=>{event.preventDefault();onClose();}}>
    <div className="h-full grid grid-rows-[auto_minmax(0,1fr)_auto] gap-3 pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)]">
      <header className="flex items-center justify-between gap-3"><strong>{item.model}</strong><button className="min-w-11 min-h-11" aria-label="Закрыть" onClick={onClose}><X/></button></header>
      {media&&<SharedMedia key={media.handle} media={media} open/>}
      <footer className="flex justify-between items-center gap-2"><button className="p-3" disabled={index===0} onClick={()=>setIndex(i=>i-1)}>←</button><span>{index+1} / {item.media.length}</span><button className="p-3" disabled={index+1>=item.media.length} onClick={()=>setIndex(i=>i+1)}>→</button></footer>
    </div>
  </dialog>,document.body);
}
export function SharedFeedGallery({api,onAccount}:{api:MiniAppApi;onAccount?:()=>void}){
  const {items,cursor,busy,error,refresh,more}=useSharedFeed(api);
  const [kind,setKind]=useState<"all"|"image"|"video">("all"),[selected,setSelected]=useState<Item|null>(null);
  const visible=items.filter(item=>kind==="all"||item.kind===kind);
  return <div className="apix-feed-gallery">
    <header className="apix-feed-toolbar feed-gallery-toolbar"><div className="feed-gallery-heading"><h1>Лента</h1><button type="button" className="feed-gallery-refresh" disabled={busy} onClick={refresh} aria-label="Обновить ленту"><RefreshCw/></button></div>
      <div className="feed-gallery-controls"><div role="group" aria-label="Тип работ" className="feed-gallery-filter-group">{([["all","Все"],["image","Фото"],["video","Видео"]] as const).map(([v,label])=><button key={v} type="button" aria-pressed={kind===v} onClick={()=>setKind(v)}>{label}</button>)}</div></div>
    </header>
    {visible.length>0&&<div className="apix-media-grid apix-feed-mosaic feed-gallery-grid" aria-busy={busy}>{visible.map(item=><article key={item.id} className="apix-feed-card feed-gallery-card">
      <div className="apix-feed-media feed-card-media">
        {item.media[0]?<SharedMedia key={item.media[0].handle} media={item.media[0]}/>:<div className="feed-media-fallback"><ImageIcon/>Нет превью</div>}
        <button type="button" className="apix-focus-ring feed-card-open" disabled={!item.media.length} aria-label={"Открыть работу "+item.id} onClick={()=>setSelected(item)}/>
        {item.kind==="video"&&<div className="feed-card-badges"><span><Film/>Видео</span></div>}
        <div className="feed-card-tools"><button type="button" className="feed-card-icon-button" disabled={!item.media.length} aria-label="Открыть внутри приложения" onClick={()=>setSelected(item)}><Maximize2/></button></div>
      </div>
      <div className="feed-card-caption"><strong className="feed-card-model">{item.model}</strong><div className="feed-card-stats"><span className="feed-card-stat" aria-label={"Лайков: "+item.likes}><Heart/>{item.likes}</span><span className="feed-card-stat" aria-label={"Поделились: "+item.shares}><Share2/>{item.shares}</span><span className="feed-card-stat" aria-label={"Повторов: "+item.repeat_count}><Repeat2/>{item.repeat_count}</span></div></div>
    </article>)}</div>}
    {!visible.length&&<div className="feed-gallery-empty" role="status">{busy?<><LoaderCircle className="animate-spin"/><p>Загружаем работы…</p></>:error?<><Images/><p>Не удалось загрузить ленту.</p></>:<><Images/><p>{cursor?"В этой странице нет работ выбранного типа.":"Работ пока нет."}</p></>}</div>}
    <div className="feed-gallery-more" role="status">{error?<button className="rounded-lg border p-3" onClick={cursor?more:refresh}>Повторить загрузку</button>:busy?<span><LoaderCircle className="animate-spin"/>Загружаем…</span>:cursor?<button type="button" className="rounded-lg border p-3" onClick={more}>Загрузить ещё</button>:<span>Это всё по текущей подборке</span>}</div>
    {onAccount&&<button type="button" className="text-sm p-3" onClick={onAccount}>Связать аккаунт (необязательно)</button>}
    {selected&&items.some(item=>item.id===selected.id)&&<SharedViewer key={selected.id} item={selected} onClose={()=>setSelected(null)}/>}
  </div>;
}
export function SharedHomeWorks({api,onFeed}:{api:MiniAppApi;onFeed:()=>void}){
  const {items,busy,error,refresh}=useSharedFeed(api,8);
  const [selected,setSelected]=useState<Item|null>(null);
  return <section aria-busy={busy}><div className="lilac-section-title"><h2><Images size={21}/>Работы из общей ленты</h2><button onClick={onFeed}>Вся лента <ArrowRight size={15}/></button></div>
    {items.length?<div className="lilac-preview-rail">{items.map(item=><button type="button" key={item.id} onClick={()=>setSelected(item)} aria-label={"Открыть работу "+item.id}><span className="lilac-video-frame" style={{display:"block",aspectRatio:"4 / 5",overflow:"hidden"}}>{item.media[0]?<SharedMedia key={item.media[0].handle} media={item.media[0]}/>:<ImageIcon/>}</span><strong>{item.model}</strong><small>{item.kind==="video"?"Видео":"Фото"} · ♥ {item.likes}</small></button>)}</div>:<div className="lilac-empty" role="status">{busy?"Загружаем работы…":error?<><p>Не удалось загрузить работы.</p><button className="lilac-primary" onClick={refresh}>Повторить загрузку</button></>:"Работ пока нет."}</div>}
    {selected&&items.some(item=>item.id===selected.id)&&<SharedViewer key={selected.id} item={selected} onClose={()=>setSelected(null)}/>}
  </section>;
}
