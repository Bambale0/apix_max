import {useEffect,useRef,useState} from "react";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";
import type {CanonicalPhotoIntent} from "./canonical-photo";

type Availability={can_repeat:boolean;source_revision:number|null};
export function CanonicalRepeat({api,id,onQuote}:{api:MiniAppApi;id:string;onQuote:(value:CanonicalPhotoIntent)=>void}){
  const [available,setAvailable]=useState<Availability|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(false);
  const c=useRef<AbortController|null>(null),mounted=useRef(false),auth=useRef(readMaxInitData());
  useEffect(()=>{
    mounted.current=true;auth.current=readMaxInitData();setAvailable(null);setBusy(false);setError(false);
    return()=>{mounted.current=false;c.current?.abort();c.current=null;};
  },[api,id]);
  const run=async(quote=false)=>{
    if(!/^[1-9][0-9]{0,9}$/.test(id)||!mounted.current||!auth.current||readMaxInitData()!==auth.current||c.current)return;
    const controller=new AbortController();c.current=controller;setBusy(true);setError(false);
    const safe=()=>mounted.current&&!controller.signal.aborted&&readMaxInitData()===auth.current;
    try{
      const path="/canonical/feed/"+id+"/repeat/";
      if(quote){
        const revision=available?.source_revision;
        if(!available?.can_repeat||revision==null||!Number.isSafeInteger(revision)||revision<0)throw Error();
        const value=await api.request<CanonicalPhotoIntent>(path+"quote",{method:"POST",body:JSON.stringify({expected_revision:revision}),cache:"no-store",redirect:"error"},controller.signal);
        if(!safe())return;
        if(value.source_id!==id||value.source_revision!==revision||value.status!=="quoted"||value.model!=="nano-banana-2")throw Error();
        onQuote(value);setAvailable(null);
      }else{
        const value=await api.request<Availability>(path+"availability",{cache:"no-store",redirect:"error"},controller.signal);
        if(!safe())return;
        if(typeof value.can_repeat!=="boolean"||value.can_repeat&&(typeof value.source_revision!=="number"||!Number.isSafeInteger(value.source_revision)||value.source_revision<0)||!value.can_repeat&&value.source_revision!==null)throw Error();
        setAvailable(value);
      }
    }catch{if(safe()){setAvailable(null);setError(true);}}
    finally{if(c.current===controller){c.current=null;if(safe())setBusy(false);}}
  };
  return <div className="p-3 grid gap-2">
    {error&&<p role="alert">Повтор недоступен. Проверьте текущий запуск и исходную работу.</p>}
    {available?.can_repeat===false?<p>Для этой работы повтор недоступен.</p>:<button className="rounded-lg border p-2 min-h-11" disabled={busy} onClick={()=>void run(available?.can_repeat===true)}>
      {busy?"Проверка…":available?.can_repeat?"Повторить — рассчитать стоимость":"Проверить возможность повтора"}
    </button>}
  </div>;
}
