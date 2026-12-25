import type { StartTarget } from "@/lib/types";

const INIT_DATA_STORAGE_KEY = "apix:telegram-init-data:v2";
// Match the server's seven-day initData limit; the server remains the HMAC authority.
const TELEGRAM_INIT_DATA_MAX_AGE_SECONDS = 7 * 24 * 60 * 60;
const TELEGRAM_INIT_DATA_FUTURE_SKEW_SECONDS = 300;
const START_PARAM_STORAGE_KEY = "apix:start-param:v2";
const DIRECT_START_TARGETS = ["feed", "remix", "prompt", "trend", "task", "profile"] as const;

function webApp(): TelegramWebApp | null {
  return typeof window === "undefined" ? null : window.Telegram?.WebApp ?? null;
}

function paramFromUrl(urlValue: string, key: string): string {
  if (!urlValue) return "";
  try {
    const url = new URL(urlValue, window.location.origin);
    const hash = url.hash.startsWith("#") ? url.hash.slice(1) : url.hash;
    const hashValue = new URLSearchParams(hash).get(key);
    return hashValue || url.searchParams.get(key) || "";
  } catch {
    return "";
  }
}

function directStartTargetFromUrl(urlValue: string): string {
  if (!urlValue) return "";
  try {
    const url = new URL(urlValue, window.location.origin);
    const hash = url.hash.startsWith("#") ? url.hash.slice(1) : url.hash;
    const hashParams = new URLSearchParams(hash);
    for (const kind of DIRECT_START_TARGETS) {
      const value = (url.searchParams.get(kind) || hashParams.get(kind) || "").trim();
      if (value) return `${kind}_${value}`;
    }
  } catch {
    return "";
  }
  return "";
}

function storedValue(key: string): string {
  try {
    return window.sessionStorage.getItem(key) || "";
  } catch {
    return "";
  }
}

function storeValue(key: string, value: string): void {
  if (!value) return;
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // Some Telegram WebViews can disable sessionStorage. Auth still works in-memory.
  }
}

/** An early UX filter, never a replacement for server-side Telegram HMAC verification. */
export function telegramInitDataIsFresh(value: string, nowSeconds = Math.floor(Date.now() / 1000)): boolean {
  if (!value.trim()) return false;
  const rawDate = new URLSearchParams(value).get("auth_date");
  if (!rawDate || !/^\d+$/.test(rawDate)) return false;
  const issuedAt = Number(rawDate);
  return Number.isSafeInteger(issuedAt)
    && issuedAt > 0
    && issuedAt <= nowSeconds + TELEGRAM_INIT_DATA_FUTURE_SKEW_SECONDS
    && nowSeconds - issuedAt <= TELEGRAM_INIT_DATA_MAX_AGE_SECONDS;
}

export function readTelegramInitData(): string {
  if (typeof window === "undefined") return "";
  const current = window.location.href;
  const early = window.__APIX_EARLY_URL__ || "";
  // The live Telegram SDK wins over a copied URL or previous WebView session.
  // Never let a stale cached value short-circuit waitForTelegramInitData().
  const candidates = [
    webApp()?.initData || "",
    paramFromUrl(current, "tgWebAppData"),
    paramFromUrl(early, "tgWebAppData"),
    storedValue(INIT_DATA_STORAGE_KEY),
  ];
  const result = candidates.find((value) => telegramInitDataIsFresh(value))?.trim() || "";
  if (result) {
    storeValue(INIT_DATA_STORAGE_KEY, result);
  } else {
    try { window.sessionStorage.removeItem(INIT_DATA_STORAGE_KEY); } catch { /* Storage is optional. */ }
  }
  return result;
}

export async function waitForTelegramInitData(timeoutMs = 8_000): Promise<string> {
  const startedAt = Date.now();
  do {
    const value = readTelegramInitData();
    if (value) return value;
    if (Date.now() - startedAt >= timeoutMs) return "";
    await new Promise((resolve) => window.setTimeout(resolve, 100));
  } while (Date.now() - startedAt <= timeoutMs);
  return "";
}

export function readStartParam(): string {
  if (typeof window === "undefined") return "";
  const current = window.location.href;
  const early = window.__APIX_EARLY_URL__ || "";
  const candidates = [
    // Public APIX links use /app?feed=<id> (and the same shape for other targets).
    // They must outrank sessionStorage, otherwise opening a second shared work in the
    // same Telegram WebView can resurrect the previously opened feed id.
    directStartTargetFromUrl(current),
    paramFromUrl(current, "tgWebAppStartParam"),
    new URL(current).searchParams.get("startapp") || "",
    webApp()?.initDataUnsafe?.start_param || "",
    directStartTargetFromUrl(early),
    paramFromUrl(early, "tgWebAppStartParam"),
    storedValue(START_PARAM_STORAGE_KEY),
  ];
  const result = candidates.find((value) => value.trim())?.trim() || "";
  storeValue(START_PARAM_STORAGE_KEY, result);
  return result;
}

export function parseStartTarget(rawValue: string): StartTarget | null {
  const value = String(rawValue || "").trim();
  if (!value) return null;
  const compound = /^remix_([1-9][0-9]{0,17})__ref_([A-Za-z0-9_-]{1,32})$/.exec(value);
  if (compound) return { kind: "remix", value: compound[1] };
  const separator = value.indexOf("_");
  if (separator < 1) return null;
  const kind = value.slice(0, separator) as StartTarget["kind"];
  const targetValue = value.slice(separator + 1).trim();
  // trend_* deep links are handled by TrendRunnerPortal so the legacy App flow
  // cannot route users into the full generation form with leaked settings.
  if (!targetValue || !["ref", "profile", "feed", "remix", "prompt", "task"].includes(kind)) {
    return null;
  }
  return { kind, value: targetValue };
}

function bestEffort(action: () => void): void {
  try { action(); } catch { /* Unsupported Telegram capabilities must not block the app. */ }
}

const fullscreenAttempted = new WeakSet<TelegramWebApp>();

export function configureTelegramWebApp(): () => void {
  const app = webApp();
  bestEffort(() => app?.ready?.());
  bestEffort(() => app?.expand?.());
  const scheme = app?.colorScheme || "dark";
  document.documentElement.classList.toggle("dark", scheme !== "light");
  if (!app) return () => {};
  const style = document.documentElement.style;
  const previous = new Map<string, string>();
  const syncInsets = () => {
    for (const [prefix, insets] of [["safe", app.safeAreaInset], ["content-safe", app.contentSafeAreaInset]] as const) {
      for (const edge of ["top", "right", "bottom", "left"] as const) {
        const key = `--tg-${prefix}-area-inset-${edge}`;
        if (!previous.has(key)) previous.set(key, style.getPropertyValue(key));
        const value = insets?.[edge];
        style.setProperty(key, `${typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : 0}px`);
      }
    }
  };
  syncInsets();
  const events: TelegramWebAppEvent[] = ["safeAreaChanged", "contentSafeAreaChanged", "viewportChanged", "fullscreenChanged", "fullscreenFailed"];
  for (const event of events) bestEffort(() => app.onEvent?.(event, syncInsets));
  bestEffort(() => {
    const supported = app.isVersionAtLeast ? app.isVersionAtLeast("8.0") : Number(app.version?.split(".")[0]) >= 8;
    if (supported && app.requestFullscreen && !fullscreenAttempted.has(app)) {
      fullscreenAttempted.add(app);
      if (!app.isFullscreen) app.requestFullscreen();
    }
  });
  // Events only synchronize geometry. A user leaving fullscreen is never forced back.
  return () => {
    for (const event of events) bestEffort(() => app.offEvent?.(event, syncInsets));
    for (const [key, value] of previous) {
      if (value) style.setProperty(key, value); else style.removeProperty(key);
    }
  };
}

export function configureStudioChrome(): () => void {
  const app = webApp();
  if (!app) return () => {};
  const previous = [app.headerColor, app.backgroundColor, app.bottomBarColor];
  const setters = [app.setHeaderColor, app.setBackgroundColor, app.setBottomBarColor];
  setters.forEach(set => bestEffort(() => set?.call(app, "#000000")));
  return () => setters.forEach((set, index) => {
    const color = previous[index];
    if (color) bestEffort(() => set?.call(app, color));
  });
}

export function telegramUserName(): string {
  const user = webApp()?.initDataUnsafe?.user;
  return [user?.first_name, user?.last_name].filter(Boolean).join(" ").trim();
}

export function haptic(type: "light" | "medium" | "heavy" = "light"): void {
  webApp()?.HapticFeedback?.impactOccurred?.(type);
}

export function notifyHaptic(type: "error" | "success" | "warning"): void {
  webApp()?.HapticFeedback?.notificationOccurred?.(type);
}

export function openExternalUrl(value: string): void {
  if (!value) return;
  const app = webApp();
  if (value.startsWith("https://t.me/") && app?.openTelegramLink) {
    app.openTelegramLink(value);
    return;
  }
  if (app?.openLink) {
    app.openLink(value);
    return;
  }
  window.open(value, "_blank", "noopener,noreferrer");
}

export function openTelegramInvoice(url: string, callback?: (status: string) => void): void {
  const app = webApp();
  if (app?.openInvoice) {
    app.openInvoice(url, callback);
    return;
  }
  openExternalUrl(url);
}

function telegramBotBase(username: string): string {
  const name = username.replace(/^@/, "");
  return /^[A-Za-z0-9_]{3,32}$/.test(name) ? `https://t.me/${name}` : "";
}

export function channelShareLink(username: string, generationId: number): string {
  const base = telegramBotBase(username);
  return base && Number.isSafeInteger(generationId) && generationId > 0
    ? `${base}?start=sharefeed_${generationId}` : "";
}

export function registrationBotLink(username: string, rawValue: string): string {
  const base = telegramBotBase(username);
  if (!base) return "";
  const compound = /^remix_([1-9][0-9]{0,17})__ref_([A-Za-z0-9_-]{1,32})$/.exec(rawValue);
  if (compound) return `${base}?start=ref_${compound[2]}__feed_${compound[1]}`;
  const target = /^(?:remix|feed)_([1-9][0-9]{0,17})$/.exec(rawValue);
  return target ? `${base}?start=feed_${target[1]}` : base;
}
