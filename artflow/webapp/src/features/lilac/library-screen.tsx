import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Copy, Heart, Library, Plus, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Sheet } from "@/components/ui/sheet";
import type { MiniAppApi } from "@/lib/api";
import { safeExternalUrl } from "@/lib/utils";
import { usePrivateMediaSource } from "@/lib/private-media";
import { AdminBoundary } from "./admin/primitives";
import { LilacModeration } from "./moderation-panel";
import { LilacPromptPublication } from "./prompt-publication";

export interface LibraryPrompt { native_library?:boolean; moderation_cover?:boolean; id: number; title: string; description?: string; prompt_text?: string; model?: string; tags?: string[]; preview_url?: string; category?: string; status?: string; reject_reason?: string; likes?: number; uses_count?: number; }
interface Props { api: MiniAppApi; actorId?:number; moderator?:boolean; initialPromptId?:number|null; onUse: (prompt: LibraryPrompt, signal: AbortSignal) => Promise<void>; }
interface Catalogue { items: LibraryPrompt[]; total: number; }
interface Collection { key: string; title: string; tag: string; }

function LibraryCover({url,alt="",detail=false}:{url?:string;alt?:string;detail?:boolean}){
  const source=usePrivateMediaSource(safeExternalUrl(url));
  return source?<img className={detail?"lilac-detail-preview":undefined} src={source} alt={alt} loading="lazy"/>:<span className="lilac-prompt-placeholder"><Library size={32}/></span>;
}

export function LilacLibrary({ api, actorId,moderator,initialPromptId,onUse }: Props) {
  const [mine, setMine] = useState(false), [page, setPage] = useState(1), [query, setQuery] = useState("");
  const [catalogue, setCatalogue] = useState<Catalogue>({ items: [], total: 0 });
  const [source, setSource] = useState("catalog"), [filterCategory, setFilterCategory] = useState(""), [tag, setTag] = useState("");
  const [collections, setCollections] = useState<Collection[]>([]);
  const [loading, setLoading] = useState(true), [error, setError] = useState("");
  const [selected, setSelected] = useState<LibraryPrompt | null>(null), [adding, setAdding] = useState(false), [busy, setBusy] = useState(false);
  const useRequest = useRef<AbortController | null>(null);
  const [useError, setUseError] = useState("");
  useEffect(() => () => useRequest.current?.abort(), []);
  useEffect(()=>{
    if(!initialPromptId)return;
    const c=new AbortController();
    void api.request<LibraryPrompt>(`/prompts/${initialPromptId}`,{},c.signal).then(item=>{if(!c.signal.aborted&&item.id===initialPromptId)setSelected(item);})
      .catch(()=>{if(!c.signal.aborted)toast.error("Промпт не найден или снят с публикации");});
    return()=>c.abort();
  },[api,initialPromptId]);
  const usePrompt = async (item: LibraryPrompt) => {
    if (busy || useRequest.current || item.status !== "approved") return;
    const controller = new AbortController(); useRequest.current = controller; setBusy(true); setUseError("");
    try { await onUse(item, controller.signal); if (!controller.signal.aborted) setSelected(null); }
    catch (e) { if (!controller.signal.aborted) setUseError(e instanceof Error ? e.message : "Не удалось открыть задание"); }
    finally { if (useRequest.current === controller) useRequest.current = null; if (!controller.signal.aborted) setBusy(false); }
  };
  const [refresh, setRefresh] = useState(0);
  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true); setError("");
    try { const params = new URLSearchParams({ page: String(page), limit: "20", source });
      if (source === "catalog" && filterCategory) params.set("category", filterCategory);
      if (source === "tag" && tag) params.set("tag", tag);
      const result = await api.request<{ items: unknown[]; total: number }>(mine ? `/prompts/my?page=${page}&limit=20` : `/prompts?${params}`, {}, signal);
      if (!signal?.aborted) {
        const items = Array.isArray(result.items) ? result.items : [];
        setCollections(!mine && source === "collections" ? items as Collection[] : []);
        setCatalogue({ items: !mine && source === "collections" ? [] : items as LibraryPrompt[], total: Number(result.total || 0) });
      }
    } catch (e) { if (!signal?.aborted) setError(e instanceof Error ? e.message : "Не удалось загрузить библиотеку"); }
    finally { if (!signal?.aborted) setLoading(false); }
  }, [api, mine, page, source, filterCategory, tag, refresh]);
  useEffect(() => { const controller = new AbortController(); void load(controller.signal); return () => controller.abort(); }, [load]);
  const copyLink = async (item: LibraryPrompt) => {
    setBusy(true);
    try { const result = await api.request<{ link: string }>(`/prompts/${item.id}/link`); await navigator.clipboard.writeText(result.link); toast.success("Ссылка скопирована"); }
    catch (e) { toast.error(e instanceof Error ? e.message : "Не удалось скопировать ссылку"); } finally { setBusy(false); }
  };
  const like = async (item: LibraryPrompt) => {
    setBusy(true);
    try { const result = await api.request<{ likes: number }>(`/prompts/${item.id}/like`, { method: "POST", body: "{}" }); setSelected({ ...item, likes: result.likes }); }
    catch (e) { toast.error(e instanceof Error ? e.message : "Не удалось поставить отметку"); } finally { setBusy(false); }
  };
  const deactivate = async (item: LibraryPrompt) => {
    if (busy) return; setBusy(true);
    try { await api.request(`/prompts/${item.id}/deactivate`, { method: "POST", body: "{}" }); setSelected(null); toast.success("Промпт снят с публикации"); await load(); }
    catch (e) { toast.error(e instanceof Error ? e.message : "Не удалось снять публикацию"); } finally { setBusy(false); }
  };
  const visible = catalogue.items.filter(item => `${item.title} ${item.description || ""}`.toLowerCase().includes(query.trim().toLowerCase()));
  return <div className="lilac-page"><header className="lilac-title"><p>Готовые задания</p><h1>Библиотека промптов</h1><span>Используйте идеи авторов или опубликуйте собственную.</span></header>
    {moderator&&actorId&&<AdminBoundary api={api} ownerId={actorId}><LilacModeration api={api}/></AdminBoundary>}
    <div className="lilac-segments"><button aria-pressed={!mine} onClick={() => { setMine(false); setPage(1); }}>Каталог</button><button aria-pressed={mine} onClick={() => { setMine(true); setPage(1); }}>Мои публикации</button></div>
    {!mine && <div className="lilac-panel"><label>Раздел библиотеки<Select value={source} onChange={e => { setSource(e.target.value); setPage(1); setQuery(""); }}><option value="catalog">Все задания</option><option value="top">Лучшие</option><option value="popular">Популярные</option><option value="collections">Подборки</option>{source === "tag" && <option value="tag">Подборка: {tag}</option>}</Select></label>{source === "catalog" && <label>Категория библиотеки<Select value={filterCategory} onChange={e => { setFilterCategory(e.target.value); setPage(1); }}><option value="">Все категории</option><option value="photo">Фото</option><option value="art">Арт</option><option value="business">Бизнес</option><option value="marketing">Маркетинг</option><option value="other">Разное</option></Select></label>}</div>}
    <Input aria-label="Поиск по текущей странице библиотеки" value={query} placeholder="Найти на этой странице" onChange={e => setQuery(e.target.value)} />
    <div className="lilac-section-title"><span>{catalogue.total} публикаций</span><Button variant="outline" onClick={() => setAdding(true)}><Plus />Добавить промпт</Button></div>
    {loading ? <p role="status">Загружаем библиотеку…</p> : error ? <div className="lilac-empty" role="alert"><p>{error}</p><Button onClick={() => void load()}><RefreshCw />Повторить</Button></div> : !mine && source === "collections" && collections.length ? <div className="lilac-task-grid">{collections.map(item => <Button variant="outline" key={item.key} onClick={() => { setTag(item.tag); setSource("tag"); setPage(1); setQuery(""); }}>{item.title}</Button>)}</div> : visible.length ? <div className="lilac-library-grid">{visible.map(item => <button key={item.id} className="lilac-prompt-card" onClick={() => { setUseError(""); setSelected(item); }}>
      <LibraryCover url={item.preview_url}/>
      <strong>{item.title}</strong><span>{item.description || "Открыть описание и параметры"}</span>{mine && <small>{({ approved: "Опубликовано", pending: "На проверке", rejected: "Не прошло проверку", deactivated: "Снято с публикации" } as Record<string, string>)[item.status || ""] || "Публикация"}</small>}
    </button>)}</div> : <div className="lilac-empty"><Library /><p>{query ? "Измените поисковый запрос." : mine ? "Ваши публикации появятся здесь после отправки." : "В библиотеке пока нет публикаций."}</p></div>}
    {(mine || source !== "collections") && <div className="lilac-pagination"><Button variant="outline" disabled={loading || page === 1} onClick={() => setPage(page - 1)}><ArrowLeft />Назад</Button><span>Страница {page}</span><Button variant="outline" disabled={loading || page * 20 >= catalogue.total} onClick={() => setPage(page + 1)}>Далее<ArrowRight /></Button></div>}
    <Sheet open={Boolean(selected)} title={selected?.title || "Промпт"} onOpenChange={open => { if (!open) { useRequest.current?.abort(); useRequest.current = null; setBusy(false); setUseError(""); setSelected(null); } }} footer={selected && <Button className="w-full" disabled={busy || selected.status !== "approved"} onClick={() => void usePrompt(selected)}>{busy ? "Открываем…" : "Использовать задание"}</Button>}>
      {selected && <div className="grid gap-3">{selected.preview_url&&<LibraryCover url={selected.preview_url} alt={selected.title} detail/>}<p>{selected.description}</p>
        {useError && <p role="alert">{useError}</p>}
        {selected.prompt_text ? <p className="lilac-prompt-text">{selected.prompt_text}</p> : <p>Описание подставится при запуске. Закрытый текст автора не раскрывается.</p>}
        {selected.reject_reason && <p role="status">Причина проверки: {selected.reject_reason}</p>}
        {mine && selected.status !== "deactivated" && <Button variant="outline" disabled={busy} onClick={() => void deactivate(selected)}>Снять мою публикацию</Button>}
        <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy || selected.status !== "approved"} onClick={() => void like(selected)}><Heart />{selected.likes || 0}</Button><Button variant="outline" disabled={busy || selected.status !== "approved"} onClick={() => void copyLink(selected)}><Copy />Скопировать ссылку</Button></div>
      </div>}
    </Sheet>
    {adding && <LilacPromptPublication api={api} onClose={() => setAdding(false)} onPublished={() => { toast.success("Промпт отправлен на проверку"); setAdding(false); setMine(true); setPage(1); setQuery(""); setRefresh(value => value + 1); }} />}
  </div>;
}
