> **Archived offline reference.** Per owner direction 26 December 2026, APIX MAX offers only Neironych models. Direct KIE has no executable worker or public catalog admission. Preserve this history and synthetic regression tests; do not activate or extend these routes.

# Independent MAX KIE Market candidate (offline)

Sources reviewed 26 December 2026:
- APIX source `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`, `artflow/api/image_service.py` (Seedream 4.5 text/edit IDs and ratio list); audited source catalog text basic 150 / high 250 MAX minor credit units.
- [KIE Seedream 4.5 request](https://docs.kie.ai/market/seedream/4-5-text-to-image), [model parameters and prices](https://kie.ai/seedream-4-5?model=seedream%2F4.5-text-to-image), [exact quality price description](https://kie.ai/seedream-4-5?model=seedream%2F4.5-edit).
- [Market task status](https://docs.kie.ai/market/common/get-task-detail), [authentication and task lifecycle](https://docs.kie.ai/getting-started).

The text-only candidate has both 2K/basic and 4K/high, eight intersecting
source/provider aspect ratios, max 3000 characters, one output, no reference
or additional controls. KIE public procurement: 6.5 KIE credits (~USD 0.0325)
per output for both tiers. This is separate from APIX retail credits; account
discounts/FX/funding/margin are not established. No automatic route fallback.

The independently scoped worker uses a single authenticated createTask
POST and durable opaque task ID; only exact matching recordInfo task/model
plus matching original input echo and explicit matching consumed credits permit private result download and
local settlement. A durable unique task claim prevents even a duplicate upstream task ID from being attached to two MAX jobs. No callback or provider credential in the ASGI process.
The download uses independently reviewed exact HTTPS CDN hosts, no forwarded
bearer/cookies, redirects, provider token, or public result exposure.
Original supported image bytes are stored unchanged with a 20 MiB local cap.
Missing usage or mismatch, unknown task state, and unexpected result
cardinality are not treated as success. Terminal upstream failure without
independent billing finality keeps the reservation held; a timeout/lost ID
cannot be recovered by local UUID using the documented Market API, and
must not trigger another POST or automatic refund. Retained known task IDs
remain available to operator reconciliation. No real API request was made.

Explicit synthetic local staging: `python -m apix_max.cli stage-local-kie-contracts
--max-user-id <synthetic admin>` after local catalog initialization. Existing
reviewed retail edits are preserved; the route is disabled. Worker
`python -m apix_max.kie_worker` has independent hard-disabled dispatch and
recovery gates; no environment setting alone starts DB/network access.
Live activation requires account credential/entitlement, exact billing and
authoritative finality review, CDN allowlist, and approved production release.
Image edit (private upload transport), other Market models and synchronous
chat endpoints are separate follow-ups. No server deployment.

## Seedream 4.5 Edit (second offline candidate)

[Official edit contract](https://docs.kie.ai/market/seedream/4-5-edit),
[model parameter and price page](https://kie.ai/seedream-4-5?model=seedream%2F4.5-edit),
[binary upload contract](https://docs.kie.ai/file-upload-api/upload-file-stream)
and [upload quickstart](https://docs.kie.ai/file-upload-api/quickstart),
reviewed 26 December 2026.

The edit route intersects APIX's three-input source cap with KIE's larger
cap; 2K/4K, eight ratios, one output, source 150/250 minor credit units,
public procurement unchanged. Local 20 MiB/file and 48 MiB total, versus
the upstream documented 30 MB/file. Private originals of the provider's
documented input types remain unmodified. All slots are validated for
ownership, purpose, size and digest before outbound upload, preserving
ordered duplicates. An immutable local job claim is committed before the
first free upload; an interruption never silently retries. Multipart uses
opaque random file names and paths, authenticating only to the fixed
documented upload origin. Verify exact filename, path, byte count, MIME,
and temporary host against the response before createTask. The documented
temporary links last up to 24 hours; no user-visible link is created.
The local job stores only ordered source IDs/digests and upload URL hashes
before the one paid generation request. Authentication of the response
echo requires the same ordered URLs (including duplicate input slots).
The input-upload origin is excluded from result CDN allowlists. A failed
upload before any paid POST can release the reservation (documented free
upload), but an ambiguous createTask or terminal generation failure cannot.
An interrupted upload claim is held for review, not replayed. Separate
upload review flag and independent hard-disabled live worker gates apply.
Local command: `stage-local-kie-edit-contracts` with synthetic catalog admin.
No real provider call or deployment.

## Grok Imagine text-to-image: fixed two-output task

This is the exact older `grok-imagine/text-to-image`, not Image 2.0 or
Grok video. Source `lena_bot@c310c499` `artflow/api/kie_model_specs.py`
352–357 and `image_service.py` 879–882 send prompt and aspect ratio,
omit `enable_pro` and other unsupported option fields. Source ratios
1:1,2:3,3:2,16:9,9:16 (`image_service.py` 175–176), existing catalog base
2 credits. Source `artflow/core/neironych_nano3_contract.py` 27–33 has only
Nano Banana 3/Muse Image 2 in MULTI_IMAGE_MODELS; source bot `image_gen.py`
1483–1519 and Mini App `miniapp_routes.py` 3225–3273 charge Grok base once
per task, regardless of returned variants. Source Mini App reconciliation
1048–1052 and finish generation records ordered `result_urls` rather than
charging extra for each delivered image. No source production records used.

Official https://docs.kie.ai/market/grok-imagine/text-to-image gives exact
model and input; https://kie.ai/grok-imagine?model=grok-imagine%2Ftext-to-image
states standard costs 4 KIE credits per task and returns two images; quality
mode costs 5, not admitted. Local cap 2,000 prompt characters is conservative
(not a claimed provider maximum). Exact result count two, distinct reviewed
HTTPS URLs, receipt exact task/model/input and 4 credits, no pro flag;
both original results downloaded and settled atomically, or unknown held.
No paid retry, no inferred refund on terminal failure, no partial success.
`fixed_bundle_outputs=2` prices one task (not two per-image prices), keeps
count=2 for both results, native MAX estimate/quote/confirmation and bot
honor the same total. Explicit local disabled stage `stage-local-kie-grok-bundle`.
Grok image edit remains disabled until its output contract is verified.
Live KIE dispatch and recovery code gates stay closed.

## Legacy Grok Video, text only

Exact source `grok-imagine/text-to-video`, not dedicated 1.5.
`lena_bot@c310c499:artflow/bot/keyboards/models.py` 187–196 fixes durations
6/10/15/20/30, ratios 2:3/3:2/1:1/16:9/9:16, 480p/720p and per-second
billing. `artflow/api/kie_model_specs.py` 208–233 and 584–592 normalize
provider duration to decimal **string** and normal mode; source catalog
rates 60/100 minor credits per second. Native MAX supports normal text
only, no mode switch, references, audio mute, 1080p or legacy task IDs.
Official API https://docs.kie.ai/market/grok-imagine/text-to-video documents
the exact model and normal/duration string/resolution input, MP4 output.
Official https://kie.ai/grok-imagine?model=grok-imagine%2Ftext-to-video
specifies 5,000-character prompts, 6–30 sec and 2.4/4.5 KIE credits per
output second at 480p/720p. Actual merchant rates not verified.

One separate typed MarketVideoRoute in the hard-closed Market worker.
Exact quote snapshots billable microseconds; before submit or poll validate
exact source duration, resolution, ratio, text/no refs, count one, and
billable duration. No safety-disabling override. Authenticated task/model,
original input echo and **explicit** `creditsConsumed` must equal the
admitted seconds times exact decimal public tier rate. This is explicit
billing evidence, not inference from result URL or guessed seconds. A
missing or different amount remains held. Before local capture, require
one bounded original MP4 from reviewed CDN and local video duration within
100 ms of the admitted output (frame/container padding allowance, never
used to recalculate cost). No transcode or extra media fetch; text-only
public tier. Actual results above local 20 MiB cap need storage review.
No live provider call, unverified failure refund/retry, or deployment.
Explicit `stage-local-kie-grok-video` disabled staging preserves price edits.

## Legacy Grok Animate — owned photo references

Exact historical `grok-imagine/image-to-video`, separate from 1.5 and text.
Source `lena_bot@c310c499:artflow/api/kie_model_specs.py` 235–246 and
`artflow/bot/keyboards/models.py` 197–206: normal mode, decimal-string
6/10/15/20/30 duration, 480p/720p at 60/100 minor credits/sec; with one photo
omit ratio, with multiple photos use the selected fixed ratio. Official
https://docs.kie.ai/market/grok-imagine/image-to-video and
https://kie.ai/grok-imagine?model=grok-imagine%2Fimage-to-video confirm
`image_urls`, up to 7 JPEG/PNG/WebP ≤10 MB, `@image1` one-based prompt
references, source-photo aspect for a single photo, same 2.4/4.5 KIE credits
per second. Local cap 10 MiB/file and 48 MiB aggregate.

Shared canonical `@Image N` checked at quote/native/transport, raw provider
markers rejected; maps to `@imageN` solely in KIE payload. Exact source
photo count 1–7, conditional aspect_ratio required for two or more and
forbidden for one. Mini App shows fixed ratio controls only for multiple
owned typed images; bot confirmation explicitly says format follows source
for one; own recipe and curated trend validation honor the same condition.
Owner-scoped immutable file hash and exact generation kind, model, input,
operation checked before upload; durable claim and URL hashes before paid
POST, verified echoed URL order at poll. No provider task ID/index, external
URL, mute, video input, spicy mode, or 1080p. Same explicit credit usage and
bounded measured original MP4 checks as text. Separate upload review gate,
`stage-local-kie-grok-animate` audited local disabled staging. No live call.

### Kling V3 Turbo — text only (offline candidate)

Source APIX at `c310c499d9a5717c71b58d4edd941d07503c667f`: `artflow/bot/keyboards/models.py` lines 99–106, `artflow/api/kie_model_specs.py` 528–534 and `artflow/api/kling_grok_service.py` 378–395. The source catalog has 720p = 5 and 1080p = 7 APIX credits per requested second. KIE's [current model page](https://kie.ai/kling-3-0-turbo) (checked 2026-12-26) lists 20.2 and 25.2 KIE credits per generated second respectively, and fixed generated audio. [Documented request example](https://docs.kie.ai/cn/market/kling/v3-turbo-text-to-video) uses string duration. Keep the source duration choices 3/5/8/10/15, three ratios 16:9/9:16/1:1, 2500 character prompt and two resolution tiers. Only the exact four input fields (prompt, duration, ratio, resolution) are sent; no Grok mode, sound flag, reference URL, or unsupported options. Require exact task/model/input and numeric creditsConsumed before original bounded MP4 download and duration verification. Do not equate KIE units and APIX credits.

`stage-local-kie-kling-turbo-text` stages the disabled source card and preserves operator-adjusted retail tariffs. Scope `kling/v3-turbo-text-to-video@kie-market-kling-v3-turbo-text-v1`; live dispatch/recovery remain code-level disabled. No actual user/account billing or result CDN proof. Kling 2.6 remains unverified because its documented API has sound-based pricing but no resolution parameter, unlike source 720p/1080p tiers. I2V is a separate route.

### Kling V3 Turbo — image only (offline candidate)

Source `artflow/bot/keyboards/models.py` 107–114 at the same commit defines one image, 3/5/8/10/15 seconds, 720p/1080p and no ratio selector. Source rates are 3/5 APIX credits per output second; the KIE [model contract](https://kie.ai/kling-3-0-turbo) specifies one JPEG/PNG up to 10 MiB, 2500 prompt characters, original framing (no aspect_ratio), generated audio fixed and 20.2/25.2 KIE credits/sec. Use the existing native single-photo editor, no invented numbered labels. Enforce file type/size on the owned metadata before quote and validate original bytes before upload; never convert the original. The shared durable KIE upload binding fences the exact actor, job and payload; verify the returned URL echo and numeric usage before capture. `stage-local-kie-kling-turbo-image` creates only disabled offline staging. Separate upload/live gates remain closed.

### Wan 2.7 — text only (offline candidate)

Source APIX at `c310c499d9a5717c71b58d4edd941d07503c667f`, `artflow/bot/keyboards/models.py` 145–152, `artflow/api/kie_model_specs.py` 544–551: 2/3/5/8/10/12/15 seconds, five explicit ratios, 720p = 3 and 1080p = 5 APIX credits per requested second. The [official KIE model page](https://kie.ai/wan-2-7-video) lists 16/24 KIE credits per generated second, five ratios, 5000 prompt characters; [API schema](https://docs.kie.ai/market/wan/2-7-text-to-video) uses integer duration and the exact `ratio` field rather than `aspect_ratio`. Preserve source `prompt_extend: false`, `watermark: false`; keep moderation default, and reject unexpected extra input/audio/seed/mode or a false moderation echo. No optional audio or advanced controls are claimed. Exact numeric usage, echoed input, original bounded MP4 and measured duration are required before capture.

`stage-local-kie-wan27-text` stages the disabled source card and preserves operator-adjusted retail tiers. `wan/2-7-text-to-video@kie-market-wan27-text-v1` remains closed to live dispatch/recovery. Separate audio, I2V and continuation modes are outside this contract.

### Wan 2.7 — first frame only (offline candidate)

Source `artflow/bot/keyboards/models.py` 153–159 omits max_refs, and `artflow/bot/handlers/video_gen.py` 655–656 and `artflow/api/miniapp_routes.py` 3007 use a default of one. Its `artflow/api/kie_model_specs.py` 552–559 and 755–766 assign only the first source URL to `first_frame_url` and support a separate explicit `last_frame_url` at transport level. Preserve the actual one-photo product surface, not an invented ordinary second slot. [KIE's image-to-video API](https://docs.kie.ai/market/wan/2-7-image-to-video) documents separate first-frame, first+last and continuation modes. The [model page](https://kie.ai/wan-2-7-video) lists JPEG/PNG/WebP ≤30 MB, 5000 prompt characters, 16/24 KIE credits/sec. Local reference storage is bounded to 20 MiB per photo. Source 720p = 3 and 1080p = 5 credits per requested second. Same 2/3/5/8/10/12/15-second choices, original framing, source prompt_extend/watermark false. Bind and verify exactly the scalar first_frame_url (not an image_urls array); reject last_frame_url, continuation/video/audio/seed and extra photos until separately supported. No conversion.

`stage-local-kie-wan27-image` creates a disabled local contract; upload and live gates remain code-level closed. Actual result/account pricing unverified.

### Wan 2.7 Image and Image Pro — standard text and photo edit (offline candidates)

Source `c310c499d9a5717c71b58d4edd941d07503c667f`: `artflow/bot/keyboards/models.py` 318–335, `artflow/api/image_service.py` 177–178, `artflow/api/kie_model_specs.py` 160–180 and 368–382. Text mode has 8 ratios, output choices 1/2/4, Base 1K/2K and Pro 1K/2K/4K. Crucially source bot `image_gen.py` 1488–1490 and Mini App `miniapp_routes.py` 3261 charge once for these two Wan models, not per output (unlike the explicit multi-image models). Audit tariffs Base 1K=1.5, 2K=2; Pro 1K=1.5, 2K=2, 4K=2.5 APIX credits per task. Preserve flat task price in both server quote and native display. [KIE's current model page](https://kie.ai/wan-2-7-image) instead prices 4.8/12 KIE credits per output respectively, standard `n` 1–4 (source intersect 1/2/4), 5000 prompt characters, eight ratios, and sequential/thinking off, explicit watermark false and seed zero per source defaults. Do not copy disabled moderation; require no false moderation echo. Exact returned image count, unique URLs, exact numeric usage = provider unit rate × requested count, matching request options, bounded original images required; no partial capture.

`stage-local-kie-wan27-photo` and `stage-local-kie-wan27-photo-pro` are explicit disabled local candidates and retain audited price revisions. **Cash margin for the flat source price across 2/4 outputs is not established**; keep disabled until margin and receipt/account review. Version 2 additionally supports source photo-edit mode, on the same cards, with 1–9 private ordered JPEG/PNG/WebP inputs, 10 MiB/file and 48 MiB aggregate local bound, minimum 240 pixels on each dimension. Header dimensions are checked at quote and upload; no decoding/transcoding or generic file restriction. Source image mode has no aspect ratio; Pro 4K is text-only. Exact input_urls order is bound before createTask, verified in receipt; the original pricing and count semantics are unchanged. Existing disabled v1 is upgraded only when exact route is recognized and no jobs exist, preserving admin tier prices. Interactive regions, palette and sequential output remain outside this contract.

### HappyHorse 1.0 — separate text and one-photo routes (offline)

Source `c310c499d9a5717c71b58d4edd941d07503c667f`: `artflow/bot/keyboards/models.py` 207–222 and `artflow/api/kie_model_specs.py` 601–617. Source tiers: text 720p = 4, 1080p = 8; photo 720p = 5, 1080p = 10 APIX credits per requested second. The source duration selector supports 3/5/8/10/12/15 seconds. [Provider model page](https://kie.ai/happyhorse-1-0) and [text contract](https://docs.kie.ai/market/happyhorse/text-to-video), [photo contract](https://docs.kie.ai/market/happyhorse/image-to-video) identify the original 1.0 family (not 1.1). The public upstream price is 28/48 KIE credits per output second. Integer duration, default seed zero, explicit five text aspect ratios; one own original first-frame image in image_urls, no ratio. Provider photo constraints are JPEG/PNG/WebP ≤10 MiB, each side ≥300 pixels, aspect within 1:2.5–2.5:1. Enforce those at quote and private upload from bounded original headers, without changing generic formats. No arbitrary seed controls, reference-to-video, video edit or unsupported audio settings. Exact input echo, receipt credits, output duration, and original MP4 are required. No partial or ambiguous capture. The two explicit local staging commands are `stage-local-kie-happyhorse-text` and `stage-local-kie-happyhorse-image`; routes are disabled and no actual account margin, callback, or CDN proof claimed.

### Kling 3.0 single-shot — text and first/last frames (offline)

Source `c310c499d9a5717c71b58d4edd941d07503c667f`: `artflow/bot/keyboards/models.py` 90–98, `artflow/api/kie_model_specs.py` 248–258 / 512–518, `artflow/api/kling_grok_service.py` 264–332. Source catalog tiers std = 6, pro = 8, 4K = 10 APIX credits per requested second; legacy 2K is not a public selectable resolution. The source single-shot service supports one first frame or two ordered first/last frames, source default sound true. [KIE official schema](https://docs.kie.ai/market/kling/kling-3-0) and [current model pricing](https://kie.ai/kling-3-0) verify 3–15 integer seconds sent as a string, std/pro/4K, 2500-character prompt, sound bool, multi_shots false; text ratio required, source frames determine image-mode framing. Upstream with sound 22.7/30.2/75.5 KIE credits/sec respectively; without sound 15.1/20.2/75.5. Source retailer rate is resolution-based regardless of sound; retain that rule and separately require exact sound-specific supplier receipt. Source-frame original JPEG/PNG up to 10 MiB/file and 20 MiB aggregate, ordered bound image_urls verified in receipt; no conversion. Text mode sends no photo or element references. Source/native app and bot offer sound switch; photo mode omits explicit ratio, and first/last semantics are labeled. No multi-shot or named elements included, no live route/account/CDN proof. `stage-local-kie-kling30-single` stages disabled contract only.
