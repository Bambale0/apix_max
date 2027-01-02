import type { NativeInput, NativeKind, NativeQuote, NativeRepeatInput, NativeRepeatPlan } from "@/lib/max-generation";
import { openFeedRemixRunner } from "@/features/feed-remix-runner";
import type {
  AppLanguage,
  AdminTrendCategory,
  AdminTrendCategoryCatalog,
  AssistantMessage,
  BootstrapData,
  FeedItem,
  GenerationTask,
  ModelInfo,
  PaymentPlan,
  PhotoPromptResult,
  VideoPromptResult,
  PreparedTrend,
  ReferralStats,
  ReferralWithdrawal,
  TrendItem,
  TrendCategoryItemsPage,
  TrendCategoryPage,
  UserProfile,
} from "@/lib/types";
import { parseStartTarget, readStartParam, readMaxInitData } from "@/lib/max";
import { asArray, asRecord } from "@/lib/utils";
import { attachmentName } from "@/lib/download";

const API_BASE = "/api/v1";
export const HISTORY_PAGE_SIZE = 100;
// Bootstrap must never hang the loading screen: even if a proxy strips
// `offset` (or rows shift under paging), stop after this many pages and
// keep whatever was already accumulated.
export const MAX_HISTORY_PAGES = 100;
export const MAX_HISTORY_ITEMS = HISTORY_PAGE_SIZE * MAX_HISTORY_PAGES;
// Feed media filters are client-side. Keep one server page large enough that
// selecting "Видео" does not dead-end just because the first small page was all images.
// React still mounts works in batches, so this does not multiply the live DOM size.
export const FEED_PAGE_SIZE = 96;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(message: string, status: number, code = "API_ERROR", details: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function readApiError(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  const record = asRecord(payload);
  const nestedError = asRecord(record.error);
  const detail = record.detail;
  const message =
    (typeof nestedError.message === "string" && nestedError.message) ||
    (typeof record.error === "string" && record.error) ||
    (typeof detail === "string" && detail) ||
    (typeof record.message === "string" && record.message) ||
    `Ошибка API ${response.status}`;
  const code =
    (typeof nestedError.code === "string" && nestedError.code) ||
    (typeof record.code === "string" && record.code) ||
    "API_ERROR";
  return new ApiError(message, response.status, code, asRecord(nestedError.details));
}

function settledValue<T>(result: PromiseSettledResult<T>, fallback: T): T {
  return result.status === "fulfilled" ? result.value : fallback;
}

function remixBodyMedia(body: Record<string, unknown>): string {
  const sourceImage = body.source_image_url;
  if (typeof sourceImage === "string" && sourceImage) return sourceImage;
  const imageUrl = body.image_url;
  if (typeof imageUrl === "string" && imageUrl) return imageUrl;
  const refs = body.reference_urls;
  if (Array.isArray(refs)) {
    const first = refs.find((item) => typeof item === "string" && item);
    if (typeof first === "string") return first;
  }
  return "";
}

function mediaLooksVideo(url: string): boolean {
  return /\.(mp4|webm|mov|m4v)(\?|$)/i.test(url);
}

function stringArray(value: unknown): string[] {
  return asArray<unknown>(value)
    .map((item) => String(item || "").trim())
    .filter(Boolean);
}

function finiteNumber(value: unknown, fallback = 0): number {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : fallback;
}

function feedItemFromPublicPayload(payload: unknown): FeedItem | null {
  const root = asRecord(payload);
  const nested = asRecord(root.data);
  const item = Object.keys(nested).length ? nested : root;
  const id = Number(item.id);
  if (!Number.isInteger(id) || id <= 0) return null;

  const resultUrls = stringArray(item.result_urls);
  const previewUrls = stringArray(item.preview_urls);
  const resultUrl = String(item.result_url || resultUrls[0] || "").trim();
  const previewUrl = String(item.preview_url || previewUrls[0] || resultUrl).trim();
  const promptVisibility = String(item.prompt_visibility || "").toLowerCase();

  return {
    id,
    native_generation: item.native_generation===true,
    repeat_available: typeof item.repeat_available==="boolean"?item.repeat_available:undefined,
    model: String(item.model || ""),
    gen_type: String(item.gen_type || item.type || ""),
    source_has_video_reference: typeof item.source_has_video_reference === "boolean" ? item.source_has_video_reference : null,
    source_required_photo_count: typeof item.source_required_photo_count === "number" ? item.source_required_photo_count : null,
    source_image_recipe_available: item.source_image_recipe_available === true,
    source_image_recipe_available_for_nano21: item.source_image_recipe_available_for_nano21 === true,
    original_image_quality: typeof item.original_image_quality === "string" ? item.original_image_quality : null,
    original_duration: typeof item.original_duration === "number" ? item.original_duration : null,
    original_aspect_ratio: typeof item.original_aspect_ratio === "string" ? item.original_aspect_ratio : null,
    original_resolution: typeof item.original_resolution === "string" ? item.original_resolution : null,
    original_grok_mode: typeof item.original_grok_mode === "string" ? item.original_grok_mode : null,
    prompt: typeof item.prompt === "string" ? item.prompt : "",
    prompt_hidden: item.prompt_hidden === true || promptVisibility === "hidden",
    result_url: resultUrl || undefined,
    result_urls: resultUrls.length ? resultUrls : (resultUrl ? [resultUrl] : []),
    preview_url: previewUrl || undefined,
    preview_urls: previewUrls.length ? previewUrls : (previewUrl ? [previewUrl] : []),
    likes_count: finiteNumber(item.likes_count ?? item.likes),
    shares_count: finiteNumber(item.shares_count ?? item.shares),
    remixes: finiteNumber(item.remixes ?? item.remix_count),
    aspect_ratio: typeof item.aspect_ratio === "string" ? item.aspect_ratio : null,
    author: typeof item.author === "string" ? item.author : "Автор",
    author_photo_url: typeof item.author_photo_url === "string" ? item.author_photo_url : null,
    is_mine: item.is_mine === true,
  };
}

export class MiniAppApi {
  private nativeMediaEnabled = false;
  constructor(private readonly initData: string) {}

  // Re-read credentials at request time: this client can outlive a Telegram SDK session.
  // Never revive an expired initData captured in the constructor.
  private currentInitData(): string {
    // SSR/test callers have no Telegram WebView; browsers must never revive stale credentials.
    if (typeof window === "undefined") return this.initData;
    return readMaxInitData();
  }

  quoteNative(kind: NativeKind, input: NativeInput, signal?: AbortSignal): Promise<NativeQuote> {
    return this.request(`/generate/${kind}/quote`, {method:"POST",body:JSON.stringify(input),redirect:"error",cache:"no-store"},signal);
  }
  private async lookupNative(key: string,auth: string): Promise<GenerationTask|null> {
    const c=new AbortController();const timer=window.setTimeout(()=>c.abort(),15000);
    try {if(!auth||auth!==this.currentInitData())throw new Error("Сессия MAX изменилась.");return await this.request<GenerationTask>(`/generation-intents/${key}`,{redirect:"error",cache:"no-store"},c.signal);} catch(e){if(e instanceof ApiError&&e.status===404)return null;throw e;}finally{window.clearTimeout(timer);}
  }
  async recoverNative(kind: NativeKind, actor: number): Promise<GenerationTask|null> {
    const auth=this.currentInitData();
    const {recoverNativeIntent}=await import("@/lib/max-generation");
    return recoverNativeIntent(actor,kind,key=>this.lookupNative(key,auth));
  }
  async submitNative(kind: NativeKind, actor: number, input: NativeInput, quote: NativeQuote): Promise<GenerationTask> {
    const auth=this.currentInitData();
    const {submitNativeIntent}=await import("@/lib/max-generation");
    return submitNativeIntent(actor,kind,input,quote,{
      lookup: key=>this.lookupNative(key,auth),
      submit: async body=>{const c=new AbortController();const timer=window.setTimeout(()=>c.abort(),20000);try{if(!auth||auth!==this.currentInitData())throw new Error("Сессия MAX изменилась.");return await this.request<GenerationTask>(`/generate/${kind}`, {method:"POST",body:JSON.stringify(body),redirect:"error",cache:"no-store"},c.signal);}finally{window.clearTimeout(timer);}},
    });
  }
  repeatPlan(sourceId:number,signal?:AbortSignal,scenario:"repeat"|"trend"="repeat"):Promise<NativeRepeatPlan> {
    return this.request(scenario==="trend"?`/trends/${sourceId}/native-plan`:`/feed/${sourceId}/repeat-plan`,{redirect:"error",cache:"no-store"},signal);
  }
  quoteNativeRepeat(input:NativeRepeatInput,signal?:AbortSignal,scenario:"repeat"|"trend"="repeat"):Promise<NativeQuote> {
    const {source_id,...body}=input;
    return this.request(scenario==="trend"?`/trends/${source_id}/native-quote`:`/feed/${source_id}/repeat-quote`,{method:"POST",body:JSON.stringify(body),redirect:"error",cache:"no-store"},signal);
  }
  async recoverNativeRepeat(actor:number,scenario:"repeat"|"trend"="repeat"):Promise<GenerationTask|null>{
    const auth=this.currentInitData();
    const {recoverNativeIntent}=await import("@/lib/max-generation");
    return recoverNativeIntent(actor,scenario,key=>this.lookupNative(key,auth));
  }
  async submitNativeRepeat(actor:number,input:NativeRepeatInput,quote:NativeQuote,scenario:"repeat"|"trend"="repeat"):Promise<GenerationTask>{
    const auth=this.currentInitData();
    const {submitNativeIntent}=await import("@/lib/max-generation");
    return submitNativeIntent(actor,scenario,input,quote,{
      lookup:key=>this.lookupNative(key,auth),
      submit:async({source_id,...body})=>{
        if(!auth||auth!==this.currentInitData())throw new Error("Сессия MAX изменилась.");
        const c=new AbortController();const timer=window.setTimeout(()=>c.abort(),20000);
        try{return await this.request<GenerationTask>(scenario==="trend"?`/trends/${source_id}/native-run`:`/feed/${source_id}/repeat`,{method:"POST",body:JSON.stringify(body),redirect:"error",cache:"no-store"},c.signal);}
        finally{window.clearTimeout(timer);}
      }
    });
  }
  enableNativeMedia(models: ModelInfo[]):void { this.nativeMediaEnabled=models.some(model=>model.native_generation===true); }

  async downloadGeneration(id: number, signal?: AbortSignal): Promise<{ blob: Blob; filename: string }> {
    const response = await fetch(`/api/web/generations/${id}/download`, { signal, credentials: "same-origin", redirect:"error",cache:"no-store", headers: { "X-Max-Init-Data": this.currentInitData() } });
    if (!response.ok) throw await readApiError(response);
    const contentType = response.headers.get("Content-Type") || "";
    if (/text\/html|application\/json/i.test(contentType)) throw new Error("Сервер не вернул файл. Обновите результат и попробуйте снова.");
    const blob = await response.blob();
    if (!blob.size) throw new Error("Получен пустой файл. Повторите скачивание позже.");
    return { blob, filename: attachmentName(response.headers.get("Content-Disposition"), id) };
  }

  async requestWeb<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
    const response = await fetch(`/api/web${path}`, {
      ...init, signal: signal ?? init.signal, credentials: "same-origin",
      headers: { ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        "X-Max-Init-Data": this.currentInitData(), ...(init.headers || {}) },
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    return ("data" in payload ? payload.data : payload) as T;
  }

  async uploadSeedanceAudio(file: File): Promise<string> {
    const form = new FormData();
    form.append("file", file);
    const result = await this.requestWeb<{ url: string }>("/seedance25/upload-reference", { method: "POST", body: form });
    if (!result.url) throw new Error("Сервер не подтвердил загрузку аудио.");
    return result.url;
  }

  async seedanceRecipe(id: number): Promise<{
    prompt: string; image_urls: string[]; video_urls: string[]; audio_ids: string[];
    control_ids?: string[];
    duration?: number; aspect_ratio?: string; resolution?: string;
  }> {
    return this.requestWeb(`/seedance25/recipe/${id}`);
  }

  async request<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
    const isForm = init.body instanceof FormData;
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: signal ?? init.signal,
      headers: {
        ...(isForm ? {} : { "Content-Type": "application/json" }),
        "X-Max-Init-Data": this.currentInitData(),
        ...(init.headers || {}),
      },
    });
    if (!response.ok) throw await readApiError(response);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async getPublicFeedItem(id: number, signal?: AbortSignal): Promise<FeedItem> {
    // Shared links must use the same owned preview routes as ordinary cards.
    const item = feedItemFromPublicPayload(await this.request<unknown>(`/feed/${id}`, {}, signal));
    if (!item || item.id!==id) throw new ApiError("Работа ленты не найдена", 404, "FEED_ITEM_NOT_FOUND");
    return item;
  }

  async getHistory(signal?: AbortSignal): Promise<GenerationTask[]> {
    const history: GenerationTask[] = [];
    const seen = new Set<number>();

    for (let pageIndex = 0; pageIndex < MAX_HISTORY_PAGES; pageIndex += 1) {
      const offset = pageIndex * HISTORY_PAGE_SIZE;
      let pageItems: GenerationTask[];
      try {
        pageItems = asArray<GenerationTask>(
          await this.request<unknown>(`/history?limit=${HISTORY_PAGE_SIZE}&offset=${offset}`, {}, signal),
        );
      } catch (error) {
        // Keep partial history instead of wiping the profile: a transient
        // failure on page N must not discard the N-1 pages already loaded.
        if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) throw error;
        if (pageIndex === 0) throw error;
        console.warn("Mini App history page failed, keeping partial history", offset, error);
        break;
      }
      let added = 0;
      for (const task of pageItems) {
        if (seen.has(task.id)) continue;
        seen.add(task.id);
        history.push(task);
        added += 1;
      }
      if (pageItems.length < HISTORY_PAGE_SIZE) break;
      // Backend ignores offset (deploy skew / proxy strips query) or rows
      // churned under us: same ids forever. Stop instead of hammering /history.
      if (added === 0) break;
    }

    return history.slice(0, MAX_HISTORY_ITEMS);
  }

  async bootstrap(signal?: AbortSignal): Promise<BootstrapData> {
    const [userResult, imageResult, videoResult, historyResult, feedResult, trendsResult, plansResult, paymentMethodsResult, paymentOptionsResult] =
      await Promise.allSettled([
        this.request<UserProfile>("/me", {}, signal),
        this.request<unknown>("/models/image", {}, signal),
        this.request<unknown>("/models/video", {}, signal),
        this.getHistory(signal),
        this.request<unknown>(`/feed?source=recent&limit=${FEED_PAGE_SIZE}`, {}, signal),
        this.request<unknown>("/trends?limit=32", {}, signal),
        this.request<unknown>("/plans", {}, signal),
        this.request<unknown>("/payment-methods", {}, signal),
        this.request<unknown>("/payment-options", {}, signal),
      ]);

    if (userResult.status === "rejected") throw userResult.reason;

    let feed = asArray<FeedItem>(settledValue(feedResult, []));
    const startTarget = parseStartTarget(readStartParam());
    if ((startTarget?.kind === "feed" || startTarget?.kind === "feedview" || startTarget?.kind === "remix") && /^\d+$/.test(startTarget.value)) {
      const requestedFeedId = Number(startTarget.value);
      const alreadyLoaded = feed.find((item) => item.id === requestedFeedId);
      if (alreadyLoaded) {
        // A shared link must deterministically open its own work, not whichever
        // recent video happened to be first in the feed response.
        feed = [alreadyLoaded, ...feed.filter((item) => item.id !== requestedFeedId)];
      } else {
        try {
          const exactItem = await this.getPublicFeedItem(requestedFeedId, signal);
          feed = [exactItem, ...feed.filter((item) => item.id !== exactItem.id)];
        } catch (error) {
          // Keep the rest of Mini App usable if an old/deleted public link is opened.
          console.warn("Unable to hydrate shared feed item", requestedFeedId, error);
        }
      }
    }

    return {
      user: userResult.value,
      imageModels: asArray<ModelInfo>(settledValue(imageResult, [])),
      videoModels: asArray<ModelInfo>(settledValue(videoResult, [])),
      recentTasks: settledValue(historyResult, []),
      historyUnavailable: historyResult.status === "rejected",
      feed,
      trends: asArray<TrendItem>(settledValue(trendsResult, [])),
      paymentPlans: asArray<PaymentPlan>(settledValue(plansResult, [])),
      paymentMethods: stringArray(settledValue(paymentMethodsResult, [])),
      lavaPlanKeys: stringArray(asRecord(settledValue(paymentOptionsResult, {})).lava_plan_keys),
    };
  }

  async refreshCore(signal?: AbortSignal): Promise<{ user: UserProfile; recentTasks: GenerationTask[] }> {
    const [user, history] = await Promise.all([
      this.request<UserProfile>("/me", {}, signal),
      this.request<unknown>(`/history?limit=${HISTORY_PAGE_SIZE}&offset=0`, {}, signal),
    ]);
    return { user, recentTasks: asArray<GenerationTask>(history) };
  }

  getGeneration(id: number, signal?: AbortSignal): Promise<GenerationTask> {
    return this.request<GenerationTask>(`/generations/${id}`, {}, signal);
  }

  async getRecentHistory(signal?: AbortSignal): Promise<GenerationTask[]> {
    return asArray<GenerationTask>(await this.request<unknown>(`/history?limit=${HISTORY_PAGE_SIZE}&offset=0`, {}, signal));
  }

  createImage(body: Record<string, unknown>): Promise<GenerationTask> {
    return this.request<GenerationTask>("/generate/image", {
      method: "POST",
      body: JSON.stringify(body),
    });
  }

  createVideo(body: Record<string, unknown>): Promise<GenerationTask> {
    return this.request<GenerationTask>("/generate/video", {
      method: "POST",
      body: JSON.stringify(body),
    });
  }

  quoteVideo(body: Record<string, unknown>, signal?: AbortSignal): Promise<{
    cost_credits: number;
    balance_credits: number;
    can_run: boolean;
    output_seconds: number | null;
    is_reserve?: boolean;
    reference_seconds: number;
    billable_seconds: number;
    rate_credits_per_second?: number | null;
  }> {
    return this.request("/generate/video/quote", {
      method: "POST",
      body: JSON.stringify(body),
    }, signal);
  }

  async checkReferenceAvailability(url: string, signal?: AbortSignal): Promise<unknown> {
    const response = await fetch("/api/web/upload-media/check", {
      method: "POST", cache: "no-store", signal,
      headers: { "Content-Type": "application/json", "X-Max-Init-Data": this.currentInitData() },
      body: JSON.stringify({ url }),
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    return payload.data || payload;
  }

  async getPhotoUploadPolicy(signal?: AbortSignal): Promise<unknown> {
    const response = await fetch("/api/web/upload-media/policy", {
      cache: "no-store", signal, headers: { "X-Max-Init-Data": this.currentInitData() },
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    return payload.data || payload;
  }

  async uploadHappyWanAsset(file: File, ownerId: number, signal: AbortSignal): Promise<{ url: string; kind: string }> {
    const form = new FormData();
    form.append("file", file);
    form.append("owner_id", String(ownerId));
    const response = await fetch("/api/web/happywan/assets", {
      method: "POST", body: form, signal, headers: { "X-Max-Init-Data": this.currentInitData() },
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    const data = asRecord(payload.data || payload);
    if (typeof data.url !== "string" || typeof data.kind !== "string") throw new Error("Сервер не подтвердил загрузку.");
    return { url: data.url, kind: data.kind };
  }

  async uploadKling4Asset(file: File, ownerId: number): Promise<{ url: string; kind?: string }> {
    const form = new FormData(); form.append("file", file); form.append("owner_id", String(ownerId));
    const response = await fetch("/api/web/kling4/assets", { method: "POST", body: form, headers: { "X-Max-Init-Data": this.currentInitData() } });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json()); const data = asRecord(payload.data || payload);
    return { url: String(data.url || ""), kind: typeof data.kind === "string" ? data.kind : undefined };
  }

  async uploadNativeMedia(file:File,signal?:AbortSignal):Promise<{url:string;kind?:string;content_type?:string;size?:number}>{
    if(/^(audio|video)\//i.test(file.type)&&file.size>8*1024*1024){
      const auth=this.currentInitData();
      const {uploadResumable}=await import("./resumable-media");
      return uploadResumable(file,async (path,init={})=>{
        for(let attempt=0;;attempt++){
          if(signal?.aborted)throw new DOMException("Загрузка отменена","AbortError");
          if(!auth||auth!==this.currentInitData())throw new Error("Сессия MAX изменилась.");
          let response:Response;
          try{response=await fetch("/api/v1/media-uploads"+path,{...init,signal,credentials:"same-origin",redirect:"error",cache:"no-store",headers:{...init.headers,"X-Max-Init-Data":auth}});}
          catch(error){if(signal?.aborted||attempt>=2)throw error;await new Promise(resolve=>setTimeout(resolve,300*(attempt+1)));continue;}
          if(!response.ok){if(attempt<2&&(response.status>=500||response.status===429)){await new Promise(resolve=>setTimeout(resolve,300*(attempt+1)));continue;}throw await readApiError(response);}
          if(auth!==this.currentInitData()||signal?.aborted)throw new Error("Сессия MAX изменилась.");
          return asRecord(await response.json());
        }
      },signal);
    }
    const response=await fetch("/api/v1/media/reference",{method:"PUT",signal,credentials:"same-origin",redirect:"error",cache:"no-store",body:file,
      headers:{"X-Max-Init-Data":this.currentInitData(),"X-File-Name":encodeURIComponent(file.name),"Content-Type":file.type||"application/octet-stream"}});
    if(!response.ok)throw await readApiError(response);
    const result=await response.json();
    if(typeof result.id!=="string"||!/^[0-9a-f-]{36}$/.test(result.id))throw new Error("Сервер не подтвердил загрузку.");
    return {url:`/api/v1/media/${result.id}`,kind:result.kind,content_type:result.content_type,size:result.size};
  }

  async uploadMedia(file: File, signal?: AbortSignal): Promise<{ url: string; kind?: string; content_type?: string; size?: number }> {
    if (this.nativeMediaEnabled) return this.uploadNativeMedia(file,signal);

    const form = new FormData();
    form.append("file", file);
    const response = await fetch("/api/web/upload-media", {
      method: "POST",
      signal,
      body: form,
      headers: { "X-Max-Init-Data": this.currentInitData() },
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    const data = asRecord(payload.data || payload);
    return {
      url: String(data.url || ""),
      kind: typeof data.kind === "string" ? data.kind : undefined,
      content_type: typeof data.content_type === "string" ? data.content_type : undefined,
      size: typeof data.size === "number" ? data.size : undefined,
    };
  }

  getFeed(source: "recent" | "top_day" | "top", limit = FEED_PAGE_SIZE, signal?: AbortSignal, offset = 0): Promise<FeedItem[]> {
    return this.request<unknown>(`/feed?source=${source}&limit=${limit}${offset ? `&offset=${offset}` : ""}`, {}, signal).then((value) => asArray<FeedItem>(value));
  }

  likeFeed(id: number): Promise<{ likes_count?: number }> {
    return this.request<{ likes_count?: number }>(`/feed/${id}/like`, { method: "POST", body: "{}" });
  }

  remixFeedItem(item: FeedItem, sourceMediaUrl?: string): Promise<GenerationTask> {
    return openFeedRemixRunner(item, sourceMediaUrl);
  }

  remixFeed(id: number, body: Record<string, unknown>): Promise<GenerationTask> {
    const media = remixBodyMedia(body);
    return openFeedRemixRunner({
      id,
      model: String(body.model || ""),
      gen_type: mediaLooksVideo(media) ? "video" : "image",
      result_url: media,
      result_urls: media ? [media] : [],
      preview_url: media,
      preview_urls: media ? [media] : [],
      aspect_ratio: typeof body.aspect_ratio === "string" ? body.aspect_ratio : null,
      author: "Автор",
      prompt_hidden: true,
    });
  }

  async shareGeneration(id: number): Promise<{ link?: string; is_public_feed?: boolean }> {
    const response = await fetch(`/api/web/feed/generations/${id}/publish`, {
      method: "POST",
      body: "{}",
      headers: {
        "Content-Type": "application/json",
        "X-Max-Init-Data": this.currentInitData(),
      },
    });
    if (!response.ok) throw await readApiError(response);
    const payload = asRecord(await response.json());
    const data = asRecord(payload.data || payload);
    return {
      link: typeof data.link === "string" ? data.link : undefined,
      is_public_feed: Boolean(data.is_public_feed),
    };
  }

  removeFeedPost(id: number): Promise<{ is_public_feed?: boolean }> {
    return this.request<{ is_public_feed?: boolean }>(`/feed/${id}/remove`, { method: "POST", body: "{}" });
  }

  savePrompt(id: number): Promise<{ is_prompt_library?: boolean }> {
    return this.request<{ is_prompt_library?: boolean }>(`/generations/${id}/share-library`, { method: "POST", body: "{}" });
  }

  removePrompt(id: number): Promise<{ is_prompt_library?: boolean }> {
    return this.request<{ is_prompt_library?: boolean }>(`/generations/${id}/remove-library`, { method: "POST", body: "{}" });
  }

  getTrends(kind?: "image" | "video", signal?: AbortSignal): Promise<TrendItem[]> {
    const query = kind ? `?kind=${kind}&limit=64` : "?limit=64";
    return this.request<unknown>(`/trends${query}`, { cache: "no-store" }, signal).then((value) => asArray<TrendItem>(value));
  }

  getTrendCategories(cursor?: string, signal?: AbortSignal): Promise<TrendCategoryPage> {
    const query = new URLSearchParams({ limit: "24" });
    if (cursor) query.set("cursor", cursor);
    return this.request<TrendCategoryPage>(`/trend-categories?${query}`, {}, signal);
  }

  getTrendCategoryItems(
    key: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<TrendCategoryItemsPage> {
    const query = new URLSearchParams({ limit: "48" });
    if (cursor) query.set("cursor", cursor);
    return this.request<TrendCategoryItemsPage>(
      `/trend-categories/${encodeURIComponent(key)}/trends?${query}`,
      {},
      signal,
    );
  }

  getAdminTrendCategories(signal?: AbortSignal): Promise<AdminTrendCategoryCatalog> {
    return this.request<AdminTrendCategoryCatalog>("/admin/trend-categories", {}, signal);
  }

  createTrendCategory(title: string, expectedRevision: number): Promise<{ revision: number; category: AdminTrendCategory }> {
    return this.request("/admin/trend-categories", {
      method: "POST",
      body: JSON.stringify({ title, expected_revision: expectedRevision }),
    });
  }

  updateTrendCategory(key: string, body: { title?: string; is_visible?: boolean; confirm_populated?: boolean; expected_revision: number }): Promise<{ revision: number; category: AdminTrendCategory }> {
    return this.request(`/admin/trend-categories/${encodeURIComponent(key)}/update`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  }

  reorderTrendCategories(keys: string[], expectedRevision: number): Promise<AdminTrendCategoryCatalog> {
    return this.request("/admin/trend-categories/reorder", {
      method: "POST",
      body: JSON.stringify({ keys, expected_revision: expectedRevision }),
    });
  }

  reassignTrendCategory(key: string, promptId: number, expectedRevision: number): Promise<{ ok: true; prompt_id: number; category_key: string; revision: number }> {
    return this.request(`/admin/trend-categories/${encodeURIComponent(key)}/reassign`, {
      method: "POST",
      body: JSON.stringify({ prompt_id: promptId, expected_revision: expectedRevision }),
    });
  }

  prepareTrend(id: number): Promise<PreparedTrend> {
    return this.request<PreparedTrend>(`/trends/${id}/prepare`, { method: "POST", body: "{}" });
  }

  getReferrals(signal?: AbortSignal): Promise<ReferralStats> {
    return this.request<ReferralStats>("/referrals", {}, signal);
  }

  createReferralWithdrawal(amountRub: number, payoutDetails: string): Promise<ReferralWithdrawal> {
    return this.request<ReferralWithdrawal>("/referrals/withdrawals", {
      method: "POST",
      body: JSON.stringify({ amount_rub: amountRub, payout_details: payoutDetails }),
    });
  }

  exchangeReferralBalance(amountRub: number): Promise<ReferralWithdrawal> {
    return this.request<ReferralWithdrawal>("/referrals/exchange", {
      method: "POST",
      body: JSON.stringify({ amount_rub: amountRub }),
    });
  }

  setLanguage(language: AppLanguage): Promise<{ language: AppLanguage }> {
    return this.request<{ language: AppLanguage }>("/settings/language", {
      method: "POST",
      body: JSON.stringify({ language }),
    });
  }

  sendAssistant(message: string, history: AssistantMessage[]): Promise<string> {
    return this.request<unknown>("/assistant", {
      method: "POST",
      body: JSON.stringify({ message, history: history.slice(-10).map(({ role, text }) => ({ role, content: text })) }),
    }).then((payload) => {
      const record = asRecord(payload);
      return String(record.reply || record.message || record.text || "Готово. Чем ещё помочь?");
    });
  }

  async photoPrompt(file: File): Promise<PhotoPromptResult> {
    const form = new FormData();
    form.append("file", file);
    const payload = await this.request<unknown>("/photo-prompt", { method: "POST", body: form });
    const record = asRecord(payload);
    return {
      prompt: String(record.prompt || record.prompt_en || record.prompt_ru || ""),
      prompt_en: typeof record.prompt_en === "string" ? record.prompt_en : undefined,
      prompt_ru: typeof record.prompt_ru === "string" ? record.prompt_ru : undefined,
      negative_prompt: typeof record.negative_prompt === "string" ? record.negative_prompt : undefined,
      model_hint: typeof record.model_hint === "string" ? record.model_hint : undefined,
    };
  }

  async videoPrompt(file: File): Promise<VideoPromptResult> {
    // Match the API file cap; ingress allows a separate multipart envelope.
    if (file.size > 100 * 1024 * 1024) {
      throw new ApiError("Файл слишком большой. Максимум 100 МБ.", 413);
    }
    const form = new FormData();
    form.append("file", file);
    const payload = await this.request<unknown>("/video-prompt", { method: "POST", body: form });
    const record = asRecord(payload);
    return {
      prompt: String(record.prompt || ""),
      credits_spent: typeof record.credits_spent === "number" ? record.credits_spent : undefined,
      model_hint: typeof record.model_hint === "string" ? record.model_hint : undefined,
    };
  }

  createPayment(provider: "tbank" | "crypto" | "tribute" | "lava", planKey: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
    return this.request<Record<string, unknown>>(`/topup/${provider}`, {
      method: "POST",
      body: JSON.stringify({ plan_key: planKey }),
    }, signal);
  }

  getAuthConfig(): Promise<{ bot_username?: string; canonical_read?: boolean }> {
    return fetch(`${API_BASE}/auth/config`).then(async (response) => {
      if (!response.ok) throw await readApiError(response);
      return (await response.json()) as { bot_username?: string; canonical_read?: boolean };
    });
  }
}
