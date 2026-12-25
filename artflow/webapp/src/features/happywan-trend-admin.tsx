import { happyWanAudioAccept, HAPPYWAN_PROMPT_MAX_CHARS, happyWanPromptLength, happyWanPromptTooLong } from "@/lib/happywan";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import type { MiniAppApi } from "@/lib/api";

type Kind = "image" | "video" | "audio";
type Slot = { id: string; kind: Kind; title: string; required: boolean; fixed_publication_asset?: string };
type Recipe = {
  prompt: string;
  options: { scenario: "text" | "reference" | "edit"; resolution: string; duration: number | null; aspect_ratio: string | null; generate_audio: boolean };
  slots: Slot[];
};
type Draft = { id: number; revision: number; private_canary?: boolean; recipe?: Recipe | null; title?: string; description?: string; preview_url?: string; category?: string };
const BASE = "/admin/happywan-trends";
const defaultRecipe = (): Recipe => ({ prompt: "", options: {
  scenario: "reference", resolution: "720p", duration: 5, aspect_ratio: "adaptive", generate_audio: true,
}, slots: [] });
const accept: Record<Kind, string> = { image: ".jpg,.jpeg,.png,.webp", video: ".mp4,.mov,.webm", audio: happyWanAudioAccept };
const kindLabel: Record<Kind, string> = { image: "Фото", video: "Видео", audio: "Аудио" };

export function HappyWanTrendAdmin({ client, categories, onChanged }: {
  client: MiniAppApi; categories: Array<{ key: string; title: string }>; onChanged: () => void;
}) {
  const [editorOpen, setEditorOpen] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loadId, setLoadId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("");
  const [previewUrl, setPreviewUrl] = useState("");
  const [previewKind, setPreviewKind] = useState<"image" | "video">("video");
  const [recipe, setRecipe] = useState(defaultRecipe);
  const [grants, setGrants] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const active = useRef(false);

  async function act(callback: () => Promise<void>) {
    if (active.current) return;
    active.current = true; setBusy(true); setNotice("");
    try { await callback(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Не удалось сохранить тренд."); }
    finally { active.current = false; setBusy(false); }
  }
  function change(slot: string, patch: Partial<Slot>) {
    setRecipe(current => ({ ...current, slots: current.slots.map(item => item.id === slot ? { ...item, ...patch } : item) }));
  }
  function add(kind: Kind) {
    setRecipe(current => {
      const n = current.slots.filter(slot => slot.kind === kind).length;
      if (n >= (kind === "image" ? 50 : 10)) return current;
      return { ...current, slots: [...current.slots, {
        id: `${kind}_${crypto.randomUUID().slice(0, 8)}`, kind, title: `${kindLabel[kind]} ${n + 1}`, required: true,
      }] };
    });
  }
  const previewUpload = (file: File) => act(async () => {
    const body = new FormData(); body.set("kind", previewKind); body.set("file", file);
    const uploaded = await client.request<{ url: string }>("/admin/trends/upload", { method: "POST", body });
    if (!uploaded.url) throw new Error("Сервер не подтвердил обложку.");
    setPreviewUrl(uploaded.url); setNotice("Обложка загружена.");
  });
  const create = () => act(async () => {
    const next = await client.request<Draft>(BASE, { method: "POST", body: JSON.stringify({
      title, description, category: category || categories[0]?.key, preview_url: previewUrl,
    }) });
    setDraft(next); setRecipe(defaultRecipe()); setGrants({}); setNotice(`Черновик №${next.id} создан. Он ещё не опубликован.`);
  });
  const open = () => act(async () => {
    const next = await client.request<Draft>(`${BASE}/${Number(loadId)}`);
    setDraft(next); setRecipe(next.recipe || defaultRecipe()); setGrants({});
    setTitle(next.title || ""); setDescription(next.description || "");
    setPreviewUrl(next.preview_url || ""); setCategory(next.category || "");
    setNotice(`Открыт тренд №${next.id}.`);
  });
  const attach = (slot: Slot, file: File) => act(async () => {
    if (!draft || !grants[slot.id]) return;
    const body = new FormData(); body.set("file", file); body.set("explicit_reuse_grant", "true");
    const result = await client.request<{ asset_id: string; kind: Kind }>(`${BASE}/${draft.id}/assets`, { method: "POST", body });
    if (!result.asset_id || result.kind !== slot.kind) throw new Error("Тип файла не соответствует слоту.");
    change(slot.id, { fixed_publication_asset: result.asset_id, required: true });
    setNotice("Разрешённый исходник сохранён в закрытом хранилище.");
  });
  const saveCard = () => act(async () => {
    if (!draft) return;
    await client.request(`${BASE}/${draft.id}`, { method: "PATCH", body: JSON.stringify({
      title, description, category: category || categories[0]?.key, preview_url: previewUrl,
    }) });
    setNotice("Карточка сохранена."); onChanged();
  });
  const revoke = (slot: Slot) => act(async () => {
    if (!draft || !slot.fixed_publication_asset ||
        !window.confirm("Отозвать права? Повтор этого тренда с данным файлом станет недоступен.")) return;
    await client.request(`${BASE}/${draft.id}/assets/${slot.fixed_publication_asset}/revoke`, { method: "POST" });
    change(slot.id, { fixed_publication_asset: undefined });
    setNotice("Разрешение отозвано. Проверьте рецепт перед новой публикацией.");
  });
  const publish = () => act(async () => {
    if (!draft || happyWanPromptTooLong(recipe.prompt)) return;
    const next = await client.request<Draft>(`${BASE}/${draft.id}/publish`, { method: "POST", body: JSON.stringify({
      previous_revision: draft.revision,
      recipe: { ...recipe, options: { ...recipe.options, ...(recipe.options.scenario === "edit" ? { duration: null, aspect_ratio: null } : {}) } },
    }) });
    setDraft(next); setNotice(next.private_canary ? `Закрытая тестовая ревизия ${next.revision} сохранена.` : `Ревизия ${next.revision} опубликована.`); onChanged();
  });
  return <details className="apix-help" onToggle={event => setEditorOpen(event.currentTarget.open)}>
    <summary>Редактор трендов HappyWan</summary>
    {editorOpen ? <div className="grid gap-3 p-3 text-sm">
      {!draft ? <>
        <label className="grid gap-1">Номер тренда HappyWan<Input value={loadId} onChange={event => setLoadId(event.target.value)} inputMode="numeric" /></label>
        <Button type="button" disabled={busy || !/^[1-9][0-9]{0,9}$/.test(loadId)} onClick={() => void open()}>Открыть рецепт</Button>
        <hr />
        <label className="grid gap-1">Название нового тренда<Input value={title} maxLength={60} onChange={event => setTitle(event.target.value)} /></label>
        <label className="grid gap-1">Описание<Textarea maxLength={200} value={description} onChange={event => setDescription(event.target.value)} /></label>
        <label className="grid gap-1">Категория<Select value={category || categories[0]?.key || ""} onChange={event => setCategory(event.target.value)}>{categories.map(row => <option key={row.key} value={row.key}>{row.title}</option>)}</Select></label>
        <label className="grid gap-1">Тип обложки<Select value={previewKind} onChange={event => setPreviewKind(event.target.value as "image" | "video")}><option value="video">Видео</option><option value="image">Фото</option></Select></label>
        <label className="grid gap-1">Загрузить обложку<input type="file" accept={accept[previewKind]} disabled={busy} onChange={event => {
          const file = event.target.files?.[0]; event.target.value = ""; if (file) void previewUpload(file);
        }} /></label>
        <Button type="button" disabled={busy || title.trim().length < 3 || !previewUrl || !categories.length} onClick={() => void create()}>Создать закрытый черновик</Button>
      </> : <>
        <p>Тренд №{draft.id} · ревизия {draft.revision}</p>
        <details className="grid gap-1"><summary>Карточка и обложка</summary><div className="grid gap-2">
          <label className="grid gap-1">Текущее название<Input value={title} maxLength={60} onChange={event => setTitle(event.target.value)} /></label>
          <label className="grid gap-1">Текущее описание<Textarea value={description} maxLength={200} onChange={event => setDescription(event.target.value)} /></label>
          <label className="grid gap-1">Новая категория<Select value={category || categories[0]?.key || ""} onChange={event => setCategory(event.target.value)}>{categories.map(row => <option key={row.key} value={row.key}>{row.title}</option>)}</Select></label>
          <label className="grid gap-1">Тип новой обложки<Select value={previewKind} onChange={event => setPreviewKind(event.target.value as "image" | "video")}><option value="video">Видео</option><option value="image">Фото</option></Select></label>
          <label className="grid gap-1">Загрузить новую обложку<input type="file" accept={accept[previewKind]} disabled={busy} onChange={event => {
            const file = event.target.files?.[0]; event.target.value = ""; if (file) void previewUpload(file);
          }} /></label>
          <Button type="button" disabled={busy || title.trim().length < 3 || !previewUrl || !categories.length} onClick={() => void saveCard()}>Сохранить карточку</Button>
        </div></details>
        <fieldset className="grid gap-2" disabled={busy}>
          <label className="grid gap-1">Скрытый промпт<Textarea value={recipe.prompt} aria-invalid={happyWanPromptTooLong(recipe.prompt) || undefined} onChange={event => setRecipe({ ...recipe, prompt: event.target.value })} /><span className="text-xs text-muted-foreground">{happyWanPromptLength(recipe.prompt).toLocaleString("ru-RU")} / {HAPPYWAN_PROMPT_MAX_CHARS.toLocaleString("ru-RU")}</span>{happyWanPromptTooLong(recipe.prompt) ? <span role="alert" className="text-destructive">Сократите промпт до 20 000 символов.</span> : null}</label>
          <label className="grid gap-1">Режим<Select value={recipe.options.scenario} onChange={event => setRecipe({ ...recipe, options: { ...recipe.options, scenario: event.target.value as Recipe["options"]["scenario"] } })}>
            <option value="text">По тексту</option><option value="reference">С референсами</option><option value="edit">Редактирование видео</option>
          </Select></label>
          <label className="grid gap-1">Разрешение<Select value={recipe.options.resolution} onChange={event => setRecipe({ ...recipe, options: { ...recipe.options, resolution: event.target.value } })}>{["480p", "720p", "1080p"].map(row => <option key={row}>{row}</option>)}</Select></label>
          {recipe.options.scenario !== "edit" ? <>
            <label className="grid gap-1">Длительность, сек<Input type="number" min={2} max={45} value={recipe.options.duration ?? 5} onChange={event => setRecipe({ ...recipe, options: { ...recipe.options, duration: Number(event.target.value) } })} /></label>
            <label className="grid gap-1">Формат<Select value={recipe.options.aspect_ratio || "adaptive"} onChange={event => setRecipe({ ...recipe, options: { ...recipe.options, aspect_ratio: event.target.value } })}>{["adaptive", "1:1", "16:9", "9:16", "4:3", "3:4", "21:9"].map(row => <option key={row}>{row}</option>)}</Select></label>
          </> : null}
          <label><input type="checkbox" checked={recipe.options.generate_audio} onChange={event => setRecipe({ ...recipe, options: { ...recipe.options, generate_audio: event.target.checked } })} /> Создавать звук</label>
          <div className="flex flex-wrap gap-2">{(Object.keys(kindLabel) as Kind[]).map(kind => <Button key={kind} type="button" variant="outline" onClick={() => add(kind)}>+ {kindLabel[kind]}</Button>)}</div>
          {recipe.slots.map((slot, position) => <div key={slot.id} className="grid gap-1 rounded-lg border p-2">
            <label className="grid gap-1">{kindLabel[slot.kind]} · слот {recipe.slots.slice(0, position + 1).filter(row => row.kind === slot.kind).length}
              <Input value={slot.title} maxLength={80} onChange={event => change(slot.id, { title: event.target.value })} />
            </label>
            {!slot.fixed_publication_asset ? <>
              <label><input type="checkbox" checked={slot.required} onChange={event => change(slot.id, { required: event.target.checked })} /> Покупатель должен заполнить</label>
              <label><input type="checkbox" checked={Boolean(grants[slot.id])} onChange={event => setGrants(state => ({ ...state, [slot.id]: event.target.checked }))} /> У меня есть право сохранить этот новый файл в публичном рецепте</label>
              <label className="grid gap-1">Загрузить закреплённый файл<input type="file" accept={accept[slot.kind]} disabled={!grants[slot.id]} onChange={event => {
                const file = event.target.files?.[0]; event.target.value = ""; if (file) void attach(slot, file);
              }} /></label>
            </> : <Button type="button" variant="outline" onClick={() => void revoke(slot)}>Отозвать права на закреплённый файл</Button>}
            <Button type="button" variant="outline" onClick={() => setRecipe(current => ({ ...current, slots: current.slots.filter(row => row.id !== slot.id) }))}>Убрать слот из следующей ревизии</Button>
          </div>)}
        </fieldset>
        <Button type="button" disabled={busy || !recipe.prompt.trim() || happyWanPromptTooLong(recipe.prompt)} onClick={() => void publish()}>Опубликовать ревизию</Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => { setDraft(null); setGrants({}); }}>Закрыть редактор</Button>
      </>}
      {notice ? <p role="status">{notice}</p> : null}
    </div> : null}
  </details>;
}
