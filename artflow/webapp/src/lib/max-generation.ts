import {emptyTypedRefs,typedReferenceIssue,seedanceAudioOnly} from "./typed-video-references.ts";
import type { GenerationDraft, GenerationTask, ModelInfo } from "./types";
import { decodeHappyWan, defaultHappyWan, happyWanPromptTooLong, type HappyWanOptions } from "./happywan.ts";

export type NativeInput = { model:string; prompt:string; mode:"text"|"image"|"video"|"audio"|"edit"; count:number;
  duration?:number; aspect_ratio?:string; quality?:string; resolution?:string; generate_audio?:boolean; reference_ids:string[]; conversation?:{role:"user"|"assistant";content:string}[] };
export type NativeQuote = { quote_revision:number; cost_minor:number; cost_credits:number; balance_credits:number; can_run:boolean; billable_duration_us?:number|null };
export type NativeKind = "image" | "video" | "assistant" | "analysis";
export type IntentKind = NativeKind | "repeat" | "trend";
export type NativeRepeatInput = { source_id:number;recipe_key:string;reference_ids:string[] };
export type NativeRepeatPlan = { recipe_key:string;model:string;kind:"image"|"video";reference_count:number;reference_slots?:string[];count:number;mode:"text"|"image";duration:number|null;aspect_ratio:string|null;quality:string|null;resolution:string|null };

export function privateMediaId(raw:string,origin=window.location.origin):string|null {
  try { const u=new URL(raw,origin); if(u.origin!==origin||u.username||u.password||u.search||u.hash)return null;
    return /^\/api\/v1\/media\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/.exec(u.pathname)?.[1]||null;
  }catch{return null;}
}

/** First opening uses the actual advertised MAX ratio, not the Telegram default. */
export function nativeHappyWanDefaults(model:ModelInfo):HappyWanOptions {
  const d=defaultHappyWan();
  return {...d,aspect_ratio:(model.aspect_ratios?.[0]??d.aspect_ratio) as HappyWanOptions["aspect_ratio"],
    resolution:(model.resolution_options?.includes(d.resolution)?d.resolution:model.resolution_options?.[0]??d.resolution) as HappyWanOptions["resolution"]};
}
export function nativeHappyWanInput(raw:unknown,prompt:string,model:ModelInfo,origin=window.location.origin):NativeInput {
  if(model.key!=="happywan"||!model.native_generation||!model.native_omni||!model.generate_audio_option)
    throw new Error("Расширенный HappyWan пока не подключён к MAX.");
  const value=decodeHappyWan(raw);
  if(!value)throw new Error("Проверьте параметры HappyWan.");
  const edit=value.scenario==="edit";
  if(edit&&!model.modes.includes("edit"))throw new Error("Редактирование видео пока недоступно в MAX. Материалы сохранены.");
  if(edit&&!value.video_urls.length)throw new Error("Для редактирования нужен видеореференс.");
  if(!prompt.trim()||happyWanPromptTooLong(prompt))throw new Error("Введите промпт до 20 000 символов.");
  if(!model.resolution_options?.includes(value.resolution)||(!edit&&(!model.aspect_ratios?.includes(value.aspect_ratio)||!model.duration_options?.includes(value.duration))))
    throw new Error("Выберите доступные формат, разрешение и длительность.");
  const groups=[["image",value.image_urls],["video",value.video_urls],["audio",value.audio_urls]] as const;
  const refs:string[]=[];
  if(value.scenario==="reference"||edit)for(const [kind,urls] of groups){
    if(urls.length>(model.reference_limits?.[kind]??0))throw new Error("Превышен лимит референсов.");
    for(const url of urls){const id=privateMediaId(url,origin);if(!id)throw new Error("Загрузите референс с устройства в MAX.");refs.push(id);}
  }
  if((value.scenario==="reference"||edit)&&(!refs.length||refs.length>(model.max_refs??0)))throw new Error("Проверьте общее число референсов.");
  const mode=edit?"edit":value.scenario==="text"?"text":value.video_urls.length?"video":value.image_urls.length?"image":"audio";
  if(!model.modes.includes(mode))throw new Error("Выбранный режим недоступен.");
  return {model:model.key,prompt:prompt.trim(),mode,count:1,...(edit?{}:{duration:value.duration,aspect_ratio:value.aspect_ratio}),resolution:value.resolution,generate_audio:value.generate_audio,reference_ids:refs};
}
export function nativeVideoDisplayQuote(input:NativeInput,quote:NativeQuote,model:ModelInfo){
  const output=input.duration??0;
  const us=quote.billable_duration_us;
  if(input.mode==="edit"){
    if(model.key!=="happywan"||!model.modes.includes("edit")||input.duration!=null||input.aspect_ratio!=null||!Number.isSafeInteger(us)||Number(us)<=45_000_000||Number(us)>90_000_000||Number(us)%10000)
      throw new Error("Сервер не подтвердил максимальный резерв для редактирования.");
    return {...quote,output_seconds:null,reference_seconds:(Number(us)-45_000_000)/1_000_000,billable_seconds:Number(us)/1_000_000,is_reserve:true};
  }
  if(model.native_typed_references&&us!==output*1_000_000)throw new Error("Сервер не подтвердил точную длительность.");
  if(model.native_omni&&(!Number.isSafeInteger(us)||Number(us)<output*1_000_000))
    throw new Error("Сервер не подтвердил тарифицируемую длительность.");
  if(model.require_billed_duration&&!model.native_omni&&us!==output*1_000_000)throw new Error("Сервер не подтвердил точную длительность.");
  const billable=us==null?output:us/1_000_000;
  return {...quote,output_seconds:input.duration??null,reference_seconds:us==null?0:(us-output*1_000_000)/1_000_000,billable_seconds:billable};
}

/** Exact native image estimate. Bundles consume one task price, not N prices. */
export function nativeImageEstimateMinor(model:ModelInfo,quality:string,count:number):number|null {
  if(!Number.isSafeInteger(count)||count<1||count>4||(model.counts?.length&&!model.counts.includes(count)))return null;
  const bundle=model.fixed_bundle_outputs;
  if(bundle!=null&&(!Number.isSafeInteger(bundle)||bundle<2||bundle>4||count!==bundle||model.counts?.length!==1||model.price_per_output!==false))return null;
  const unit=Math.round((model.quality_prices?.[quality]??model.quality_options?.find(opt=>opt.value===quality)?.credits??model.credits)*100);
  if(model.task_price_for_counts&&(bundle!=null||model.price_per_output!==false||!model.counts?.includes(count)||model.counts.length<2))return null;
  const total=unit*(bundle==null&&!model.task_price_for_counts?count:1);
  return Number.isSafeInteger(total)&&total>0?total:null;
}

/** Do not silently drop advanced controls or external media on native routes. */
export function nativeInput(kind:"image"|"video",draft:GenerationDraft,model:ModelInfo,origin=window.location.origin):NativeInput {
  if(!model.native_generation||draft.promptId!==null||draft.model!==model.key)throw new Error("Этот сценарий пока не подключён к MAX.");
  const typedIssue=typedReferenceIssue(draft,model);
  if(typedIssue)throw new Error(typedIssue);
  if(kind==="video"&&model.key==="happywan"){
    if(draft.taskCount>1)throw new Error("Пакетный запуск отдельных задач пока не подключён к MAX.");
    return nativeHappyWanInput(draft.happywan??nativeHappyWanDefaults(model),draft.prompt,model,origin);
  }
  const audioControl=kind==="video"&&model.generate_audio_option===true;
  const kling=draft.kling4;
  if(kling&&(kling.image_urls?.length||kling.video_urls?.length||kling.elements?.length||kling.voices?.length||kling.first_frame_url||kling.last_frame_url||kling.keyframe_urls?.length||kling.keep_original_sound))throw new Error("Именованные материалы пока не подключены к MAX. Материалы сохранены.");
  if(draft.videoUrl||draft.audioIds.length||draft.characterIds.length||draft.seedanceControlIds?.length||draft.seedanceVideoRefs?.length||draft.seed!==null||draft.grokMode!=="normal"||draft.wanFirstFrameUrl||draft.wanLastFrameUrl||draft.wanReferenceAudioUrls?.length||draft.wanReferenceVideoUrls?.length||draft.wanReferenceFileUrls?.length||draft.wanReferenceLinkUrls?.length||(draft.wanAudio===false&&!audioControl)||draft.wanNsfwChecker===false)
    throw new Error("Расширенные параметры этой модели пока не подключены к MAX. Материалы сохранены.");
  if(draft.taskCount>1)throw new Error("Пакетный запуск отдельных задач пока не подключён к MAX.");
  const typed=model.native_typed_references&&kind==="video"?(draft.typedVideoRefs??emptyTypedRefs()):null;
  const urls=typed?[...typed.image,...typed.audio]:draft.referenceUrls;
  const refs=urls.map(url=>{const id=privateMediaId(url,origin);if(!id)throw new Error("Загрузите референс с устройства в MAX.");return id;});
  const mode=typed&&seedanceAudioOnly(model)&&typed.audio.length&&!typed.image.length?"audio":refs.length?"image":"text";
  if(!model.modes.includes(mode)||refs.length>(model.max_refs||0))throw new Error("Модель не поддерживает выбранные материалы.");
  if((kind==="video"||model.quality_by_mode&&Object.keys(model.quality_by_mode).length>0)&&draft.mode!==mode)throw new Error("Выбранный режим и референсы не совпадают.");
  const input:NativeInput={model:model.key,prompt:draft.prompt.trim(),mode,count:kind==="image"?draft.count:1,reference_ids:refs};
  if(kind==="image"&&(model.fixed_bundle_outputs!=null||model.task_price_for_counts)&&nativeImageEstimateMinor(model,draft.quality,input.count)===null)throw new Error("Пакет результатов не подтверждён.");
  if(!input.prompt)throw new Error("Введите промпт.");
  if(model.max_prompt&&input.prompt.length>model.max_prompt)throw new Error("Промпт слишком длинный.");
  if(model.aspect_ratios?.length&&(!model.aspect_ratio_modes?.length||model.aspect_ratio_modes.includes(mode))&&refs.length>=(model.aspect_ratio_min_refs??0))input.aspect_ratio=draft.aspectRatio;
  if(model.quality_options?.length){
    if(model.quality_by_mode?.[mode]&&!model.quality_by_mode[mode].includes(draft.quality))throw new Error("Выберите качество, доступное в этом режиме.");
    input.quality=draft.quality;
  }
  if(model.resolution_options?.length)input.resolution=draft.resolution;
  if(kind==="video"&&model.duration_options?.length)input.duration=draft.duration;
  if(audioControl)input.generate_audio=draft.wanAudio!==false;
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
  if(!Number.isSafeInteger(actor)||actor<=0||!Number.isSafeInteger(quote.quote_revision)||!Number.isSafeInteger(quote.cost_minor)||quote.cost_minor<0||(quote.cost_minor===0&&kind!=="assistant"&&kind!=="analysis") )throw new Error("Нельзя подтвердить стоимость запуска.");
  const slot=`apix:max-intent:v1:${actor}:${kind}`;
  const hash=await deps.digest(JSON.stringify(input));
  return deps.lock(slot,async()=>{
    let pending:Intent|null=null;
    const raw=deps.storage.getItem(slot);
    if(raw){try{pending=JSON.parse(raw) as Intent;}catch{throw new Error("Не удалось прочитать сохранённый запуск. Не создавайте новую задачу.");}
      if(!pending||!UUID.test(pending.key)||!/^[0-9a-f]{64}$/.test(pending.hash)||!Number.isSafeInteger(pending.revision)||!Number.isSafeInteger(pending.minor)||pending.minor<0||(pending.minor===0&&kind!=="assistant"&&kind!=="analysis"))throw new Error("Повреждён сохранённый запуск.");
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
