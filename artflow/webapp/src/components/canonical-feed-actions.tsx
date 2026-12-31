import {useEffect,useRef,useState} from "react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";

export type LikeState={id:string;liked:boolean;likes_count:number};
export type PublicationState={id:string;published:boolean;revision:number};
export type Work={work_id:string;model:string;kind:"image"|"video"|"music";status:"pending"|"processing"|"done"|"failed";created_at:string;finished_at:string|null;credits:string;is_public:boolean;can_publish:boolean;publication_revision:number;media:{handle:string;type:"image"|"video"}[]};
export type WorksPage={items:Work[];next_cursor:string|null};
const idPattern=/^[1-9][0-9]{0,18}$/;
const count=(n:unknown):n is number=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
const validLike=(v:unknown,id:string):v is LikeState=>!!v&&typeof v==="object"&&(v as LikeState).id===id&&typeof (v as LikeState).liked==="boolean"&&count((v as LikeState).likes_count);
const validPublication=(v:unknown,id:string):v is PublicationState=>!!v&&typeof v==="object"&&(v as PublicationState).id===id&&typeof (v as PublicationState).published==="boolean"&&count((v as PublicationState).revision);

// Read canonical actor-specific state first. No optimistic toggle, no inferred false,
// no retries of an uncertain mutation. A subsequent explicit read reconciles state.
function useAction<T>(api:MiniAppApi,id:string,resource:"like"|"publication",validate:(v:unknown,id:string)=>v is T,onSuccess?:(v:T,write:boolean)=>void){
  const [state,setState]=useState<T|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const auth=useRef(readMaxInitData()),active=useRef(false),requestRef=useRef<AbortController|null>(null);
  useEffect(()=>{
    active.current=true;auth.current=readMaxInitData();setState(null);setBusy(false);setError(false);
    return()=>{active.current=false;requestRef.current?.abort();requestRef.current=null;};
  },[api,id,resource]);
  const send=async(body?:object)=>{
    const actor=auth.current;
    if(!active.current||!actor||actor!==readMaxInitData()||requestRef.current||!idPattern.test(id))return;
    const c=new AbortController();requestRef.current=c;setBusy(true);setError(false);
    const safe=()=>active.current&&!c.signal.aborted&&actor===readMaxInitData();
    try{
      const data=await api.request<unknown>("/canonical/feed/"+id+"/"+resource,{method:body?"PUT":"GET",cache:"no-store",redirect:"error",...(body?{body:JSON.stringify(body)}:{})},c.signal);
      if(!safe())return;
      if(!validate(data,id))throw Error();
      setState(data);onSuccess?.(data,!!body);
    }catch{if(safe()){setState(null);setError(true);}}
    finally{if(requestRef.current===c){requestRef.current=null;if(safe())setBusy(false);}}
  };
  return {state,busy,error,send};
}

export function CanonicalLike({api,id,onCount}:{api:MiniAppApi;id:string;onCount:(n:number)=>void}){
  const {state,busy,error,send}=useAction(api,id,"like",validLike,v=>onCount(v.likes_count));
  return <div className="p-3 grid gap-2">
    {error&&<p role="alert">Не удалось подтвердить реакцию. Проверьте текущее состояние.</p>}
    <button className="rounded-lg border p-2 min-h-11" disabled={busy} aria-pressed={state?.liked} onClick={()=>void send(state?{liked:!state.liked}:undefined)}>
      {busy?"Проверка…":state?(state.liked?"Убрать лайк":"Поставить лайк"):"Проверить реакцию"}
    </button>
  </div>;
}

export function CanonicalPublication({api,work,onChange}:{api:MiniAppApi;work:Work;onChange:(id:string,published:boolean)=>void}){
  const {state,busy,error,send}=useAction(api,work.work_id,"publication",validPublication,(v,write)=>{if(write)onChange(v.id,v.published);});
  // Publishing is offered only for the central owned row's explicitly approved result.
  // Removing an existing publication is allowed even if it is no longer publishable.
  const allowed=state?(state.published||work.can_publish):(work.is_public||work.can_publish);
  return <div className="grid gap-2">
    <p>{(state?.published??work.is_public)?"В общей ленте":"Не опубликована"}</p>
    {error&&<p role="alert">Состояние публикации не подтверждено. Проверьте его заново.</p>}
    {allowed&&<button className="rounded-lg border p-2 min-h-11" disabled={busy} onClick={()=>void send(state?{published:!state.published,expected_revision:state.revision}:undefined)}>
      {busy?"Проверка…":state?(state.published?"Убрать из ленты":"Опубликовать"):"Проверить публикацию"}
    </button>}
  </div>;
}
