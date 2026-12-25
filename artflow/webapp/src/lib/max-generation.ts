import type { GenerationDraft, GenerationTask, ModelInfo } from "./types";

export type NativeInput = { model:string; prompt:string; mode:"text"|"image"|"video"|"audio"; count:number;
  duration?:number; aspect_ratio?:string; quality?:string; resolution?:string; reference_ids:string[] };
export type NativeQuote = { quote_revision:number; cost_minor:number; cost_credits:number; balance_credits:number; can_run:boolean };
export type NativeKind = "image" | "video";
export type IntentKind = NativeKind | "repeat" | "trend";
export type NativeRepeatInput = { source_id:number;recipe_key:string;reference_ids:string[] };
export type NativeRepeatPlan = { recipe_key:string;model:string;kind:NativeKind;reference_count:number;reference_slots?:string[];count:number;mode:"text"|"image";duration:number|null;aspect_ratio:string|null;quality:string|null;resolution:string|null };

export function privateMediaId(raw:string,origin=window.location.origin):string|null {
  try { const u=new URL(raw,origin); if(u.origin!==origin||u.username||u.password||u.search||u.hash)return null;
    return /^\/api\/v1\/media\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/.exec(u.pathname)?.[1]||null;
  }catch{return null;}
}

/** Do not silently drop advanced controls or external media on native routes. */
export function nativeInput(kind:NativeKind,draft:GenerationDraft,model:ModelInfo,origin=window.location.origin):NativeInput {
  if(!model.native_generation||draft.promptId!==null||draft.model!==model.key)throw new Error("Этот сценарий пока не подключён к MAX.");
  if(draft.videoUrl||draft.audioIds.length||draft.characterIds.length||draft.seedanceControlIds?.length||draft.seedanceVideoRefs?.length||draft.seed!==null||draft.grokMode!=="normal"||draft.wanFirstFrameUrl||draft.wanLastFrameUrl||draft.wanReferenceAudioUrls?.length||draft.wanReferenceVideoUrls?.length||draft.wanReferenceFileUrls?.length||draft.wanReferenceLinkUrls?.length||draft.wanAudio===false||draft.wanNsfwChecker===false)
    throw new Error("Расширенные параметры этой модели пока не подключены к MAX. Материалы сохранены.");
  if(draft.taskCount>1)throw new Error("Пакетный запуск отдельных задач пока не подключён к MAX.");
  const refs=draft.referenceUrls.map(url=>{const id=privateMediaId(url,origin);if(!id)throw new Error("Загрузите референс с устройства в MAX.");return id;});
  const mode=refs.length?"image":"text";
  if(!model.modes.includes(mode)||refs.length>(model.max_refs||0))throw new Error("Модель не поддерживает выбранные материалы.");
  if(kind==="video"&&draft.mode!==mode)throw new Error("Выбранный режим и референсы не совпадают.");
  const input:NativeInput={model:model.key,prompt:draft.prompt.trim(),mode,count:kind==="image"?draft.count:1,reference_ids:refs};
  if(!input.prompt)throw new Error("Введите промпт.");
  if(model.aspect_ratios?.length)input.aspect_ratio=draft.aspectRatio;
  if(model.quality_options?.length)input.quality=draft.quality;
  if(model.resolution_options?.length)input.resolution=draft.resolution;
  if(kind==="video"&&model.duration_options?.length)input.duration=draft.duration;
  return input;
}

interface Intent { key:string; hash:string; revision:number; minor:number }
interface Transport<T extends object=NativeInput> { lookup: (key:string)=>Promise<GenerationTask|null>; submit: (body:T & {request_key:string;quote_revision:number;quoted_minor:number})=>Promise<GenerationTask> }
interface IntentDeps {storage:Pick<Storage,"getItem"|"setItem"|"removeItem">;lock:<T>(name:string,work:()=>Promise<T>)=>Promise<T>;uuid:()=>string;digest:(value:string)=>Promise<string>}
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
function browserDeps():IntentDeps {
  if(!navigator.locks||!crypto.subtle||!crypto.randomUUID)throw new Error("Клиент MAX не поддерживает безопасное сохранение запуска. Обновите приложение.");
  return {storage:localStorage,lock:async(name,work)=>await navigator.locks.request(name,work),uuid:()=>crypto.randomUUID(),
    digest:async value=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(value)))).map(b=>b.toString(16).padStart(2,"0")).join("")};
}
function validTask(task:GenerationTask){return Number.isSafeInteger(task.id)&&task.id>0&&typeof task.status==="string";}
/** Local write-ahead intent: never stores a raw prompt, file URL or credential. */
export async function submitNativeIntent<T extends object>(actor:number,kind:IntentKind,input:T,quote:NativeQuote,transport:Transport<T>,deps:IntentDeps=browserDeps()):Promise<GenerationTask> {
  if(!Number.isSafeInteger(actor)||actor<=0||!Number.isSafeInteger(quote.quote_revision)||!Number.isSafeInteger(quote.cost_minor)||quote.cost_minor<1 )throw new Error("Нельзя подтвердить стоимость запуска.");
  const slot=`apix:max-intent:v1:${actor}:${kind}`;
  const hash=await deps.digest(JSON.stringify(input));
  return deps.lock(slot,async()=>{
    let pending:Intent|null=null;
    const raw=deps.storage.getItem(slot);
    if(raw){try{pending=JSON.parse(raw) as Intent;}catch{throw new Error("Не удалось прочитать сохранённый запуск. Не создавайте новую задачу.");}
      if(!pending||!UUID.test(pending.key)||!/^[0-9a-f]{64}$/.test(pending.hash)||!Number.isSafeInteger(pending.revision)||!Number.isSafeInteger(pending.minor))throw new Error("Повреждён сохранённый запуск.");
      const existing=await transport.lookup(pending.key);
      if(existing){if(!validTask(existing))throw new Error("Сервер не подтвердил задачу.");deps.storage.removeItem(slot);return existing;}
      if(pending.hash!==hash||pending.revision!==quote.quote_revision||pending.minor!==quote.cost_minor)throw new Error("Предыдущий запуск не подтверждён. Восстановите его исходные параметры, чтобы не списать кредиты повторно.");
    }else{
      if(!quote.can_run)throw new Error("Недостаточно кредитов.");
      pending={key:deps.uuid(),hash,revision:quote.quote_revision,minor:quote.cost_minor};
      const encoded=JSON.stringify(pending);deps.storage.setItem(slot,encoded);
      if(deps.storage.getItem(slot)!==encoded)throw new Error("Не удалось сохранить ключ запуска. Генерация не отправлена.");
    }
    if(!quote.can_run)throw new Error("Недостаточно кредитов.");
    let task:GenerationTask;
    try{task=await transport.submit({...input,request_key:pending.key,quote_revision:pending.revision,quoted_minor:pending.minor});}
    catch(error){
      const details=(error as {details?:{admission?:unknown}} | null)?.details;
      if(details?.admission==="not_admitted"){
        const existing=await transport.lookup(pending.key);
        if(existing){if(!validTask(existing))throw new Error("Сервер не подтвердил задачу.");deps.storage.removeItem(slot);return existing;}
        deps.storage.removeItem(slot);
      }
      throw error;
    }
    if(!validTask(task))throw new Error("Запуск не подтверждён. Повторите проверку, не создавая новую задачу.");
    deps.storage.removeItem(slot);return task;
  });
}

export async function recoverNativeIntent(actor:number,kind:IntentKind,lookup:Transport["lookup"],deps:IntentDeps=browserDeps()):Promise<GenerationTask|null>{
  const slot=`apix:max-intent:v1:${actor}:${kind}`;
  return deps.lock(slot,async()=>{
    const raw=deps.storage.getItem(slot);if(!raw)return null;
    let pending:Intent;try{pending=JSON.parse(raw);}catch{throw new Error("Не удалось прочитать сохранённый запуск.");}
    if(!pending||!UUID.test(pending.key)||!/^[0-9a-f]{64}$/.test(pending.hash))throw new Error("Повреждён сохранённый запуск.");
    const task=await lookup(pending.key);if(!task)return null;
    if(!validTask(task))throw new Error("Сервер не подтвердил задачу.");
    deps.storage.removeItem(slot);return task;
  });
}
