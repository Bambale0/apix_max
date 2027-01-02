export type AppMode = "booting" | "live" | "locked" | "error" | "canonical";

export type AppTab =
  | "home"
  | "ideas"
  | "models"
  | "library"
  | "music"
  | "assistant"
  | "help"
  | "billing"
  | "owner"
  | "account"
  | "create"
  | "works"
  | "studio"
  | "photo"
  | "video"
  | "motion"
  | "feed"
  | "trends"
  | "services"
  | "profile"
  | "settings";

export type GenerationStatus = "pending" | "processing" | "done" | "failed" | string;
export type AppLanguage = "ru" | "en";

/** Read-only test controls: deliberately not assignable to a billable ModelInfo. */
export interface TestModelPreview {
  key: string;
  kind: "image" | "video";
  name: string;
  display_name: string;
  modes: string[];
  aspect_ratios: string[];
  aspect_ratio_modes: string[];
  aspect_ratio_min_refs: number;
  quality: string[];
  quality_by_mode: Record<string,string[]>;
  resolutions: string[];
  durations: number[];
  counts: number[];
  max_prompt: number;
  max_refs: number;
  reference_kinds: string[];
  reference_limits: Record<string,number>;
  generate_audio_option: boolean;
  audio_requires_visual?: boolean;
  fixed_bundle_outputs: number | null;
}

export interface UserProfile {
  test_model_previews?: TestModelPreview[];
  pinterest_preview?:boolean;
  catalog_admin?:boolean;
  user_admin?:boolean;
  operations_admin?:boolean;
  manual_credit_admin?:boolean;
  preprod_owner?:boolean;
  canonical_feed_preview?:boolean;
  canonical_feed_shared?:boolean;
  finance_admin?:boolean;
  credit_debt_minor?: number;
  native_referrals_enabled?:boolean;
  referral_admin?:boolean;
  referral_cashouts_enabled?:boolean;
  referral_payout_reviewer?:boolean;
  referral_risk_reviewer?:boolean;
  payment_admin?:boolean;
  tbank_payment_admin?:boolean;
  trend_manager?:boolean;
  native_trends_enabled?:boolean;
  prompt_moderator?:boolean;
  native_library_enabled?:boolean;
  miniapp_ux2_available?: boolean;
  id: number;
  max_user_id?: string;

  username?: string | null;
  full_name?: string | null;
  first_name?: string | null;
  last_name?: string | null;
  photo_url?: string | null;
  credits: number;
  referral_balance?: number;
  referral_code?: string;
  referral_link?: string;
  referral_withdraw_min_rub?: number;
  language?: AppLanguage;
  channel_url?: string | null;
  is_admin?: boolean;
}

export interface ModelOption {
  value: string;
  label?: string;
  credits?: number;
}

export interface ModelInfo {
  native_generation?: boolean;
  native_omni?: boolean;
  native_typed_references?: boolean;
  reference_limits?: Record<string,number>;
  generate_audio_option?: boolean;
  auto_route_by_inputs?: boolean;
  key: string;
  display_name: string;
  description?: string;
  credits: number;
  modes: string[];
  aspect_ratios?: string[];
  aspect_ratio_modes?: string[];
  quality_by_mode?: Record<string,string[]>;
  aspect_ratio_min_refs?: number;
  quality_options?: ModelOption[];
  quality_prices?: Record<string, number>;
  duration_options?: number[];
  durations?: number[];
  resolution_options?: string[];
  resolutions?: string[];
  motion_controls?: string[];
  mode_options?: string[];
  counts?: number[];
  price_per_output?: boolean;
  fixed_bundle_outputs?: number|null;
  task_price_for_counts?: boolean;
  repeat_max_refs?: number | null;
  submission_timeout_ms?: number | null;
  max_refs?: number;
  max_prompt?:number;
  require_billed_duration?:boolean;
  max_refs_with_video?: number | null;
  has_quality?: boolean;
  is_per_second?: boolean;
  credits_per_sec?: number | null;
  resolution_credits_per_sec?:Record<string,number>;
  supports_video_input?: boolean;
  requires_video_input?: boolean;
  requires_reference_images?: boolean;
  duration_from_source?: boolean;
  max_audio_ids?: number;
  max_character_ids?: number;
  has_seed?: boolean;
  video_input_prices?: Record<string, number>;
  price_table?: Record<string, Record<string, number>>;
  available_in_studio?: boolean;
}

export interface GenerationTask {
  service_id?:string;
  native_generation?: boolean;
  publication_allowed?: boolean;
  library_allowed?:boolean;
  recovery_required?: boolean;
  result?: { text?: string; media_ids?: string[] } | null;
  id: number;
  task_id?: string | null;
  model: string;
  gen_type: "image" | "video" | "music" | "audio" | string;
  prompt?: string;
  prompt_hidden?: boolean;
  prompt_actions_allowed?: boolean;
  curated_trend_id?: number | null;
  source_feed_gen_id?: number | null;
  status: GenerationStatus;
  result_url?: string | null;
  result_urls?: string[];
  preview_url?: string | null;
  preview_urls?: string[];
  error?: string | null;
  credits_spent?: number;
  aspect_ratio?: string | null;
  duration?: number | null;
  quality?: string | null;
  created_at?: string;
  completed_at?: string | null;
  is_public_feed?: boolean;
  /** Completed repeats of a published work; absent/null means unavailable. */
  remixes?: number | null;
  is_prompt_library?: boolean;
}

export interface FeedItem {
  native_generation?: boolean;
  repeat_available?: boolean;
  id: number;
  model: string;
  gen_type?: string;
  source_has_video_reference?: boolean | null;
  source_required_photo_count?: number | null;
  source_image_recipe_available?: boolean;
  source_image_recipe_available_for_nano21?: boolean;
  original_image_quality?: string | null;
  original_duration?: number | null;
  original_aspect_ratio?: string | null;
  original_resolution?: string | null;
  original_grok_mode?: string | null;
  prompt?: string;
  prompt_hidden?: boolean;
  result_url?: string;
  result_urls?: string[];
  preview_url?: string;
  preview_urls?: string[];
  likes_count?: number;
  shares_count?: number;
  remixes?: number;
  aspect_ratio?: string | null;
  author?: string;
  author_photo_url?: string | null;
  is_mine?: boolean;
}

export interface TrendUserField {
  key: string;
  label: string;
  type: "text" | "number" | "date";
  required?: boolean;
  max_length?: number;
  placeholder?: string;
  suffix?: string;
}

export interface TrendItem {
  native_trend?:boolean;
  id: number;
  studio?: "happywan-curated";
  kind: "image" | "video";
  title: string;
  description?: string;
  preview_url?: string | null;
  model?: string | null;
  category?: string;
  category_title?: string;
  category_emoji?: string;
  uses_count?: number;
  settings?: Record<string, unknown>;
  user_fields?: TrendUserField[];
}

export interface TrendCategoryShelf {
  key: string;
  title: string;
  sort_order: number;
  trend_count: number;
  preview_items: TrendItem[];
}

export interface TrendCategoryPage {
  items: TrendCategoryShelf[];
  has_more: boolean;
  next_cursor?: string | null;
}

export interface TrendCategoryItemsPage {
  category: Pick<TrendCategoryShelf, "key" | "title" | "sort_order">;
  items: TrendItem[];
  has_more: boolean;
  next_cursor?: string | null;
}

export interface AdminTrendCategory extends Pick<TrendCategoryShelf, "key" | "title" | "sort_order" | "trend_count"> {
  is_visible: boolean;
  published_count: number;
}

export interface AdminTrendCategoryCatalog {
  revision: number;
  items: AdminTrendCategory[];
}

export interface PreparedTrend extends TrendItem {
  prompt_id: number;
  model: string;
  settings: Record<string, unknown>;
  prompt_hidden: true;
}

export interface PaymentPlan {
  key: string;
  title: string;
  credits: number;
  price_rub?: number;
  price_usdt?: number;
  price_tribute_usd?: number;
  price_stars?: number;
}

export interface ReferralChild {
  id: number;
  username?: string | null;
  full_name?: string | null;
  generations_count?: number;
  paid_rub?: number;
}

export interface ReferralCommission {
  id: number;
  transaction_id: number;
  payer_user_id: number;
  payer_username?: string | null;
  payer_full_name?: string | null;
  level: number;
  rate: number;
  payment_amount_rub: number;
  amount_rub: number;
  balance_after_rub: number;
  event_type: "accrual" | "reversal" | string;
  provider: string;
  created_at: string;
}

export interface ReferralWithdrawal {
  id: number;
  amount_rub: number;
  amount_credits?: number | null;
  payout_details: string;
  status: string;
  created_at: string;
}

export interface ReferralStats {
  referral_code?: string;
  referral_link?: string;
  bonus_l1_credits?: number;
  commission_l1?: number;
  commission_l2?: number;
  commission_l3?: number;
  withdraw_min_rub?: number;
  withdraw_min_credits?: number | null;
  exchange_min_rub?: number | null;
  exchange_rate_rub_per_credit?: number | null;
  counts?: { l1?: number; l2?: number; l3?: number };
  balance?: {
    total_earned?: number;
    pending_withdrawals?: number;
    available_to_withdraw?: number;
  };
  feed_remix_reward_rub?: number;
  children?: Record<string, ReferralChild[]>;
  commission_ledger?: ReferralCommission[];
  withdrawals?: ReferralWithdrawal[];
}

export interface BootstrapData {
  historyUnavailable?: boolean;
  user: UserProfile;
  imageModels: ModelInfo[];
  videoModels: ModelInfo[];
  recentTasks: GenerationTask[];
  feed: FeedItem[];
  trends: TrendItem[];
  paymentPlans: PaymentPlan[];
  paymentMethods: string[];
  lavaPlanKeys?: string[];
}

export type PhotoUploadError = "network" | "timeout" | "empty_file" | "too_large" | "invalid_file"
  | "invalid_response" | "policy_unavailable" | "source_required" | "rejected";
export interface PhotoUploadState {
  operationId: string;
  status: "queued" | "uploading" | "error";
  name: string;
  size: number;
  contentType: string;
  error?: PhotoUploadError;
}

export interface ReferenceMaterial {
  /** Local draft identity, not a server asset id or authorization token. */
  id: string;
  url: string;
  included: boolean;
  name?: string;
  size?: number;
  contentType?: string;
  /** Pending replacements keep the previous url until their own success. */
  upload?: PhotoUploadState;
}

export interface GenerationDraft {
  happywan?: import("./happywan").HappyWanOptions;
  typedVideoRefs?: import("./typed-video-references").TypedVideoRefs;
  kling4?: import("./kling4").Kling4Options;
  kind: "image" | "video" | "motion";
  model: string;
  prompt: string;
  promptId: number | null;
  sourceTitle?: string;
  aspectRatio: string;
  quality: string;
  count: number;
  taskCount: number;
  mode: string;
  duration: number;
  resolution: string;
  referenceUrls: string[];
  /** When present this is canonical; referenceUrls stays empty until projection. */
  referenceMaterials?: ReferenceMaterial[];
  videoUrl: string;
  seedanceVideoRefs?: string[];
  seedanceControlIds?: string[];
  videoStart: number;
  videoEnd: number | null;
  audioIds: string[];
  characterIds: string[];
  seed: number | null;
  grokMode: string;
  /** Wan3 options. Ordinary users only need model, prompt, and refs. */
  wanAudio?: boolean;
  wanNsfwChecker?: boolean;
  wanReferenceAudioUrls?: string[];
  wanReferenceVideoUrls?: string[];
  wanReferenceFileUrls?: string[];
  wanReferenceLinkUrls?: string[];
  wanFirstFrameUrl?: string;
  wanLastFrameUrl?: string;
}

export interface StartTarget {
  kind: "ref" | "profile" | "feed" | "feedview" | "remix" | "prompt" | "task" | "trend" | "trendview" | "section" | "payment" | "checkout";
  value: string;
}

export interface AssistantMessage {
  role: "user" | "assistant";
  text: string;
}

export interface PhotoPromptResult {
  prompt: string;
  prompt_en?: string;
  prompt_ru?: string;
  negative_prompt?: string;
  model_hint?: string;
}

export interface VideoPromptResult {
  prompt: string;
  credits_spent?: number;
  model_hint?: string;
}
