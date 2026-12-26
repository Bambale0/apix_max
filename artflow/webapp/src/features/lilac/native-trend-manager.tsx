import {useEffect,useRef,useState} from "react";
import {Button} from "@/components/ui/button";
import {Input} from "@/components/ui/input";
import {Select} from "@/components/ui/select";
import {Textarea} from "@/components/ui/textarea";
import {Sheet} from "@/components/ui/sheet";
import type {MiniAppApi} from "@/lib/api";
import {privateMediaId} from "@/lib/max-generation";
import type {ModelInfo} from "@/lib/types";
import {readMaxInitData} from "@/lib/max";

type Draft={title:string;description:string;category:string;kind:"image"|"video";model:string;prompt:string;mode:"text"|"image";count:number;
  duration:number|null;aspect_ratio:string|null;quality:string|null;resolution:string|null;reference_slots:string[];cover_id:string|null};
type Record=Draft&{id:number;revision:number;status:"draft"|"published"|"archived"};
const defaults=(m:ModelInfo,kind:Draft["kind"]):Draft=>({title:"",description:"",category:"",kind,model:m.key,prompt:"",mode:m.modes.includes("text")?"text":"image",
  count:m.counts?.[0]??1,duration:m.duration_options?.[0]??null,aspect_ratio:m.aspect_ratio_min_refs?null:m.aspect_ratios?.[0]??null,
  quality:m.quality_options?.[0]?.value??null,resolution:m.resolution_options?.[0]??null,reference_slots:m.modes.includes("text")?[]:["Ваш референс"],cover_id:null});
export function NativeTrendManager({api,imageModels,videoModels,onChanged}:{api:MiniAppApi;imageModels:ModelInfo[];videoModels:ModelInfo[];onChanged:()=>void}){
  const models=[...imageModels.map(m=>({model:m,kind:"image" as const})),...videoModels.map(m=>({model:m,kind:"video" as const}))].filter(row=>row.model.native_generation&&row.model.modes.some(mode=>mode==="image"||mode==="text"));
  const [records,setRecords]=useState<Record[]>([]),[open,setOpen]=useState(false),[draft,setDraft]=useState<Draft|null>(null),[editing,setEditing]=useState<Record|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[action,setAction]=useState<{row:Record;kind:"publish"|"archive"}|null>(null);
  const [coverName,setCoverName]=useState("");const inFlight=useRef(false),active=useRef(true),auth=useRef(readMaxInitData());
  useEffect(()=>{active.current=true;return()=>{active.current=false;};},[]);
  const requireSession=()=>{if(!auth.current||auth.current!==readMaxInitData())throw new Error("Сессия MAX изменилась.");};
  const load=async()=>{requireSession();const rows=await api.request<Record[]>("/max-admin/trends",{cache:"no-store",redirect:"error"});if(active.current)setRecords(rows);};
  const run=async(fn:()=>Promise<void>)=>{if(inFlight.current)return;inFlight.current=true;setBusy(true);setError("");try{requireSession();await fn();}catch(e){if(active.current)setError(e instanceof Error?e.message:"Не удалось сохранить тренд.");}finally{inFlight.current=false;if(active.current)setBusy(false);}};
  const chosen=models.find(row=>row.model.key===draft?.model&&row.kind===draft.kind)?.model;
  const patch=(value:Partial<Draft>)=>setDraft(current=>current?{...current,...value}:current);
  const begin=()=>{const row=models[0];if(!row){setError("Нет проверенных моделей.");return;}setEditing(null);setDraft(defaults(row.model,row.kind));setCoverName("");};
  const edit=(row:Record)=>{setEditing(row);const {id,revision,status,...values}=row;setDraft(values);setCoverName(row.cover_id?"Обложка загружена":"");};
  const save=()=>void run(async()=>{
    if(!draft||!chosen)return;
    const ratio=(chosen.aspect_ratio_modes?.length&&!chosen.aspect_ratio_modes.includes(draft.mode))||chosen.aspect_ratio_min_refs&&draft.reference_slots.length<chosen.aspect_ratio_min_refs?null:draft.aspect_ratio??chosen.aspect_ratios?.[0]??null;
    const data={...draft,aspect_ratio:ratio};
    const saved=await api.request<Record>(editing?`/max-admin/trends/${editing.id}`:"/max-admin/trends",
      {method:editing?"PATCH":"POST",body:JSON.stringify(editing?{...data,expected_revision:editing.revision}:data),redirect:"error"});
    if(!Number.isSafeInteger(saved.id))throw Error("Сервер не подтвердил черновик.");
    setDraft(null);setEditing(null);await load();
  });
  const transition=()=>void run(async()=>{
    if(!action)return;
    await api.request(`/max-admin/trends/${action.row.id}/${action.kind}`,{method:"POST",body:JSON.stringify({expected_revision:action.row.revision}),redirect:"error"});
    setAction(null);await load();onChanged();
  });
  const upload=(file?:File)=>{if(!file||!draft)return;void run(async()=>{
    if(!file.type.startsWith(draft.kind+"/"))throw Error("Тип обложки должен совпадать с типом тренда.");
    const result=await api.uploadMedia(file);const id=privateMediaId(result.url);
    if(!id||result.kind!==draft.kind)throw Error("Обложка не подтверждена.");
    if(active.current){patch({cover_id:id});setCoverName(file.name);}
  });};
  const valid=!!draft&&!!chosen&&draft.title.trim().length>=3&&!!draft.category.trim()&&!!draft.prompt.trim()&&
    (draft.mode==="text"?draft.reference_slots.length===0:draft.reference_slots.length>0&&draft.reference_slots.length<=(chosen.max_refs||0)&&draft.reference_slots.every(v=>v.trim().length>0));
  return <section className="lilac-panel"><h2>Управление трендами MAX</h2><p>Создайте отдельный сценарий, задайте подписи референсов и опубликуйте после проверки.</p>
    <Button variant="outline" onClick={()=>{setOpen(true);void run(load);}}>Открыть тренды</Button>
    <Sheet open={open} title="Тренды MAX" onOpenChange={state=>{if(!busy){setOpen(state);setDraft(null);setAction(null);}}}>
      {error&&<p role="alert">{error}</p>}
      {action?<div className="grid gap-3"><p>{action.kind==="publish"?"Опубликовать":"Снять с публикации"}: {action.row.title}?</p>
        <Button disabled={busy} onClick={transition}>Подтвердить</Button><Button variant="outline" disabled={busy} onClick={()=>setAction(null)}>Отмена</Button></div>:
      draft&&chosen?<div className="grid gap-2">
        <label>Модель<Select value={draft.model} disabled={busy} onChange={e=>{const row=models.find(r=>r.model.key===e.target.value);if(row)setDraft({...defaults(row.model,row.kind),title:draft.title,description:draft.description,category:draft.category,prompt:draft.prompt});}}>{models.map(row=><option key={row.model.key} value={row.model.key}>{row.model.display_name}</option>)}</Select></label>
        <label>Название<Input value={draft.title} maxLength={120} onChange={e=>patch({title:e.target.value})}/></label>
        <label>Папка<Input value={draft.category} maxLength={80} onChange={e=>patch({category:e.target.value})}/></label>
        <label>Описание<Textarea value={draft.description} maxLength={500} onChange={e=>patch({description:e.target.value})}/></label>
        <label>Закрытый промпт<Textarea value={draft.prompt} maxLength={20000} onChange={e=>patch({prompt:e.target.value})}/></label>
        <label>Режим<Select value={draft.mode} onChange={e=>patch({mode:e.target.value as Draft["mode"],reference_slots:e.target.value==="image"?["Ваш референс"]:[]})}>{chosen.modes.filter(v=>v==="text"||v==="image").map(mode=><option key={mode} value={mode}>{mode==="text"?"По тексту":"По фото"}</option>)}</Select></label>
        {draft.mode==="image"&&<label>Подпись каждого референса (по одной на строку)<Textarea value={draft.reference_slots.join("\n")} onChange={e=>patch({reference_slots:e.target.value.split("\n")})}/></label>}
        <label>Количество<Select value={String(draft.count)} onChange={e=>patch({count:Number(e.target.value)})}>{(chosen.counts||[1]).map(n=><option key={n}>{n}</option>)}</Select></label>
        {chosen.duration_options?.length?<label>Длительность<Select value={String(draft.duration)} onChange={e=>patch({duration:Number(e.target.value)})}>{chosen.duration_options.map(n=><option key={n}>{n}</option>)}</Select></label>:null}
        {chosen.aspect_ratios?.length&&(!chosen.aspect_ratio_modes?.length||chosen.aspect_ratio_modes.includes(draft.mode))&&draft.reference_slots.length>=(chosen.aspect_ratio_min_refs??0)?<label>Формат<Select value={draft.aspect_ratio||chosen.aspect_ratios[0]} onChange={e=>patch({aspect_ratio:e.target.value})}>{chosen.aspect_ratios.map(n=><option key={n}>{n}</option>)}</Select></label>:null}
        {chosen.quality_options?.length?<label>Качество<Select value={chosen.quality_by_mode?.[draft.mode]&&!chosen.quality_by_mode[draft.mode].includes(draft.quality??"")?"":draft.quality||""} onChange={e=>patch({quality:e.target.value})}>{chosen.quality_by_mode?.[draft.mode]&&!chosen.quality_by_mode[draft.mode].includes(draft.quality??"")&&<option value="" disabled>Выберите доступное качество</option>}{chosen.quality_options.filter(n=>!chosen.quality_by_mode?.[draft.mode]||chosen.quality_by_mode[draft.mode].includes(n.value)).map(n=><option key={n.value} value={n.value}>{n.label||n.value}</option>)}</Select></label>:null}
        {chosen.resolution_options?.length?<label>Разрешение<Select value={draft.resolution||""} onChange={e=>patch({resolution:e.target.value})}>{chosen.resolution_options.map(n=><option key={n}>{n}</option>)}</Select></label>:null}
        <label>Обложка (необязательно)<Input type="file" accept={draft.kind+"/*"} disabled={busy} onChange={e=>{upload(e.target.files?.[0]);e.target.value="";}}/></label>
        {coverName&&<p>{coverName}<Button variant="outline" onClick={()=>{patch({cover_id:null});setCoverName("");}}>Убрать</Button></p>}
        <Button disabled={busy||!valid} onClick={save}>Сохранить черновик</Button><Button variant="outline" disabled={busy} onClick={()=>setDraft(null)}>Отмена</Button>
      </div>:<div className="grid gap-3"><Button disabled={busy||!models.length} onClick={begin}>Создать тренд</Button>
        {records.map(row=><article key={row.id} className="lilac-panel"><strong>{row.title}</strong><p>{row.category} · {row.status==="published"?"Опубликован":row.status==="draft"?"Черновик":"Архив"}</p>
          {row.status==="published"?<Button variant="outline" disabled={busy} onClick={()=>setAction({row,kind:"archive"})}>Снять</Button>:<><Button variant="outline" disabled={busy} onClick={()=>edit(row)}>Редактировать</Button><Button disabled={busy} onClick={()=>setAction({row,kind:"publish"})}>Опубликовать</Button></>}
        </article>)}<Button variant="outline" disabled={busy} onClick={()=>void run(load)}>Обновить</Button></div>}
    </Sheet>
  </section>;
}
