import { HappyWanCuratedTrend } from "@/features/happywan-curated-trend";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Film, ImageIcon, LoaderCircle, Repeat2, UploadCloud, X } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import { readStudioActor, readStudioBalance, subscribeStudioActor, subscribeStudioBalance } from "@/lib/studio-balance";
import { clearPendingTopup, readPendingTopup, savePendingTopup, sameTopupAttempt, revokePaymentAccess, subscribePaymentAccessRevoked } from "@/lib/topup-recovery";
import type { FeedItem, GenerationTask, ModelInfo } from "@/lib/types";
import { notifyHaptic, openExternalUrl } from "@/lib/telegram";
import { cn, firstMedia, safeExternalUrl } from "@/lib/utils";
import { feedUserReferenceCapacity } from "@/features/feed-repeat-references";
import {
  canReopenPayment, checkoutAmountLabel, checkoutOptions, checkoutProviderLabel, clearRepeatDraft,
  paymentFromResponse, paymentResolution, readRepeatDraft, saveRepeatDraft,
  type FeedCheckoutPlan, type PaymentProvider, type RepeatDraft, type RepeatPayment,
} from "@/features/feed-repeat-payment";

const FEED_REMIX_EVENT = "apix:open-feed-remix-runner";
const RUNNER_ROOT_ID = "apix-feed-remix-runner-root";
const API_BASE = "/api/v1";
const ACCEPTED_REFERENCE_IMAGES = "image/jpeg,image/png,image/webp,image/heic,image/heif,image/avif";
const ACCEPTED_REFERENCE_EXTENSIONS = ".jpg,.jpeg,.png,.webp,.heic,.heif,.avif";

type ModelBucket = "image" | "video";
type RunnerPhase = "idle" | "uploading" | "generating" | "error";
type FeedRemixEventDetail = { item: FeedItem; sourceMediaUrl?: string };
type PendingRemix = { resolve: (task: GenerationTask) => void; reject: (error: Error) => void };

type UploadResponse = { url?: string; content_type?: string; size?: number };
type FeedCheckoutQuote = {
  cost_credits: number;
  balance_credits: number;
  deficit_credits: number;
  can_run: boolean;
  recommended_plan?: FeedCheckoutPlan | null;
  source_video_edit?: boolean;
  effective_duration_seconds?: number;
  output_seconds?: number;
  reference_seconds?: number;
  billable_seconds?: number;
  duration_options?: number[];
  default_duration?: number;
  effective_duration?: number;
  duration_lock_reason?: string | null;
};

function draftStorage(): Storage | null {
  try { return window.sessionStorage; } catch { return null; }
}

type LaunchScope = { actorId: number; sourceId: number };
const launchMarkerKey = (scope: LaunchScope) => `apix:feed-launch:v1:${scope.actorId}:${scope.sourceId}:remix`;
function launchIsUncertain(scope: LaunchScope): boolean {
  try { const storage = draftStorage(); return !storage || storage.getItem(launchMarkerKey(scope)) !== null; }
  catch { return true; }
}
function newLaunchRequestKey(): string | null {
  // Fail closed when the WebView cannot provide unpredictable request identity.
  try {
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  } catch { return null; }
}
function readLaunchRequestKey(scope: LaunchScope | null): string | null {
  if (!scope) return null;
  try {
    const value = draftStorage()?.getItem(launchMarkerKey(scope));
    return value && /^[a-f0-9]{32}$/.test(value) ? value : null;
  } catch { return null; }
}
function writeLaunchMarker(scope: LaunchScope, pending: boolean, key?: string): boolean {
  try {
    const storage = draftStorage();
    if (!storage) return false;
    if (pending) storage.setItem(launchMarkerKey(scope), key || "pending");
    else storage.removeItem(launchMarkerKey(scope));
    return (storage.getItem(launchMarkerKey(scope)) !== null) === pending;
  } catch { return false; }
}

class FeedApiError extends Error {
  constructor(message: string, readonly status: number, readonly code = "") { super(message); }
}

let runnerRoot: Root | null = null;
let runnerMounted = false;
let pendingRemix: PendingRemix | null = null;

function ensureFeedRemixRunnerPortal(): void {
  if (typeof document === "undefined" || runnerMounted) return;
  let host = document.getElementById(RUNNER_ROOT_ID);
  if (!host) {
    host = document.createElement("div");
    host.id = RUNNER_ROOT_ID;
    document.body.appendChild(host);
  }
  runnerRoot = runnerRoot || createRoot(host);
  runnerRoot.render(<FeedRemixRunnerPortal />);
  runnerMounted = true;
}

function initDataHeader(): string {
  try {
    return window.Telegram?.WebApp?.initData || window.sessionStorage.getItem("apix:telegram-init-data:v2") || "";
  } catch {
    return window.Telegram?.WebApp?.initData || "";
  }
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const initData = initDataHeader();
  return { ...(initData ? { "X-Telegram-Init-Data": initData } : {}), ...extra };
}

async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const body = init.body;
  const isForm = body instanceof FormData;
  const response = await fetch(path.startsWith("/api/") ? path : `${API_BASE}${path}`, {
    ...init,
    headers: authHeaders({
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...((init.headers || {}) as Record<string, string>),
    }),
  });
  if (!response.ok) {
    let message = `Ошибка API ${response.status}`;
    let code = "";
    try {
      const payload = await response.json();
      code = String(payload?.detail?.code || payload?.error?.code || "");
      message = String(payload?.error?.message || (typeof payload?.detail === "string" ? payload.detail : payload?.detail?.message) || payload?.message || message);
    } catch {
      // Keep fallback message.
    }
    throw new FeedApiError(message, response.status, code);
  }
  if (response.status === 204) return undefined as T;
  const payload = await response.json();
  return (payload?.data || payload) as T;
}

async function uploadReferenceImage(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch("/api/web/upload-media", {
    method: "POST",
    body: form,
    headers: authHeaders(),
  });
  if (!response.ok) {
    let message = `Ошибка API ${response.status}`;
    try {
      const payload = await response.json();
      message = String(payload?.error?.message || payload?.detail || payload?.message || message);
    } catch {
      // Keep fallback message.
    }
    throw new Error(message);
  }
  const payload = await response.json();
  return (payload?.data || payload) as UploadResponse;
}

function openFeedRemixRunner(item: FeedItem, sourceMediaUrl?: string): Promise<GenerationTask> {
  ensureFeedRemixRunnerPortal();
  if (pendingRemix) pendingRemix.reject(new Error("Открыт новый повтор"));
  return new Promise<GenerationTask>((resolve, reject) => {
    pendingRemix = { resolve, reject };
    window.dispatchEvent(new CustomEvent<FeedRemixEventDetail>(FEED_REMIX_EVENT, { detail: { item, sourceMediaUrl } }));
  });
}

function modelDurations(model?: ModelInfo): number[] {
  if (model?.duration_options?.length) return model.duration_options;
  if (model?.durations?.length) return model.durations;
  return [];
}

function modelResolutions(model?: ModelInfo): string[] {
  if (model?.resolution_options?.length) return model.resolution_options;
  if (model?.resolutions?.length) return model.resolutions;
  return ["720p", "1080p"];
}

function modelAspectRatios(model?: ModelInfo): string[] {
  return model?.aspect_ratios?.length ? model.aspect_ratios : ["1:1", "4:5", "9:16", "16:9"];
}

function selectedModelBucket(modelKey: string, videoModels: ModelInfo[]): ModelBucket {
  return videoModels.some((model) => model.key === modelKey) ? "video" : "image";
}

function mediaLooksVideo(url: string | null | undefined): boolean {
  return /\.(mp4|webm|mov|m4v)(\?|$)/i.test(String(url || ""));
}

function itemLooksVideo(item: FeedItem): boolean {
  return item.gen_type === "video" || mediaLooksVideo(firstMedia(item));
}

function FeedRemixRunnerPortal() {
  const [happySource, setHappySource] = useState<number | null>(null);
  const balance = useSyncExternalStore(subscribeStudioBalance, readStudioBalance, () => null);
  const viewerId = useSyncExternalStore(subscribeStudioActor, readStudioActor, () => null);
  const previousBalance = useRef(balance);
  const [item, setItem] = useState<FeedItem | null>(null);
  const [sourceMediaUrl, setSourceMediaUrl] = useState("");
  const [sourceSelectionMissing, setSourceSelectionMissing] = useState(false);
  const [imageModels, setImageModels] = useState<ModelInfo[]>([]);
  const [videoModels, setVideoModels] = useState<ModelInfo[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [phase, setPhase] = useState<RunnerPhase>("idle");
  const [error, setError] = useState("");
  const [modelKey, setModelKey] = useState("");
  const [mode, setMode] = useState("image");
  const [aspectRatio, setAspectRatio] = useState("1:1");
  const [quality, setQuality] = useState("basic");
  const [count, setCount] = useState(1);
  const [duration, setDuration] = useState(5);
  const [durationOverride, setDurationOverride] = useState<number | undefined>();
  const [resolution, setResolution] = useState("720p");
  const [grokMode, setGrokMode] = useState("normal");
  const [references, setReferences] = useState<string[]>([]);
  const [changeRequest, setChangeRequest] = useState("");
  const [quote, setQuote] = useState<FeedCheckoutQuote | null>(null);
  // Capabilities survive a rejected price request so readers can correct it.
  // This is not a payable offer; launch still requires the exact current quote.
  const [durationOffer, setDurationOffer] = useState<{
    sourceId: number; model: string;
    options?: number[]; locked: boolean; reason?: string | null; effective?: number; defaultDuration?: number;
  } | null>(null);
  const [quotedBody, setQuotedBody] = useState("");
  const [quoteBusy, setQuoteBusy] = useState(false);
  const [payment, setPayment] = useState<RepeatPayment | null>(null);
  const paymentWaiting = Boolean(payment);
  const paymentRef = useRef<RepeatPayment | null>(null);
  const [opening, setOpening] = useState(false);
  const [paymentChecking, setPaymentChecking] = useState(false);
  const activeScope = useRef<{ actorId: number; sourceId: number } | null>(null);
  const openSequence = useRef(0);
  const paymentCheckInFlight = useRef(false);
  const [paymentBusy, setPaymentBusy] = useState(false);
  const [selectedPaymentProvider, setSelectedPaymentProvider] = useState<PaymentProvider | null>(null);
  const quoteRequestSequence = useRef(0);
  const launchInFlight = useRef(false);
  const [launchUncertain, setLaunchUncertain] = useState(false);
  const [historyChecked, setHistoryChecked] = useState(false);
  const [historySummary, setHistorySummary] = useState("");
  const paymentInFlight = useRef(false);
  const paymentAbort = useRef<AbortController | null>(null);
  const paymentCheckAbort = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const allModels = useMemo(() => [...imageModels, ...videoModels], [imageModels, videoModels]);
  const selectedModel = useMemo(() => allModels.find((model) => model.key === modelKey), [allModels, modelKey]);
  const bucket = selectedModelBucket(modelKey, videoModels);
  const busy = opening || phase === "uploading" || phase === "generating" || modelsLoading;
  const sourcePreview = sourceSelectionMissing ? "" : safeExternalUrl(sourceMediaUrl) || safeExternalUrl(firstMedia(item || {}));
  const sourceIsVideo = item ? itemLooksVideo(item) : false;
  const creatorRecipeReplay = sourceIsVideo && typeof item?.source_has_video_reference === "boolean";
  const imageRecipeForModel = (candidateKey: string) => Boolean(
    item?.source_image_recipe_available
    && (candidateKey === "midjourney-imagine"
      || allModels.find((model) => model.key === candidateKey)?.modes?.includes("image"))
  );
  const originalImageRecipe = Boolean(!sourceIsVideo && bucket === "image" && imageRecipeForModel(modelKey));
  const needsOriginalVideo = sourceIsVideo && item?.source_has_video_reference !== false;
  const creatorTextOnly = Boolean(
    creatorRecipeReplay && selectedModel && !needsOriginalVideo
    && !selectedModel.modes?.includes("image")
    && !selectedModel.modes?.includes("multimodal")
    && selectedModel.modes?.includes("text"),
  );
  const userReferenceLimit = feedUserReferenceCapacity(
    selectedModel, sourceIsVideo, needsOriginalVideo, originalImageRecipe,
  );
  const requiredPhotos = creatorRecipeReplay && !creatorTextOnly
    ? Math.max(1, item?.source_required_photo_count ?? 1) : 0;
  const referencesMissing = references.length < requiredPhotos;
  const referencesOverLimit = references.length > userReferenceLimit;
  const referenceLimitMessage = creatorTextOnly
    ? "Автор создал ролик без фото — эта модель принимает только текст. Повтор сохраняет исходный промпт."
    : creatorRecipeReplay
    ? `Для повтора нужно фото: ${requiredPhotos}. Загружено: ${references.length}. Можно добавить до ${userReferenceLimit}. ${needsOriginalVideo ? "Будет использован только исходный видео-референс автора." : "Готовое видео автора не будет отправлено модели."}`
    : sourceIsVideo
      ? `Для этой модели можно добавить своих фото: ${userReferenceLimit}. Нужна поддержка исходного видео.`
      : originalImageRecipe
        ? `Повтор по исходному рецепту автора: лицо возьмём с твоих фото (до ${userReferenceLimit}). Готовое изображение автора не отправляется модели.`
        : item?.is_mine
          ? `Исходная работа занимает один слот. Можно добавить своих фото: ${userReferenceLimit}.`
          : `Повтор по промпту автора и твоему фото недоступен для этой модели или публикации.`;
  const aspectRatios = modelAspectRatios(selectedModel);
  const currentDurationOffer = durationOffer?.sourceId === item?.id && durationOffer?.model === modelKey ? durationOffer : null;
  const durationLocked = Boolean(selectedModel?.duration_from_source || currentDurationOffer?.locked);
  const durations = currentDurationOffer?.options ?? modelDurations(selectedModel);
  const durationIndex = Math.max(0, durations.indexOf(duration));
  const selectedDuration = durationLocked ? currentDurationOffer?.effective ?? duration : duration;
  const resolutions = modelResolutions(selectedModel);
  const modeOptions = selectedModel?.modes?.length ? selectedModel.modes : [bucket === "video" ? "image" : "image"];
  const qualityOptions = selectedModel?.quality_options?.length ? selectedModel.quality_options : [{ value: "basic", label: "Базовое" }];
  const countOptions = selectedModel?.counts?.length ? selectedModel.counts : [1];
  const requestBody = useMemo(() => {
    if (!item || !selectedModel || referencesOverLimit || referencesMissing) return null;
    if (!sourceIsVideo && bucket === "image" && !item.is_mine
      && (!originalImageRecipe || references.length === 0)) return null;
    if (creatorRecipeReplay && (selectedModel.key !== item.model || (creatorTextOnly ? references.length > 0 : references.length === 0))) return null;
    const sourceMedia = sourcePreview || "";
    const primaryUserReference = references[0] || "";
    const chosenMode = creatorTextOnly ? "text" : bucket === "video" ? mode : "image";
    return {
      model: selectedModel.key,
      change_request: changeRequest.trim(),
      mode: chosenMode,
      duration: creatorRecipeReplay ? item.original_duration ?? duration : duration,
      ...(bucket !== "video" || durationOverride == null ? {} : { duration_override: durationOverride }),
      aspect_ratio: creatorRecipeReplay ? item.original_aspect_ratio ?? aspectRatio : aspectRatio,
      resolution: creatorRecipeReplay ? item.original_resolution ?? resolution : resolution,
      ...(creatorRecipeReplay && aspectRatio !== item.original_aspect_ratio
        ? { aspect_ratio_override: aspectRatio } : {}),
      ...(creatorRecipeReplay && resolution !== item.original_resolution
        ? { resolution_override: resolution } : {}),
      image_url: primaryUserReference || (!sourceIsVideo ? sourceMedia || null : null),
      source_image_url: !sourceIsVideo ? sourceMedia || null : null,
      reference_urls: references,
      // Server restores author-supplied video inputs from trusted provenance.
      // Never treat a rendered feed MP4 as an original reference video.
      video_url: creatorRecipeReplay ? null : sourceIsVideo && chosenMode === "video" ? sourceMedia || null : null,
      video_start: 0,
      video_end: null,
      audio_ids: [],
      character_ids: [],
      seed: null,
      grok_mode: creatorRecipeReplay ? item.original_grok_mode ?? grokMode : grokMode,
      quality,
      count,
    };
  }, [aspectRatio, bucket, changeRequest, count, creatorRecipeReplay, creatorTextOnly, duration, durationOverride, grokMode, item, mode, originalImageRecipe, quality, references, referencesMissing, referencesOverLimit, resolution, selectedModel, sourceIsVideo, sourcePreview]);
  const requestBodyKey = requestBody ? JSON.stringify(requestBody) : "";
  const liveQuoteRequest = useRef<{ id: number; body: Record<string, unknown>; key: string } | null>(null);
  liveQuoteRequest.current = item && requestBody && !sourceSelectionMissing ? { id: item.id, body: requestBody, key: requestBodyKey } : null;
  const quoteReady = Boolean(quote && quotedBody === requestBodyKey && !quoteBusy && !sourceSelectionMissing && !balance?.open);
  const canLaunch = quoteReady && quote?.can_run === true && !launchUncertain && Boolean(activeScope.current);
  const paymentOptions = checkoutOptions(quote?.recommended_plan);
  const paymentOption = paymentOptions.find((option) => option.provider === selectedPaymentProvider) || paymentOptions[0];

  const resetForm = useCallback((nextItem: FeedItem | null = null, draft: RepeatDraft | null = null, selectedSource?: string) => {
    quoteRequestSequence.current++;
    setDurationOffer(null);
    setLaunchUncertain(false);
    setHistoryChecked(false);
    setHistorySummary("");
    setItem(nextItem);
    // A fresh gallery click wins over an older saved result. A plain deep-link
    // reopen restores the selection made before an interrupted checkout.
    const freshSource = safeExternalUrl(selectedSource);
    const savedSource = safeExternalUrl(draft?.sourceMediaUrl);
    const imageSource = Boolean(nextItem && !itemLooksVideo(nextItem));
    setSourceSelectionMissing(Boolean(imageSource && draft && !freshSource && !savedSource));
    setSourceMediaUrl(freshSource || savedSource || (!draft && imageSource ? firstMedia(nextItem!) : ""));
    setPhase("idle");
    setError("");
    setSelectedPaymentProvider(null);
    setReferences(draft?.references || []);
    const sourceHasRecipe = nextItem && itemLooksVideo(nextItem) && typeof nextItem.source_has_video_reference === "boolean";
    setChangeRequest(draft?.changeRequest || "");
    setQuote(null);
    setQuotedBody("");
    setQuoteBusy(false);
    paymentRef.current = draft?.payment || null;
    setPayment(paymentRef.current);
    setPaymentChecking(false);
    setPaymentBusy(false);
    setModelKey(sourceHasRecipe ? nextItem.model : draft?.modelKey || nextItem?.model || "");
    setMode(sourceHasRecipe ? "image" : draft?.mode || (nextItem && itemLooksVideo(nextItem) ? "text" : "image"));
    setAspectRatio(draft?.aspectRatio || (sourceHasRecipe ? nextItem.original_aspect_ratio || "9:16" :
      (nextItem?.source_image_recipe_available ? nextItem.original_aspect_ratio : null))
      || nextItem?.aspect_ratio || "1:1");
    setQuality(draft?.quality || (nextItem?.source_image_recipe_available ? nextItem.original_image_quality : null) || "basic");
    setCount(draft?.count || 1);
    setDuration(draft?.durationOverride ?? (sourceHasRecipe ? nextItem.original_duration || 5 : draft?.duration || 5));
    setDurationOverride(draft?.durationOverride);
    setResolution(draft?.resolution || (sourceHasRecipe ? nextItem.original_resolution || "720p" : "720p"));
    setGrokMode(sourceHasRecipe ? nextItem.original_grok_mode || "normal" : draft?.grokMode || "normal");
    setGrokMode(draft?.grokMode || "normal");
  }, []);

  // Persist the same actor/source snapshot synchronously before each payment side effect.
  const draftSnapshot = useRef<RepeatDraft | null>(null);
  draftSnapshot.current = item ? {
    savedAt: Date.now(), sourceMediaUrl, references, changeRequest, modelKey, mode,
    aspectRatio, quality, count, duration, durationOverride, resolution, grokMode, payment: paymentRef.current,
  } : null;
  const persistDraft = useCallback((nextPayment = paymentRef.current) => {
    const scope = activeScope.current;
    if (!scope || !draftSnapshot.current || scope.sourceId !== item?.id) return false;
    return saveRepeatDraft(draftStorage(), scope.actorId, scope.sourceId, {
      ...draftSnapshot.current, savedAt: Date.now(), payment: nextPayment,
    });
  }, [item?.id]);
  useEffect(() => {
    if (!opening) persistDraft();
  }, [opening, persistDraft, sourceMediaUrl, references, changeRequest, modelKey, mode, aspectRatio, quality, count, duration, durationOverride, resolution, grokMode, payment]);

  const cancelPending = useCallback((message = "Повтор отменён") => {
    if (pendingRemix) pendingRemix.reject(new Error(message));
    pendingRemix = null;
  }, []);

  useLayoutEffect(() => {
    const unsubscribe = subscribePaymentAccessRevoked(actorId => {
      if (!happySource && activeScope.current?.actorId !== actorId) return;
      setHappySource(null);
      paymentAbort.current?.abort(); paymentCheckAbort.current?.abort();
      quoteRequestSequence.current++; openSequence.current++;
      activeScope.current = null;
      cancelPending("Сессия недоступна. Откройте повтор заново.");
      resetForm(null);
    });
    return () => { unsubscribe(); paymentAbort.current?.abort(); paymentCheckAbort.current?.abort(); };
  }, [cancelPending, resetForm, happySource]);

  const loadModels = useCallback(async () => {
    if (modelsLoading || (imageModels.length && videoModels.length)) return;
    setModelsLoading(true);
    try {
      const [images, videos] = await Promise.all([apiJson<ModelInfo[]>("/models/image"), apiJson<ModelInfo[]>("/models/video")]);
      setImageModels(Array.isArray(images) ? images : []);
      setVideoModels(Array.isArray(videos) ? videos : []);
    } catch (loadError) {
      toast.error(loadError instanceof Error ? loadError.message : "Не удалось загрузить модели");
    } finally {
      setModelsLoading(false);
    }
  }, [imageModels.length, modelsLoading, videoModels.length]);

  useEffect(() => {
    const onOpen = (event: Event) => {
      const detail = (event as CustomEvent<FeedRemixEventDetail>).detail;
      if (!detail?.item) return;
      const sequence = ++openSequence.current;
      activeScope.current = null;
      setHappySource(detail.item.model === "happywan" ? detail.item.id : null);
      if (detail.item.model === "happywan") {
        setOpening(false);
        setItem(null);
        return;
      }
      setOpening(true);
      resetForm(detail.item, null, detail.sourceMediaUrl);
      void loadModels();
      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 15_000);
      void apiJson<{ id: number; tg_id?: number }>("/me", { signal: controller.signal }).then((viewer) => {
        if (sequence !== openSequence.current) return;
        if (!Number.isSafeInteger(viewer.id) || viewer.id <= 0) throw new Error("Не удалось подтвердить аккаунт");
        activeScope.current = { actorId: viewer.id, sourceId: detail.item.id };
        const telegramId = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
        const legacyId = telegramId && viewer.tg_id === telegramId ? telegramId : undefined;
        const draft = readRepeatDraft(draftStorage(), viewer.id, detail.item.id, Date.now(), legacyId);
        const shared = readPendingTopup(draftStorage(), viewer.id);
        if (draft?.payment?.sharedGuard && !shared) {
          // The common payment cabinet reconciled or explicitly acknowledged this attempt.
          draft.payment = null;
          saveRepeatDraft(draftStorage(), viewer.id, detail.item.id, draft);
        } else if (draft?.payment && !shared) {
          // Preserve legacy pending attempts when they first enter the shared flow.
          if (!savePendingTopup(draftStorage(), viewer.id, draft.payment)) throw new Error("Не удалось сохранить проверку оплаты");
          draft.payment = { ...draft.payment, sharedGuard: true };
          saveRepeatDraft(draftStorage(), viewer.id, detail.item.id, draft);
        } else if (draft && shared && (!draft.payment || (draft.payment.sharedGuard && !sameTopupAttempt(draft.payment, shared)))) {
          draft.payment = { ...shared, sharedGuard: true };
        } else if (draft?.payment && shared && sameTopupAttempt(draft.payment, shared)) {
          draft.payment = { ...draft.payment, sharedGuard: true };
          saveRepeatDraft(draftStorage(), viewer.id, detail.item.id, draft);
        }
        resetForm(detail.item, draft, detail.sourceMediaUrl);
        if (!draft && shared) { paymentRef.current = { ...shared, sharedGuard: true }; setPayment(paymentRef.current); }
        setLaunchUncertain(launchIsUncertain(activeScope.current));
      }).catch(() => {
        if (sequence === openSequence.current) setError("Не удалось подтвердить аккаунт. Откройте повтор ещё раз перед оплатой.");
      }).finally(() => {
        window.clearTimeout(timeout);
        if (sequence === openSequence.current) setOpening(false);
      });
    };
    window.addEventListener(FEED_REMIX_EVENT, onOpen);
    return () => window.removeEventListener(FEED_REMIX_EVENT, onOpen);
  }, [loadModels, resetForm]);

  useEffect(() => {
    if (!item || !allModels.length) return;
    if (itemLooksVideo(item) && typeof item.source_has_video_reference === "boolean") {
      if (!allModels.some((model) => model.key === item.model)) {
        setError("Модель автора сейчас недоступна. Точный повтор выполнить нельзя.");
      }
      return;
    }
    if (modelKey && allModels.some((model) => model.key === modelKey)) return;
    const matchingKind = itemLooksVideo(item) ? videoModels : imageModels;
    const fallback = matchingKind.find((model) => model.key === item.model) || matchingKind[0];
    if (fallback) {
      setModelKey(fallback.key);
      if (fallback.key !== item.model) toast.info("Модель автора недоступна. Выбрана похожая модель — проверь настройки.");
    } else {
      setError("Нет доступной модели для повтора этой работы");
    }
  }, [allModels, imageModels, item, modelKey, videoModels]);

  useEffect(() => {
    if (!selectedModel) return;
    // Exact replay keeps the creator's settings; do not silently downgrade an
    // original 480p/10s request to the current UI's first available option.
    if (creatorRecipeReplay) return;
    const nextRatios = modelAspectRatios(selectedModel);
    if (!nextRatios.includes(aspectRatio)) setAspectRatio(nextRatios[0] || "1:1");
    const nextDurations = modelDurations(selectedModel);
    if (!nextDurations.includes(duration)) { setDuration(nextDurations[0] || 5); setDurationOverride(undefined); }
    const nextResolutions = modelResolutions(selectedModel);
    if (!nextResolutions.includes(resolution)) setResolution(nextResolutions[0] || "720p");
    const nextQuality = selectedModel.quality_options?.map((option) => option.value) || ["basic"];
    if (!nextQuality.includes(quality)) setQuality(nextQuality[0] || "basic");
    const nextCounts = selectedModel.counts || [1];
    if (!nextCounts.includes(count)) setCount(nextCounts[0] || 1);
    if (!modeOptions.includes(mode)) setMode(modeOptions[0] || "image");
  }, [aspectRatio, count, creatorRecipeReplay, duration, mode, modeOptions, quality, resolution, selectedModel]);

  // A quote is a read-only offer; it must match the exact payload ultimately
  // submitted. A changed duration/quality/photo invalidates the old price.
  const refreshQuote = useCallback(async (id: number, body: Record<string, unknown>, key: string, quiet = false) => {
    if (sourceSelectionMissing) return null;
    const requestSequence = ++quoteRequestSequence.current;
    if (!quiet) setQuoteBusy(true);
    try {
      const latest = await apiJson<FeedCheckoutQuote>(`/feed/${id}/remix/quote`, {
        method: "POST", body: JSON.stringify(body),
      });
      if (typeof latest.cost_credits !== "number" || !Number.isFinite(latest.cost_credits) || latest.cost_credits < 0
        || typeof latest.balance_credits !== "number" || !Number.isFinite(latest.balance_credits)
        || typeof latest.deficit_credits !== "number" || !Number.isFinite(latest.deficit_credits) || latest.deficit_credits < 0
        || typeof latest.can_run !== "boolean") {
        throw new Error("Стоимость повтора временно недоступна");
      }
      if (requestSequence === quoteRequestSequence.current) {
        setQuote(latest);
        setDurationOffer({ sourceId: id, model: String(body.model), options: latest.duration_options,
          locked: Boolean(latest.source_video_edit || latest.duration_lock_reason), reason: latest.duration_lock_reason,
          effective: latest.effective_duration_seconds ?? latest.effective_duration, defaultDuration: latest.default_duration });
        setQuotedBody(key);
      }
      return latest;
    } catch (quoteError) {
      if (requestSequence === quoteRequestSequence.current) {
        if (quoteError instanceof FeedApiError && [401, 403].includes(quoteError.status) && activeScope.current) {
          revokePaymentAccess(activeScope.current.actorId); return null;
        }
        setQuote(null);
        setQuotedBody("");
        if (!quiet) setError(quoteError instanceof Error ? quoteError.message : "Не удалось получить стоимость");
      }
      return null;
    } finally {
      if (requestSequence === quoteRequestSequence.current) setQuoteBusy(false);
    }
  }, [sourceSelectionMissing]);

  useLayoutEffect(() => {
    const previous = previousBalance.current;
    previousBalance.current = balance;
    if (happySource) {
      if (previous && previous.actorId !== readStudioActor()) {
        setHappySource(null);
        cancelPending("Аккаунт изменился. Откройте повтор заново.");
      }
      return;
    }
    if (!item) return;
    if (previous && (!balance || previous.actorId !== balance.actorId)) {
      paymentAbort.current?.abort(); paymentCheckAbort.current?.abort();
      quoteRequestSequence.current++;
      openSequence.current++;
      activeScope.current = null;
      cancelPending("Аккаунт изменился. Откройте повтор заново.");
      resetForm(null);
      return;
    }
    if (balance?.open) {
      quoteRequestSequence.current++;
      setQuote(null); setQuotedBody("");
    } else if (previous?.open && balance && activeScope.current?.actorId === balance.actorId) {
      const shared = readPendingTopup(draftStorage(), balance.actorId);
      if (paymentRef.current?.sharedGuard && !shared) {
        paymentRef.current = null; setPayment(null); persistDraft(null);
      } else if (shared && (!paymentRef.current || (paymentRef.current.sharedGuard && !sameTopupAttempt(paymentRef.current, shared)))) {
        paymentRef.current = { ...shared, sharedGuard: true }; setPayment(paymentRef.current);
      }
      const current = liveQuoteRequest.current;
      if (current) void refreshQuote(current.id, current.body, current.key);
    }
  }, [balance, happySource, item?.id, refreshQuote, cancelPending, resetForm, persistDraft]);

  useEffect(() => {
    quoteRequestSequence.current++;
    if (!item || !requestBody || !requestBodyKey || sourceSelectionMissing || opening) {
      setQuote(null);
      setQuotedBody("");
      return;
    }
    setQuote(null);
    setQuotedBody("");
    setError("");
    setQuoteBusy(true);
    const timer = window.setTimeout(() => {
      void refreshQuote(item.id, requestBody, requestBodyKey);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [item?.id, requestBodyKey, refreshQuote, sourceSelectionMissing, opening]);

  const checkPayment = useCallback(async (quiet = false) => {
    const current = paymentRef.current;
    const scope = activeScope.current;
    if (!current || !scope || !item || !requestBody || paymentCheckInFlight.current) return;
    paymentCheckInFlight.current = true;
    setPaymentChecking(true);
    const controller = new AbortController();
    paymentCheckAbort.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    void refreshQuote(item.id, requestBody, requestBodyKey, true);
    try {
      const transactions = current.transactionId
        ? await apiJson<{ transactions: unknown[] }>("/api/web/billing/transactions?limit=100", { signal: controller.signal })
        : { transactions: [] };
      if (activeScope.current !== scope || paymentRef.current !== current) return;
      const resolution = paymentResolution(current, transactions.transactions);
      if (resolution !== "pending") {
        if (!persistDraft(null)) throw new Error("Не удалось сохранить результат проверки. Повторите проверку оплаты.");
        if (current.sharedGuard && !clearPendingTopup(draftStorage(), scope.actorId, current)) throw new Error("Текущая оплата изменилась. Откройте повтор ещё раз для новой проверки.");
        // A receipt can beat its balance refresh. Never expose actions using the pre-settlement quote.
        setQuote(null);
        setQuotedBody("");
        const latestRequest = liveQuoteRequest.current;
        if (latestRequest) void refreshQuote(latestRequest.id, latestRequest.body, latestRequest.key);
        paymentRef.current = null;
        setPayment(null);
        if (resolution === "paid") {
          setError("");
          notifyHaptic("success");
          toast.success("Оплата подтверждена");
        } else {
          setError(resolution === "failed"
            ? "Платёж завершился ошибкой. При необходимости можно создать новую оплату."
            : "Платёж возвращён. При необходимости можно создать новую оплату.");
        }
      } else if (!quiet) {
        setError(current.transactionId
          ? "Платёж пока не подтверждён. Проверьте его позже или откройте ту же оплату."
          : "Статус этой оплаты пока нельзя подтвердить. Проверьте операцию у платёжного сервиса или обратитесь в поддержку. Новая оплата не создаётся.");
      }
    } catch (checkError) {
      if (activeScope.current === scope && checkError instanceof FeedApiError && [401, 403].includes(checkError.status)) {
        revokePaymentAccess(scope.actorId); return;
      }
      if (!quiet && activeScope.current === scope) setError(checkError instanceof Error ? checkError.message : "Не удалось проверить оплату. Попробуйте позже.");
    } finally {
      window.clearTimeout(timeout);
      if (paymentCheckAbort.current === controller) paymentCheckAbort.current = null;
      paymentCheckInFlight.current = false;
      if (activeScope.current === scope) setPaymentChecking(false);
    }
  }, [item, persistDraft, refreshQuote, requestBodyKey]);

  useEffect(() => {
    if (!paymentWaiting || !item || !requestBody || !requestBodyKey || opening || paymentBusy) return;
    let attempts = 0;
    const timer = window.setInterval(() => {
      if (++attempts > 48) {
        window.clearInterval(timer);
        setError("Платёж пока не подтверждён. Нажмите «Проверить оплату»; если статус не обновляется, обратитесь в поддержку. Новая оплата не создаётся.");
        return;
      }
      void checkPayment(true);
    }, 2500);
    const onReturn = () => {
      if (document.visibilityState === "visible") void checkPayment(true);
    };
    window.addEventListener("focus", onReturn);
    document.addEventListener("visibilitychange", onReturn);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onReturn);
      document.removeEventListener("visibilitychange", onReturn);
    };
  }, [item?.id, paymentWaiting, checkPayment, requestBodyKey, opening, paymentBusy]);

  const payInline = useCallback(async () => {
    const plan = quote?.recommended_plan;
    const provider = paymentOption?.provider;
    const scope = activeScope.current;
    if (!quoteReady || quote?.can_run || !plan || !provider || !scope || !draftSnapshot.current || busy || paymentBusy || paymentInFlight.current || paymentRef.current) return;
    const existing = readPendingTopup(draftStorage(), scope.actorId);
    if (existing) {
      paymentRef.current = { ...existing, sharedGuard: true }; setPayment(paymentRef.current);
      setError("Предыдущая оплата ещё не подтверждена. Проверь её в кабинете оплаты.");
      return;
    }
    const pending: RepeatPayment = {
      sharedGuard: true, startedAt: Date.now(), provider, planKey: plan.key, transactionId: null, checkoutUrl: null,
    };
    const snapshot = { ...draftSnapshot.current, savedAt: Date.now(), payment: pending };
    // A lost POST response may still have created an invoice. Save its guard before the first await.
    if (!savePendingTopup(draftStorage(), scope.actorId, pending) || !saveRepeatDraft(draftStorage(), scope.actorId, scope.sourceId, snapshot)) {
      setError("Не удалось сохранить оплату в этом браузере. Разрешите хранилище и откройте повтор ещё раз; счёт не создан.");
      return;
    }
    paymentRef.current = pending;
    setPayment(pending);
    paymentInFlight.current = true;
    setPaymentBusy(true);
    setError("");
    const controller = new AbortController();
    paymentAbort.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 45_000);
    try {
      const response = await apiJson<Record<string, unknown>>(`/topup/${provider}`, {
        method: "POST", body: JSON.stringify({ plan_key: plan.key }), signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const nextPayment = paymentFromResponse(pending, response);
      // Preserve the returned same-checkout URL before Telegram or the browser can leave this page.
      const liveScope = activeScope.current;
      const sameAttempt = liveScope?.actorId === scope.actorId && liveScope.sourceId === scope.sourceId
        && paymentRef.current?.startedAt === pending.startedAt
        && paymentRef.current.provider === pending.provider && paymentRef.current.planKey === pending.planKey;
      const latestDraft = sameAttempt && draftSnapshot.current ? draftSnapshot.current
        : readRepeatDraft(draftStorage(), scope.actorId, scope.sourceId) || snapshot;
      const stored = saveRepeatDraft(draftStorage(), scope.actorId, scope.sourceId, { ...latestDraft, payment: nextPayment });
      const sharedStored = savePendingTopup(draftStorage(), scope.actorId, nextPayment);
      // A reopened view of this attempt must not later autosave its pre-response marker over the invoice.
      if (sameAttempt) {
        paymentRef.current = nextPayment;
        setPayment(nextPayment);
      }
      if (liveScope !== scope) return; // Never navigate a newer view after a late response.
      if (!stored || !sharedStored) throw new Error("Ссылка оплаты получена, но не сохранена. Не создавайте новый платёж; проверьте текущую оплату.");
      if (!nextPayment.checkoutUrl) throw new Error("Безопасная платёжная ссылка не получена. Проверьте текущую оплату перед повтором.");
      openExternalUrl(nextPayment.checkoutUrl);
      toast.success("Оплата открыта — вернись сюда после зачисления");
    } catch (payError) {
      if (activeScope.current === scope) {
        if (payError instanceof FeedApiError && [401, 403].includes(payError.status)) {
          revokePaymentAccess(scope.actorId); return;
        }
        const message = payError instanceof Error ? payError.message : "Не удалось открыть оплату";
        setError(`${message} Проверьте текущую оплату: новый счёт не создаётся.`);
        toast.error(message);
      }
    } finally {
      window.clearTimeout(timeout);
      if (paymentAbort.current === controller) paymentAbort.current = null;
      paymentInFlight.current = false;
      if (activeScope.current === scope) setPaymentBusy(false);
    }
  }, [busy, paymentBusy, paymentOption?.provider, quote?.can_run, quote?.recommended_plan, quoteReady]);

  const reopenPayment = useCallback(() => {
    const current = paymentRef.current;
    if (!current?.checkoutUrl || !canReopenPayment(current) || paymentBusy) return;
    if (!persistDraft(current)) {
      setError("Не удалось сохранить оплату в этом браузере. Проверьте текущую операцию у платёжного сервиса.");
      return;
    }
    openExternalUrl(current.checkoutUrl);
  }, [paymentBusy, persistDraft]);

  const close = useCallback(() => {
    if (busy || paymentBusy) return;
    cancelPending();
    persistDraft();
    const scope = activeScope.current;
    if (scope) clearRepeatDraft(draftStorage(), scope.actorId, scope.sourceId);
    activeScope.current = null;
    openSequence.current++;
    resetForm(null);
  }, [busy, paymentBusy, cancelPending, persistDraft, resetForm]);

  const addReferenceFiles = useCallback(async (files: File[]) => {
    if (!files.length || busy || opening || !activeScope.current) return;
    const sequence = openSequence.current;
    const maximum = userReferenceLimit;
    if (references.length + files.length > maximum) {
      setError(referenceLimitMessage);
      return;
    }
    setPhase("uploading");
    setError("");
    try {
      const uploaded: string[] = [];
      for (const file of files) {
        const result = await uploadReferenceImage(file);
        if (sequence !== openSequence.current) return;
        if (result.url) uploaded.push(result.url);
      }
      if (!uploaded.length) throw new Error("Не удалось получить загруженное фото. Попробуй ещё раз.");
      setReferences((current) => Array.from(new Set([...current, ...uploaded])));
      if (bucket === "video" && modeOptions.includes("image")) setMode("image");
      notifyHaptic("success");
      toast.success(uploaded.length === 1 ? "Референс добавлен" : `Добавлено референсов: ${uploaded.length}`);
      setPhase("idle");
    } catch (uploadError) {
      if (sequence !== openSequence.current) return;
      notifyHaptic("error");
      const message = uploadError instanceof Error ? uploadError.message : "Не удалось загрузить референс";
      setError(message);
      setPhase("error");
      toast.error(message);
    } finally {
      if (sequence === openSequence.current && fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [bucket, busy, opening, modeOptions, referenceLimitMessage, references.length, userReferenceLimit]);

  const submit = useCallback(async () => {
    if (!item || !selectedModel || !requestBody || !canLaunch || busy || launchInFlight.current) return;
    const scope = activeScope.current;
    if (!scope || launchIsUncertain(scope)) { setLaunchUncertain(true); return; }
    const requestKey = newLaunchRequestKey();
    if (!requestKey || !writeLaunchMarker(scope, true, requestKey)) {
      setError("Для безопасного запуска требуется защищённое хранилище и генератор случайных ключей WebView.");
      setLaunchUncertain(true);
      return;
    }
    const sequence = openSequence.current;
    launchInFlight.current = true;
    const controller = new AbortController();
    // Provider admission can take longer than a short UI request budget. If this
    // still expires, keep the exact idempotency key and require claim recovery;
    // never turn an AbortError into permission for a second paid submission.
    const timeout = window.setTimeout(() => controller.abort(), 120_000);
    setPhase("generating");
    setError("");
    try {
      const task = await apiJson<GenerationTask>(`/feed/${item.id}/remix`, {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({
          ...requestBody,
          idempotency_key: requestKey,
          ...(item && itemLooksVideo(item) ? { quoted_credits: quote?.cost_credits } : {}),
        }),
      });
      if (!Number.isSafeInteger(task?.id) || task.id <= 0) throw new Error("Ответ запуска не подтверждён");
      writeLaunchMarker(scope, false);
      if (activeScope.current !== scope || sequence !== openSequence.current) return;
      pendingRemix?.resolve(task);
      pendingRemix = null;
      notifyHaptic("success");
      toast.success("Повтор запущен");
      persistDraft();
      if (scope) clearRepeatDraft(draftStorage(), scope.actorId, scope.sourceId);
      activeScope.current = null;
      openSequence.current++;
      resetForm(null);
    } catch (runError) {
      const rejected = runError instanceof FeedApiError && (
        ["feed_remix_precharge_denied", "feed_remix_preadmission_price_changed"].includes(runError.code || "") || [401, 403].includes(runError.status)
      );
      if (rejected) writeLaunchMarker(scope, false);
      if (activeScope.current !== scope || sequence !== openSequence.current) return;
      setLaunchUncertain(!rejected);
      if (rejected) { setQuote(null); setQuotedBody(""); }
      if (runError instanceof FeedApiError && [401, 403].includes(runError.status)) activeScope.current = null;
      notifyHaptic("error");
      const message = runError instanceof Error ? runError.message : "Не удалось запустить повтор";
      setError(message);
      setPhase("error");
      toast.error(message);
      if (rejected && activeScope.current) void refreshQuote(item.id, requestBody, requestBodyKey, true);
    } finally {
      window.clearTimeout(timeout);
      launchInFlight.current = false;
    }
  }, [busy, canLaunch, item, persistDraft, quote, refreshQuote, requestBody, requestBodyKey, resetForm, selectedModel]);

  const checkLaunchHistory = async () => {
    const scope = activeScope.current;
    if (!scope) return;
    setHistoryChecked(false);
    const requestKey = readLaunchRequestKey(scope);
    try {
      if (requestKey) {
        // Keyed recovery is tied to the exact original paid submission. No
        // blind last-20 history heuristic or manual restart of ambiguous jobs.
        const result = await apiJson<{
          state: "complete" | "processing" | "unavailable"; task: GenerationTask | null;
        }>(`/feed/remix-claim/${encodeURIComponent(requestKey)}`);
        if (scope !== activeScope.current) return;
        if (result.state === "complete" && result.task && Number.isSafeInteger(result.task.id)) {
          writeLaunchMarker(scope, false);
          pendingRemix?.resolve(result.task);
          pendingRemix = null;
          toast.success("Исходный запуск найден");
          activeScope.current = null;
          openSequence.current++;
          resetForm(null);
          return;
        }
        setHistorySummary(result.state === "processing"
          ? "Исходный запрос ещё обрабатывается или требует проверки; новый платный запуск заблокирован."
          : "Точного результата пока нет. Сохраняем ключ запуска: не создавай новую платную задачу.");
        return;
      }
      // Legacy sessionStorage markers lack a server key; retain the old
      // history view without incorrectly pretending the task is proven.
      const history = await apiJson<GenerationTask[]>("/history?limit=20");
      if (scope !== activeScope.current) return;
      if (!Array.isArray(history)) throw new Error("История недоступна");
      setHistorySummary(history.length ? history.slice(0, 5).map(task => `#${task.id}: ${task.status}`).join(" · ") : "В последних задачах пока нет записей. Задача может появиться позднее.");
      setHistoryChecked(true);
    } catch { if (scope === activeScope.current) setError("Не удалось проверить запуск. Попробуй позже."); }
  };

  const phaseLabel = useMemo(() => {
    if (phase === "uploading") return "Загружаем референсы…";
    if (phase === "generating") return "Запускаем повтор…";
    if (phase === "error") return "Проверь настройки и попробуй ещё раз";
    return "Добавь свои материалы, проверь стоимость и нажми «Запустить повтор».";
  }, [phase]);

  if (happySource) return viewerId ? <HappyWanCuratedTrend key={`${viewerId}:${happySource}`}
    viewerId={viewerId} id={-happySource} request={apiJson} miniApp
    onClose={() => { setHappySource(null); cancelPending(); }}
    onTask={task => { setHappySource(null); pendingRemix?.resolve(task); pendingRemix = null; }} /> : null;

  return (
    <Sheet
      balanceUnavailableReason={paymentWaiting || paymentBusy || busy || launchUncertain ? "Завершите текущую операцию или проверьте уже открытую оплату ниже." : undefined}
      open={Boolean(item)}
      title="Повторить работу"
      description="Сценарий автора уже выбран. Добавь свои материалы и подтверди стоимость."
      onOpenChange={(open) => {
        if (!open) close();
      }}
      footer={
        <div className="grid gap-2">
          {sourceSelectionMissing || error ? <p className="rounded-xl border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">{
            sourceSelectionMissing ? "Сохранённый выбор фото устарел. Выберите фото заново в ленте; поцелуи не списаны." : error
          }</p> : null}
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="font-semibold">Стоимость: {quoteReady ? `${quote?.cost_credits} 💋` : "считаем…"}</span>
            <span className="text-muted-foreground">Баланс: {quoteReady ? `${quote?.balance_credits} 💋` : "—"}</span>
          </div>
          {paymentWaiting ? (
            <div className="grid gap-2">
              {payment?.provider === "tribute" && !payment.transactionId && quoteReady && quote?.can_run ? (
                <div className="grid gap-1 rounded-xl border border-border px-3 py-2 text-xs" role="status">
                  <p className="font-semibold">Баланс достаточен для повтора</p>
                  <p className="text-muted-foreground">Статус этой оплаты не подтверждён. Новое пополнение заблокировано, чтобы избежать повторной оплаты.</p>
                </div>
              ) : <Button className="min-h-11 w-full rounded-xl" disabled>Ждём подтверждение оплаты…</Button>}
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" disabled={busy || paymentBusy || paymentChecking} onClick={() => void checkPayment()}>
                  {paymentChecking ? <LoaderCircle className="size-4 animate-spin" /> : null}
                  Проверить оплату
                </Button>
                {payment && canReopenPayment(payment) ? <Button variant="outline" disabled={busy || paymentBusy} onClick={reopenPayment}>Открыть эту оплату</Button> : null}
              </div>
            </div>
          ) : quoteReady && !quote?.can_run && quote?.recommended_plan ? (
            paymentOption ? <div className="grid gap-2">
              <p className="text-xs text-muted-foreground">{quote.recommended_plan.label} · {quote.recommended_plan.credits} 💋</p>
              {paymentOptions.length > 1 ? <label className="grid gap-1 text-xs font-semibold">
                Способ оплаты
                <select
                  className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm"
                  value={paymentOption.provider}
                  disabled={busy || paymentBusy}
                  onChange={(event) => setSelectedPaymentProvider(event.target.value as PaymentProvider)}
                >
                  {paymentOptions.map((option) => <option key={option.provider} value={option.provider}>
                    {checkoutProviderLabel(option.provider)} · {checkoutAmountLabel(option)}
                  </option>)}
                </select>
              </label> : <p className="text-xs text-muted-foreground">{checkoutProviderLabel(paymentOption.provider)}</p>}
              <Button className="min-h-11 w-full rounded-xl" disabled={busy || paymentBusy || !activeScope.current} onClick={() => void payInline()}>
                {paymentBusy ? <LoaderCircle className="size-4 animate-spin" /> : null}
                {`Пополнить здесь · ${checkoutAmountLabel(paymentOption)}`}
              </Button>
            </div> : <p className="text-xs text-destructive">Для этого пакета пока нет доступного способа оплаты.</p>
          ) : null}
          {!paymentWaiting && quoteReady && !quote?.can_run && !quote?.recommended_plan ? (
            <p className="text-xs text-destructive">Недостаточно 💋, активных пакетов пополнения пока нет.</p>
          ) : null}
          <Button className="min-h-11 rounded-xl" disabled={busy || paymentBusy || !canLaunch} onClick={() => void submit()}>
            {phase === "generating" ? <LoaderCircle className="size-4 animate-spin" /> : <Repeat2 className="size-4" />}
            {phase === "generating" ? "Запуск…" : `Запустить повтор · ${quoteReady ? quote?.cost_credits : "—"} 💋`}
          </Button>
        </div>
      }
    >
      {item ? (
        <div className="grid gap-3 text-sm">
          {launchUncertain ? <div className="grid gap-2 rounded-xl border border-amber-500/40 p-3" role="status">
            <p>Результат запуска неизвестен. Проверь историю задач перед новым запуском, чтобы избежать повторного списания.</p>
            <p className="text-xs text-muted-foreground">Проверка действует в этой вкладке. Повтор с другого устройства может создать отдельную платную задачу.</p>
            <Button variant="outline" onClick={() => void checkLaunchHistory()}>Проверить историю</Button>
            {historySummary ? <p className="text-xs">{historySummary}</p> : null}
            {!readLaunchRequestKey(activeScope.current) ? <Button variant="outline" disabled={!historyChecked} onClick={() => {
              const scope = activeScope.current;
              if (scope && writeLaunchMarker(scope, false)) {
                setLaunchUncertain(false); setHistoryChecked(false); setHistorySummary(""); setError("");
              }
            }}>Я проверил историю — разрешить новый запуск</Button> : null}
          </div> : null}
          <div className="grid grid-cols-[88px_1fr] gap-3 rounded-xl border border-border bg-card/65 p-2">
            <div className="overflow-hidden rounded-lg bg-muted">
              {sourcePreview ? (
                sourceIsVideo ? (
                  <video src={sourcePreview} muted playsInline preload="metadata" className="aspect-square size-full object-cover" />
                ) : (
                  <img src={sourcePreview} alt="" className="aspect-square size-full object-cover" />
                )
              ) : (
                <div className="grid aspect-square place-items-center text-muted-foreground">{sourceIsVideo ? <Film /> : <ImageIcon />}</div>
              )}
            </div>
            <div className="min-w-0 self-center">
              <p className="truncate font-semibold">{item.author || "Автор"}</p>
              <p className="truncate text-xs text-muted-foreground">{item.model}</p>
              <p className="mt-1 text-xs text-muted-foreground">
                {creatorRecipeReplay
                  ? creatorTextOnly
                    ? "Повторим исходный текстовый запрос автора. Эта модель не поддерживает фото-референсы."
                    : needsOriginalVideo
                      ? "Применим исходный промпт автора и его входной видео-референс, если он был."
                      : "Применим исходный промпт автора к твоему фото. Готовое видео автора не передаётся."
                  : !sourceIsVideo && item.source_image_recipe_available
                    ? "Применим промпт автора к твоим фото. Готовую работу автора модели не отправляем."
                    : !sourceIsVideo && !item.is_mine
                      ? "Для этой публикации повтор по промпту автора недоступен."
                    : "Исходная работа будет использована как основной референс."}
              </p>
            </div>
          </div>

          <section className="rounded-xl border border-border p-3" aria-label="Персонализация повтора">
            <h3 className="font-semibold">Одежда, причёска и цифры</h3>
            <p className="mt-1 text-xs text-muted-foreground">Укажи, что хочешь изменить, или оставь поле пустым.</p>
            <label className="mt-2 grid gap-1 text-sm">
            <span className="font-semibold">Что изменить в образе</span>
            <textarea
              rows={2}
              maxLength={800}
              className="min-h-16 resize-y rounded-xl border border-input bg-background px-3 py-2 text-sm"
              placeholder="Например: белый костюм, причёска каре, число 35. Остальное сохрани."
              value={changeRequest}
              disabled={busy}
              onChange={(event) => setChangeRequest(event.target.value)}
            />
            <span className="text-[11px] text-muted-foreground">Изменим только указанные детали. Промпт автора остаётся скрыт.</span>
          </label>
          </section>

          {!creatorTextOnly && <div className="grid gap-2 rounded-xl border border-border bg-card/60 p-3">
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="font-semibold">Твоё фото / референсы</p>
                <p className="text-xs text-muted-foreground">{referenceLimitMessage}</p>
              </div>
              <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept={`${ACCEPTED_REFERENCE_IMAGES},${ACCEPTED_REFERENCE_EXTENSIONS}`}
                multiple
                disabled={busy || opening || !activeScope.current || references.length >= userReferenceLimit}
                onChange={(event) => void addReferenceFiles(Array.from(event.target.files || []))}
              />
              <Button type="button" variant="outline" size="sm" disabled={busy || opening || !activeScope.current || references.length >= userReferenceLimit} onClick={() => fileInputRef.current?.click()}>
                {phase === "uploading" ? <LoaderCircle className="size-4 animate-spin" /> : <UploadCloud className="size-4" />}
                Добавить
              </Button>
            </div>
            {creatorRecipeReplay && !creatorTextOnly && referencesMissing && !referencesOverLimit ? (
              <p role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs">
                Не хватает фото: {requiredPhotos - references.length}. Добавь {requiredPhotos - references.length === 1 ? "ещё одно" : "недостающие"} фото
                {" "}({"@Image" + (references.length + 1)}{requiredPhotos - references.length > 1 ? "–@Image" + requiredPhotos : ""}).
                Запуск и списание пока недоступны.
              </p>
            ) : null}
            {referencesOverLimit ? <p role="alert" className="text-xs text-destructive">Сохранённые фото не удалены. {referenceLimitMessage} Удали лишние фото или выбери другую модель.</p> : null}
            {references.length ? (
              <div className="flex flex-wrap gap-1.5">
                {references.map((url, index) => (
                  <span key={url} className="inline-flex max-w-full items-center gap-1 rounded-full bg-muted px-2 py-1 text-xs">
                    <span className="truncate">Реф #{index + 1}</span>
                    <button type="button" className="text-muted-foreground" onClick={() => setReferences((current) => current.filter((itemUrl) => itemUrl !== url))} aria-label="Удалить референс">
                      <X className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            ) : null}
          </div>}

          <details className="rounded-xl border border-border p-3"><summary className="apix-focus-ring cursor-pointer">Настройки повтора</summary><div className="mt-3 grid gap-3">
          <label className="grid gap-1 text-xs font-semibold">
            Модель
            <select className="min-h-11 rounded-xl border border-input bg-background px-3 text-sm" value={modelKey} onChange={(event) => setModelKey(event.target.value)} disabled={busy || modelsLoading || creatorRecipeReplay}>
              {modelsLoading ? <option>Загружаем модели…</option> : null}
              {imageModels.length && !creatorRecipeReplay ? <optgroup label="Фото">{imageModels.map((model) => <option key={model.key} value={model.key} disabled={(!sourceIsVideo && !item?.is_mine && !imageRecipeForModel(model.key)) || references.length > feedUserReferenceCapacity(model, sourceIsVideo, needsOriginalVideo, Boolean(!sourceIsVideo && imageRecipeForModel(model.key)))}>{model.display_name}</option>)}</optgroup> : null}
              {videoModels.length ? <optgroup label="Видео">{videoModels.map((model) => <option key={model.key} value={model.key} disabled={(creatorRecipeReplay && model.key !== item.model) || references.length > feedUserReferenceCapacity(model, sourceIsVideo, needsOriginalVideo)}>{model.display_name}</option>)}</optgroup> : null}
            </select>
          </label>

          <div className="grid grid-cols-2 gap-2">
            <label className="grid gap-1 text-xs font-semibold">
              Формат
              <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={aspectRatio} onChange={(event) => setAspectRatio(event.target.value)} disabled={busy}>
                {aspectRatios.map((ratio) => <option key={ratio} value={ratio}>{ratio}</option>)}
              </select>
            </label>

            {bucket === "image" ? (
              <label className="grid gap-1 text-xs font-semibold">
                Качество
                <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={quality} onChange={(event) => setQuality(event.target.value)} disabled={busy}>
                  {qualityOptions.map((option) => <option key={option.value} value={option.value}>{option.label || option.value}</option>)}
                </select>
              </label>
            ) : (
              <label className="grid gap-1 text-xs font-semibold">
                Режим
                <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={mode} onChange={(event) => setMode(event.target.value)} disabled={busy || creatorRecipeReplay}>
                  {modeOptions.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
            )}
          </div>

          {bucket === "image" ? (
            <label className="grid gap-1 text-xs font-semibold">
              Количество вариантов
              <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={count} onChange={(event) => setCount(Number(event.target.value) || 1)} disabled={busy}>
                {countOptions.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
            </label>
          ) : (
            <div className="grid gap-3">
              <div className="grid gap-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold">Длительность</span>
                  <span className="rounded-lg border border-border bg-muted/45 px-2 py-1 text-xs font-semibold">{selectedDuration} сек</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={Math.max(0, durations.length - 1)}
                  step={1}
                  value={durationIndex}
                  disabled={busy || durationLocked || durations.length <= 1}
                  aria-label="Длительность видео в повторе"
                  aria-valuetext={`${selectedDuration} секунд`}
                  className="apix-focus-ring h-8 w-full cursor-pointer accent-primary disabled:cursor-default disabled:opacity-60"
                  onChange={(event) => {
                    const nextDuration = durations[Number(event.target.value)];
                    if (nextDuration != null) { setDuration(nextDuration); setDurationOverride(nextDuration); }
                  }}
                />
                {durationLocked ? <p className="text-xs text-muted-foreground">{currentDurationOffer?.reason || "Длительность определяется исходным видео."}</p> : null}
                <div className="flex flex-wrap items-center gap-1 text-[10px] text-muted-foreground">
                  {creatorRecipeReplay && durationOverride != null ? (
                    <button
                      type="button"
                      className="apix-focus-ring min-h-11 rounded px-2 py-1 text-primary"
                      disabled={busy}
                      onClick={() => {
                        setDuration(currentDurationOffer?.defaultDuration ?? item?.original_duration ?? modelDurations(selectedModel)[0] ?? duration);
                        setDurationOverride(undefined);
                      }}
                    >
                      Длительность автора
                    </button>
                  ) : null}
                  {durations.map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={cn(
                        "apix-focus-ring min-h-11 min-w-11 rounded px-2 py-1 transition",
                        value === selectedDuration ? "font-semibold text-primary" : "hover:text-foreground",
                      )}
                      disabled={busy || durationLocked}
                      onClick={() => { setDuration(value); setDurationOverride(value); }}
                    >
                      {value} сек
                    </button>
                  ))}
                </div>
              </div>
              <label className="grid gap-1 text-xs font-semibold">
                Разрешение
                <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={resolution} onChange={(event) => setResolution(event.target.value)} disabled={busy}>
                  {resolutions.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
            </div>
          )}

          {selectedModel?.mode_options?.length ? (
            <label className="grid gap-1 text-xs font-semibold">
              Motion / вариант
              <select className="min-h-10 rounded-xl border border-input bg-background px-3 text-sm" value={grokMode} onChange={(event) => setGrokMode(event.target.value)} disabled={busy}>
                {selectedModel.mode_options.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
            </label>
          ) : null}

          </div></details>
          <div className="rounded-xl border border-primary/25 bg-primary/5 px-3 py-2 text-xs">
            {quoteReady ? (
              <div className="flex items-center justify-between gap-3">
                <span>Стоимость: <strong>{quote?.cost_credits} 💋</strong></span>
                <span className={quote?.can_run ? "text-emerald-500" : "text-destructive"}>
                  {quote?.can_run ? "Можно запускать" : `Не хватает ${quote?.deficit_credits} 💋`}
                </span>
              </div>
            ) : <span>{referencesMissing ? `Для расчёта стоимости добавь фото: ${references.length}/${requiredPhotos}.` : quoteBusy ? "Рассчитываем стоимость по тарифу…" : "Стоимость пока недоступна"}</span>}
            {quoteReady && quote?.source_video_edit ? <p className="mt-2 text-muted-foreground">Редактирование исходного ролика: длительность и кадр берутся из источника. Для оплаты: {quote.effective_duration_seconds} сек.</p> : null}
            {paymentWaiting ? <p className="mt-2 text-muted-foreground">После оплаты баланс обновится здесь автоматически. Фото и настройки останутся на месте.</p> : null}
          </div>
          <p className={cn("rounded-xl border border-border bg-muted/45 px-3 py-2 text-xs text-muted-foreground", phase !== "idle" && "text-foreground")}>{phaseLabel}</p>
        </div>
      ) : null}
    </Sheet>
  );
}

ensureFeedRemixRunnerPortal();

export { openFeedRemixRunner };
