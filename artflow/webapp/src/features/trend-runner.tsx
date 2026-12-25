import { OPEN_CURATED_HAPPYWAN } from "@/lib/happywan-trend-nav";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Film, ImageIcon, ImagePlus, LoaderCircle, X } from "lucide-react";
import { toast } from "sonner";

import { TaskDetailSheet } from "@/components/task-detail-sheet";
import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import { readStudioActor, readStudioBalance, subscribeStudioActor, subscribeStudioBalance } from "@/lib/studio-balance";
import { clearPendingTopup, readPendingTopup, savePendingTopup, sameTopupAttempt, revokePaymentAccess, subscribePaymentAccessRevoked } from "@/lib/topup-recovery";
import { canReopenPayment, paymentFromResponse, paymentResolution, type RepeatPayment, type PaymentProvider } from "@/features/feed-repeat-payment";
import { isPinterestServiceTrend } from "@/features/pinterest-service";
import { openPinterestService } from "@/features/pinterest-service-runner";
import { HappyWanCuratedTrend } from "@/features/happywan-curated-trend";
import type { GenerationTask, TrendItem, TrendUserField } from "@/lib/types";
import { notifyHaptic, openExternalUrl, readStartParam, readTelegramInitData } from "@/lib/telegram";
import { clearPendingTrendRun, parseRecoverableTrendRuns, readPendingTrendRun, savePendingTrendRun, trendRunNeedsReadOnlyRecovery, TREND_RUN_UNCERTAIN_MESSAGE, type PendingTrendRun, type RecoverableTrendRun } from "@/lib/trend-run-recovery";
import { safeExternalUrl } from "@/lib/utils";

const TREND_RUNNER_EVENT = "apix:open-trend-runner";
const API_BASE = "/api/v1";
const RUNNER_ROOT_ID = "apix-trend-runner-root";
const ACCEPTED_TREND_PHOTOS = "image/jpeg,image/png,image/webp,image/heic,image/heif,image/avif,.jpg,.jpeg,.png,.webp,.heic,.heif,.avif";
const TREND_USER_NUMBER_RE = /^-?\d+(?:[.,]\d+)?$/;

function trendUserFieldValid(field: TrendUserField, value: string): boolean {
  const clean = value.trim();
  if (!clean) return field.required === false;
  if (field.type === "number") return TREND_USER_NUMBER_RE.test(clean);
  return clean.length <= Math.max(1, Math.min(160, field.max_length || 160));
}

function initialTrendUserValues(trend: TrendPublic): Record<string, string> {
  return Object.fromEntries((trend.user_fields || []).slice(0, 6).map((field) => [field.key, ""]));
}

type RunnerPhase = "idle" | "uploading" | "generating" | "error";
type TrendPublic = TrendItem & {
  user_photo_hint?: string | null;
  model_label?: string | null;
  status?: string;
};

type TrendUploadResponse = {
  asset_id: string;
  url: string;
  kind: "image";
  filename?: string;
  content_type?: string;
  size?: number;
};

type TrendRunResponse = {
  ok?: boolean;
  task: GenerationTask;
  credits?: number;
};

type TrendCheckoutQuote = {
  duration_options?: number[];
  default_duration?: number;
  effective_duration?: number;
  duration_lock_reason?: string | null;
  cost_credits: number;
  balance_credits: number;
  can_run: boolean;
  deficit_credits: number;
  recommended_plan?: {
    key: string;
    label: string;
    credits: number;
    price_rub: number;
  } | null;
};

type TrendRunnerEventDetail = {
  trend?: TrendPublic;
  trendId?: number;
};

type TrendRunStatus = { state: "not_found" | "processing" | "uncertain" | "complete" | "unavailable"; task: GenerationTask | null };

let runnerRoot: Root | null = null;
let runnerMounted = false;

function ensureTrendRunnerPortal(): void {
  if (typeof document === "undefined" || runnerMounted) return;
  let host = document.getElementById(RUNNER_ROOT_ID);
  if (!host) {
    host = document.createElement("div");
    host.id = RUNNER_ROOT_ID;
    document.body.appendChild(host);
  }
  runnerRoot = runnerRoot || createRoot(host);
  runnerRoot.render(<TrendRunnerPortal />);
  runnerMounted = true;
}

class TrendApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
  }
}

async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const body = init.body;
  const isForm = body instanceof FormData;
  const response = await fetch(path.startsWith("/api/") ? path : `${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      "X-Telegram-Init-Data": readTelegramInitData(),
      ...(init.headers || {}),
    },
  });
  if (!response.ok) {
    let message = response.status >= 500
      ? "Не удалось запустить тренд. Попробуйте ещё раз."
      : `Ошибка API ${response.status}`;
    let code: string | undefined;
    try {
      const payload = await response.json();
      const detail = payload?.detail;
      code = typeof detail?.code === "string" ? detail.code : undefined;
      message = String(payload?.error?.message || detail?.message || detail || payload?.message || message);
    } catch {
      // Keep fallback message.
    }
    throw new TrendApiError(message, response.status, code);
  }
  if (response.status === 204) return undefined as T;
  const payload = await response.json();
  return (payload?.data || payload) as T;
}

function buildIdempotencyKey(trendId: number): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `trend-${trendId}-${crypto.randomUUID()}`;
  }
  return `trend-${trendId}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function parseTrendStartParam(): number | null {
  const raw = readStartParam();
  const match = /^trend_(\d+)$/i.exec(raw);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isInteger(value) && value > 0 ? value : null;
}

function openTrendRunner(trend: TrendPublic): void {
  ensureTrendRunnerPortal();
  window.dispatchEvent(new CustomEvent<TrendRunnerEventDetail>(TREND_RUNNER_EVENT, { detail: { trend } }));
}

function openTrendRunnerById(trendId: number): void {
  ensureTrendRunnerPortal();
  window.dispatchEvent(new CustomEvent<TrendRunnerEventDetail>(TREND_RUNNER_EVENT, { detail: { trendId } }));
}

function TrendRunnerPortal() {
  const balance = useSyncExternalStore(subscribeStudioBalance, readStudioBalance, () => null);
  const viewerId = useSyncExternalStore(subscribeStudioActor, readStudioActor, () => null);
  const previousBalance = useRef(balance);
  const [trend, setTrend] = useState<TrendPublic | null>(null);
  const [curatedTrend, setCuratedTrend] = useState<{ id: number; restoreFrom?: number } | null>(null);
  const [phase, setPhase] = useState<RunnerPhase>("idle");
  const [error, setError] = useState("");
  const [pendingRun, setPendingRun] = useState<PendingTrendRun | null>(null);
  const [serverRunCheck, setServerRunCheck] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [serverRuns, setServerRuns] = useState<RecoverableTrendRun[]>([]);
  const [localPreview, setLocalPreview] = useState("");
  const [uploadedAsset, setUploadedAsset] = useState<TrendUploadResponse | null>(null);
  const [userValues, setUserValues] = useState<Record<string, string>>({});
  const [selectedTask, setSelectedTask] = useState<GenerationTask | null>(null);
  const [taskOpen, setTaskOpen] = useState(false);
  const [taskBusy, setTaskBusy] = useState(false);
  const [checkout, setCheckout] = useState<TrendCheckoutQuote | null>(null);
  // Retain only safe capabilities for correction, never a payable price or balance.
  const [durationOffer, setDurationOffer] = useState<Pick<TrendCheckoutQuote,
    "duration_options" | "default_duration" | "effective_duration" | "duration_lock_reason"
  > | null>(null);
  const [checkoutError, setCheckoutError] = useState("");
  const [checkoutBusy, setCheckoutBusy] = useState(false);
  const [duration, setDuration] = useState<number | null>(null);
  const checkoutSequence = useRef(0);
  const [paymentBusy, setPaymentBusy] = useState(false);
  const [paymentWaiting, setPaymentWaiting] = useState(false);
  const paymentRef = useRef<RepeatPayment | null>(null);
  const [paymentChecking, setPaymentChecking] = useState(false);
  const [paymentChecked, setPaymentChecked] = useState<RepeatPayment | null>(null);
  const paymentOwner = useRef<number | null>(null);
  const paymentAbort = useRef<AbortController | null>(null);
  const heldTrend = useRef<TrendPublic | null>(null);
  if (trend) heldTrend.current = trend;
  const paymentStorage = () => { try { return window.sessionStorage; } catch { return null; } };
  const paymentCheckInFlight = useRef(false);
  const operationSequence = useRef(0);
  const [paymentMethods, setPaymentMethods] = useState<string[]>([]);
  const processedStart = useRef<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const runKeyRef = useRef<{ fingerprint: string; key: string } | null>(null);

  const uncertainRunKey = pendingRun ? (pendingRun.requestKey || "unavailable") : null;
  const genericBusy = phase === "uploading" || phase === "generating";
  const busy = genericBusy;
  const preview = safeExternalUrl(trend?.preview_url || "");
  const isVideoPreview = trend?.kind === "video" || /\.(mp4|webm|mov)(\?|$)/i.test(preview);
  const hint = trend?.user_photo_hint || "Загрузите одно чёткое фото. Остальные параметры тренда уже настроены администратором.";
  const userFields = (trend?.user_fields || []).slice(0, 6);
  const userFieldsReady = userFields.every((field) => trendUserFieldValid(field, userValues[field.key] || ""));
  const personalized = userFields.length > 0;

  const resetRunner = useCallback(() => {
    paymentAbort.current?.abort();
    heldTrend.current = null;
    paymentOwner.current = null;
    setPaymentChecked(null);
    operationSequence.current++;
    checkoutSequence.current++;
    setDuration(null);
    runKeyRef.current = null;
    setPendingRun(null);
    setServerRunCheck("idle");
    setServerRuns([]);
    setPhase("idle");
    setError("");
    setCheckout(null);
    setDurationOffer(null);
    setCheckoutError("");
    setCheckoutBusy(false);
    setPaymentBusy(false);
    setPaymentWaiting(false);
    paymentRef.current = null;
    setPaymentMethods([]);
    setUploadedAsset(null);
    setUserValues({});
    setLocalPreview((current) => {
      if (current) URL.revokeObjectURL(current);
      return "";
    });
  }, []);

  const closeRunner = useCallback(() => {
    if (busy || paymentBusy) return;
    if (paymentWaiting || uncertainRunKey) { setTrend(null); return; }
    resetRunner();
    setTrend(null);
  }, [busy, paymentWaiting, paymentBusy, uncertainRunKey, resetRunner]);

  useLayoutEffect(() => subscribePaymentAccessRevoked(actorId => {
    if (paymentOwner.current !== actorId && previousBalance.current?.actorId !== actorId) return;
    resetRunner(); setTrend(null); setCuratedTrend(null); setTaskOpen(false); setSelectedTask(null);
  }), [resetRunner]);

  const showTrend = useCallback((next: TrendPublic) => {
    if (heldTrend.current && (paymentRef.current || uncertainRunKey || serverRuns.length > 0 || genericBusy || heldTrend.current.id === next.id)) {
      setTrend(heldTrend.current);
      if (heldTrend.current.id !== next.id) setError(uncertainRunKey ? TREND_RUN_UNCERTAIN_MESSAGE : "Сначала проверь оплату предыдущего повтора. Фото и настройки сохранены.");
      return;
    }
    resetRunner();
    setCuratedTrend(next.studio === "happywan-curated" ? next : null);
    if (next.studio === "happywan-curated") { setTrend(null); return; }
    if (isPinterestServiceTrend(next)) {
      // Pinterest is a standalone service, not a paid /trends/{id}/run.
      // Always use the standalone service with its validated quote and routes.
      setTrend(null);
      openPinterestService();
      return;
    }
    setUserValues(initialTrendUserValues(next)); setTrend(next);
  }, [resetRunner, uncertainRunKey, serverRuns.length, genericBusy]);

  useEffect(() => {
    const resume = (event: Event) => {
      const detail = (event as CustomEvent<{ trend: number; generation: number }>).detail;
      if (!detail || heldTrend.current || !Number.isSafeInteger(detail.trend) || detail.trend === 0 ||
          !Number.isSafeInteger(detail.generation) || detail.generation < 1) return;
      resetRunner();
      setTrend(null);
      setCuratedTrend({ id: detail.trend, restoreFrom: detail.generation });
    };
    window.addEventListener(OPEN_CURATED_HAPPYWAN, resume);
    return () => window.removeEventListener(OPEN_CURATED_HAPPYWAN, resume);
  }, [resetRunner]);

  const loadTrend = useCallback(async (trendId: number) => {
    try {
      const payload = await apiJson<TrendPublic>(`/trends/${trendId}`);
      showTrend(payload);
    } catch (loadError) {
      toast.error(loadError instanceof Error ? loadError.message : "Не удалось открыть тренд");
    }
  }, [showTrend]);

  useEffect(() => {
    const onOpen = (event: Event) => {
      const detail = (event as CustomEvent<TrendRunnerEventDetail>).detail || {};
      if (detail.trend) {
        showTrend(detail.trend);
      } else if (detail.trendId) {
        void loadTrend(detail.trendId);
      }
    };
    window.addEventListener(TREND_RUNNER_EVENT, onOpen);
    return () => window.removeEventListener(TREND_RUNNER_EVENT, onOpen);
  }, [loadTrend, showTrend]);

  const refreshCheckout = useCallback(async (trendId: number, quiet = false, signal?: AbortSignal) => {
    const sequence = ++checkoutSequence.current;
    setCheckout(null);
    setCheckoutError("");
    if (!quiet) setCheckoutBusy(true);
    try {
      const query = duration == null ? "" : `?duration=${duration}`;
      const quote = await apiJson<TrendCheckoutQuote>(`/trends/${trendId}/checkout${query}`, { signal });
      if (
        typeof quote?.can_run !== "boolean"
        || typeof quote.cost_credits !== "number" || !Number.isFinite(quote.cost_credits) || quote.cost_credits < 0
        || typeof quote.balance_credits !== "number" || !Number.isFinite(quote.balance_credits)
        || typeof quote.deficit_credits !== "number" || !Number.isFinite(quote.deficit_credits) || quote.deficit_credits < 0
      ) {
        throw new Error("Стоимость временно недоступна");
      }
      if (sequence !== checkoutSequence.current) return null;
      setCheckout(quote);
      setDurationOffer({ duration_options: quote.duration_options, default_duration: quote.default_duration,
        effective_duration: quote.effective_duration, duration_lock_reason: quote.duration_lock_reason });
      return quote;
    } catch (checkoutError) {
      if (sequence !== checkoutSequence.current) return null;
      if (checkoutError instanceof TrendApiError && [401, 403].includes(checkoutError.status)) {
        const owner = paymentOwner.current ?? readStudioBalance()?.actorId;
        if (owner) revokePaymentAccess(owner);
        else { resetRunner(); setTrend(null); }
        return null;
      }
      setCheckout(null);
      setCheckoutError(checkoutError instanceof Error ? checkoutError.message : "Не удалось получить стоимость");
      if (!quiet) {
        toast.error(checkoutError instanceof Error ? checkoutError.message : "Не удалось получить стоимость");
      }
      return null;
    } finally {
      if (!quiet && sequence === checkoutSequence.current) setCheckoutBusy(false);
    }
  }, [duration, resetRunner]);

  useLayoutEffect(() => {
    const previous = previousBalance.current;
    previousBalance.current = balance;
    if (previous && (!balance || previous.actorId !== balance.actorId)) {
      if (curatedTrend && !balance && previous.actorId === readStudioActor()) return;
      resetRunner(); setTrend(null); setCuratedTrend(null); return;
    }
    if (!trend) return;
    if (balance?.open) {
      checkoutSequence.current++;
      setCheckout(null);
    } else if (previous?.open && balance) {
      void refreshCheckout(trend.id);
    }
  }, [balance, curatedTrend, trend?.id, refreshCheckout, resetRunner]);

  useEffect(() => {
    if (!trend?.id) return;
    void refreshCheckout(trend.id);
  }, [refreshCheckout, trend?.id]);

  useEffect(() => {
    if (!trend?.id) return;
    const sequence = operationSequence.current;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    void apiJson<{ id: number }>("/me", { signal: controller.signal }).then(async viewer => {
      if (sequence !== operationSequence.current || controller.signal.aborted || !Number.isSafeInteger(viewer.id)) return;
      paymentOwner.current = viewer.id;
      const saved = readPendingTopup(paymentStorage(), viewer.id);
      // Preserve the current in-memory URL, but follow an acknowledged/settled shared guard.
      if (!saved || !paymentRef.current || !sameTopupAttempt(saved, paymentRef.current)) { paymentRef.current = saved; setPaymentWaiting(Boolean(saved)); }
      const unresolved = readPendingTrendRun(paymentStorage(), viewer.id);
      if (unresolved) {
        setPendingRun(unresolved);
        setError(TREND_RUN_UNCERTAIN_MESSAGE);
      }
      setServerRunCheck("loading");
      // A lost sessionStorage entry must not silently allow another paid POST:
      // first discover the actor's still-unlinked claims on the server.
      const response = await apiJson<unknown>("/trends/runs/recoverable", { signal: controller.signal });
      if (sequence !== operationSequence.current || controller.signal.aborted || paymentOwner.current !== viewer.id) return;
      const recovered = parseRecoverableTrendRuns(response);
      if (!recovered) throw new Error("Неверный ответ о незавершённых запусках");
      setServerRuns(recovered);
      setServerRunCheck("ready");
    }).catch(() => {
      if (sequence !== operationSequence.current || controller.signal.aborted) return;
      setServerRunCheck("error");
      setError("Не удалось проверить незавершённые запуски на сервере. Новый платный запуск заблокирован.");
    })
      .finally(() => window.clearTimeout(timeout));
    return () => { controller.abort(); window.clearTimeout(timeout); };
  }, [trend?.id]);

  useEffect(() => {
    if (!trend?.id) return;
    const sequence = operationSequence.current;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    void apiJson<string[]>("/payment-methods", { signal: controller.signal })
      .then((methods) => {
        if (sequence === operationSequence.current && !controller.signal.aborted) setPaymentMethods(Array.isArray(methods) ? methods : []);
      }).catch(error => {
        if (sequence !== operationSequence.current || controller.signal.aborted) return;
        if (error instanceof TrendApiError && [401, 403].includes(error.status)) {
          const owner = paymentOwner.current ?? readStudioBalance()?.actorId;
          if (owner) revokePaymentAccess(owner);
          else { resetRunner(); setTrend(null); }
          return;
        }
        setPaymentMethods([]);
      }).finally(() => window.clearTimeout(timeout));
    return () => { controller.abort(); window.clearTimeout(timeout); };
  }, [trend?.id, resetRunner]);

  const checkPayment = useCallback(async (quiet = false) => {
    const payment = paymentRef.current;
    const owner = paymentOwner.current;
    const sequence = operationSequence.current;
    if (!payment || !owner || !trend || paymentCheckInFlight.current) return;
    paymentCheckInFlight.current = true; setPaymentChecking(true); setPaymentChecked(null);
    const controller = new AbortController(); paymentAbort.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    try {
      const history = await apiJson<{ transactions: unknown[] }>("/api/web/billing/transactions?limit=100", { signal: controller.signal });
      if (sequence !== operationSequence.current || payment !== paymentRef.current || controller.signal.aborted) return;
      if (!Array.isArray(history.transactions)) throw new Error("История недоступна");
      const resolution = paymentResolution(payment, history.transactions);
      setCheckout(null);
      await refreshCheckout(trend.id, quiet, controller.signal);
      if (sequence !== operationSequence.current || payment !== paymentRef.current || controller.signal.aborted) return;
      if (resolution !== "pending") {
        if (!clearPendingTopup(paymentStorage(), owner, payment)) throw new Error("Текущая оплата изменилась");
        paymentRef.current = null; setPaymentWaiting(false);
        setError(resolution === "paid" ? "Оплата подтверждена. Проверь стоимость и нажми «Создать»."
          : resolution === "failed" ? "Платёж завершился ошибкой. Можно выбрать новое пополнение."
          : "Платёж возвращён. Можно выбрать новое пополнение.");
      } else if (!quiet) {
        setPaymentChecked(payment);
        setError("Платёж пока не подтверждён. Проверь его позже или обратись в поддержку. Достаточный баланс не подтверждает оплату этого счёта.");
      }
    } catch (error) {
      if (sequence === operationSequence.current && error instanceof TrendApiError && [401, 403].includes(error.status)) {
        revokePaymentAccess(owner); return;
      }
      if (sequence === operationSequence.current && !quiet) setError("Не удалось проверить оплату. Повтори проверку позже; новая оплата не создаётся.");
    } finally {
      window.clearTimeout(timeout);
      if (paymentAbort.current === controller) paymentAbort.current = null;
      paymentCheckInFlight.current = false;
      if (sequence === operationSequence.current) setPaymentChecking(false);
    }
  }, [trend, refreshCheckout]);

  useEffect(() => {
    if (!paymentWaiting || paymentBusy || !trend?.id) return;
    let attempts = 0;
    const timer = window.setInterval(() => {
      if (++attempts > 48) { window.clearInterval(timer); return; }
      void checkPayment(true);
    }, 2500);
    const onReturn = () => { if (document.visibilityState === "visible") void checkPayment(true); };
    window.addEventListener("focus", onReturn);
    document.addEventListener("visibilitychange", onReturn);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", onReturn); document.removeEventListener("visibilitychange", onReturn); };
  }, [paymentWaiting, paymentBusy, checkPayment, trend?.id]);

  const payInline = useCallback(async () => {
    const plan = checkout?.recommended_plan;
    if (!plan || paymentBusy || paymentRef.current) return;
    const owner = paymentOwner.current;
    if (!owner) { setError("Дождись подтверждения аккаунта перед оплатой."); return; }
    const saved = readPendingTopup(paymentStorage(), owner);
    if (saved) { paymentRef.current = saved; setPaymentWaiting(true); return; }
    const provider = paymentMethods.find((method) => ["tbank", "crypto", "tribute", "lava"].includes(method));
    if (!provider) {
      toast.error("Сейчас нет доступного способа оплаты");
      return;
    }
    setPaymentBusy(true);
    const sequence = operationSequence.current;
    const pending: RepeatPayment = { startedAt: Date.now(), provider: provider as PaymentProvider, planKey: plan.key, transactionId: null, checkoutUrl: null };
    if (!savePendingTopup(paymentStorage(), owner, pending)) { setPaymentBusy(false); setError("Не удалось сохранить защиту оплаты. Разреши хранилище браузера."); return; }
    paymentRef.current = pending;
    setPaymentWaiting(true);
    const controller = new AbortController(); paymentAbort.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 20_000);
    try {
      const payment = await apiJson<Record<string, unknown>>(`/topup/${provider}`, {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({ plan_key: plan.key }),
      });
      if (sequence !== operationSequence.current || !paymentRef.current || controller.signal.aborted) return;
      paymentRef.current = paymentFromResponse(paymentRef.current, payment);
      if (!savePendingTopup(paymentStorage(), owner, paymentRef.current)) throw new Error("Не удалось сохранить номер оплаты");
      const url = paymentRef.current.checkoutUrl;
      if (!url) throw new Error("Платёжная ссылка не получена");
      setPaymentWaiting(true);
      openExternalUrl(url);
      toast.info("Оплата открыта. После возвращения проверь её статус.");
    } catch (paymentError) {
      if (sequence !== operationSequence.current) return;
      if (paymentError instanceof TrendApiError && [401, 403].includes(paymentError.status)) {
        revokePaymentAccess(owner); return;
      }
      if (paymentError instanceof TrendApiError && paymentError.status >= 400 && paymentError.status < 500 && paymentError.status !== 408) {
        if (clearPendingTopup(paymentStorage(), owner, pending)) { paymentRef.current = null; setPaymentWaiting(false); }
      }
      setError("Результат создания оплаты не подтверждён. Проверь уже открытую оплату перед новой попыткой.");
    } finally {
      window.clearTimeout(timeout);
      if (paymentAbort.current === controller) paymentAbort.current = null;
      if (sequence === operationSequence.current) setPaymentBusy(false);
    }
  }, [checkout?.recommended_plan, paymentBusy, paymentMethods]);

  useEffect(() => {
    const trendId = parseTrendStartParam();
    if (!trendId || processedStart.current === trendId) return;
    processedStart.current = trendId;
    void loadTrend(trendId);
  }, [loadTrend]);

  useEffect(() => () => {
    paymentAbort.current?.abort();
    setLocalPreview((current) => {
      if (current) URL.revokeObjectURL(current);
      return "";
    });
  }, []);

  const checkUncertainRun = useCallback(async (key: string, trendId: number) => {
    try {
      const status = await apiJson<TrendRunStatus>(`/trends/${trendId}/runs/${encodeURIComponent(key)}`);
      if (status.state === "complete" && status.task?.id) {
        const owner = paymentOwner.current;
        const saved = owner ? readPendingTrendRun(paymentStorage(), owner) : null;
        if (saved && saved.requestKey === key && saved.trendId === trendId
            && !clearPendingTrendRun(paymentStorage(), owner!, saved)) {
          setError("Задача найдена, но не удалось убрать защиту повторного запуска. Проверь доступ к хранилищу браузера.");
          return false;
        }
        setPendingRun(null);
        setServerRuns((current) => current.filter((run) => !(run.request_key === key && run.trend_id === trendId)));
        setSelectedTask(status.task);
        setTaskOpen(true);
        setTrend(null);
        resetRunner();
        toast.success("Задача найдена. Повторный запуск не требуется.");
        return true;
      }
      setError(TREND_RUN_UNCERTAIN_MESSAGE);
      return false;
    } catch {
      // A failed read-only lookup cannot prove a paid POST was not accepted.
      setError(TREND_RUN_UNCERTAIN_MESSAGE);
      return false;
    }
  }, [resetRunner]);

  const startTrend = useCallback(async (assetId: string, values: Record<string, string>) => {
    if (!trend || genericBusy || paymentBusy || balance?.open || uncertainRunKey) return;
    if (serverRunCheck !== "ready" || serverRuns.length > 0) {
      setError("Незавершённые запуски не проверены. Сначала проверь предыдущие задачи на сервере; новая генерация не создавалась.");
      return;
    }
    if (!checkout || checkoutBusy || !checkout.can_run) {
      toast.error("Сначала дождись расчёта стоимости тренда");
      return;
    }
    const owner = paymentOwner.current;
    if (!owner) {
      setError("Дождись подтверждения аккаунта перед запуском. Платная генерация не создавалась.");
      return;
    }
    const previous = readPendingTrendRun(paymentStorage(), owner);
    if (previous) {
      setPendingRun(previous);
      setError(TREND_RUN_UNCERTAIN_MESSAGE);
      return;
    }
    const fingerprint = JSON.stringify([trend.id, assetId, values, duration]);
    const requestKey = runKeyRef.current?.fingerprint === fingerprint
      ? runKeyRef.current.key
      : buildIdempotencyKey(trend.id);
    const attempt: PendingTrendRun = { trendId: trend.id, requestKey, startedAt: Date.now() };
    if (!savePendingTrendRun(paymentStorage(), owner, attempt)) {
      setPendingRun(readPendingTrendRun(paymentStorage(), owner));
      setError("Не удалось сохранить защиту запуска. Проверь хранилище Mini App; платная генерация не создавалась.");
      return;
    }
    runKeyRef.current = { fingerprint, key: requestKey };
    setPendingRun(attempt);
    setError("");
    const sequence = operationSequence.current;
    try {
      setPhase("generating");
      const result = await apiJson<TrendRunResponse>(`/trends/${trend.id}/run`, {
        method: "POST",
        body: JSON.stringify({
          asset_id: assetId,
          idempotency_key: requestKey,
          user_values: values,
          quoted_credits: checkout.cost_credits,
          ...(duration == null ? {} : { duration }),
        }),
      });
      if (sequence !== operationSequence.current) return;
      if (!result.task?.id) throw new Error("Не удалось подтвердить создание задачи");
      if (clearPendingTrendRun(paymentStorage(), owner, attempt)) setPendingRun(null);
      setSelectedTask(result.task);
      setTaskOpen(true);
      notifyHaptic("success");
      toast.success("Тренд запущен");
      setTrend(null);
      resetRunner();
    } catch (runError) {
      if (sequence !== operationSequence.current) return;
      notifyHaptic("error");
      // A 5xx, timeout, 409 (running claim), or malformed response does not
      // prove that no paid generation was accepted. Query status via GET only.
      if (!(runError instanceof TrendApiError && runError.code === "trend_quote_stale")
          && trendRunNeedsReadOnlyRecovery(runError instanceof TrendApiError ? runError.status : undefined)) {
        const key = runKeyRef.current?.key;
        if (key) {
          setPendingRun(attempt);
          setPhase("error");
          setError(TREND_RUN_UNCERTAIN_MESSAGE);
          const resolved = await checkUncertainRun(key, trend.id);
          if (!resolved && sequence === operationSequence.current) toast.error(TREND_RUN_UNCERTAIN_MESSAGE);
          return;
        }
      }
      // Only a definite client rejection is evidence of no accepted paid
      // work. Network failure, 409/429/5xx and malformed success keep the
      // write-ahead guard for GET-only recovery after reload.
      const rejected = runError instanceof TrendApiError
        && (runError.code === "trend_quote_stale"
          || !trendRunNeedsReadOnlyRecovery(runError.status));
      if (rejected && clearPendingTrendRun(paymentStorage(), owner, attempt)) setPendingRun(null);
      const message = runError instanceof Error ? runError.message : "Не удалось запустить тренд";
      setError(message);
      setPhase("error");
      if (runError instanceof TrendApiError && runError.code === "trend_quote_stale") {
        await refreshCheckout(trend.id);
        setPhase("idle");
        return;
      }
      toast.error(message);
    }
  }, [checkout, checkoutBusy, duration, genericBusy, paymentBusy, balance?.open, uncertainRunKey, serverRunCheck, serverRuns.length, checkUncertainRun, refreshCheckout, resetRunner, trend]);

  const runPhoto = useCallback(async (file: File | undefined | null) => {
    if (!trend || !file || genericBusy) return;
    setError("");
    const sequence = operationSequence.current;
    setUploadedAsset(null);
    setLocalPreview((current) => {
      if (current) URL.revokeObjectURL(current);
      return URL.createObjectURL(file);
    });
    try {
      setPhase("uploading");
      const form = new FormData();
      form.append("file", file);
      const uploaded = await apiJson<TrendUploadResponse>("/trends/upload", { method: "POST", body: form });
      if (sequence !== operationSequence.current) return;
      if (!uploaded.asset_id) throw new Error("Не удалось подтвердить загрузку фото");
      setUploadedAsset(uploaded);
      setPhase("idle");
      toast.success("Фото готово. Проверь стоимость и нажми «Создать».");
    } catch (runError) {
      if (sequence !== operationSequence.current) return;
      notifyHaptic("error");
      const message = runError instanceof Error ? runError.message : "Не удалось загрузить фото";
      setError(message);
      setPhase("error");
      toast.error(message);
    }
  }, [genericBusy, trend]);

  const refreshTask = useCallback(async (task: GenerationTask) => {
    if (taskBusy) return;
    setTaskBusy(true);
    try {
      const updated = await apiJson<GenerationTask>(`/generations/${task.id}`);
      setSelectedTask(updated);
    } catch (refreshError) {
      toast.error(refreshError instanceof Error ? refreshError.message : "Не удалось обновить задачу");
    } finally {
      setTaskBusy(false);
    }
  }, [taskBusy]);

  const toggleTaskShare = useCallback(async (task: GenerationTask) => {
    if (taskBusy) return;
    setTaskBusy(true);
    try {
      if (task.is_public_feed) {
        await apiJson(`/feed/${task.id}/remove`, { method: "POST", body: "{}" });
        setSelectedTask({ ...task, is_public_feed: false });
        toast.success("Публикация убрана из ленты");
      } else {
        await apiJson(`/api/web/feed/generations/${task.id}/publish`, { method: "POST", body: "{}" });
        setSelectedTask({ ...task, is_public_feed: true });
        toast.success("Работа опубликована");
      }
    } catch (shareError) {
      toast.error(shareError instanceof Error ? shareError.message : "Не удалось изменить публикацию");
    } finally {
      setTaskBusy(false);
    }
  }, [taskBusy]);

  const toggleTaskLibrary = useCallback(async (task: GenerationTask) => {
    if (taskBusy) return;
    setTaskBusy(true);
    try {
      if (task.is_prompt_library) {
        await apiJson(`/generations/${task.id}/remove-library`, { method: "POST", body: "{}" });
      } else {
        await apiJson(`/generations/${task.id}/share-library`, { method: "POST", body: "{}" });
      }
      setSelectedTask({ ...task, is_prompt_library: !task.is_prompt_library });
    } catch (libraryError) {
      toast.error(libraryError instanceof Error ? libraryError.message : "Не удалось изменить библиотеку");
    } finally {
      setTaskBusy(false);
    }
  }, [taskBusy]);

  const phaseLabel = useMemo(() => {
    if (phase === "uploading") return "Загружаем фото…";
    if (phase === "generating") return "Запускаем генерацию…";
    if (phase === "error") return "Можно выбрать фото ещё раз";
    return uploadedAsset ? "Заменить фото" : "Загрузить фото";
  }, [personalized, phase, trend?.kind, uploadedAsset]);

  return (
    <>
      <Sheet
        balanceUnavailableReason={paymentWaiting || paymentBusy || busy ? "Завершите текущую операцию или проверьте уже открытую оплату ниже." : undefined}
        open={Boolean(trend)}
        title={trend?.title || "Повторить тренд"}
        description="Загрузи фото и подтверди стоимость. Сценарий тренда уже настроен."
        onOpenChange={(open) => {
          if (!open) closeRunner();
        }}
      >
        {trend ? (
          <div className="grid gap-3">
              <div className="overflow-hidden rounded-xl border border-border bg-muted">
                {preview ? (
                  isVideoPreview ? (
                    <video src={preview} muted playsInline preload="metadata" controls className="max-h-[42dvh] w-full object-cover" />
                  ) : (
                    <img src={preview} alt="Превью тренда" className="max-h-[42dvh] w-full object-cover" />
                  )
                ) : (
                  <div className="grid min-h-40 place-items-center text-muted-foreground">
                    {trend.kind === "video" ? <Film /> : <ImageIcon />}
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-border bg-card/60 p-3 text-sm text-muted-foreground">
                {trend.description ? <p className="mb-2 text-foreground">{trend.description}</p> : null}
                <p>{hint}</p>
              </div>

              {trend.kind === "video" && durationOffer?.effective_duration != null ? (
                <div className="grid gap-2 text-sm">
                  <label className="grid gap-2">
                    Длительность видео
                    <select aria-label="Длительность видео" className="min-h-11 rounded-lg border border-border bg-background px-3"
                      value={duration ?? checkout?.effective_duration ?? durationOffer.default_duration ?? durationOffer.effective_duration}
                      disabled={genericBusy || paymentBusy || Boolean(balance?.open) || Boolean(durationOffer.duration_lock_reason) || (durationOffer.duration_options?.length ?? 0) <= 1}
                      onChange={event => {
                        checkoutSequence.current++;
                        setCheckout(null);
                        setDuration(Number(event.target.value));
                        runKeyRef.current = null;
                        setError("");
                      }}>
                      {(durationOffer.duration_options?.length ? durationOffer.duration_options : [durationOffer.effective_duration]).map(seconds => <option key={seconds} value={seconds}>{seconds} сек</option>)}
                    </select>
                  </label>
                  {durationOffer.duration_lock_reason ? <span className="text-xs text-muted-foreground">{durationOffer.duration_lock_reason}</span> : null}
                  {duration != null ? <Button type="button" variant="outline" className="min-h-11 whitespace-normal"
                    disabled={genericBusy || paymentBusy || checkoutBusy || Boolean(balance?.open)}
                    onClick={() => {
                      checkoutSequence.current++;
                      setCheckout(null);
                      setDuration(null);
                      runKeyRef.current = null;
                      setError("");
                    }}>Вернуть длительность автора</Button> : null}
                </div>
              ) : null}
              <div className="rounded-xl border border-primary/20 bg-primary/5 p-3">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className="text-xs text-muted-foreground">Стоимость повтора</p>
                    <p className="text-lg font-semibold text-foreground">
                      {checkoutBusy && !checkout ? "Считаем…" : `${checkout?.cost_credits ?? "—"} 💋`}
                    </p>
                  </div>
                  {checkout ? (
                    <div className="text-right text-[11px] text-muted-foreground">
                      <p>Баланс: {checkout.balance_credits} 💋</p>
                      {!checkout.can_run ? <p>Не хватает: {checkout.deficit_credits} 💋</p> : <p className="text-emerald-500">Можно запускать</p>}
                    </div>
                  ) : null}
                </div>
                {checkoutError && !checkout && !checkoutBusy ? <div className="mt-3 grid gap-2">
                  <p role="alert" className="text-sm text-destructive">{checkoutError}. Стоимость не подтверждена.</p>
                  <Button type="button" variant="outline" className="min-h-11"
                    disabled={genericBusy || paymentBusy || Boolean(balance?.open)}
                    onClick={() => void refreshCheckout(trend.id)}>Повторить расчёт</Button>
                </div> : null}
                {paymentWaiting ? <div className="mt-3 grid gap-2">
                  <p className="text-xs">Статус оплаты ещё не подтверждён. Фото и настройки сохранены.</p>
                  <Button variant="outline" disabled={paymentBusy || paymentChecking} onClick={() => void checkPayment()}>Проверить оплату</Button>
                  {paymentRef.current && canReopenPayment(paymentRef.current) ? <Button variant="outline" onClick={() => openExternalUrl(paymentRef.current!.checkoutUrl!)}>Открыть эту оплату</Button> : null}
                  {paymentChecked === paymentRef.current && paymentChecked && !paymentChecked.transactionId ? <>
                    <p className="text-xs">Статус этой попытки неизвестен. Проверь историю и платёжный сервис: новый счёт может привести к повторной оплате.</p>
                    <Button variant="outline" className="whitespace-normal" disabled={paymentChecking} onClick={() => {
                      if (paymentOwner.current && paymentChecked === paymentRef.current && clearPendingTopup(paymentStorage(), paymentOwner.current, paymentChecked)) {
                        paymentRef.current = null; setPaymentWaiting(false); setPaymentChecked(null);
                        setError("Статус прошлой оплаты остаётся неизвестным. Новая оплата — только по твоему нажатию.");
                      }
                    }}>Историю проверил — разрешить новое пополнение</Button>
                  </> : null}
                </div> : null}
                {checkout && !checkout.can_run && checkout.recommended_plan ? (
                  <div className="mt-3 grid gap-1.5">
                    <Button
                      type="button"
                      disabled={paymentBusy || paymentWaiting || paymentMethods.length === 0}
                      className="min-h-11 w-full"
                      onClick={() => void payInline()}
                    >
                      {paymentBusy ? <LoaderCircle className="size-4 animate-spin" /> : null}
                      {paymentWaiting
                        ? "Ждём подтверждение оплаты…"
                        : `Пополнить здесь · ${checkout.recommended_plan.price_rub} ₽`}
                    </Button>
                    <p className="text-center text-[10px] text-muted-foreground">
                      +{checkout.recommended_plan.credits} 💋. Возвращаться в раздел «Баланс» не нужно.
                    </p>
                  </div>
                ) : null}
              </div>

              {serverRunCheck !== "ready" ? (
                <p role="alert" className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs">
                  {serverRunCheck === "loading" ? "Проверяем предыдущие платные запуски на сервере…"
                    : "Не удалось подтвердить отсутствие незавершённых запусков. Новый платный запуск временно заблокирован."}
                </p>
              ) : null}
              {serverRuns.length > 0 ? (
                <div className="grid gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm">
                  <p role="alert">На сервере найдены незавершённые попытки. Сначала проверь их через GET — новую генерацию не запускаем.</p>
                  {serverRuns.filter((run) => run.request_key !== pendingRun?.requestKey).map((run) => (
                    <Button key={run.request_key} type="button" variant="outline" className="whitespace-normal"
                      onClick={() => void checkUncertainRun(run.request_key, run.trend_id)}>
                      Проверить прежний запуск тренда №{run.trend_id} без списания
                    </Button>
                  ))}
                </div>
              ) : null}

              {userFields.length ? (
                <div className="grid gap-2 rounded-xl border border-primary/20 bg-primary/5 p-3">
                  <div>
                    <p className="text-xs font-semibold text-foreground">Параметры тренда</p>
                    <p className="text-[10px] text-muted-foreground">Можно изменить только эти поля. Скрытый промпт останется скрытым.</p>
                  </div>
                  {userFields.map((field) => {
                    const value = userValues[field.key] || "";
                    const valid = trendUserFieldValid(field, value);
                    return (
                      <label key={field.key} className="grid gap-1 text-[11px] font-medium">
                        <span>{field.label}{field.required === false ? "" : " *"}</span>
                        <div className="flex items-center gap-2">
                          <input
                            type={field.type === "date" ? "date" : "text"}
                            inputMode={field.type === "number" ? "decimal" : "text"}
                            value={value}
                            maxLength={field.type === "date" ? undefined : Math.max(1, Math.min(160, field.max_length || 160))}
                            placeholder={field.placeholder || ""}
                            aria-invalid={Boolean(value) && !valid}
                            disabled={genericBusy}
                            className="min-h-10 min-w-0 flex-1 rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-primary/60"
                            onChange={(event) => {
                              let nextValue = event.target.value;
                              if (field.type === "number") nextValue = nextValue.replace(/[^0-9.,-]/g, "").slice(0, 160);
                              setUserValues((current) => ({ ...current, [field.key]: nextValue }));
                            }}
                          />
                          {field.suffix ? <span className="text-xs text-muted-foreground">{field.suffix}</span> : null}
                        </div>
                        {value && !valid ? <small className="text-destructive">Проверь значение поля «{field.label}»</small> : null}
                      </label>
                    );
                  })}
                </div>
              ) : null}

              {localPreview ? (
                <div className="overflow-hidden rounded-xl border border-primary/30 bg-primary/10">
                  <img src={localPreview} alt="Ваше фото" className="max-h-56 w-full object-contain" />
                </div>
              ) : null}

              <input
                ref={fileInputRef}
                type="file"
                accept={ACCEPTED_TREND_PHOTOS}
                className="sr-only"
                disabled={genericBusy}
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  event.currentTarget.value = "";
                  void runPhoto(file);
                }}
              />

              <Button disabled={genericBusy} className="min-h-12 w-full" onClick={() => fileInputRef.current?.click()}>
                {phase === "uploading" ? <LoaderCircle className="animate-spin" /> : <ImagePlus />}
                {phaseLabel}
              </Button>

              {uploadedAsset ? (
                <Button
                  disabled={genericBusy || paymentBusy || checkoutBusy || Boolean(balance?.open) || Boolean(uncertainRunKey) || serverRunCheck !== "ready" || serverRuns.length > 0 || !userFieldsReady || !checkout || !checkout.can_run}
                  className="min-h-12 w-full"
                  onClick={() => {
                    if (uploadedAsset) void startTrend(uploadedAsset.asset_id, userValues);
                  }}
                >
                  {phase === "generating" ? <LoaderCircle className="animate-spin" /> : null}
                  {phase === "generating" ? "Генерирую…" : `Создать · ${checkout?.cost_credits ?? "—"} 💋`}
                </Button>
              ) : null}

              {pendingRun && trend ? (
                <div className="grid gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm">
                  <p role="alert">{TREND_RUN_UNCERTAIN_MESSAGE}</p>
                  {pendingRun.trendId > 0 && pendingRun.requestKey ? (
                    <Button type="button" variant="outline"
                      onClick={() => void checkUncertainRun(pendingRun.requestKey, pendingRun.trendId)}>
                      Проверить запуск без нового списания
                    </Button>
                  ) : (
                    <p>Сохранённые данные попытки повреждены или недоступны. Повторный запуск заблокирован; обратись в поддержку.</p>
                  )}
                </div>
              ) : null}

              {personalized && !userFieldsReady ? (
                <p className="text-center text-[10px] text-muted-foreground">Заполни отмеченные поля, затем загрузи фото и нажми «Создать».</p>
              ) : null}

              {error ? <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-xs text-destructive">{error}</div> : null}

              <div className="flex items-start gap-2 rounded-lg border border-border bg-muted/30 p-2 text-[11px] text-muted-foreground">
                <X className="mt-0.5 size-3.5 shrink-0" />
                <p>Модель, скрытый промпт, формат и качество сохраняются из рецепта автора. Для видео можно выбрать доступную длительность.</p>
              </div>
            </div>
        ) : null}
      </Sheet>

      {curatedTrend && viewerId ? <HappyWanCuratedTrend key={`${viewerId}:${curatedTrend.id}:${curatedTrend.restoreFrom || 0}`}
        viewerId={viewerId} id={curatedTrend.id} restoreFrom={curatedTrend.restoreFrom} request={apiJson} miniApp
        onClose={() => setCuratedTrend(null)} onTask={task => {
          setCuratedTrend(null); setSelectedTask(task); setTaskOpen(true);
        }} /> : null}

      <TaskDetailSheet
        task={selectedTask}
        open={taskOpen}
        busy={taskBusy}
        onOpenChange={setTaskOpen}
        onRefresh={(task) => void refreshTask(task)}
        onShare={(task) => void toggleTaskShare(task)}
        onToggleLibrary={(task) => void toggleTaskLibrary(task)}
      />
    </>
  );
}

async function copyTrendLink(trend: TrendPublic): Promise<void> {
  const payload = await apiJson<{ link?: string }>(`/trends/${trend.id}/link`);
  const link = payload.link || "";
  if (!link) throw new Error("Ссылка недоступна");
  await navigator.clipboard.writeText(link);
}

if (typeof window !== "undefined") {
  window.setTimeout(() => ensureTrendRunnerPortal(), 0);
}

export { TrendRunnerPortal, copyTrendLink, openTrendRunner, openTrendRunnerById };
