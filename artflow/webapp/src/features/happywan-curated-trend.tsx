import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { HappyWanTopup } from "@/features/happywan-topup";
import { Sheet } from "@/components/ui/sheet";
import { happyWanAudioAccept, acceptsHappyWanPrice, hasHappyWanPrice } from "@/lib/happywan";
import type { GenerationTask } from "@/lib/types";
import { safeExternalUrl } from "@/lib/utils";

type Requester = <T>(path: string, init?: RequestInit) => Promise<T>;
type Kind = "image" | "video" | "audio";
type Slot = { id: string; kind: Kind; title: string; required: boolean; replaceable: boolean };
type Prepared = {
  revision: number; owner_id: number; requires_confirmation: true;
  options?: Record<string, string | number | boolean>;
  reader_assets?: Record<string, string>;
  trend: { title: string; preview_url?: string };
  recipe: { scenario: string; generate_audio: boolean; duration: number | null; resolution: string; aspect_ratio: string | null; slots: Slot[] };
};
type Quote = {
  cost_credits: number; billable_seconds: number; reference_seconds: number; can_run: boolean; confirmation: string;
};

const allowed: Record<Kind, string> = { image: ".jpg,.jpeg,.png,.webp", video: ".mp4,.mov,.webm", audio: happyWanAudioAccept };

export function HappyWanCuratedTrend({ id, viewerId, restoreFrom, request, onClose, onTask, miniApp = false }: {
  id: number; viewerId: number; restoreFrom?: number; miniApp?: boolean; request: Requester; onClose: () => void; onTask: (task: GenerationTask) => void;
}) {
  const [options, setOptions] = useState<Record<string, string | number | boolean>>({});
  const [prepared, setForm] = useState<Prepared | null>(null);
  const form = prepared?.owner_id === viewerId ? prepared : null;
  const [assets, setAssets] = useState<Record<string, string>>({});
  const [quote, setQuote] = useState<Quote | null>(null);
  const [shownPrice, setShownPrice] = useState<{ key: string; quote: Quote } | null>(null);
  const [priceError, setPriceError] = useState("");
  const [error, setError] = useState("");
  const [step, setStep] = useState<"opening" | "uploading" | "run" | "idle">("opening");
  const [uncertain, setUncertain] = useState(false);
  const operation = useRef<AbortController | null>(null);
  const url = `/trends/${id}/happywan`;
  const missing = form?.recipe.slots.some(slot => slot.replaceable && slot.required && !assets[slot.id]);
  const bodyKey = form ? JSON.stringify({
    owner_id: form.owner_id, revision: form.revision, reader_assets: assets, ...(id < 0 ? { options } : {}),
  }) : "";
  const visibleQuote = uncertain ? quote : shownPrice?.key === bodyKey ? shownPrice.quote : null;

  function pendingKey(value: Prepared) {
    return `apix:happywan-feed:${viewerId}:${id}:${value.revision}`;
  }
  function forgetPending(value: Prepared) {
    try { sessionStorage.removeItem(pendingKey(value)); } catch { /* No persistent storage. */ }
  }

  useEffect(() => {
    const controller = new AbortController();
    const query = restoreFrom ? `?from_generation=${restoreFrom}` : "";
    request<Prepared>(`${url}/prepare${query}`, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      if (value.owner_id !== viewerId) throw new Error("Аккаунт изменился. Откройте рецепт заново.");
      if (value.requires_confirmation) {
        setForm(value);
        setOptions(value.options || {});
        setAssets(value.reader_assets || {});
        try {
          const saved = JSON.parse(sessionStorage.getItem(pendingKey(value)) || "null");
          if (saved?.quote?.confirmation && saved.quote.can_run && saved.assets && saved.options) {
            setAssets(saved.assets); setOptions(saved.options); setQuote(saved.quote); setUncertain(true);
            setError("Отправка не подтверждена. Проверьте историю или повторите ту же попытку.");
          }
        } catch { /* No prior attempt in this tab. */ }
      }
    }).catch(caught => {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Не удалось открыть рецепт.");
    }).finally(() => { if (!controller.signal.aborted) setStep("idle"); });
    return () => { controller.abort(); operation.current?.abort(); };
  }, [request, url, restoreFrom, viewerId]);

  const [priceRefresh, setPriceRefresh] = useState(0);
  useEffect(() => {
    if (!bodyKey || missing || uncertain) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setPriceError("");
      void request<Quote>(`${url}/quote`, { method: "POST", body: bodyKey, signal: controller.signal }).then(value => {
        if (!value.confirmation || !hasHappyWanPrice(value)) throw new Error("Сервер не подтвердил резерв.");
        if (!controller.signal.aborted) setShownPrice({ key: bodyKey, quote: value });
      }).catch((cause: Error) => {
        if (!controller.signal.aborted) setPriceError(cause.message || "Стоимость недоступна.");
      });
    }, 280);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [bodyKey, missing, uncertain, request, url, priceRefresh]);

  async function act(phase: "uploading" | "run", callback: (signal: AbortSignal, markSubmitted: () => void) => Promise<void>) {
    if (operation.current) return;
    const controller = new AbortController();
    operation.current = controller; setStep(phase); setError("");
    let submitted = false;
    try { await callback(controller.signal, () => { submitted = true; }); }
    catch (caught) {
      if (controller.signal.aborted) return;
      const status = (caught as { status?: number }).status;
      if (submitted && (!status || status >= 500)) {
        setUncertain(true);
        setError("Не удалось получить подтверждение. Можно повторить отправку той же попытки: второго списания не будет.");
      } else {
        if (phase === "run") { if (form) forgetPending(form); setUncertain(false); setQuote(null); }
        if (phase === "run" && status === 402) {
          setShownPrice(current => current ? { ...current, quote: { ...current.quote, can_run: false } } : current);
        }
        setError(caught instanceof Error ? caught.message : "Не удалось выполнить действие.");
      }
    } finally { if (!controller.signal.aborted) { operation.current = null; setStep("idle"); } }
  }

  async function add(slot: Slot, file: File) {
    if (!form || uncertain) return;
    await act("uploading", async signal => {
      const data = new FormData();
      data.set("file", file);
      data.set("owner_id", String(form.owner_id));
      data.set("revision", String(form.revision));
      data.set("slot_id", slot.id);
      const asset = await request<{ asset_id: string; slot_id: string; kind: Kind }>(`${url}/assets`, { method: "POST", body: data, signal });
      if (asset.slot_id !== slot.id || asset.kind !== slot.kind || !asset.asset_id) throw new Error("Сервер не подтвердил файл.");
      if (!signal.aborted) { setQuote(null); setAssets(state => ({ ...state, [slot.id]: asset.asset_id })); }
    });
  }

  function checkout() {
    if (!form || missing || !bodyKey || (uncertain && !quote?.can_run)) return;
    return act("run", async (signal, markSubmitted) => {
      let approved = quote;
      if (!uncertain) {
        const value = await request<Quote>(`${url}/quote`, { method: "POST", body: bodyKey, signal });
        if (!value.confirmation || !hasHappyWanPrice(value)) {
          throw Object.assign(new Error("Сервер не подтвердил резерв."), { status: 422 });
        }
        if (signal.aborted) return;
        if (!acceptsHappyWanPrice(visibleQuote?.cost_credits, value)) {
          setShownPrice({ key: bodyKey, quote: value });
          if (value.can_run) setError("Проверьте новую цену перед запуском.");
          return;
        }
        approved = value;
      }
      if (!approved || signal.aborted) return;
      try { sessionStorage.setItem(pendingKey(form), JSON.stringify({ quote: approved, assets, options })); }
      catch { throw Object.assign(new Error("Не удалось сохранить подтверждение. Разрешите хранение данных вкладки."), { status: 409 }); }
      setQuote(approved);
      markSubmitted();
      const result = await request<{ task: GenerationTask }>(`${url}/run`, {
        method: "POST", body: JSON.stringify({ ...JSON.parse(bodyKey), confirmation: approved.confirmation }), signal,
      });
      if (!result.task?.id) throw new Error("Не получили номер задачи.");
      forgetPending(form);
      if (!signal.aborted) { setQuote(null); setUncertain(false); onTask(result.task); }
    });
  }

  const preview = safeExternalUrl(form?.trend.preview_url || "");
  const busy = step !== "idle";
  return <Sheet open title={form?.trend.title || "Тренд HappyWan"}
    description="Проверьте материалы и стоимость. При открытии ничего не запускается."
    onOpenChange={open => { if (!open && step !== "run") onClose(); }}>
    {step === "opening" ? <p role="status">Открываем рецепт…</p> : null}
    {form ? <div className="grid gap-3">
      {preview ? <video src={preview} controls muted playsInline preload="metadata" className="max-h-[42dvh] w-full rounded-lg" /> : null}
      <p className="text-sm">{form.recipe.resolution} · {form.recipe.duration ? `${form.recipe.duration} сек.` : "длительность исходного видео"}</p>
      {id < 0 ? <fieldset disabled={busy || uncertain} className="grid gap-2 text-sm" onChange={() => setQuote(null)}>
        <legend>Режим · {({ text: "По тексту", reference: "По материалам", edit: "Редактирование" } as Record<string, string>)[form.recipe.scenario]}</legend>
        <label>Пожелания к ролику<textarea className="block w-full rounded border p-2" maxLength={500} defaultValue={String(options.personalization ?? "")}
          onChange={e => setOptions({ ...options, personalization: e.target.value })} /></label>
        <label>Разрешение <select defaultValue={String(options.resolution ?? form.recipe.resolution)} onChange={e => setOptions({ ...options, resolution: e.target.value })}>
          {["480p", "720p", "1080p"].map(v => <option key={v}>{v}</option>)}</select></label>
        {form.recipe.scenario !== "edit" ? <>
          <label>Длительность, сек. <input type="number" min={2} max={45} defaultValue={Number(options.duration ?? form.recipe.duration ?? 5)}
            onChange={e => setOptions({ ...options, duration: Number(e.target.value) })} /></label>
          <label>Формат <select defaultValue={String(options.aspect_ratio ?? form.recipe.aspect_ratio ?? "adaptive")} onChange={e => setOptions({ ...options, aspect_ratio: e.target.value })}>
            {["adaptive", "1:1", "16:9", "9:16", "4:3", "3:4", "21:9"].map(v => <option key={v}>{v}</option>)}</select></label>
        </> : <p>Формат и длительность определяет исходное видео.</p>}
        <label><input type="checkbox" defaultChecked={Boolean(options.generate_audio ?? form.recipe.generate_audio)}
          onChange={e => setOptions({ ...options, generate_audio: e.target.checked })} /> Создать звук</label>
      </fieldset> : null}
      {form.recipe.slots.map(slot => <div key={slot.id} className="grid gap-1 rounded-lg border p-3 text-sm">
        {slot.replaceable ? <label className="grid gap-1">{slot.title}{slot.required ? " · обязательно" : " · по желанию"}
          <input type="file" accept={allowed[slot.kind]} disabled={busy || uncertain}
            aria-label={`Загрузить: ${slot.title}`} onChange={event => {
              const file = event.target.files?.[0]; event.target.value = ""; if (file) void add(slot, file);
            }} />
        </label> : <strong>{slot.title} · {id < 0 ? "закреплено автором" : "сохранён в тренде"}</strong>}
        {assets[slot.id] ? <p>Материал добавлен</p> : null}
      </div>)}
      {visibleQuote ? <section aria-label="Стоимость" className="grid gap-2 rounded-lg border p-3">
        <p>Резерв: <strong>{visibleQuote.cost_credits} кр.</strong> · {visibleQuote.billable_seconds} сек.</p>
        <p className="text-sm">Входное видео: {visibleQuote.reference_seconds} сек. Неиспользованный резерв вернётся.</p>
        {!visibleQuote.can_run ? <><p>Не хватает кредитов.</p>
          <HappyWanTopup viewerId={viewerId} miniApp={miniApp} disabled={busy || uncertain} />
          <Button type="button" variant="ghost" size="sm" disabled={busy || uncertain} onClick={() => setPriceRefresh(value => value + 1)}>Обновить баланс</Button></> : null}
      </section> : <p role="status">{missing ? "Добавьте обязательные материалы." : priceError || "Проверяем стоимость…"}</p>}
      <Button type="button" disabled={busy || missing || (!visibleQuote && !priceError) || visibleQuote?.can_run === false} onClick={() => void checkout()}>
        {uncertain ? "Повторить отправку без второго списания" : "Создать видео"}
      </Button>
    </div> : null}
    {error ? <p className="mt-2 text-sm text-destructive" role="alert">{error}</p> : null}
  </Sheet>;
}
