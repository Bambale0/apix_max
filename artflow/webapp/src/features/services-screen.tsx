import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Bot, Camera, Film, Headphones, ImageIcon, LifeBuoy, Music2, RefreshCw, Send, Sparkles, Upload, Users } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  fetchPinterestServiceInfo,
  openPinterestService,
  type PinterestServiceInfo,
} from "@/features/pinterest-service-runner";
import { t } from "@/lib/i18n";
import { readMaxInitData } from "@/lib/max";
import type { AppTab, AssistantMessage, GenerationTask, PhotoPromptResult, VideoPromptResult } from "@/lib/types";
import { formatKisses } from "@/lib/utils";
import type { MiniAppApi } from "@/lib/api";
import { LilacAudioTools } from "@/features/lilac/audio-tools";
import { creditErrorToast } from "@/lib/credit-error-toast";

interface ServicesScreenProps {
  onBalanceOpen?: () => void;
  nativeText?: ReactNode;
  lilac?: boolean;
  messages: AssistantMessage[];
  assistantBusy: boolean;
  photoPromptBusy: boolean;
  photoPromptResult: PhotoPromptResult | null;
  videoPromptBusy: boolean;
  videoPromptResult: VideoPromptResult | null;
  onAssistantSend: (message: string) => void;
  onPhotoPrompt: (file: File) => void;
  onVideoPrompt: (file: File) => void;
  onUsePrompt: (prompt: string) => void;
  onUseVideoPrompt: (prompt: string) => void;
  onNavigate: (tab: AppTab) => void;
}

type MusicModel = { key: string; display_name: string; credits: number };
type SunoVoice = {
  id: number;
  name: string;
  status: string;
  style?: string | null;
  language?: string;
  validate_phrase?: string | null;
  provider_voice_id?: string | null;
  error?: string | null;
};

function miniappHeaders(json = true): HeadersInit {
  return {
    ...(json ? { "Content-Type": "application/json" } : {}),
    "X-Max-Init-Data": readMaxInitData(),
  };
}

async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: {
      ...miniappHeaders(!(init.body instanceof FormData)),
      ...(init.headers || {}),
    },
  });
  if (!response.ok) {
    let message = `API ${response.status}`;
    try {
      const payload = await response.json();
      message = String(payload.detail || payload.message || payload.error?.message || message);
    } catch {
      // keep generic message
    }
    throw Object.assign(new Error(message), { status: response.status });
  }
  return (await response.json()) as T;
}

function ServicesScreen({
  onBalanceOpen,
  nativeText,
  lilac = false,
  messages,
  assistantBusy,
  photoPromptBusy,
  photoPromptResult,
  videoPromptBusy,
  videoPromptResult,
  onAssistantSend,
  onPhotoPrompt,
  onVideoPrompt,
  onUsePrompt,
  onUseVideoPrompt,
  onNavigate,
}: ServicesScreenProps) {
  const copy = t("ru").services;
  const nativeMax = nativeText !== undefined;
  const [message, setMessage] = useState("");
  const [selectedFileName, setSelectedFileName] = useState("");
  const [selectedVideoFileName, setSelectedVideoFileName] = useState("");
  const [pinterestService, setPinterestService] = useState<PinterestServiceInfo | null>(null);
  const [pinterestLoading, setPinterestLoading] = useState(true);
  const inputRef = useRef<HTMLInputElement>(null);
  const videoInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    fetchPinterestServiceInfo()
      .then((info) => {
        if (active) setPinterestService(info);
      })
      .catch(() => {
        if (active) setPinterestService(null);
      })
      .finally(() => {
        if (active) setPinterestLoading(false);
      });
    return () => {
      active = false;
    };
  }, [nativeMax]);

  const send = () => {
    const value = message.trim();
    if (!value || assistantBusy) return;
    onAssistantSend(value);
    setMessage("");
  };

  const pinterestPrice = pinterestLoading
    ? "…"
    : pinterestService
      ? pinterestService.preview_only?"Тест":pinterestService.price_credits!=null?formatKisses(pinterestService.price_credits, { compact: true }):"—"
      : "—";

  const services = [
    { title: "Оживить", description: "Image-to-video", icon: Film, tab: "video" as AppTab },
    { title: "Изменить", description: "Edit-модели", icon: ImageIcon, tab: "photo" as AppTab },
    { title: "Музыка", legacyOnly: true, description: "Suno генерация", icon: Music2, tab: (lilac ? "music" : "services") as AppTab },
    { title: "Avatar", legacyOnly: true, description: "Фото и аудио", icon: Headphones, tab: "video" as AppTab },
    { title: "Партнёры", description: "Рефералы", icon: Users, tab: "profile" as AppTab },
    { title: "Помощь", description: "Task ID и ошибки", icon: LifeBuoy, tab: (lilac ? "help" : "profile") as AppTab },
    {
      title: "Pinterest",
      legacyOnly: !(pinterestService?.preview_only||pinterestService?.available),
      description: pinterestService?.description || "Pinterest AI со своей внешностью",
      icon: Sparkles,
      pinterest: true,
      badge: "Новинка",
      price: pinterestPrice,
    },
  ].filter(service => !nativeMax || !service.legacyOnly);

  return (
    <div className="grid gap-3">
      <div className="flex items-center justify-between gap-2 px-0.5">
        <div>
          <div className="flex items-center gap-2"><h1 className="text-lg font-bold tracking-tight sm:text-xl">{copy.title}</h1><Badge variant="outline">AI</Badge></div>
          <details className="apix-help"><summary>{copy.whatHere}</summary><p className="pb-2">{nativeMax ? "Фото, видео, помощник и анализ материалов." : copy.whatHereText}</p></details>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-1.5 sm:grid-cols-7">
        {services.map(({ title, description, icon: Icon, tab, pinterest, badge, price }) => {
          const serviceTitle = pinterest
            ? `${description}${pinterestLoading ? " · цена загружается" : pinterestService ? pinterestService.preview_only?" · тестовый режим":` · запуск ${pinterestPrice}` : " · откройте для повторной проверки"}`
            : description;
          return (
            <button
              key={title}
              type="button"
              title={serviceTitle}
              className={`apix-focus-ring relative flex min-h-[64px] flex-col items-center justify-center gap-1 rounded-xl border px-1 text-center active:scale-[0.97] ${pinterest ? "border-primary/40 bg-primary/10" : "border-border bg-card/70"}`}
              onClick={() => {
                if (pinterest) {
                  openPinterestService(pinterestService || undefined);
                  return;
                }
                if (tab) onNavigate(tab);
              }}
            >
              {badge ? <span className="absolute right-1 top-1 rounded-full border border-primary/25 bg-primary/15 px-1.5 py-0.5 text-[6px] font-black uppercase tracking-wide text-primary">{badge}</span> : null}
              {price ? <span className="absolute left-1 top-1 rounded-full border border-border/70 bg-background/80 px-1.5 py-0.5 text-[6px] font-black tracking-wide text-foreground">{price}</span> : null}
              <span className={`grid size-8 place-items-center rounded-lg ${pinterest ? "bg-primary/20 text-primary" : "bg-primary/12 text-primary"}`}><Icon className="size-4" /></span>
              <span className="max-w-full truncate text-[9px] font-semibold leading-none">{title}</span>
            </button>
          );
        })}
      </div>

      <div className={lilac ? "grid gap-2.5" : "grid gap-2.5 xl:grid-cols-[minmax(0,1fr)_minmax(320px,0.85fr)]"}>
        <section className="grid gap-2.5 lg:grid-cols-2">
          {nativeText ?? <>
          {!lilac && <Card>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-primary"><Bot className="size-4" /><CardTitle>{copy.assistant}</CardTitle></div>
                <Badge variant="secondary">{messages.length}</Badge>
              </div>
            </CardHeader>
            <CardContent className="grid gap-2">
              <div className="max-h-[46dvh] min-h-28 space-y-1.5 overflow-y-auto rounded-lg border border-border bg-background/35 p-2">
                {messages.length ? messages.map((item, index) => (
                  <div
                    key={`${item.role}-${index}`}
                    className={item.role === "user" ? "ml-7 rounded-xl rounded-br-sm bg-primary px-2.5 py-2 text-xs text-primary-foreground" : "mr-7 rounded-xl rounded-bl-sm bg-secondary px-2.5 py-2 text-xs text-secondary-foreground"}
                  >
                    {item.text}
                  </div>
                )) : (
                  <div className="grid min-h-24 place-items-center px-3 text-center text-xs text-muted-foreground">
                    {copy.assistantEmpty}
                  </div>
                )}
              </div>
              <div className="flex gap-1.5">
                <Input
                  value={message}
                  placeholder={copy.assistantPlaceholder}
                  onChange={(event) => setMessage(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      send();
                    }
                  }}
                />
                <Button size="icon" disabled={!message.trim() || assistantBusy} onClick={send} aria-label="Отправить">
                  {assistantBusy ? <span className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent" /> : <Send />}
                </Button>
              </div>
              <details className="apix-help">
                <summary>Как работает помощник</summary>
                <p className="pb-2">Он использует текущий registry моделей и последние сообщения диалога.</p>
              </details>
            </CardContent>
          </Card>}

          <Card>
            <CardHeader className="pb-2">
              <div className="flex items-center gap-2 text-primary"><Camera className="size-4" /><CardTitle>{copy.photoPrompt}</CardTitle></div>
            </CardHeader>
            <CardContent className="grid gap-2">
              <input
                ref={inputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp,image/gif"
                className="hidden"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  setSelectedFileName(file.name);
                  onPhotoPrompt(file);
                  event.target.value = "";
                }}
              />
              <button
                type="button"
                className="apix-focus-ring flex min-h-24 items-center justify-center gap-3 rounded-xl border border-dashed border-primary/35 bg-primary/6 px-3 py-3 text-left"
                onClick={() => inputRef.current?.click()}
              >
                <Camera className="size-6 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold">{selectedFileName || copy.chooseImage}</span>
                  <span className="mt-0.5 block text-[10px] text-muted-foreground">JPEG, PNG, WEBP, GIF</span>
                </span>
              </button>
              {photoPromptBusy ? (
                <div className="flex items-center justify-center gap-2 rounded-lg bg-muted px-3 py-2 text-xs text-muted-foreground">
                  <span className="size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" /> {copy.analyze}
                </div>
              ) : null}
              {photoPromptResult?.prompt ? (
                <div className="grid gap-2 rounded-xl border border-border bg-background/35 p-2.5">
                  <Textarea value={photoPromptResult.prompt} readOnly className="min-h-28" />
                  <div className="flex items-center justify-between gap-2">
                    {photoPromptResult.model_hint ? <p className="truncate text-[10px] text-muted-foreground">{photoPromptResult.model_hint}</p> : <span />}
                    <Button size="sm" onClick={() => onUsePrompt(photoPromptResult.prompt)}><Sparkles /> {copy.use}</Button>
                  </div>
                </div>
              ) : null}
              <details className="apix-help">
                <summary>Об обработке файла</summary>
                <p className="pb-2">Выберите фото в одном из поддерживаемых форматов. Перед отправкой проверьте стоимость анализа.</p>
              </details>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <div className="flex items-center gap-2 text-primary"><Film className="size-4" /><CardTitle>Видео → промпт</CardTitle></div>
            </CardHeader>
            <CardContent className="grid gap-2">
              <input
                ref={videoInputRef}
                type="file"
                accept="video/mp4,video/quicktime,video/webm"
                className="hidden"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  setSelectedVideoFileName(file.name);
                  onVideoPrompt(file);
                  event.target.value = "";
                }}
              />
              <button
                type="button"
                className="apix-focus-ring flex min-h-24 items-center justify-center gap-3 rounded-xl border border-dashed border-primary/35 bg-primary/6 px-3 py-3 text-left"
                onClick={() => videoInputRef.current?.click()}
              >
                <Film className="size-6 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold">{selectedVideoFileName || "Выбрать видео"}</span>
                  <span className="mt-0.5 block text-[10px] text-muted-foreground">Сделаю подробный промпт для похожего ролика</span>
                </span>
              </button>
              {videoPromptBusy ? (
                <div className="flex items-center justify-center gap-2 rounded-lg bg-muted px-3 py-2 text-xs text-muted-foreground">
                  <span className="size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" /> Анализирую видео…
                </div>
              ) : null}
              {videoPromptResult?.prompt ? (
                <div className="grid gap-2 rounded-xl border border-border bg-background/35 p-2.5">
                  <Textarea value={videoPromptResult.prompt} readOnly className="min-h-28" />
                  <div className="flex items-center justify-between gap-2">
                    <p className="truncate text-[10px] text-muted-foreground">
                      {videoPromptResult.model_hint || "Видео → промпт"}
                      {typeof videoPromptResult.credits_spent === "number" ? ` · ${formatKisses(videoPromptResult.credits_spent)}` : ""}
                    </p>
                    <Button size="sm" onClick={() => onUseVideoPrompt(videoPromptResult.prompt)}><Sparkles /> {copy.use}</Button>
                  </div>
                </div>
              ) : null}
              <details className="apix-help">
                <summary>Об обработке видео</summary>
                <p className="pb-2">После подтверждения видео отправится на анализ. Стоимость будет списана с баланса.</p>
              </details>
            </CardContent>
          </Card>
          </>}
        </section>

        {!nativeMax && !lilac && <MusicSunoPanel onBalanceOpen={onBalanceOpen} />}
      </div>
    </div>
  );
}

function MusicSunoPanel({ onCreated, initialModel, initialPrompt, onInitialPromptConsumed, audioToolsApi, onBalanceOpen, balanceCredits }: { onCreated?: (task: GenerationTask) => void; initialModel?: string; initialPrompt?: string; onInitialPromptConsumed?: () => void; audioToolsApi?: MiniAppApi; onBalanceOpen?: () => void; balanceCredits?: number } = {}) {
  const copy = t("ru").services;
  const [models, setModels] = useState<MusicModel[]>([]);
  const [voices, setVoices] = useState<SunoVoice[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [modelKey, setModelKey] = useState(initialModel || "");
  const [prompt, setPrompt] = useState(initialPrompt || "");
  useEffect(() => { if (initialPrompt) onInitialPromptConsumed?.(); }, [initialPrompt, onInitialPromptConsumed]);
  const [title, setTitle] = useState("");
  const [style, setStyle] = useState("");
  const [instrumental, setInstrumental] = useState(false);
  const [voiceId, setVoiceId] = useState("");
  const [voiceName, setVoiceName] = useState("");
  const [voiceFile, setVoiceFile] = useState<File | null>(null);
  const [voiceLanguage, setVoiceLanguage] = useState("ru"), [otherLanguage, setOtherLanguage] = useState("");
  const [voiceStart, setVoiceStart] = useState("0"), [voiceEnd, setVoiceEnd] = useState("10");
  const [voiceDescription, setVoiceDescription] = useState(""), [voiceStyle, setVoiceStyle] = useState(""), [voiceSkill, setVoiceSkill] = useState("");
  const [voiceError, setVoiceError] = useState("");
  const voiceInputRef = useRef<HTMLInputElement>(null);
  const voiceLanguageCode = voiceLanguage === "other" ? otherLanguage.trim().toLowerCase() : voiceLanguage;
  const voiceSegmentValid = Boolean(voiceStart.trim() && voiceEnd.trim()) && Number.isFinite(Number(voiceStart)) && Number.isFinite(Number(voiceEnd)) && Number(voiceStart) >= 0 && Number(voiceEnd) - Number(voiceStart) >= 3 && Number(voiceEnd) - Number(voiceStart) <= 60;

  const selectedModel = useMemo(() => models.find((model) => model.key === modelKey) || models[0], [modelKey, models]);
  const readyVoices = voices.filter((voice) => String(voice.status).toLowerCase() === "ready");
  const selectedVoice = readyVoices.find((voice) => String(voice.id) === voiceId);
  const customMode = Boolean(title.trim() || style.trim() || voiceId);
  const customDetailsComplete = !customMode || (Boolean(title.trim()) && Boolean(style.trim() || selectedVoice?.style?.trim()));
  const promptLimit = customMode ? 5000 : 500;
  const promptTooLong = prompt.length > promptLimit;
  const insufficientBalance = typeof balanceCredits === "number" && Boolean(selectedModel) && balanceCredits < selectedModel!.credits;
  const creditShortfall = insufficientBalance && selectedModel ? Math.max(0, selectedModel.credits - (balanceCredits || 0)) : 0;

  const refresh = async () => {
    setLoading(true);
    try {
      const [modelRows, voiceRows] = await Promise.all([
        apiJson<MusicModel[]>("/models/music"),
        apiJson<SunoVoice[]>("/music/voices"),
      ]);
      setModels(Array.isArray(modelRows) ? modelRows : []);
      setVoices(Array.isArray(voiceRows) ? voiceRows : []);
      if (!modelKey && modelRows[0]?.key) setModelKey(modelRows[0].key);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Не удалось загрузить музыку/Suno");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const createMusic = async () => {
    const text = prompt.trim();
    if (!text || busy || loading || !selectedModel || text.length > promptLimit || !customDetailsComplete || insufficientBalance) return;
    setBusy(true);
    try {
      const payload: Record<string, unknown> = {
        prompt: text,
        instrumental,
        model: selectedModel?.key,
        title: title.trim() || undefined,
        style: style.trim() || undefined,
        voice_record_id: voiceId ? Number(voiceId) : undefined,
      };
      const task = await apiJson<GenerationTask>("/generate/music", { method: "POST", body: JSON.stringify(payload) });
      onCreated?.(task);
      toast.success("Музыкальная задача создана");
      setPrompt("");
    } catch (error) {
      creditErrorToast(error, "Не удалось создать музыку", onBalanceOpen);
    } finally {
      setBusy(false);
    }
  };

  const createVoice = async () => {
    if (busy || !voiceSegmentValid || !/^[a-z]{2,8}$/.test(voiceLanguageCode)) return;
    if (!voiceFile) return toast.error("Выбери аудио для голоса");
    if (!voiceName.trim()) return toast.error("Укажи название голоса");
    setBusy(true);
    setVoiceError("");
    try {
      const form = new FormData();
      form.append("file", voiceFile);
      form.append("name", voiceName.trim());
      const selectedVoiceStyle = audioToolsApi ? voiceStyle : style;
      if (selectedVoiceStyle.trim()) form.append("style", selectedVoiceStyle.trim());
      if (voiceDescription.trim()) form.append("description", voiceDescription.trim());
      if (voiceSkill.trim()) form.append("singer_skill_level", voiceSkill.trim());
      form.append("language", voiceLanguageCode);
      form.append("vocal_start_s", voiceStart);
      form.append("vocal_end_s", voiceEnd);
      await apiJson("/music/voices", { method: "POST", body: form });
      toast.success("Голос отправлен на подготовку");
      setVoiceFile(null);
      setVoiceName("");
      await refresh();
    } catch (error) {
      setVoiceError(error instanceof Error ? error.message : "Не удалось создать голос");
      toast.error(error instanceof Error ? error.message : "Не удалось создать голос");
    } finally {
      setBusy(false);
    }
  };

  const refreshVoice = async (id: number) => {
    setBusy(true);
    try {
      await apiJson(`/music/voices/${id}/refresh`, { method: "POST", body: "{}" });
      await refresh();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Не удалось обновить голос");
    } finally {
      setBusy(false);
    }
  };

  const verifyVoice = async (id: number, file: File) => {
    if (busy) return;
    setBusy(true);
    try {
      const form = new FormData(); form.append("file", file);
      await apiJson(`/music/voices/${id}/verify`, { method: "POST", body: form });
      toast.success("Запись отправлена на подтверждение"); await refresh();
    } catch (error) { toast.error(error instanceof Error ? error.message : "Не удалось подтвердить голос"); }
    finally { setBusy(false); }
  };

  return (
    <Card className="min-w-0">
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-primary"><Music2 className="size-4" /><CardTitle>{copy.musicTitle}</CardTitle></div>
          <Button variant="ghost" size="sm" disabled={loading} onClick={() => void refresh()}><RefreshCw className="size-4" /> {copy.refreshVoices}</Button>
        </div>
      </CardHeader>
      <CardContent className="grid gap-3">
        <section className="grid gap-2 rounded-xl border border-border bg-card/45 p-2.5">
          <div className="grid gap-2 min-[520px]:grid-cols-2">
            <label className="grid gap-1 text-xs font-medium">
              Модель
              <Select aria-label="Модель" value={selectedModel?.key || ""} onChange={(event) => setModelKey(event.target.value)}>
                {models.map((model) => <option key={model.key} value={model.key}>{model.display_name} · {formatKisses(model.credits)}</option>)}
              </Select>
            </label>
            <label className="grid gap-1 text-xs font-medium">
              Голос
              <Select value={voiceId} onChange={(event) => setVoiceId(event.target.value)}>
                <option value="">Без кастомного голоса</option>
                {readyVoices.map((voice) => <option key={voice.id} value={voice.id}>{voice.name}</option>)}
              </Select>
            </label>
          </div>
          <Textarea value={prompt} maxLength={promptLimit} onChange={(event) => setPrompt(event.target.value)} placeholder={copy.musicPrompt} className="min-h-24" aria-label="Промпт для музыки" />
          <p className="text-xs text-muted-foreground" aria-live="polite">Символы: {prompt.length}/{promptLimit}{customMode ? " · расширенный режим" : " · простой режим, максимум 500"}</p>
          {promptTooLong && <p role="alert">Сократите текст до {promptLimit} символов.</p>}
          <div className="grid gap-2 min-[520px]:grid-cols-2">
            <Input value={title} onChange={(event) => setTitle(event.target.value)} placeholder={copy.trackTitle} />
            <Input value={style} onChange={(event) => setStyle(event.target.value)} placeholder={copy.style} />
          </div>
          {customMode && !customDetailsComplete && <p role="status">В расширенном режиме укажите название и стиль трека. Для выбранного голоса можно использовать сохранённый стиль.</p>}
          <label className="flex items-center gap-2 rounded-xl border border-border bg-background/45 px-3 py-2 text-xs">
            <input type="checkbox" checked={instrumental} onChange={(event) => setInstrumental(event.target.checked)} />
            {copy.instrumental}
          </label>
          {selectedModel && <div className="rounded-lg border border-border bg-background/45 px-3 py-2 text-xs" aria-live="polite">
            <p>Стоимость: <strong>{formatKisses(selectedModel.credits)}</strong></p>
            {typeof balanceCredits === "number" && <p>Баланс: {formatKisses(balanceCredits)}</p>}
            {insufficientBalance && <p role="alert">Не хватает: {formatKisses(creditShortfall)}. Пополните баланс перед генерацией.</p>}
          </div>}
          <Button disabled={busy || loading || !selectedModel || !prompt.trim() || promptTooLong || !customDetailsComplete || insufficientBalance} onClick={() => void createMusic()}><Music2 className="size-4" /> {busy ? "Создаём…" : copy.createMusic}</Button>
          {!loading && !models.length && <p role="status">Музыкальные модели сейчас недоступны. Обновите список позже.</p>}
        </section>

        {audioToolsApi && <LilacAudioTools api={audioToolsApi} model={selectedModel} onCreated={onCreated} onBalanceOpen={onBalanceOpen} />}
        <section className="grid gap-2 rounded-xl border border-border bg-card/45 p-2.5">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">{copy.voices}</h3>
            <Badge variant="outline">{voices.length}</Badge>
          </div>
          <input
            ref={voiceInputRef}
            aria-label="Исходная запись голоса"
            type="file"
            accept="audio/mpeg,audio/wav,audio/x-wav,audio/mp4,audio/aac,audio/flac,audio/ogg"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0] || null;
              setVoiceFile(file);
              event.target.value = "";
            }}
          />
          <div className="grid gap-2 min-[520px]:grid-cols-[minmax(0,1fr)_auto]">
            <Input value={voiceName} onChange={(event) => setVoiceName(event.target.value)} placeholder={copy.voiceName} />
            <Button variant="outline" onClick={() => voiceInputRef.current?.click()}><Upload className="size-4" /> {voiceFile?.name || copy.chooseAudio}</Button>
          </div>
          {audioToolsApi && <div className="lilac-voice-options grid gap-3"><p className="lilac-note">Выберите чистый вокальный фрагмент от 3 до 60 секунд. Используйте свой голос или запись с разрешением исполнителя.</p>
            <label>Язык голоса<Select aria-label="Язык голоса" value={voiceLanguage} disabled={busy} onChange={e => setVoiceLanguage(e.target.value)}><option value="ru">Русский</option><option value="en">English</option><option value="other">Другой язык</option></Select></label>
            {voiceLanguage === "other" && <label>Код языка<Input aria-label="Код языка" value={otherLanguage} minLength={2} maxLength={8} pattern="[a-zA-Z]{2,8}" placeholder="Например, es или fr" disabled={busy} onChange={e => setOtherLanguage(e.target.value)} /></label>}
            <div className="grid grid-cols-2 gap-3"><label>Начало фрагмента, сек<Input aria-label="Начало фрагмента, сек" type="number" min="0" step="0.01" value={voiceStart} disabled={busy} onChange={e => setVoiceStart(e.target.value)} /></label><label>Конец фрагмента, сек<Input aria-label="Конец фрагмента, сек" type="number" min="3" step="0.01" value={voiceEnd} disabled={busy} onChange={e => setVoiceEnd(e.target.value)} /></label></div>
            {!voiceSegmentValid && <p role="status">Фрагмент должен длиться от 3 до 60 секунд; конец — позже начала.</p>}
            <details className="apix-help"><summary>Дополнительные параметры голоса</summary><div className="grid gap-3 pb-3"><label>Описание голоса<Textarea value={voiceDescription} maxLength={1000} disabled={busy} onChange={e => setVoiceDescription(e.target.value)} /></label><label>Стиль голоса<Input value={voiceStyle} maxLength={256} disabled={busy} onChange={e => setVoiceStyle(e.target.value)} /></label><label>Уровень исполнителя<Input value={voiceSkill} maxLength={32} placeholder="Необязательно" disabled={busy} onChange={e => setVoiceSkill(e.target.value)} /></label></div></details>
          </div>}
          {voiceError && <p role="alert">{voiceError}</p>}
          <Button variant="secondary" disabled={busy || !voiceFile || !voiceName.trim() || !voiceSegmentValid || !/^[a-z]{2,8}$/.test(voiceLanguageCode)} onClick={() => void createVoice()}>{copy.createVoice}</Button>
          <div className="grid gap-1.5">
            {voices.map((voice) => (
              <div key={voice.id} className="flex min-w-0 items-center justify-between gap-2 rounded-xl border border-border bg-background/45 px-2 py-1.5 text-xs">
                <div className="min-w-0">
                  <p className="truncate font-semibold">{voice.name}</p>
                  <p className="text-xs text-muted-foreground">{({ ready: "Готов к использованию", awaiting_verification: "Нужно подтверждение", processing: "Подготавливаем", failed: "Ошибка" } as Record<string, string>)[voice.status] || voice.status}{voice.error ? ` · ${voice.error}` : ""}</p>
                  {voice.status === "awaiting_verification" && voice.validate_phrase && <label className="grid gap-2 py-2">Прочитайте фразу своим голосом: «{voice.validate_phrase}»<input aria-label={`Запись подтверждения: ${voice.name}`} type="file" accept="audio/*" disabled={busy} onChange={event => { const file = event.target.files?.[0]; if (file) void verifyVoice(voice.id, file); event.target.value = ""; }} /></label>}
                </div>
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void refreshVoice(voice.id)}>Обновить</Button>
              </div>
            ))}
            {!voices.length ? <p className="text-xs text-muted-foreground">Голоса пока не созданы.</p> : null}
          </div>
        </section>
      </CardContent>
    </Card>
  );
}

export { ServicesScreen, MusicSunoPanel };
