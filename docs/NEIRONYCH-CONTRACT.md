# Neironych transport: MAX-only, disabled by default

Source: official public SDK/OpenAPI and machine-readable model catalog (`neuronych/api-integrations`, d27b65889075fec36cf87f657bd9e6fa2710378f). The current APIX MAX product uses its own credentials, unique durable provider-operation UUID and explicitly versioned route mapping. Never reuse Telegram APIX keys or upstream results. No real credentials or paid requests have been used.

## Offline-tested endpoints
- Image prompt: `POST /v1/images/generations`, `response_format=b64_json`, exact original bytes; image types recognized without transcoding. Editing: `POST /v1/images/edits`, repeated multipart `image[]` from owned media bytes, never fetch a user URL. Only if the exact route allows it.
- Video text: `POST /v1/videos/generations`, save authenticated response `request_id`, then GET `/v1/videos/{id}` and same-origin `/content`; preserve bytes. Video/image/audio reference upload tickets and omnimodal model-specific options are separate work, not silently discarded. No arbitrary signed media URL fetch. Local bounded byte store cannot serve large production videos.
- Text: `/v1/chat/completions` and `/v1/responses` are distinct route contracts with separate bounded output controls. Token-based costing and multimodal analysis authorization still require the model-specific quote/settlement contract. No generic music endpoint is documented by this SDK, so music transport stays unimplemented.

## Failure policy
One POST at most per durable provider UUID. Send both `Idempotency-Key` and `X-Client-Request-Id`. Do not automatically retry timeout, redirect, 429, 5xx, invalid response, or lookup 404. Recovery is a read-only `GET /api/v1/generations/by-client-request-id/{UUID}`; exact operation and model/receipt identity must match. Refund only with explicit failed/cancelled, `billing_status=not_chargeable` and no charge, or definitive local pre-dispatch validation. The currently inspected public generation read schema may not expose billing_status: missing proof remains held/unknown, not assumed free. Accepted video IDs recover through GET status. No auto-refund or double debit. Deadlines, object-storage quotas, per-model prices/reconciliation, and billing finality need review before any real activation.

Example model contracts documented by the official catalog include Muse Image 2 (1K/2K), Nano Banana 2.1, HappyWan (2–45 s, 480/720/1080, exact input video seconds matter), Seedance 2.5 (4–30 s), Qwen4-Max (Chat Completions) and GPT-6.2 Sol (Responses). Their presence is **not** an entitlement or release-ready MAX pricing contract. No routes are registered by default; all existing catalog entries remain disabled.

## Pinned offline candidates
`model_contract_candidates.json` records 10 carefully matched base models and 26 documented resolution tiers from the exact SDK and APIX source catalog. Candidate registry stages only disabled local catalog entries through `stage-local-model-contracts` and an explicitly granted local catalog admin. No auto activation, no live adapter, no keys. The first six image and four video candidates are conservative subsets: Muse Image 2 and Nano Banana 3 have verified documentation for edit/ordered owned images; remaining image candidates text-only until edit details confirmed; video candidates text-only until reference upload and billing seconds contracts are implemented. Unsupported resolutions and undocumented aspect/count controls are not guessed.
Source credit units and upstream public RUB prices remain separate. Actual margin, account entitlement, finality and live price verification remain launch gates. Exact per-quality and per-resolution rates, revision-controlled complete tariff edits and provider resolution mapping are tested with synthetic requests; no blind use of base price for a more expensive tier.

## Advanced reference transport (offline)
Pinned SDK `POST /v1/media/uploads` ticket plus original-byte storage PUT with exact Content-Type/Length. Separate explicit approved storage-host list and a raw request with no provider credentials/cookies or redirects. Reject expired, unapproved, or malformed tickets before generation; no arbitrary URL fetch. Private media duration measured locally in integer microseconds with bounded ffprobe, not client metadata. HappyWan offline candidate uses documented output + measured input video seconds at the same tier price, fractional ledger units rounded up, and holds the reservation if confirmed usage differs/is missing. Image/audio references add no seconds. Grouped type-specific arrays preserve slot order/duplicates. Seedance 2.5 ticket transport is separate: input-video billing/edit/extend/draft not guessed. Actual object storage allowlist, provider entitlement, billing finality and full special-form UI integration are still required before activation; no real calls.

### MAX text services (offline candidates)
Source APIX commit c310c499d9a5717c71b58d4edd941d07503c667f: assistant and photo → prompt do not debit credits; video → prompt uses the 3-credit catalog entry `llm.video-prompt`. The separate MAX candidate keys preserve these semantics without copying accounts, data or credentials. Sponsored operations require explicit per-account and global daily admission limits (UTC); every admitted attempt, including an unknown result, consumes the quota, without creating zero-amount wallet entries. A separate local catalog admin can stage disabled candidates with `stage-local-text-contracts --max-user-id ... --sponsored-actor-limit ... --sponsored-global-limit ...`. No provider is registered by staging.

Pinned SDK d27b658 lists qwen4-max token rates (108.65 RUB / 1M input, 325.93 RUB / 1M output). The text route uses the chat-completions shape, bounded output and history. Image bytes stay private, provided inline using image_url data URI; video is sampled locally into up to eight 640px timestamped JPEG frames (no audio and no direct video_url contract assumed). This is an analysis derivative; saved original bytes remain unchanged. Current dev store limit is 20 MiB, unlike source video analysis's 100 MiB; production storage/ingress, visual coverage for long clips, provider entitlements, sponsored budget and billing finality need review before enabling. No live paid call was performed. Native client wiring follows separately.

## Expanded offline model registry
Pinned SDK d27b65889075fec36cf87f657bd9e6fa2710378f data/models.json and
openapi/neironych-api.json; source c310c499d9a5717c71b58d4edd941d07503c667f
catalog and source contracts artflow/api/wan30_contract.py,
artflow/api/kling4_contract.py and artflow/api/minimax_h3_adapter.py.
Nine additional mode-specific candidates (19 total, 43 exact tier
evidence records), still disabled:
- Seedream 5.0 Pro text and edit separately (source basic/high, 2 credits
  each, 1K/2K SDK, exact 11 ratios, one output, edit up to 8 ordered photos
  and 48 MiB with multipart schema). No silent text/edit price sharing.
- GPT Image 2 text and edit separately: conservative 1K 1024x1024 model
  example, one result and at most one edit reference. GPT Image 2.5
  Sunburst text exact SDK 3840x2160 high 4K example. Backend sends explicit
  size matrix, not a guessed resolution/quality string; other sizes/modes
  stay closed. Source flat 1.5 credits, upstream cost evidence separately.
- Wan 3/Prime text only, exact resolution tiers and duration intersections
  (2–30 / 4–30 sec), source 4500 character max. Base Wan supports generated
  audio control, Prime does not. No unverified aspect ratio for base Wan;
  Prime 16:9/1:1/9:16. No assumed video-reference or edit billing.
- MiniMax H3 text 4–15 seconds, source 768P/2K mapped to pinned 768p/2k,
  example 16:9. Reference/keyframe contracts not staged.
- Kling 4 reference variant text mode (source permits no material text),
  3–30 seconds, 720p/1080p exact default rates, source max 8000 and no
  dangling @materials. Require exact confirmed usage.billed_seconds vs
  admitted integer microseconds before content download/capture; unknown
  mismatch holds the job. No claim for advanced voices/elements/keyframes,
  video-input rate or billing yet.
Native Mini App uses actual native options and native quote/confirm rather
than legacy Wan quote or Kling material editor on these text-only contracts;
preserves/rejects unsupported previous draft materials, and only sends
declared audio control. Slider retains each allowed duration with sparse
visible ticks. All candidate routes are offline staged, activation remains
blocked pending entitlement, paid contract/finality review, source option
parity and real device verification. No upstream paid requests.

## Typed reference admission, separate offline revisions

`stage-local-video-references --max-user-id ...` explicitly upgrades three
existing disabled candidates after `stage-local-model-contracts`: Wan 3,
Wan 3 Prime, Kling 4 reference. It requires the exact previous contract,
local SQLite catalog admin, no existing generation jobs for those keys, and
preserves independently edited resolution rates and audit history. The base
registry subsequently leaves these revised contracts alone. This is not an
activation command. Registry routes remain unchanged until the advanced
version is explicitly selected in a synthetic adapter.

The pinned Wan source `artflow/api/wan30_contract.py` measures video/audio
separately, bounds each type to 15 seconds and caps output+video at 30
seconds; source reservation is output plus input video. The pinned SDK
lists the Wan default resolution rates and reference transport, but does
not independently establish upstream input-video settlement arithmetic.
Wan image references (10) plus optional audio (5, measured positive and
at most 15 seconds in aggregate; an image is required) use the default
output-only price. Prime has no audio generation switch. Kling 4 image
references (10) use the default tier; the separate video_input rates and
billing are not guessed. All three revisions conservatively require exact
confirmed billed duration; missing or different usage keeps the reservation
under reconciliation. No audio or video input is allowed on the Kling
revision. The generic Mini App mixed-reference editor is still pending;
the backend and text-bot typed media flow accept only the verified policy.

`ReferencePolicy` is checked twice: on owner-scoped quote/admission and
before **any** provider upload ticket. It validates ordered duplicates as
separate slots, exact image/audio/video count and byte limits, integer
server-measured media durations, visual dependency, output+video cap when
applicable, and canonical numbered `@Image N`, `@Video N`, `@Audio N`
references. Unknown/absent labels fail closed. No URL from the prompt is
used for transport. The SDK's MiniMax H3 (9/3/3, total 12, 2–15 seconds per
video/audio, max 15 seconds each type, visual required), Wan video and
Kling4 video limits (3–30 seconds each, max 30 total) are separately
represented as **transport-validation-only policies**, not priced routes.
MiniMax H3 source catalog has different internal model base prices and
shared public quality variants; we do not improvise new image/reference
billing or provider receipts. Live agent documentation URLs were not
accessible during this pass; all evidence is from the exact published SDK
snapshot and exact original APIX source revision. No live upstream request,
provider activation, webhook or server deployment.

### Native MAX typed video editor
The revised registry exposes a capability flag and per-kind slot counts,
not private routing or provider data. The native video editor uses its own
photo/audio slots with explicit ordinal labels and authenticated original
byte upload, owner-scoped draft storage, previews, cancellation and clear
audio action. It blocks ordinal-shifting removals until the affected
prompt labels are edited. Changing model does not erase the MAX slots;
unsupported saved groups must be explicitly removed or a compatible model
selected. Earlier generic/legacy material is not silently projected into
a native Kling request. The server validates media durations and exact
quote; client also requires exact output billed seconds for these revisions
(no input video). HappyWan retains its separate source-video pricing and
editor. Video input and all real generation admission remain disabled.

The native text bot also shows the numbered media summary on the quote
confirmation screen. Its explicit audio-only reset preserves the remaining
photo/video slots and original private bytes; clearing a referenced group
requires the user to edit/clear the affected labels first. Successful reset
invalidates the current quote and rotates the callback nonce. Cancelling an
in-flight import fences its final attachment claim; there is no replacement,
resend, charge, or deletion of the imported original. The typed admission
still rechecks the final ordered slots before creating any job.

## Explicit one-shot generation runner (live gates closed)
`python -m apix_max.generation_worker` is a separate MAX-only process,
not started by the ASGI app. Exact `model_key@route_version` allowlist
selects a single pinned version per model from 26 offline route revisions
(19 initial registry routes, three advanced revisions, HappyWan advanced,
three text service routes). Transport-only unpriced Seedance/H3/etc are
not selectable. Reviewed storage host allowlist is required for dispatch
of typed media routes. The separate `MAX_GENERATION_NEIRONYCH_API_KEY`
is worker-only; no source Telegram key or MAX bot credential is needed.
The dispatch and read-only recovery configuration flags are independently
parsed, but code-level live gates explicitly remain false until actual
provider entitlements, exact billing and receipt finality are verified.
Even setting all environment flags cannot open the DB, create a client,
or make an upstream request through this entry point today.

Mock-injected one-shot cycles filter each claim/settlement by exact model
key, kind, payload model identity and immutable route-version before any
mutation. A mismatched/unsupported job stays unmodified and its held funds
are not refunded or captured by the wrong worker. Concurrent claims still
use an atomic status comparison; recovery never sends a generation POST.
Stale submissions are marked unknown only after a conservative two-hour
worker lease (including multi-file ticket+PUT), never requeued. Tests
verify real adapter request shape using synthetic local mock transports
and separately exercise scoped PostgreSQL concurrency. No real paid or
read-only provider request is made by development/CI.

## Nano Banana image edits: explicit offline revisions

Exact original APIX `c310c499.../artflow/api/image_service.py` defines
reference caps NB2/NB2.1/Pro/Lite as 4/4/4/10 and model-specific ratios.
Exact independent Neironych gateway source
`Bambale0/ooo@66b756459c2153d39df3b803db3724cac9499c7a`:
`app/contracts/registry.py` (`image_reference_limit`, `nano_aspect_ratios`,
`validate_request`); `app/inference/router.py` lines 293–335 explicitly
uses the multipart count cap (not just JSON references); `app/contracts/catalog.json`
model procurement tiers; `app/inference/service.py` image quote uses the
same default generation rate for each image, with no reference-image fee
on these models. Pinned public SDK d27b658 confirms model ids and 1K/2K/4K
(Lite 1K only) default price tiers. These are reviewed source contracts,
not an account entitlement or confirmed live provider outcome.

Use the strict intersection: NB2 up to 3 references and 5 ratios; NB2.1
up to 4 and 14 ratios; Pro up to 4 and 10 ratios; Lite up to 3 and 5 ratios.
All use one output per task, exact resolution mapping, 48 MiB aggregate
local bound (not a claimed upstream size cap), original private bytes
as repeated multipart `image[]`. Quote and transport both reject excess
slots, unsupported mode, ratio or resolution, and foreign media before
network submission. No new source or upstream price is guessed.
`stage-local-image-references --max-user-id ...` requires the existing
exact disabled base contracts, local SQLite catalog admin and no jobs for
those model keys; existing edited tier prices are retained, revision and
source/gateway evidence audited. Base staging never overwrites these
revisions. Runtime has 30 selectable **offline route revisions** after
adding the four; all live code-level release gates remain closed. No paid
requests, no real provider or server deployment.

## Seedance 2.0 / 2.5 image-only references

Exact original APIX `c310c499.../artflow/core/neironych_seedance_contract.py`
defines 9 and 30 image references, fixed six ratios and 4–15 / 4–30 second
ranges respectively. Exact gateway `Bambale0/ooo@66b756459c2153d39df3b803db3724cac9499c7a`
`app/contracts/registry.py` (`video_reference_limits`, `video_aspect_ratios`,
`validate_video`, `video_reserve_seconds`) and `app/catalog/video_edit_pricing.py`
confirm the same image counts, fixed ratios, default rate and output-only
seconds when there are no input videos, edit, extend, or draft. The pinned
SDK d27b658 confirms the base rates and typed URL arrays; Seedance 2.5
explicitly documents the @Image reference example and supports turning
output audio off. Seedance 2.0 has no audio toggle in this candidate.

Two explicit disabled upgrades extend `stage-local-video-references`:
9/30 owner-scoped originals, 96 MiB aggregate local bound, exact typed
photo labels, output-only charge and confirmed billed-duration proof.
Keep reviewed tariffs, no new quality tiers, no input audio/videos, frames,
edit/extend/draft, adaptive, or 4K. Require exact old disabled route and
no jobs. The native editor accepts the 30 photo slots where advertised,
retains private draft media, and excludes legacy Seedance DOM enhancer,
legacy audio controls and request endpoints. Runtime now has 32 offline
route revisions, still no live dispatch or recovery. Missing/mismatched
usage remains unknown and never causes an automatic re-submit. No paid
requests or deployment.

## Own result / recipe restoration

Native completed results can be explicitly cloned to a new owner-only
reference via the selected output index. The original bytes, digest,
filename, type and result purpose remain unchanged; a deterministic
owner+result clone identity makes retries/concurrent requests idempotent
without consuming credits or making provider requests. Non-owner, pending,
wrong index and mismatched metadata are rejected. The separate own recipe
read returns only the original user's visible image/video prompt, exact
input controls and ordered private reference URLs; inherited repeat/trend
recipes remain hidden. Native studio restores the recipe without submitting,
checks current model capability, protects unrelated draft work, and uses
private clone references rather than treating a result URL as an upload.
Multi-result selection is explicit. No network provider request or deployment.

### Seedance 2 Fast / Mini availability fence
Both source cards exist (480p/720p), but the pinned public Neironych SDK
omits `seedance-2.0-fast` and `seedance-2.0-mini`. The exact gateway catalog
`Bambale0/ooo@66b756459c2153d39df3b803db3724cac9499c7a/app/contracts/catalog.json`
explicitly operator-blocklists both. KIE current model-specific official
docs were not readable/available, so no guessed or blocked live route was
added. Original source cards/rates remain in the disabled catalog; separate
verified provider-specific contracts are required. No activation attempt.

## Grok Imagine Video 1.5 image reference revision

Dedicated source runtime `grok-imagine-video-1-5-preview` (not legacy Grok)
uses 1–15 seconds, 480p/720p and up to seven photos in
`lena_bot@c310c499:artflow/api/grok15_adapter.py`; exact catalog source variants
60/100 minor credits per output second. SDK `d27b658` specifies 7/0/0 refs.
Gateway `ooo@66b7564:app/contracts/registry.py` 324–365, 510–535, 596–617
accepts seven image references, output seconds with no video input, rejects
1080p with references; `app/inference/router.py` 231–278 exposes media tickets.
ArgoLink official https://argolink.io/en/models/grok-imagine-video-1.5
confirms reference arrays, resolution and output-second charging without
image surcharge, and **zero-based** provider photo labels `<IMAGE_0>` etc.
Use intersection of fixed source ratios 1:1,16:9,9:16,3:2,2:3 (no adaptive or
auto), local 10 MiB/file 48 MiB aggregate, ordered actor-owned image bytes.

Shared quote/transport `ReferencePolicy` validates native one-based
`@Image N`, rejects raw provider markers and out-of-range references;
only transport maps to `<IMAGE_(N-1)>`. Stored prompts and native UI do not
change. Canonical labels, size and byte constraints validated before any
ticket. Exact billed output seconds required before result download/capture.
No audio/preset voices, start/end frames, video edit, 1080p, audio toggle,
legacy Grok routing, or new rates. Explicit disabled local upgrade only,
versioned, no production key, actual usage verification or deployment.

KIE old Grok text-to-image official https://kie.ai/Grok-imagine documents
**two** output images per task, not the current Market adapter's one-output
contract. Do not silently drop extra results or invent one-output rates.
Qwen 2 pricing depends on aspect ratio (see https://kie.ai/pt/qwen-image-2);
exact tier evidence still pending. Those source image cards remain disabled.
