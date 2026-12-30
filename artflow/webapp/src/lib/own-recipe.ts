import type {GenerationDraft,ModelInfo} from "./types";
import {decodeHappyWan,HAPPYWAN} from "./happywan.ts";
import {nativeHappyWanDefaults,nativeInput,privateMediaId} from "./max-generation.ts";
import {switchDraftModel} from "./draft-media.ts";

export type OwnRecipe={job_id:number;kind:"image"|"video";model:string;prompt:string;mode:"text"|"image"|"video"|"audio"|"edit";count:number;duration:number|null;aspect_ratio:string|null;quality:string|null;resolution:string|null;generate_audio:boolean|null;references:{url:string;kind:"image"|"video"|"audio"}[]};
function uniqueModel(draft:GenerationDraft,model:ModelInfo){if(!model.native_generation||draft.promptId!==null)throw new Error("Модель сейчас недоступна.");return switchDraftModel(draft,model);}
function groups(refs:OwnRecipe["references"],origin:string,max:number){
  if(!Array.isArray(refs)||refs.length>max)throw new Error("Материалы недоступны.");
  const result={image:[] as string[],video:[] as string[],audio:[] as string[]};
  for(const item of refs){const id=privateMediaId(item?.url,origin);if(!id||!(["image","video","audio"] as const).includes(item.kind))throw new Error("Материалы недоступны.");result[item.kind].push(`/api/v1/media/${id}`);}
  return result;
}
function matches<T>(value:T|null,options:T[]|undefined){return options?.length?value!==null&&options.includes(value):value===null;}
/** Restore only exact current supported parameters. Never invent or submit a new request. */
export function ownRecipeDraft(recipe:OwnRecipe,base:GenerationDraft,model:ModelInfo,origin:string):GenerationDraft {
  if(recipe.kind!==base.kind||recipe.model!==model.key||!model.native_generation||!recipe.prompt?.trim()||!model.modes.includes(recipe.mode)||!(model.counts??[1]).includes(recipe.count))throw new Error("Рецепт или модель изменились.");
  const max=model.key===HAPPYWAN&&model.native_omni&&model.max_refs===70?70:50;
  const ref=groups(recipe.references,origin,max);
  const edit=model.key===HAPPYWAN&&recipe.mode==="edit";
  if(!matches(recipe.quality,model.quality_by_mode?.[recipe.mode]??model.quality_options?.map(x=>x.value))||!matches(recipe.resolution,model.resolution_options)||!matches(recipe.aspect_ratio,edit||(model.aspect_ratio_modes?.length&&!model.aspect_ratio_modes.includes(recipe.mode))||recipe.mode==="image"&&ref.image.length<(model.aspect_ratio_min_refs??0)?[]:model.aspect_ratios)||!matches(recipe.duration,recipe.kind==="video"&&!edit?model.duration_options:undefined)||(recipe.generate_audio!==null&&!model.generate_audio_option))throw new Error("Настройки модели изменились. Исходная работа сохранена.");
  let next={...uniqueModel(base,model),prompt:recipe.prompt,mode:recipe.mode,count:recipe.count,
    duration:recipe.duration??base.duration,aspectRatio:recipe.aspect_ratio??base.aspectRatio,quality:recipe.quality??base.quality,resolution:recipe.resolution??base.resolution,wanAudio:recipe.generate_audio??true};
  if(model.key===HAPPYWAN&&recipe.kind==="video"){
    const options=decodeHappyWan({...nativeHappyWanDefaults(model),scenario:edit?"edit":recipe.mode==="text"?"text":"reference",duration:edit?nativeHappyWanDefaults(model).duration:recipe.duration,resolution:recipe.resolution,aspect_ratio:edit?nativeHappyWanDefaults(model).aspect_ratio:recipe.aspect_ratio,generate_audio:recipe.generate_audio??true,image_urls:ref.image,video_urls:ref.video,audio_urls:ref.audio});
    if(!options)throw new Error("Рецепт HappyWan недоступен.");next={...next,happywan:options};
  }else if(model.native_typed_references&&recipe.kind==="video"){
    if(ref.video.length)throw new Error("Видеореференсы пока недоступны.");next={...next,typedVideoRefs:{image:ref.image,audio:ref.audio}};
  }else{
    if(ref.video.length||ref.audio.length)throw new Error("Исходные материалы пока недоступны в редакторе.");next={...next,referenceUrls:ref.image};
  }
  const value=nativeInput(recipe.kind,next,model,origin);
  if(value.mode!==recipe.mode||value.reference_ids.length!==recipe.references.length)throw new Error("Не все исходные материалы восстановлены.");
  return next;
}
/** Explicit selected result -> a private reference in an empty video draft. */
export function ownPhotoVideoDraft(url:string,base:GenerationDraft,model:ModelInfo,origin:string):GenerationDraft{
  const id=privateMediaId(url,origin);if(!id||!model.native_generation||!model.modes.includes("image"))throw new Error("Видео по фото пока недоступно.");
  const photo=`/api/v1/media/${id}`,next={...uniqueModel(base,model),mode:"image"};
  if(model.key===HAPPYWAN){if(!model.native_omni)throw new Error("Референсы HappyWan недоступны.");return {...next,happywan:{...nativeHappyWanDefaults(model),scenario:"reference",image_urls:[photo]}};}
  if(model.native_typed_references){if((model.reference_limits?.image??0)<1)throw new Error("Фото недоступны для модели.");return {...next,typedVideoRefs:{image:[photo],audio:[]}};}
  if((model.max_refs??0)<1)throw new Error("Фото недоступны для модели.");return {...next,referenceUrls:[photo]};
}
