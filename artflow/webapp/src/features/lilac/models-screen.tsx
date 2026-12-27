import { useEffect, useMemo, useState } from "react";
import { ArrowRight, Film, ImageIcon, Search } from "lucide-react";
import { MiniAppApi } from "@/lib/api";
import { formatCredits } from "@/lib/utils";
import type { ModelInfo, TestModelPreview } from "@/lib/types";

interface Props { api: MiniAppApi; imageModels: ModelInfo[]; videoModels: ModelInfo[]; onSelect: (model: ModelInfo, kind: "image" | "video" | "music") => void; previewModels?:TestModelPreview[]; onSelectPreview?:(model:TestModelPreview)=>void; }

export function LilacModels({ api, imageModels, videoModels, onSelect, previewModels, onSelectPreview }: Props) {
  const [kind, setKind] = useState<"image" | "video">("image");
  const [query, setQuery] = useState("");
  const [planned, setPlanned] = useState<Record<"image" | "video", string[]>>({image: [], video: []});
  const [catalogState, setCatalogState] = useState<"loading" | "ready" | "error">("loading");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setCatalogState("loading"); setPlanned({image: [],video: []});
    api.request<{cards?: Record<string, unknown> }>("/catalog", {}, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      const safe = (key: string) => Array.isArray(result.cards?.[key]) ? (result.cards![key] as unknown[]).filter((v): v is string => typeof v === "string" && v.length <= 256) : [];
      setPlanned({image: safe("image"), video: safe("video")}); setCatalogState("ready");
    }).catch(() => { if (!controller.signal.aborted) setCatalogState("error"); });
    return () => controller.abort();
  }, [api, refresh]);
  const all = previewModels !== undefined ? [] : kind === "image" ? imageModels : videoModels;
  const previews=(previewModels??[]).filter(model=>model.kind===kind);
  const previewRows=previews.filter(model=>model.display_name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const rows = useMemo(() => all.filter(model => `${model.display_name} ${model.description || ""}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())), [all, query]);
  const inactive = planned[kind].filter(name => !all.some(model => model.display_name === name) && !previews.some(model=>model.name===name) && name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  return <div className="lilac-page"><header className="lilac-title"><p>Каталог возможностей</p><h1>Нейросети</h1><span>Модели APIX MAX. Доступность зависит от готовности интеграций.</span></header>
    <label className="lilac-search"><Search size={18} /><input aria-label="Найти нейросеть" placeholder="Поиск по моделям" value={query} onChange={e => setQuery(e.target.value)} /></label>
    <div className="lilac-segments">{([{ key: "image", label: "Фото", Icon: ImageIcon }, { key: "video", label: "Видео", Icon: Film }] as const).map(({ key, label, Icon }) => <button key={key} aria-pressed={kind === key} onClick={() => setKind(key)}><Icon size={17} />{label}</button>)}</div>
    {catalogState === "loading" && <p role="status">Загружаем каталог…</p>}
    {catalogState === "error" && <div role="alert" className="lilac-panel"><p>Не удалось загрузить каталог.</p><button className="apix-focus-ring underline" onClick={() => setRefresh(n => n + 1)}>Повторить загрузку</button></div>}
    {previewRows.map(model=><button key={model.key} type="button" className="lilac-model-card" onClick={()=>onSelectPreview?.(model)}>
      <div><h2>{model.display_name}</h2><p>Настройте модель в тестовом режиме</p></div>
      <div className="lilac-tags">{model.modes.map(mode=><span key={mode}>{({text:"По описанию",image:"По фото",video:"По видео",audio:"По аудио"} as Record<string,string>)[mode]??mode}</span>)}{model.max_refs>0&&<span>До {model.max_refs} референсов</span>}{model.aspect_ratios.slice(0,4).map(ratio=><span key={ratio}>{ratio}</span>)}</div>
      <div className="lilac-model-footer"><span>Тестовый режим<small>Запуск закрыт</small></span><span>Выбрать <ArrowRight size={17}/></span></div>
    </button>)}
    {rows.map(model => <button key={model.key} className="lilac-model-card" onClick={() => onSelect(model, kind)}><div><h2>{model.display_name}</h2><p>{model.description || "Настройте модель под свою задачу"}</p></div>
      <div className="lilac-tags">{model.modes?.map(mode => <span key={mode}>{({ text: "По описанию", image: "По фото", video: "По видео", motion: "Движение" } as Record<string, string>)[mode] || mode}</span>)}{model.max_refs ? <span>До {model.max_refs} фото</span> : null}{model.aspect_ratios?.slice(0, 4).map(ratio => <span key={ratio}>{ratio}</span>)}</div>
      <div className="lilac-model-footer"><span>{model.is_per_second ? "От " : ""}{formatCredits(model.credits)} кр.{model.is_per_second ? "/сек" : ""}<small>Точная стоимость перед запуском</small></span><span>Выбрать <ArrowRight size={17} /></span></div>
    </button>)}
    {inactive.map(name => <button key={"planned-" + name} type="button" className="lilac-model-card" disabled aria-label={name + " — готовится к подключению"}><div><h2>{name}</h2><p>Готовится к подключению</p></div><div className="lilac-model-footer"><span>Пока недоступно</span></div></button>)}
    {!rows.length && !previewRows.length && !inactive.length && catalogState === "ready" && <div className="lilac-empty"><Search /><p>{query ? "По вашему запросу ничего не найдено. Измените поиск." : "В этой категории сейчас нет доступных моделей."}</p></div>}
  </div>;
}
