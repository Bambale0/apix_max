import { privateMediaId } from "@/lib/max-generation";
import { usePrivateMediaPreview } from "@/lib/private-media";
import { PrivatePreviewStatus } from "./private-preview-status";
import type { ModelInfo } from "@/lib/types";
import { useEffect, useRef, useState } from "react";
import { Select } from "@/components/ui/select";
import {
  happyWanAudioAccept, happyWanDuration, happyWanRatios, happyWanResolutions, happyWanSlots,
  type HappyWanOptions, type HappyWanSlot,
} from "@/lib/happywan";

type Props = {
  value: HappyWanOptions;
  nativeModel?: ModelInfo;
  prompt: string;
  busy: boolean;
  onBusyChange: (value: boolean) => void;
  onChange: (value: HappyWanOptions, prompt?: string) => void;
  onUpload: (file: File, signal: AbortSignal) => Promise<{ url: string; kind: string }>;
};

const slotData = {
  image_urls: ["Фото", "Image", "image/png,image/jpeg,image/webp", "image"],
  video_urls: ["Видео", "Video", "video/mp4,video/webm,video/quicktime", "video"],
  audio_urls: ["Аудио", "Audio", happyWanAudioAccept, "audio"],
} as const;

function NativePreview({url,kind}:{url:string;kind:"image"|"video"|"audio"}){
  const [open,setOpen]=useState(false);
  const state=usePrivateMediaPreview(url,open),preview=state.url;
  return <div className="min-w-0"><button type="button" className="underline" onClick={()=>setOpen(!open)}>{open?"Скрыть":"Просмотреть"}</button>
    {open && (preview ? kind==="image"?<img src={preview} alt="Фотореференс" className="max-h-28 rounded"/>:kind==="video"?<video src={preview} controls playsInline className="max-h-36 max-w-full"/>:<audio src={preview} controls className="max-w-full"/>:<PrivatePreviewStatus source={url} status={state.status}/>)}</div>;
}
export function HappyWanMaterials({value, nativeModel, prompt, busy, onBusyChange, onChange, onUpload}: Props) {
  const limits=nativeModel?{image_urls:nativeModel.reference_limits?.image??0,video_urls:nativeModel.reference_limits?.video??0,audio_urls:nativeModel.reference_limits?.audio??0}:happyWanSlots;
  const total=value.image_urls.length+value.video_urls.length+value.audio_urls.length;
  const ratios=nativeModel?happyWanRatios.filter(r=>nativeModel.aspect_ratios?.includes(r)):happyWanRatios;
  const resolutions=nativeModel?happyWanResolutions.filter(r=>nativeModel.resolution_options?.includes(r)):happyWanResolutions;
  const transfer = useRef<AbortController | null>(null);
  const [notice, setNotice] = useState("");
  useEffect(() => () => {
    transfer.current?.abort();
    onBusyChange(false);
  }, [onBusyChange]);

  async function upload(slot: HappyWanSlot, files: File[]) {
    if (!files.length || transfer.current) return;
    if (files.length + value[slot].length > limits[slot] || (nativeModel && files.length+total>(nativeModel.max_refs??0))) {
      setNotice(`Лимит: ${limits[slot]} этого типа${nativeModel ? `, всего ${nativeModel.max_refs??0}` : ""}. Выберите меньше файлов.`);
      return;
    }
    const controller = new AbortController();
    transfer.current = controller;
    setNotice("");
    onBusyChange(true);
    let next = value;
    try {
      for (let index = 0; index < files.length; index += 1) {
        setNotice(`Загружаю ${index + 1} из ${files.length}`);
        const timer = window.setTimeout(() => controller.abort("upload_timeout"), 120_000);
        try {
          const asset = await onUpload(files[index], controller.signal);
          if (controller.signal.aborted) return;
          if (asset.kind !== slotData[slot][3] || !(nativeModel ? privateMediaId(asset.url) : asset.url.startsWith("https://"))) {
            throw new Error("Сервер не подтвердил нужный тип файла.");
          }
          next = { ...next, [slot]: [...next[slot], asset.url] };
          onChange(next);
        } finally { window.clearTimeout(timer); }
      }
      setNotice("");
    } catch (error) {
      setNotice(controller.signal.aborted
        ? "Загрузка прервана. Уже загруженные файлы сохранены."
        : (error instanceof Error ? error.message : "Материал не загрузился."));
    } finally {
      transfer.current = null;
      onBusyChange(false);
    }
  }

  function remove(slot: HappyWanSlot, index: number) {
    const token = slotData[slot][1];
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}_@])(@${token} ?|${token})([0-9]+)(?![\\p{L}\\p{N}_])`, "gu");
    const refs = [...prompt.matchAll(pattern)];
    if (refs.some(match => Number(match[2]) === index + 1)) {
      setNotice(`Сначала уберите @${token} ${index + 1} из промпта.`);
      return;
    }
    const adjusted = prompt.replace(pattern, (match, prefix, digits) =>
      Number(digits) > index + 1 ? `${prefix}${Number(digits) - 1}` : match);
    onChange({ ...value, [slot]: value[slot].filter((_, item) => item !== index) }, adjusted);
    setNotice("");
  }

  return <section aria-label="Студия HappyWan" className="grid gap-3 rounded-xl border border-border p-3">
    <fieldset disabled={busy} className="grid min-w-0 gap-3">
      <label className="grid gap-1 text-xs">Режим HappyWan
        <Select value={value.scenario} onChange={(event) => onChange({
          ...value, scenario: event.target.value as HappyWanOptions["scenario"],
        })}>
          <option value="text">Быстро · по описанию</option>
          <option value="reference" disabled={Boolean(nativeModel&&!nativeModel.native_omni)}>PRO · с референсами</option>
          <option value="edit" disabled={Boolean(nativeModel&&!nativeModel.modes.includes("edit"))}>PRO · редактирование видео{nativeModel&&!nativeModel.modes.includes("edit") ? " (пока недоступно)" : ""}</option>
        </Select>
      </label>
      <label className="grid gap-1 text-xs">Разрешение
        <Select value={value.resolution} onChange={event => onChange({
          ...value, resolution: event.target.value as HappyWanOptions["resolution"],
        })}>{!resolutions.includes(value.resolution) ? <option value={value.resolution} disabled>Выберите разрешение</option>:null}{resolutions.map(item => <option key={item}>{item}</option>)}</Select>
      </label>
      {value.scenario !== "edit" ? <div className="grid gap-3">
        <div className="grid gap-1 rounded-lg border border-border p-3">
          <label className="grid gap-1 text-xs">
            <span className="flex items-center justify-between gap-2">
              <span>Длительность</span>
              <output className="font-semibold tabular-nums">{value.duration} с</output>
            </span>
            <input aria-label="Длительность HappyWan" aria-valuetext={`${value.duration} с`}
              className="h-11 w-full accent-primary focus-visible:outline-2 focus-visible:outline-offset-2"
              type="range" min={happyWanDuration.min} max={happyWanDuration.max} step={1} value={value.duration}
              onChange={event => onChange({ ...value, duration: event.currentTarget.valueAsNumber })}/>
          </label>
          <div className="flex justify-between text-xs text-muted-foreground" aria-hidden="true">
            <span>{happyWanDuration.min} с</span><span>{happyWanDuration.max} с</span>
          </div>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Быстрый выбор длительности">
            {happyWanDuration.presets.map(seconds => <button key={seconds} type="button"
              aria-pressed={seconds === value.duration}
              className="min-h-11 min-w-11 rounded-md border border-border px-2 text-xs tabular-nums aria-pressed:border-primary aria-pressed:bg-primary/15"
              onClick={() => onChange({ ...value, duration: seconds })}>{seconds} с</button>)}
          </div>
        </div>
        <label className="grid gap-1 text-xs">Формат
          <Select value={value.aspect_ratio} onChange={event => onChange({
            ...value, aspect_ratio: event.target.value as HappyWanOptions["aspect_ratio"],
          })}>{!ratios.includes(value.aspect_ratio) ? <option value={value.aspect_ratio} disabled>Выберите формат</option>:null}{ratios.map(item => <option key={item} value={item}>{item === "adaptive" ? "Авто" : item}</option>)}</Select>
        </label>
      </div> : <p className="text-xs text-muted-foreground">Формат и длительность результата задаёт первое видео. Нужен видеореференс; резерв до 45 секунд результата плюс исходные видео. Неиспользованный остаток вернётся.</p>}
      <label className="flex items-center gap-2 text-xs">
        <input type="checkbox" checked={value.generate_audio} onChange={event =>
          onChange({ ...value, generate_audio: event.target.checked })}/> Видео со звуком
      </label>
      {value.scenario !== "text" ? (Object.keys(slotData) as HappyWanSlot[]).map(slot => {
        const [label, token, accept] = slotData[slot];
        return <div key={slot} className="grid gap-1 rounded-lg border border-border p-2 text-xs">
          <label className="grid gap-1">{label} · {value[slot].length}/{limits[slot]}
            <input aria-label={`Загрузить ${label.toLowerCase()} HappyWan`} type="file" accept={accept} multiple disabled={Boolean(nativeModel&&(!nativeModel.native_omni||value[slot].length>=limits[slot]||total>=(nativeModel.max_refs??0)))}
              onChange={event => {
                const files = Array.from(event.target.files || []);
                event.currentTarget.value = "";
                void upload(slot, files);
              }}/>
          </label>
          {value[slot].map((url, index) => <div key={`${url}:${index}`} className="flex justify-between gap-2">
            <code>@{token} {index + 1}</code>{nativeModel&&privateMediaId(url)?<NativePreview url={url} kind={slotData[slot][3]}/>:null}
            <button type="button" onClick={() => remove(slot, index)}>Убрать</button>
          </div>)}
        </div>;
      }) : null}
    </fieldset>
    {busy ? <button className="text-left text-xs" type="button" onClick={() => transfer.current?.abort()}>Отменить загрузку</button> : null}
    {notice ? <p aria-live="polite" className="text-xs">{notice}</p> : null}
    {nativeModel&&!nativeModel.native_omni?<p role="status" className="text-xs">Расширенный контракт HappyWan пока недоступен.</p>:null}
    <p className="text-xs text-muted-foreground">В цену входят секунды результата и входных видео. Фото и аудио не добавляют тарифицируемых секунд.</p>
  </section>;
}
