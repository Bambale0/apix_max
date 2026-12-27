import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { AspectRatioGlyph, CreationModeGlyph, creationModeHint } from "@/components/creation-controls";
import { Check, Film, ImageIcon, Layers2, SlidersHorizontal, Upload, X } from "lucide-react";
import { cn } from "@/lib/utils";
import type { TestModelPreview } from "@/lib/types";
import { useEffect, useState, type ReactNode } from "react";

/** Local, actor-scoped preview only. No MediaStore, API, quote or submit callbacks. */
export interface PreviewDraft {
  model: string;
  mode: string;
  prompt: string;
  aspectRatio: string;
  quality: string;
  resolution: string;
  duration: number;
  count: number;
  audio: boolean;
  /** Actor-scoped in-memory only. Never serialized or submitted. */
  localPhotos?: File[];
  localMedia?: LocalMedia[];
}

type MediaKind="image"|"video"|"audio";
type LocalMedia={kind:MediaKind;file:File};
const mediaKinds:MediaKind[]=["image","video","audio"];
const markerKind:Record<MediaKind,string>={image:"Image",video:"Video",audio:"Audio"};
const fileLabel:Record<MediaKind,string>={image:"фото",video:"видео",audio:"аудио"};
function mediaLimit(model:TestModelPreview,kind:MediaKind) {
  return model.reference_kinds.includes(kind)?Math.min(model.max_refs,model.reference_limits[kind]??model.max_refs):0;
}
function mediaCompatible(model:TestModelPreview,media:LocalMedia[]) {
  return media.length<=model.max_refs&&mediaKinds.every(k=>media.filter(x=>x.kind===k).length<=mediaLimit(model,k));
}
function mediaMode(model:TestModelPreview,media:LocalMedia[]) {
  return (["video","image","audio"] as MediaKind[]).find(k=>media.some(x=>x.kind===k)&&model.modes.includes(k))??(media.some(x=>x.kind==="audio")&&model.audio_requires_visual&&model.modes.includes("image")?"image":undefined);
}
const modes: Record<string,string> = {text:"Текст", image:"Фото", video:"Видео", audio:"Аудио"};
const refs: Record<string,string> = {image:"Фото",video:"Видео",audio:"Аудио",file:"Файлы"};
function first<T>(value:T|undefined, options:T[], fallback:T):T {
  return value !== undefined && options.includes(value) ? value : options[0] ?? fallback;
}
function ratios(model:TestModelPreview,mode:string) {
  return !model.aspect_ratio_modes.length || model.aspect_ratio_modes.includes(mode) ? model.aspect_ratios : [];
}
function qualities(model:TestModelPreview,mode:string) {
  return Object.keys(model.quality_by_mode).length ? model.quality_by_mode[mode] ?? [] : model.quality;
}
export function normalizePreview(model:TestModelPreview, previous?:Partial<PreviewDraft>):PreviewDraft {
  const localPhotos=model.kind==="image"?previous?.localPhotos??[]:[];
  const localMedia=model.kind==="video"?previous?.localMedia??[]:[];
  const mode=localPhotos.length>0&&model.modes.includes("image")? "image":mediaMode(model,localMedia)??first(previous?.mode,model.modes,"text");
  return {
    model:model.key,mode,prompt:previous?.prompt??"",
    aspectRatio:first(previous?.aspectRatio,ratios(model,mode),""),
    quality:first(previous?.quality,qualities(model,mode),""),
    resolution:first(previous?.resolution,model.resolutions,""),
    duration:first(previous?.duration,model.durations,0),
    count:first(previous?.count,model.counts,1),audio:model.generate_audio_option ? previous?.audio??true : true,
    ...(localPhotos.length?{localPhotos}:{}),...(localMedia.length?{localMedia}:{}),
  };
}
function Group({label,children,className}:{label:string;children:ReactNode;className?:string}) {
  return <div className={cn("apix-parameter-group grid min-w-0 gap-1",className)} role="group" aria-label={label}>
    <p className="text-xs font-medium">{label}</p><div className="apix-parameter-chips flex min-w-0 flex-wrap gap-1.5">{children}</div>
  </div>;
}
function Chips<T extends string|number|boolean>({label,values,value,onChange,format}:{label:string;values:T[];value:T;onChange:(v:T)=>void;format?:(v:T)=>string}) {
  if(!values.length)return null;
  return <Group label={label}>{values.map(v=><button type="button" key={String(v)} aria-pressed={value===v}
    className={cn("apix-focus-ring min-h-8 rounded-lg border px-2.5 text-xs font-semibold transition",value===v?"border-primary/45 bg-primary/15 text-primary":"border-border bg-card/45 text-muted-foreground")}
    onClick={()=>onChange(v)}>{format?format(v):String(v)}</button>)}</Group>;
}

function LocalPhoto({file,index,onRemove}:{file:File;index:number;onRemove:()=>void}) {
  const [url,setUrl]=useState("");
  useEffect(()=>{const next=URL.createObjectURL(file);setUrl(next);return ()=>URL.revokeObjectURL(next);},[file]);
  return <div className="relative min-w-0 overflow-hidden rounded-lg border bg-card/60">
    {url&&<img src={url} alt={`Локальное фото ${index+1}`} className="aspect-square w-full object-cover"/>}
    <button type="button" className="apix-focus-ring absolute right-1 top-1 rounded-full bg-background/90 p-1" aria-label={`Удалить локальное фото ${index+1}`} onClick={onRemove}><X className="size-4"/></button>
    <p className="truncate px-1 text-[10px] text-muted-foreground">Фото {index+1} · локально</p>
  </div>;
}

function LocalVideoReference({item,label,onRemove}:{item:LocalMedia;label:string;onRemove:()=>void}) {
  const [url,setUrl]=useState("");
  useEffect(()=>{const next=URL.createObjectURL(item.file);setUrl(next);return ()=>URL.revokeObjectURL(next);},[item.file]);
  return <div className="relative min-w-0 overflow-hidden rounded-lg border bg-card/60 p-1">
    {url&&(item.kind==="image"?<img src={url} alt={label} className="aspect-square w-full object-cover"/>:item.kind==="video"?<video src={url} aria-label={label} controls playsInline muted preload="metadata" className="aspect-video w-full rounded"/>:<audio src={url} aria-label={label} controls preload="metadata" className="w-full"/> )}
    <div className="flex items-center justify-between gap-1"><span className="text-xs">{label} · локально</span><button type="button" className="apix-focus-ring rounded-full bg-background/90 p-1" aria-label={`Удалить ${label}`} onClick={onRemove}><X className="size-4"/></button></div>
  </div>;
}

export function ModelPreviewScreen({kind,models,draft,onChange}:{kind:"image"|"video";models:TestModelPreview[];draft?:PreviewDraft;onChange:(draft:PreviewDraft)=>void}) {
  const [localNotice,setLocalNotice]=useState("");
  const model=models.find(m=>m.key===draft?.model)??models[0];
  const title=kind==="image"?"Фото":"Видео",Icon=kind==="image"?ImageIcon:Film;
  if(!model)return <div className="lilac-panel" role="status">Нет доступных настроек для теста.</div>;
  const value=normalizePreview(model,draft),more=value.prompt.length>model.max_prompt;
  const set=(patch:Partial<PreviewDraft>)=>onChange(normalizePreview(model,{...value,...patch}));
  const photos=value.localPhotos??[];
  const media=value.localMedia??[];
  const parkedMedia=!mediaCompatible(model,media);
  const photoLimit=model.kind==="image"&&model.modes.includes("image")&&model.reference_kinds.includes("image")?Math.min(model.max_refs,model.reference_limits.image??model.max_refs):0;
  const parked=photos.length>photoLimit;
  const selectModel=(next:TestModelPreview)=>{
    const limit=next.modes.includes("image")&&next.reference_kinds.includes("image")?Math.min(next.max_refs,next.reference_limits.image??next.max_refs):0;
    if(kind==="image"&&photos.length>limit){setLocalNotice("У выбранной модели меньше слотов. Уберите лишние локальные фото; исходный черновик сохранён.");return;}
    if(kind==="video"&&!mediaCompatible(next,media)){setLocalNotice("Типы или число референсов не подходят новой модели. Материалы и промпт сохранены.");return;}
    setLocalNotice("");onChange(normalizePreview(next,value));
  };
  const addLocal=(files:File[])=>{
    if(!files.length)return;
    if(photos.length+files.length>photoLimit){setLocalNotice("Превышен лимит референсов; ни одно фото не удалено.");return;}
    setLocalNotice("");set({localPhotos:[...photos,...files],mode:"image"});
  };
  const addMedia=(kind:MediaKind,files:File[])=>{
    if(!files.length)return;
    const next=[...media,...files.map(file=>({kind,file}))];
    if(!mediaCompatible(model,next)){setLocalNotice("Превышен лимит референсов; ни один материал не удалён.");return;}
    setLocalNotice("");set({localMedia:next});
  };
  const removeMedia=(remove:(item:LocalMedia,index:number)=>boolean)=>{
    const remaining=media.filter((item,index)=>!remove(item,index));
    for(const k of mediaKinds){
      const original=media.filter(x=>x.kind===k),kept=remaining.filter(x=>x.kind===k);
      const changedAt=original.findIndex((x,i)=>x!==kept[i])+1;
      if(changedAt>0&&Array.from(value.prompt.matchAll(/(?:^|[^\w@])@?(image|video|audio)[ _]*([1-9][0-9]*)(?!\w)/gi)).some(m=>m[1].toLowerCase()===k&&Number(m[2])>=changedAt)){
        setLocalNotice("Сначала уберите из промпта ярлыки удаляемых или перенумерованных референсов.");return;
      }
    }
    setLocalNotice("");set({localMedia:remaining});
  };
  const ratioOptions=ratios(model,value.mode),qualityOptions=qualities(model,value.mode);
  const durationIndex=Math.max(0,model.durations.indexOf(value.duration));
  const visibleDurations=model.durations.length>10?model.durations.filter(n=>n===model.durations[0]||n===model.durations[model.durations.length-1]||n%5===0||n===value.duration):model.durations;
  return <div className="apix-generation-layout creation-editor grid min-w-0 gap-3" data-creation-kind={kind} data-testid="model-preview-editor">
    <div className="creation-editor-scroll"><div className="apix-generation-main grid min-w-0 gap-2.5">
      <div className="apix-generation-titlebar flex min-w-0 items-center justify-between gap-2 px-0.5">
        <div className="flex items-center gap-2"><span className="apix-generation-icon grid size-8 shrink-0 place-items-center rounded-lg bg-primary/12 text-primary"><Icon className="size-4"/></span><div>
          <h1 className="apix-generation-title text-lg font-bold tracking-tight sm:text-xl">{title}</h1>
          <p className="apix-generation-subtitle text-[11px] text-muted-foreground">{kind==="image"?"Опишите идею или добавьте свои фото.":"Создайте сцену по описанию или своим материалам."}</p>
        </div></div><Badge variant="outline">Тест</Badge>
      </div>
      <p className="ux2-inline-notice text-xs" role="status">Тестовый режим. Настройки доступны, загрузка, расчёт цены и запуск закрыты.</p>
      <Card className="apix-generation-card creation-idea-panel min-w-0 overflow-hidden"><CardContent className="apix-generation-card-content grid min-w-0 gap-2.5">
        <label className="creation-model-field grid min-w-0 gap-1 text-xs font-medium">Модель
          <Select aria-label="Модель" value={model.key} onChange={event=>{const next=models.find(m=>m.key===event.target.value);if(next)selectModel(next);}}>
            {models.map(m=><option key={m.key} value={m.key}>{m.display_name}</option>)}
          </Select>
        </label>
        <Group label="Режим" className="creation-modes">{model.modes.map(mode=><button type="button" key={mode} aria-label={modes[mode]??mode} aria-pressed={value.mode===mode} className="creation-mode apix-focus-ring" onClick={()=>{if(kind==="image"&&mode==="text"&&photos.length){setLocalNotice("Сначала уберите локальные фото, чтобы перейти к текстовому режиму.");return;}if(kind==="video"&&media.length&&mode!==mediaMode(model,media)){setLocalNotice("Материалы определяют текущий режим. Сначала уберите несовместимые референсы.");return;}setLocalNotice("");set({mode});}}>
          <span className="creation-mode-art"><CreationModeGlyph mode={mode}/></span><span className="creation-mode-copy"><strong>{modes[mode]??mode}</strong><small>{creationModeHint(mode)}</small></span>{value.mode===mode&&<Check className="creation-mode-check" aria-hidden="true"/>}
        </button>)}</Group>
        <label className="creation-prompt-field grid min-w-0 gap-1 text-xs font-medium">Промпт
          <Textarea className="apix-prompt-input min-h-24" value={value.prompt} placeholder="Сцена, стиль, свет, движение, детали" maxLength={Math.max(model.max_prompt,value.prompt.length)} aria-invalid={more||undefined} onChange={e=>set({prompt:e.target.value})}/>
          <span className="text-[10px] text-muted-foreground">{value.prompt.length.toLocaleString("ru-RU")} / {model.max_prompt.toLocaleString("ru-RU")}</span>
          {more&&<span role="alert">Промпт длиннее лимита новой модели. Текст сохранён.</span>}
        </label>
        {kind==="video"&&(model.max_refs>0||media.length>0)&&<div className="grid gap-2">
          <div className="flex items-center justify-between gap-2"><p className="text-xs font-medium">Референсы (локально) · {media.length}/{model.max_refs}</p>
          {media.length>0&&<Button variant="ghost" size="sm" onClick={()=>removeMedia(()=>true)}>Очистить материалы</Button>}</div>
          {mediaKinds.map(k=>{
            const selected=media.map((item,index)=>({item,index})).filter(x=>x.item.kind===k);
            const limit=mediaLimit(model,k);
            if(!limit&&!selected.length)return null;
            return <div key={k} className="grid gap-1.5">
              <div className="flex items-center justify-between gap-1"><Badge variant="outline">{refs[k]}: {selected.length}/{limit}</Badge>
                {k==="audio"&&selected.length>0&&<Button variant="ghost" size="sm" onClick={()=>removeMedia(item=>item.kind==="audio")}>Обнулить аудиореференсы</Button>}</div>
              {selected.length>0&&<div className={cn("grid gap-2",k==="image"?"grid-cols-3":"grid-cols-1")}>{selected.map(({item,index},n)=><LocalVideoReference key={index} item={item} label={`@${markerKind[k]} ${n+1}`} onRemove={()=>removeMedia((_,i)=>i===index)}/>)}</div>}
              {limit>0&&<label className="apix-focus-ring relative flex cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed p-2 text-xs font-medium focus-within:ring-2 focus-within:ring-primary"><Upload className="size-4"/>Добавить {fileLabel[k]} (локально)
                <input type="file" aria-label={`Добавить ${fileLabel[k]} (локально)`} accept={k+"/*"} multiple className="absolute inset-0 w-full cursor-pointer opacity-0" onChange={event=>{addMedia(k,Array.from(event.target.files??[]));event.target.value="";}}/>
              </label>}
            </div>;
          })}
          {parkedMedia&&<p role="alert" className="text-xs">Материалы сохранены локально, но новая модель не поддерживает все типы или слоты.</p>}
          {model.audio_requires_visual&&media.some(x=>x.kind==="audio")&&!media.some(x=>x.kind==="image"||x.kind==="video")&&<p role="alert" className="text-xs">Для аудио нужен визуальный референс.</p>}
          {model.key.startsWith("kling-4")&&<p className="text-xs text-muted-foreground">Отдельные первый/последний кадры, персонажи и голоса не подтверждены этим маршрутом.</p>}
          <p className="text-[10px] text-muted-foreground">Файлы остаются в текущей MAX-сессии; ярлыки показаны как в боте. Длительность и провайдер не проверялись. Отправка закрыта.</p>
        </div>}
        {kind==="image"&&(photoLimit>0||photos.length>0)&&<div className="grid gap-2">
          <div className="flex items-center justify-between gap-2"><p className="text-xs font-medium">Референсы (локально) · {photos.length}/{photoLimit}</p>{photos.length>0&&<Button variant="ghost" size="sm" onClick={()=>{setLocalNotice("");set({localPhotos:[]});}}>Очистить фото</Button>}</div>
          {photos.length>0&&<div className="grid grid-cols-3 gap-2">{photos.map((file,index)=><LocalPhoto key={index} file={file} index={index} onRemove={()=>{setLocalNotice("");set({localPhotos:photos.filter((_,i)=>i!==index)});}}/>)}</div>}
          {parked&&<p role="alert" className="text-xs">Фотографии сохранены локально, но не подходят по числу слотов новой модели. Переключите модель или уберите лишние.</p>}
          {photoLimit>0&&<label className="apix-focus-ring relative flex cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed p-2 text-xs font-medium focus-within:ring-2 focus-within:ring-primary"><Upload className="size-4"/>Добавить фото (локально)
            <input type="file" aria-label="Добавить фото (локально)" accept="image/*" multiple className="absolute inset-0 w-full cursor-pointer opacity-0" onChange={event=>{addLocal(Array.from(event.target.files??[]));event.target.value="";}}/>
          </label>}
          <p className="text-[10px] text-muted-foreground">Фото остаются в текущей MAX-сессии на устройстве, отправка и запуск закрыты.</p>
        </div>}
        {localNotice&&<p role="alert" className="text-xs">{localNotice}</p>}
      </CardContent></Card>
      <Card className="apix-generation-card creation-output-panel min-w-0 overflow-hidden"><CardHeader className="apix-generation-card-header pb-2"><CardTitle className="creation-settings-title"><SlidersHorizontal aria-hidden="true"/>Параметры</CardTitle></CardHeader>
        <CardContent className="apix-generation-card-content grid min-w-0 gap-3">
          {ratioOptions.length>0&&<Group label="Формат" className="creation-ratios">{ratioOptions.map(r=><button type="button" key={r} aria-label={r} aria-pressed={value.aspectRatio===r} className="creation-ratio apix-focus-ring" onClick={()=>set({aspectRatio:r})}><AspectRatioGlyph ratio={r}/><span>{r}</span></button>)}</Group>}
          {model.aspect_ratio_min_refs>0&&ratioOptions.length>0&&<p className="text-xs text-muted-foreground">Формат применяется от {model.aspect_ratio_min_refs} референсов; одно фото сохраняет свой формат.</p>}
          <Chips label="Качество" values={qualityOptions} value={value.quality} onChange={quality=>set({quality})}/>
          {model.fixed_bundle_outputs?<p className="text-sm">{model.fixed_bundle_outputs} изображения за одну задачу</p>:<Chips label="Результатов в задаче" values={model.counts} value={value.count} onChange={count=>set({count})}/>}
          {model.durations.length>0&&<div className="apix-parameter-group grid min-w-0 gap-1.5"><div className="flex items-center justify-between gap-2"><p className="text-xs font-medium">Длительность</p><Badge variant="outline">{value.duration} сек</Badge></div>
            <input type="range" min={0} max={Math.max(0,model.durations.length-1)} step={1} value={durationIndex} disabled={model.durations.length===1} aria-label="Длительность видео" aria-valuetext={value.duration+" секунд"} className="apix-focus-ring h-8 w-full cursor-pointer accent-primary" onChange={e=>{const duration=model.durations[Number(e.target.value)];if(duration!==undefined)set({duration});}}/>
            <div className="creation-duration-options flex flex-wrap items-center justify-between gap-1 text-[10px]">{visibleDurations.map(duration=><button key={duration} type="button" aria-pressed={value.duration===duration} className="creation-duration-choice apix-focus-ring min-w-0 rounded px-1 py-0.5" onClick={()=>set({duration})}>{duration} сек</button>)}</div>
          </div>}
          <Chips label="Разрешение" values={model.resolutions} value={value.resolution} onChange={resolution=>set({resolution})}/>
          {model.generate_audio_option&&<Chips label="Звук" values={[true,false]} value={value.audio} format={v=>v?"Со звуком":"Без звука"} onChange={audio=>set({audio})}/>}
        </CardContent>
      </Card>
    </div></div>
    <aside className="apix-launch-bar xl:sticky xl:top-16 xl:self-start"><Card className="apix-launch-card border-primary/25 bg-popover/95 shadow-xl"><CardContent className="grid gap-2 p-2.5 sm:p-3">
      <div className="apix-launch-row flex items-center justify-between gap-2"><div className="creation-launch-summary"><Layers2 aria-hidden="true"/><span><strong>{title}</strong><small>{model.display_name}</small></span></div><span className="text-xs">Тариф не рассчитан</span><Button disabled className="apix-submit-button w-full">Запуск закрыт</Button></div>
    </CardContent></Card></aside>
  </div>;
}
