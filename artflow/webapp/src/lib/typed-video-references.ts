import type {GenerationDraft,ModelInfo} from "./types";
export type TypedVideoRefs={image:string[];audio:string[]};
export const seedanceAudioOnly=(model:ModelInfo|undefined)=>Boolean(model?.key==="bytedance/seedance-2-5"&&model.native_typed_references&&model.modes.includes("audio")&&model.reference_limits?.audio===10);
export const emptyTypedRefs=():TypedVideoRefs=>({image:[],audio:[]});
export const typedCount=(value:TypedVideoRefs|undefined)=>(value?.image.length??0)+(value?.audio.length??0);
const mediaPath=/^\/api\/v1\/media\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export function decodeTypedRefs(value:unknown):TypedVideoRefs|null{
  if(!value||typeof value!=="object"||Array.isArray(value))return null;
  const r=value as Record<string,unknown>;
  if(!Array.isArray(r.image)||r.image.length>30||!Array.isArray(r.audio)||r.audio.length>10||![...r.image,...r.audio].every(x=>typeof x==="string"&&mediaPath.test(x)))return null;
  return {image:[...r.image],audio:[...r.audio]};
}
const markers=/@(Image|Video|Audio) ([1-9][0-9]{0,2})(?![\p{L}\p{N}_])/gu;
export function typedMarkerIssue(prompt:string,refs:TypedVideoRefs):string|null{
  for(const match of prompt.matchAll(markers)){
    const count=match[1]==="Image"?refs.image.length:match[1]==="Audio"?refs.audio.length:0;
    if(Number(match[2])>count)return "Промпт ссылается на отсутствующий референс.";
  }
  return prompt.replace(markers,"").includes("@")?"Используйте ярлыки @Image N или @Audio N.":null;
}
/** Do not silently shift any referenced ordinal, even when removing an earlier slot. */
export function typedRemovalAllowed(prompt:string,kind:keyof TypedVideoRefs,index:number):boolean{
  const name=kind==="image"?"Image":"Audio";
  return ![...prompt.matchAll(markers)].some(m=>m[1]===name&&Number(m[2])>=index+1);
}
export function legacyVideoMaterials(draft:GenerationDraft):boolean{
  const k=draft.kling4,h=draft.happywan;
  return Boolean(draft.referenceMaterials?.some(item=>item.upload||(item.included&&item.url))||draft.referenceUrls.length||draft.videoUrl||draft.audioIds.length||draft.characterIds.length||draft.seedanceControlIds?.length||draft.seedanceVideoRefs?.length||
    draft.wanFirstFrameUrl||draft.wanLastFrameUrl||draft.wanReferenceAudioUrls?.length||draft.wanReferenceVideoUrls?.length||draft.wanReferenceFileUrls?.length||draft.wanReferenceLinkUrls?.length||
    k&&(k.image_urls?.length||k.video_urls?.length||k.elements?.length||k.voices?.length||k.first_frame_url||k.last_frame_url||k.keyframe_urls?.length||k.keep_original_sound)||
    h&&(h.image_urls.length||h.video_urls.length||h.audio_urls.length));
}
export function typedReferenceIssue(draft:GenerationDraft,model:ModelInfo|undefined):string|null{
  const value=draft.typedVideoRefs??emptyTypedRefs();
  if(!model?.native_typed_references)return typedCount(value)?"Референсы MAX сохранены. Выберите совместимую модель или очистите их вручную.":null;
  if(!decodeTypedRefs(value))return "Проверьте сохранённые референсы MAX.";
  if(legacyVideoMaterials(draft))return "Прежние материалы сохранены. Они не отправятся автоматически; очистите их или вернитесь к предыдущей модели.";
  if(value.image.length>(model.reference_limits?.image??0)||value.audio.length>(model.reference_limits?.audio??0)||typedCount(value)>(model.max_refs??0))return "Модель не поддерживает часть сохранённых референсов. Уберите лишние материалы.";
  const audioOnly=seedanceAudioOnly(model);
  if(value.audio.length&&!value.image.length&&!audioOnly)return "Для аудиореференса необходимо фото.";
  if(draft.mode==="audio"&&(!audioOnly||!value.audio.length||value.image.length))return "В режиме аудио добавьте аудиофайлы без фото или выберите режим фото для смешанных референсов.";
  if(draft.mode==="image"&&!value.image.length)return "В режиме с референсами нужно хотя бы одно фото.";
  if(draft.mode!=="image"&&draft.mode!=="audio"&&typedCount(value))return "Выберите режим с референсами или очистите материалы.";
  return typedMarkerIssue(draft.prompt,value);
}
