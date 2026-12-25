import {useEffect,useRef,useState} from "react";
import {Bot,Camera,Film} from "lucide-react";
import {Button} from "@/components/ui/button";
import {Card,CardHeader,CardTitle,CardContent} from "@/components/ui/card";
import {Textarea} from "@/components/ui/textarea";
import type {MiniAppApi} from "@/lib/api";
import {readMaxInitData} from "@/lib/max";
import {privateMediaId,type NativeInput,type NativeQuote} from "@/lib/max-generation";
import {TEXT_SERVICES,ownServiceTask,serviceInput,terminalServiceTask,validServiceQuote,type TextMode} from "@/lib/native-text-services";
import type {ModelInfo,GenerationTask} from "@/lib/types";

type Source={id:string;name:string};
type Draft={message:string;source:Source|null};
type Props={api:MiniAppApi;actor:number;mode:TextMode;onTask:(task:GenerationTask)=>void;onUse?:(prompt:string)=>void;onBalance:()=>void};
const MAX_FILE=20*1024*1024;
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
function restore(key:string,mode:TextMode):Draft{
  const fallback={message:TEXT_SERVICES[mode].instruction,source:null};
  try{
    const raw=JSON.parse(sessionStorage.getItem(key)||"null");
    if(!raw||typeof raw.message!=="string"||Array.from(raw.message).length>4000)return fallback;
    const source=raw.source&&uuid.test(raw.source.id)&&typeof raw.source.name==="string"&&raw.source.name.length<=255?raw.source:null;
    return {message:raw.message,source:mode==="assistant"?null:source};
  }catch{return fallback;}
}
function errorText(cause:unknown){return cause instanceof Error?cause.message:"Не удалось выполнить операцию.";}
export function NativeTextPanel({api,actor,mode,onTask,onUse,onBalance}:Props){
  const cfg=TEXT_SERVICES[mode],Icon=mode==="assistant"?Bot:mode==="photo"?Camera:Film;
  const key=`apix:max-text-draft:v1:${actor}:${mode}`;
  const [draft,setDraft]=useState<Draft>(()=>restore(key,mode));
  const [model,setModel]=useState<ModelInfo|null>(null),[loaded,setLoaded]=useState(false);
  const [history,setHistory]=useState<GenerationTask[]>([]),[task,setTask]=useState<GenerationTask|null>(null);
  const [quote,setQuote]=useState<{input:NativeInput;quote:NativeQuote}|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const [refresh,setRefresh]=useState(0);
  const auth=useRef(readMaxInitData()),mounted=useRef(false),lock=useRef(false),callback=useRef(onTask),lastNotification=useRef("");
  callback.current=onTask;
  const active=()=>mounted.current&&Boolean(auth.current)&&auth.current===readMaxInitData();
  const requireSession=()=>{if(!active())throw new Error("Сессия MAX изменилась. Откройте приложение заново.");};
  const remember=(job:GenerationTask)=>{
    requireSession();
    if(!ownServiceTask(job,mode))throw new Error("Предыдущая задача относится к другому сервису. Проверьте раздел «Мои работы».");
    setTask(job);setHistory(old=>[job,...old.filter(row=>row.id!==job.id)]);
    const notice=`${job.id}:${job.status}:${Boolean(job.recovery_required)}`;if(notice!==lastNotification.current){lastNotification.current=notice;callback.current(job);}
  };
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(()=>{try{sessionStorage.setItem(key,JSON.stringify(draft));}catch{/* visible draft retained in memory */}},[draft,key]);
  useEffect(()=>{
    const c=new AbortController();setLoaded(false);setError("");
    void Promise.all([api.request<ModelInfo[]>(`/models/${cfg.kind}`,{cache:"no-store",redirect:"error"},c.signal),api.getRecentHistory(c.signal)])
      .then(async ([models,jobs])=>{
        if(c.signal.aborted||!active())return;
        setModel(Array.isArray(models)?models.find(row=>row.key===cfg.model&&row.native_generation&&row.modes.includes(cfg.mode))||null:null);
        const own=jobs.filter(row=>ownServiceTask(row,mode));setHistory(own);
        setTask(own.sort((a,b)=>b.id-a.id)[0]||null);
        const previous=await api.recoverNative(cfg.kind,actor);
        if(!c.signal.aborted&&active()&&previous){
          if(ownServiceTask(previous,mode))remember(previous);else setError("Предыдущий запуск относится к другому сервису. Проверьте «Мои работы».");
        }
      }).catch(e=>{if(!c.signal.aborted&&active())setError(errorText(e));})
      .finally(()=>{if(!c.signal.aborted&&active())setLoaded(true);});
    return()=>c.abort();
  },[api,actor,mode,refresh]);
  useEffect(()=>{
    if(!task||terminalServiceTask(task)||!ownServiceTask(task,mode))return;
    const c=new AbortController();let timer:number;
    const poll=async()=>{
      try{requireSession();const latest=await api.getGeneration(task.id,c.signal);if(!c.signal.aborted&&active()){
        if(!ownServiceTask(latest,mode)||latest.id!==task.id)throw new Error("Сервер не подтвердил задачу.");
        remember(latest);if(!terminalServiceTask(latest))timer=window.setTimeout(poll,4000);
      }}catch(e){if(!c.signal.aborted&&active()){setError(errorText(e));timer=window.setTimeout(poll,10000);}}
    };
    timer=window.setTimeout(poll,2500);
    return()=>{c.abort();window.clearTimeout(timer);};
  },[api,task?.id,task?.status,mode]);
  const change=(value:Draft)=>{setDraft(value);setQuote(null);setError("");};
  async function upload(file:File){
    if(lock.current||!model||!loaded)return;
    if(file.size<=0||file.size>MAX_FILE){setError("Файл должен быть не больше 20 МБ.");return;}
    lock.current=true;setBusy(true);setError("");setQuote(null);
    const c=new AbortController();const timeout=window.setTimeout(()=>c.abort(),30000);
    try{
      requireSession();const result=await api.uploadNativeMedia(file,c.signal);requireSession();
      const id=privateMediaId(result.url);
      if(!id||result.kind!==cfg.mode)throw new Error("Сервер не подтвердил тип файла.");
      setDraft(old=>({...old,source:{id,name:file.name.slice(0,255)}}));
    }catch(e){if(active())setError(errorText(e));}
    finally{window.clearTimeout(timeout);lock.current=false;if(active())setBusy(false);}
  }
  async function priced(input:NativeInput){
    const c=new AbortController();const timeout=window.setTimeout(()=>c.abort(),15000);
    try{return await api.quoteNative(cfg.kind,input,c.signal);}finally{window.clearTimeout(timeout);}
  }
  async function prepare(){
    if(lock.current||!model||!loaded)return;lock.current=true;setBusy(true);setError("");setQuote(null);
    try{
      requireSession();
      const previous=await api.recoverNative(cfg.kind,actor);requireSession();
      if(previous){remember(previous);return;}
      const input=serviceInput(mode,model,draft.message,draft.source?.id||null,history);
      const value=await priced(input);requireSession();
      if(!validServiceQuote(value))throw new Error("Сервер не подтвердил стоимость.");
      setQuote({input,quote:value});
    }catch(e){if(active())setError(errorText(e));}
    finally{lock.current=false;if(active())setBusy(false);}
  }
  async function confirm(){
    if(lock.current||!quote||!quote.quote.can_run)return;
    lock.current=true;setBusy(true);setError("");
    const snapshot=quote;
    try{
      requireSession();const fresh=await priced(snapshot.input);requireSession();
      if(!validServiceQuote(fresh))throw new Error("Сервер не подтвердил стоимость.");
      if(fresh.quote_revision!==snapshot.quote.quote_revision||fresh.cost_minor!==snapshot.quote.cost_minor||!fresh.can_run){setQuote({input:snapshot.input,quote:fresh});setError("Условия изменились. Проверьте расчёт повторно.");return;}
      const job=await api.submitNative(cfg.kind,actor,snapshot.input,fresh);requireSession();
      remember(job);setQuote(null);
      if(mode==="assistant"&&job.prompt===snapshot.input.prompt)setDraft({message:"",source:null});
    }catch(e){if(active())setError(errorText(e));}
    finally{lock.current=false;if(active())setBusy(false);}
  }
  const pending=Boolean(task&&!terminalServiceTask(task));
  const result=task?.status==="done"?task.result?.text:null;
  return <Card className="min-w-0" aria-label={cfg.title}>
    <CardHeader><CardTitle className="flex items-center gap-2"><Icon className="size-5"/>{cfg.title}</CardTitle></CardHeader>
    <CardContent className="grid gap-3">
      {mode==="assistant"&&<div role="log" aria-live="polite" aria-label="Диалог с помощником" className="max-h-[45dvh] overflow-y-auto grid gap-2">
        {[...history].filter(row=>row.status==="done"&&row.result?.text).sort((a,b)=>a.id-b.id).slice(-10).map(row=><div key={row.id} className="grid gap-1"><p className="rounded-lg bg-primary/10 p-2 whitespace-pre-wrap break-words"><strong>Вы:</strong> {row.prompt}</p><p className="rounded-lg bg-secondary p-2 whitespace-pre-wrap break-words"><strong>APIX:</strong> {row.result?.text}</p><Button variant="outline" size="sm" onClick={()=>void navigator.clipboard.writeText(row.result!.text!).catch(()=>setError("Не удалось скопировать текст."))}>Скопировать ответ</Button></div>)}
      </div>}
      {!loaded?<p role="status">Проверяем доступность сервиса…</p>:!model?<p role="status">Сервис пока недоступен в MAX.</p>:null}
      {mode!=="assistant"&&<label className="grid gap-1 text-sm">Исходный {mode==="photo"?"файл фото":"видеофайл"} · до 20 МБ
        <input aria-label={mode==="photo"?"Выбрать фото для анализа":"Выбрать видео для анализа"} disabled={!loaded||!model||busy||pending} type="file" accept={mode==="photo"?"image/*":"video/*"} onChange={event=>{const file=event.target.files?.[0];event.target.value="";if(file)void upload(file);}}/>
        {draft.source&&<span className="break-all">{draft.source.name} <Button size="sm" variant="outline" type="button" disabled={busy||pending} onClick={()=>change({...draft,source:null})}>Убрать</Button></span>}
      </label>}
      {mode==="video"&&<p className="text-xs text-muted-foreground">Анализ по выбранным кадрам, без аудио. Исходный файл сохраняется приватно.</p>}
      <Textarea aria-label={mode==="assistant"?"Сообщение помощнику":"Задание для анализа"} maxLength={4000} placeholder={mode==="assistant"?"Спросите о чём угодно":"Что описать?"} value={draft.message} disabled={busy||pending} onChange={e=>change({...draft,message:e.target.value})}/>
      {!quote?<Button disabled={!loaded||!model||busy||pending||!draft.message.trim()||(mode!=="assistant"&&!draft.source)} onClick={()=>void prepare()}>Проверить стоимость</Button>:
        <div className="grid gap-2 border rounded-lg p-2" aria-label="Подтверждение стоимости">
          <p>Стоимость: <strong>{quote.quote.cost_minor===0?"Бесплатно":`${quote.quote.cost_credits} кр.`}</strong></p>
          {quote.quote.cost_minor===0&&<p className="text-xs">В пределах дневного лимита.</p>}
          <p>Баланс: {quote.quote.balance_credits} кр.</p>
          {!quote.quote.can_run&&<Button variant="outline" onClick={onBalance}>Пополнить баланс</Button>}
          <Button disabled={busy||!quote.quote.can_run} onClick={()=>void confirm()}>{quote.quote.cost_minor===0?"Подтвердить бесплатный запуск":`Запустить за ${quote.quote.cost_credits} кр.`}</Button>
          <Button variant="outline" disabled={busy} onClick={()=>setQuote(null)}>Отмена</Button>
        </div>}
      {busy&&<p role="status">Проверяем…</p>}
      {pending&&<p role="status">Задача #{task?.id} принята. {task?.recovery_required?"Проверяем результат, не запускайте повторно.":"Ожидаем результат."}</p>}
      {task?.status==="failed"&&<p role="status">Не удалось получить ответ. Проверьте историю задачи.</p>}
      {error&&<p role="alert" className="text-destructive break-words">{error}</p>}
      {result&&mode!=="assistant"&&<div className="grid gap-2"><Textarea aria-label="Готовый промпт" readOnly value={result}/><Button variant="outline" onClick={()=>void navigator.clipboard.writeText(result).catch(()=>setError("Не удалось скопировать текст."))}>Скопировать</Button>{onUse&&<Button onClick={()=>onUse(result)}>Использовать в редакторе</Button>}</div>}
      <Button variant="outline" size="sm" disabled={busy} onClick={()=>setRefresh(n=>n+1)}>Проверить историю</Button>
    </CardContent>
  </Card>;
}
