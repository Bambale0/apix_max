import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import {Input} from "@/components/ui/input";
import {Sheet} from "@/components/ui/sheet";
import type {MiniAppApi} from "@/lib/api";
import {privateMediaId,type NativeRepeatPlan,type NativeRepeatInput,type NativeQuote} from "@/lib/max-generation";
import type {FeedItem,GenerationTask} from "@/lib/types";
import {usePrivateMediaSource} from "@/lib/private-media";
import {readMaxInitData} from "@/lib/max";
import {readStudioBalance} from "@/lib/studio-balance";

function Slot({index,label,url,onFile,onClear,disabled}:{index:number;label?:string;url:string;onFile:(f:File)=>void;onClear:()=>void;disabled:boolean}){
  const preview=usePrivateMediaSource(url);
  return <div className="grid gap-1"><label>{label||`Референс ${index+1}`}<Input type="file" accept="image/*" disabled={disabled}
    onChange={event=>{const f=event.target.files?.[0];event.target.value="";if(f)onFile(f);}} /></label>
    {preview&&<img src={preview} alt={`Ваш референс ${index+1}`} className="max-h-36 object-contain"/>}
    {url&&<Button variant="outline" type="button" disabled={disabled} onClick={onClear}>Убрать референс {index+1}</Button>}</div>;
}
export function NativeRepeatSheet({api,actor,item,onClose,onTask,scenario="repeat"}:{api:MiniAppApi;actor:number;item:Pick<FeedItem,"id">;scenario?:"repeat"|"trend";onClose:()=>void;onTask:(task:GenerationTask)=>void}){
  const [plan,setPlan]=useState<NativeRepeatPlan|null>(null),[refs,setRefs]=useState<string[]>([]),[quote,setQuote]=useState<NativeQuote|null>(null);
  const [busy,setBusy]=useState(true),[error,setError]=useState(""),[storageFailed,setStorageFailed]=useState(false);
  const active=useRef(true),operation=useRef(false),auth=useRef(readMaxInitData());
  const ensureSession=()=>{if(!auth.current||auth.current!==readMaxInitData())throw new Error("Сессия MAX изменилась.");};
  const draftKey=`apix:max-${scenario}-draft:v1:${actor}:${item.id}`;
  function save(current:string[],recipe:string){
    try{localStorage.setItem(draftKey,JSON.stringify({recipe,refs:current}));setStorageFailed(false);}
    catch{setStorageFailed(true);}
  }
  useEffect(()=>{
    active.current=true;const c=new AbortController();
    void (async()=>{
      try{
        ensureSession();const recovered=await api.recoverNativeRepeat(actor,scenario);
        if(c.signal.aborted)return;
        if(recovered){if((scenario==="trend"?recovered.curated_trend_id:recovered.source_feed_gen_id)===item.id){try{localStorage.removeItem(draftKey);}catch{}}onTask(recovered);return;}
        const next=await api.repeatPlan(item.id,c.signal,scenario);
        if(!Number.isSafeInteger(next.reference_count)||next.reference_count<0||next.reference_count>50||!["image","video"].includes(next.kind))throw new Error("Сценарий повтора недоступен.");
        const values=Array<string>(next.reference_count).fill("");
        try{
          const draft=JSON.parse(localStorage.getItem(draftKey)||"null");
          if(draft?.recipe===next.recipe_key&&Array.isArray(draft.refs)&&draft.refs.length===values.length){
            draft.refs.forEach((url:unknown,i:number)=>{if(typeof url==="string"&&privateMediaId(url))values[i]=url;});
          }
        }catch{setStorageFailed(true);}
        if(!c.signal.aborted){setPlan(next);setRefs(values);}
      }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Не удалось открыть повтор.");}
      finally{if(!c.signal.aborted)setBusy(false);}
    })();
    return()=>{active.current=false;c.abort();};
  },[api,actor,item.id,draftKey]);
  const input=():NativeRepeatInput|null=>{
    if(!plan||refs.length!==plan.reference_count||refs.some(url=>!privateMediaId(url)))return null;
    return {source_id:item.id,recipe_key:plan.recipe_key,reference_ids:refs.map(url=>privateMediaId(url)!)};
  };
  const upload=async(index:number,file:File)=>{
    if(!plan||busy||operation.current||!file.type.startsWith("image/"))return;
    operation.current=true;setBusy(true);setError("");setQuote(null);
    try{
      ensureSession();const result=await api.uploadMedia(file);
      if(!active.current)return;
      if(!privateMediaId(result.url)||result.kind!=="image")throw new Error("Сервер не подтвердил референс.");
      const next=[...refs];next[index]=result.url;setRefs(next);save(next,plan.recipe_key);
    }catch(e){if(active.current)setError(e instanceof Error?e.message:"Не удалось загрузить референс.");}
    finally{operation.current=false;if(active.current)setBusy(false);}
  };
  const check=async()=>{
    if(busy||operation.current)return;const data=input();if(!data)return;
    operation.current=true;setBusy(true);setError("");
    try{ensureSession();const offer=await api.quoteNativeRepeat(data,undefined,scenario);if(active.current)setQuote(offer);}
    catch(e){if(active.current){setQuote(null);setError(e instanceof Error?e.message:"Стоимость недоступна.");}}
    finally{operation.current=false;if(active.current)setBusy(false);}
  };
  const submit=async()=>{
    const data=input();if(!data||!quote||!quote.can_run||busy||operation.current||storageFailed)return;
    operation.current=true;setBusy(true);setError("");
    try{
      ensureSession();const recovered=await api.recoverNativeRepeat(actor,scenario);
      if(recovered){if(active.current){if((scenario==="trend"?recovered.curated_trend_id:recovered.source_feed_gen_id)===item.id){try{localStorage.removeItem(draftKey);}catch{}}onTask(recovered);}return;}
      ensureSession();const fresh=await api.quoteNativeRepeat(data,undefined,scenario);
      if(fresh.quote_revision!==quote.quote_revision||fresh.cost_minor!==quote.cost_minor||!fresh.can_run){if(active.current)setQuote(fresh);return;}
      ensureSession();const task=await api.submitNativeRepeat(actor,data,fresh,scenario);
      if(active.current){try{localStorage.removeItem(draftKey);}catch{}onTask(task);}
    }catch(e){if(active.current)setError(e instanceof Error?e.message:"Запуск не подтверждён. Повторите проверку.");}
    finally{operation.current=false;if(active.current)setBusy(false);}
  };
  return <Sheet open title={scenario==="trend"?"Повторить тренд":"Повторить работу"} description="Исходный промпт скрыт. Используются только ваши референсы."
    onOpenChange={open=>{if(!open&&!operation.current)onClose();}}
    footer={<div className="grid gap-2">{quote&&<p role="status">Стоимость: {quote.cost_credits} кр. · Баланс: {quote.balance_credits} кр.</p>}
      {quote&&!quote.can_run?<Button onClick={()=>readStudioBalance()?.onOpen()}>Пополнить баланс</Button>:
        quote?<Button disabled={busy||storageFailed||!input()} onClick={()=>void submit()}>Подтвердить повтор</Button>:
          <Button disabled={busy||storageFailed||!input()} onClick={()=>void check()}>Проверить стоимость</Button>}</div>}>
      <div className="grid gap-3">{busy&&!plan&&<p role="status">Проверяем сценарий…</p>}{error&&<p role="alert">{error}</p>}
      {storageFailed&&<p role="alert">Хранилище недоступно. Запуск заблокирован для защиты от повторного списания.</p>}
      {plan&&<><p>{plan.model} · {plan.kind==="video"?"Видео":"Фото"} · {plan.count} результат(а)</p>
        {!!plan.duration&&<p>Длительность: {plan.duration} сек.</p>}
        {plan.reference_count===0?<p>Для этого сценария референсы не нужны.</p>:refs.map((url,i)=><Slot key={i} index={i} label={plan.reference_slots?.[i]} url={url} disabled={busy}
          onFile={file=>void upload(i,file)} onClear={()=>{const next=[...refs];next[i]="";setRefs(next);setQuote(null);save(next,plan.recipe_key);}}/>)}</>}
      </div>
  </Sheet>;
}
