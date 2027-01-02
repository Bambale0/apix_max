import type { StartTarget } from "@/lib/types";

const MAX_INIT_DATA_MAX_AGE_SECONDS = 3600;
const MAX_INIT_DATA_FUTURE_SKEW_SECONDS = 60;
const TARGETS = ["feed", "feedview", "remix", "prompt", "trend", "trendview", "task", "profile"] as const;

export function maxBridge(): MaxWebApp | undefined {
  return typeof window === "undefined" ? undefined : window.WebApp;
}

// Only an early UX check. The backend verifies the original bytes with the MAX bot token.
export function maxInitDataIsFresh(raw: string, now = Math.floor(Date.now() / 1000)): boolean {
  if (!raw || raw.length > 16384) return false;
  const fields = new URLSearchParams(raw);
  if (new Set(fields.keys()).size !== Array.from(fields.keys()).length) return false;
  const date = fields.get("auth_date");
  if (!date || !/^\d+$/.test(date)) return false;
  const issued = Number(date);
  return Number.isSafeInteger(issued) && issued > 0 && issued <= now + MAX_INIT_DATA_FUTURE_SKEW_SECONDS && now - issued <= MAX_INIT_DATA_MAX_AGE_SECONDS;
}

export function readMaxInitData(): string {
  if (typeof window === "undefined") return "";
  const live = maxBridge()?.initData;
  // Do not fall back to another identity if the SDK provides invalid/stale data.
  if (live) return maxInitDataIsFresh(live) ? live : "";
  for (const address of [window.location.href, window.__APIX_EARLY_URL__ || ""]) {
    if (!address) continue;
    try {
      const fragment = new URLSearchParams(new URL(address).hash.slice(1));
      if (fragment.getAll("WebAppData").length !== 1) continue;
      const raw = fragment.get("WebAppData") || "";
      if (maxInitDataIsFresh(raw)) return raw;
    } catch { /* Invalid URL cannot authenticate. */ }
  }
  return "";
}

export async function waitForMaxInitData(timeoutMs = 8000): Promise<string> {
  const end = Date.now() + timeoutMs;
  do {
    const raw = readMaxInitData();
    if (raw) return raw;
    if (Date.now() >= end) return "";
    await new Promise(resolve => window.setTimeout(resolve, 100));
  } while (true);
}

export function readStartParam(): string {
  if (typeof window === "undefined") return "";
  const signedStart = new URLSearchParams(readMaxInitData()).get("start_param");
  if (signedStart) return signedStart;
  // Direct links are navigation hints only, never authority or an identity.
  const current = new URL(window.location.href);
  for (const target of TARGETS) {
    const value = current.searchParams.get(target) || "";
    if (/^[A-Za-z0-9_-]{1,120}$/.test(value)) return target + "_" + value;
  }
  return current.searchParams.get("startapp") || "";
}

export function parseStartTarget(rawValue: string): StartTarget | null {
  const value = String(rawValue || "").trim();
  const compound = /^remix_([1-9][0-9]{0,17})__ref_([A-Za-z0-9_-]{1,32})$/.exec(value);
  if (compound) return { kind: "remix", value: compound[1] };
  const checkout = /^checkout_([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/.exec(value);
  if(checkout)return {kind:"checkout",value:checkout[1]};
  const payment = /^payment_(lava|tbank)_([A-Za-z0-9_-]{1,64})$/.exec(value);
  if (payment) return {kind:"payment",value:payment[1]+"_"+payment[2]};
  const section = /^section_(feed|trends|library|settings|studio|owner|pinterest|payment|commonfeed)$/.exec(value);
  if (section) return { kind: "section", value: section[1] };
  if(value.startsWith("feedview_")||value.startsWith("trendview_")){const match=/^(feedview|trendview)_([1-9][0-9]{0,15})$/.exec(value);return match&&Number.isSafeInteger(Number(match[2]))?{kind:match[1] as "feedview"|"trendview",value:match[2]}:null;}
  const separator = value.indexOf("_");
  if (separator < 1) return null;
  const kind = value.slice(0, separator) as StartTarget["kind"];
  const targetValue = value.slice(separator + 1);
  if (!/^[A-Za-z0-9_-]{1,120}$/.test(targetValue) || !["ref", "profile", "feed", "feedview", "remix", "prompt", "task", "trend"].includes(kind)) return null;
  return { kind, value: targetValue };
}

// MAX doesn't document Telegram fullscreen or inset events. Keep the existing CSS
// safe-area fallbacks and let the actual MAX viewport resize normally.
export function configureMaxWebApp(): () => void {
  document.documentElement.classList.toggle("dark", !window.matchMedia("(prefers-color-scheme: light)").matches);
  return () => {};
}

export function configureStudioChrome(): () => void { return () => {}; }

function ignoreBridgeFailure(action: () => unknown): void {
  try { void Promise.resolve(action()).catch(() => undefined); } catch { /* Optional UX capability. */ }
}

export function haptic(type: "light" | "medium" | "heavy" = "light"): void {
  ignoreBridgeFailure(() => maxBridge()?.HapticFeedback?.impactOccurred?.(type));
}

export function notifyHaptic(type: "error" | "success" | "warning"): void {
  ignoreBridgeFailure(() => maxBridge()?.HapticFeedback?.notificationOccurred?.(type));
}

export function openExternalUrl(value: string): void {
  let link: URL;
  try { link = new URL(value); } catch { return; }
  if (link.protocol !== "https:" || link.username || link.password || link.hostname === "t.me" || link.hostname === "telegram.me") return;
  const app = maxBridge();
  if (link.hostname === "max.ru" && app?.openMaxLink) app.openMaxLink(link.href);
  else if (app?.openLink) app.openLink(link.href);
  else window.open(link.href, "_blank", "noopener,noreferrer");
}

function maxBotBase(username: string): string {
  const name = username.replace(/^@/, "");
  return /^[A-Za-z0-9_]{3,64}$/.test(name) ? "https://max.ru/" + name : "";
}

export function channelShareLink(username: string, generationId: number): string {
  const base = maxBotBase(username);
  return base && Number.isSafeInteger(generationId) && generationId > 0
    ? base + "?startapp=feed_" + generationId : "";
}

export function registrationBotLink(username: string, rawValue: string): string {
  const base = maxBotBase(username);
  if (!base) return "";
  return /^[A-Za-z0-9_-]{1,120}$/.test(rawValue) ? base + "?startapp=" + encodeURIComponent(rawValue) : base;
}
