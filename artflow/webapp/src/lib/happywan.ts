export const HAPPYWAN = "happywan";
export const HAPPYWAN_PROMPT_MAX_CHARS = 20_000;
export function happyWanPromptLength(prompt: string): number {
  return Array.from(prompt).length;
}
export function happyWanPromptTooLong(prompt: string): boolean {
  return happyWanPromptLength(prompt) > HAPPYWAN_PROMPT_MAX_CHARS;
}
export const happyWanDuration = { min: 2, max: 45, presets: [5, 10, 15, 20, 30, 45] } as const;
export const happyWanResolutions = ["480p", "720p", "1080p"] as const;
export const happyWanRatios = ["adaptive", "1:1", "16:9", "9:16", "4:3", "3:4", "21:9"] as const;
// Match the backend audio extensions explicitly; iOS file pickers can misclassify audio/*.
export const happyWanAudioAccept = ".wav,.mp3,.m4a,.aac,.flac,.ogg,.oga,.opus";

export const happyWanSlots = { image_urls: 50, video_urls: 10, audio_urls: 10 } as const;

export type HappyWanSlot = keyof typeof happyWanSlots;
export type HappyWanScenario = "text" | "reference" | "edit";
export interface HappyWanOptions {
  scenario: HappyWanScenario;
  duration: number;
  resolution: typeof happyWanResolutions[number];
  aspect_ratio: typeof happyWanRatios[number];
  generate_audio: boolean;
  image_urls: string[];
  video_urls: string[];
  audio_urls: string[];
}

export function singleHappyWanPhoto(task: {
  gen_type: string; status: string; result_url?: string | null; result_urls?: string[];
}): string | undefined {
  if (task.gen_type !== "image" || !["done", "completed"].includes(task.status)) return;
  const urls = new Set([task.result_url, ...(task.result_urls || [])].filter(Boolean));
  if (urls.size === 1) return [...urls][0] || undefined;
}

export function defaultHappyWan(): HappyWanOptions {
  return {
    scenario: "text", duration: 5, resolution: "720p", aspect_ratio: "adaptive",
    generate_audio: true, image_urls: [], video_urls: [], audio_urls: [],
  };
}

export function decodeHappyWan(raw: unknown): HappyWanOptions | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return;
  const item = raw as HappyWanOptions;
  if (!["text", "reference", "edit"].includes(item.scenario)
    || !happyWanResolutions.includes(item.resolution) || !happyWanRatios.includes(item.aspect_ratio)
    || typeof item.generate_audio !== "boolean" || !Number.isInteger(item.duration)
    || item.duration < happyWanDuration.min || item.duration > happyWanDuration.max) return;
  const draft = { ...defaultHappyWan(), scenario: item.scenario, duration: item.duration, resolution: item.resolution,
    aspect_ratio: item.aspect_ratio, generate_audio: item.generate_audio };
  for (const field of Object.keys(happyWanSlots) as HappyWanSlot[]) {
    const urls = item[field];
    if (!Array.isArray(urls) || urls.length > happyWanSlots[field]
      || urls.some(url => typeof url !== "string" || url.length > 2048 || !(url.startsWith("https://") || /^\/api\/v1\/media\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(url)))) return;
    draft[field] = [...urls];
  }
  return draft;
}

export type HappyWanPrice = { cost_credits: number; billable_seconds: number; can_run: boolean; is_reserve?: boolean };

export function hasHappyWanPrice(quote: HappyWanPrice | null | undefined): quote is HappyWanPrice {
  return Boolean(quote && Number.isFinite(quote.cost_credits) && quote.cost_credits > 0
    && Number.isFinite(quote.billable_seconds) && quote.billable_seconds > 0 && typeof quote.can_run === "boolean");
}

export function acceptsHappyWanPrice(shown: number | undefined, current: HappyWanPrice): boolean {
  return hasHappyWanPrice(current) && current.can_run && typeof shown === "number"
    && Number.isFinite(shown) && current.cost_credits <= shown;
}

export function happyWanMissingAssets(options: HappyWanOptions): boolean {
  return options.scenario === "edit" ? options.video_urls.length === 0
    : options.scenario === "reference" && options.image_urls.length + options.video_urls.length + options.audio_urls.length === 0;
}

export function happyWanBody(value?: HappyWanOptions): Record<string, unknown> {
  const options = decodeHappyWan(value) || defaultHappyWan();
  if (options.scenario === "text") {
    return { ...options, image_urls: [], video_urls: [], audio_urls: [] };
  }
  if (options.scenario === "edit") {
    const { duration: _duration, aspect_ratio: _ratio, ...edit } = options;
    return edit;
  }
  return options as unknown as Record<string, unknown>;
}
