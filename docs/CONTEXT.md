# Execution ledger

Baseline: empty apix_max repository; APIX source c310c499d9a5717c71b58d4edd941d07503c667f. Audit covers 257 API operations, 671 handler registrations, 25 FSM groups, 52 DB tables, 44 public model cards.

Scope: independent MAX bot and Mini App, no server deployment. The existing React UI must be carried over in full. Source import is not a running MAX application.

## Milestones
- [x] Inventory and import exact full frontend (including all tests, assets and lock file).
- [x] MAX-only identity foundation, verified WebAppData, secret-protected webhook intake, explicit reply worker, local API bootstrap, separate MAX bridge. Production/device checks remain deferred.
- [ ] Initial schema/migration exists for independent users, reply outbox and catalog. PostgreSQL integration, ledger, catalog admin and pricing still needed; payments remain off.
- [ ] Image, video, music, analysis, assistant: unified provider routes, durable tasks and settlement, owner-scoped references.
- [ ] User works, media delivery, feed, trends, repeat plans, Pinterest, prompt library.
- [ ] Partners, settings, moderation, admin operations, full parity of flows and permissions.
- [ ] All local/CI regression checks and actual MAX device checks; production separately authorized.

## Security / release boundaries
No Telegram identity, keys or shared databases. MAX initData verified server side; platform chat ID separate from user ID; no unsolicited notification or broadcast. No real generation, real provider credentials, payment, webhook registration, cloud hosting or server actions during development.

Source docs: https://dev.max.ru/docs/webapps/validation, https://dev.max.ru/docs/webapps/bridge, https://dev.max.ru/docs-api/objects/Update, https://dev.max.ru/docs/legal/requirements. Existing frontend's Telegram transport, old URLs and pricing paths are pending migration and must not be used in a real MAX release.

## Foundation implementation
Secret-validated MAX launch payloads only; no unsafe client identity. HMAC issued within 1 hour, duplicate keys rejected. Original UI sources retained, new active entry point uses MAX SDK and same-origin APIs, old standalone entry points inactive. Reply outbox claims before send; timeout unknown, no auto retry. Initial migration is explicit, never automatically applied to the server.

## Ledger & catalog slice
Initial isolated wallet: integer minor units, atomic reserve/capture/refund and credit claims, immutable entries, owner-scoped read API. Seed contains only public APIX display card names and active catalog variants, not technical provider keys or user data. All 170 variants and six plans disabled; repeated local seed does not overwrite admin prices. MAX catalog UI shows planned models without a generation action. Separate local catalog admin can edit price with optimistic revision and audit entries. Payment provider, provider capabilities/quote contracts and actual generation remain future work.

## Generation core slice
- Added migrations 0004/0005: owner-scoped durable generation jobs and bounded byte-preserving media objects. No production storage or adapter configured.
- Server quote validates the verified model-specific contract and revision; idempotency is scoped per internal user plus canonical request hash; job + reserve are one transaction. Terminal result + wallet capture/refund are atomic. Ambiguous submits hold funds and never automatically resend; stale claims become unknown; read-only polls are throttled and terminal transitions use compare-and-swap.
- Separate MAX API: `/api/v1/generate/{kind}/quote`, `/api/v1/generate/{kind}`, `/api/v1/history`, `/api/v1/generations/{id}`, private raw `PUT /api/v1/media/reference`, authenticated media and job downloads. All generation/upload submissions remain disabled in default application wiring. Existing legacy generation forms are not yet migrated to these new typed intent endpoints; provider contract mapping, real media/object storage, UI integration and delivery remain pending.
- Tests use synthetic provider outcomes only. Model contract must be explicitly verified, price rules are fixed or per-second only when configured, no fallback guesses from public price-card seed. Result media bytes are not converted; downloads use attachment and no-store/nosniff. No third-party fetch, paid operation, or notification.

## Neironych adapter slice
Added explicit offline-tested provider transport and version-pinned routes against the official public SDK OpenAPI (`d27b658`). Persist UUID before a submit; both operation headers match; recover using read-only receipts, never resend a paid POST. Exact endpoint seams: image generation/multipart edits, text chat/responses, asynchronous video and authenticated same-origin content. Preserve output bytes, do not fetch arbitrary external result URLs. Missing explicit nonchargeable billing proof remains held. No default provider route, keys, or network worker. Music, media upload tickets, per-model capability/price mapping, model-specific frontend generation and production storage remain pending. See docs/NEIRONYCH-CONTRACT.md.

## Native studio slice
The original studio now uses typed MAX intents for explicitly activated, verified image/video models. Pricing is confirmed by the server, exact owner-scoped submission keys are written before sending, and uncertain responses are recovered without introducing a new charge. Known not-admitted failures must also be confirmed via owner-scoped lookup. Original reference bytes use private MAX uploads; result image/video preview and download use authenticated same-origin media, with external publication disabled until ACLs are implemented. Unsupported advanced parameters fail explicitly rather than being dropped. No provider or model activation, paid request or server action. Production media/streaming, native payment, advanced model contracts and other domain UI remain pending; actual MAX mobile WebView support for safe intent storage must be verified before activation.

## Revocable MAX feed slice
Owner explicitly publishes a completed original image/video result, without its prompt or input references. The public alias is distinct from the private media identifier, no-store, and revoked on removal; republishing rotates the alias. Gallery ranks recent/top/day and own works; likes are unique by viewer, author self-likes are excluded. Private originals and wallet state are preserved on removal. Feed publication is off by default; native repeat and channel sharing are not enabled until their separate privacy/attribution and MAX contracts are implemented. Prompt library and moderation are subsequent slices.

## MAX native repeat slice
Only explicitly published compatible image/video recipes are repeatable during opt-in development. The plan exposes model/settings and ordered input slot count, never the source prompt or private reference IDs. The viewer replaces every slot with their own image; duplicates and order are retained. The server reconstructs the original prompt/configuration, quotes the current revision, and atomically admits a durable job/reservation. A repeat stores its direct source and immutable root creator, including repeat-of-repeat chains. Completed repeat counts exclude failed/pending work. Previously admitted exact retries recover after source revocation; fresh launches from revoked aliases are denied. Repeat history redacts the original prompt. No commission policy or payout has been enabled; native repeat and feed remain disabled by default.

## Prompt library and moderation
Separate MAX library records with explicit consent and pending/approved/rejected/deactivated state, immutable prompt text and owner-bound optional uploaded cover. Only approved content enters the public catalogue; unapproved text and covers visible to owner and separately granted moderator only. Public cover aliases revoke on deactivation. Distinct viewer likes/uses are idempotent and do not charge; using an approved open prompt prepares an editable native draft, never launches generation. Owner can explicitly send their own completed generation prompt to review; closed repeat prompts are rejected. Moderator role is separate from pricing admins and self-approval is forbidden. Default disabled; no real user data, paid call, or deployment.

## Curated MAX trends
Separate manager role and draft/edit/publish/archive lifecycle with revision checks; new trends enter their selected folder first. Native category shelves/items, signed MAX links, revocable image/video covers, explicit ordered viewer image slots with individual captions, and server-side hidden recipe. Same typed quote/intent and atomic wallet reservation as direct/repeat jobs, exact recovery after archive, root curator preserved and count only completed jobs. Own trend results remain private until explicit feed publication; hidden template prompts cannot be published to the library. Existing native repeat sheet renders the trend slots and quotes; MAX deep links prepare, not launch. Basic verified image/video recipes supported; model-specific advanced HappyWan/Seedance materials and user fields remain separate. Default disabled; no server or actual provider calls.

## Model registry slice
10 version-pinned Neironych candidate base models/26 tiers staged via a catalog-admin-only local CLI, never enabled. Source credits and public upstream RUB rates tracked independently. Exact tier quotes, complete optimistic tariff updates, per-resolution video costs, quality-to-resolution mapping and bounded ordered input bytes; all candidates exercised using mock HTTP transport. Live provider billing finality, account entitlements/margin and advanced model reference contracts remain blockers for real activation, without blocking offline development.

## Advanced reference transport slice
Reference duration metadata from bounded local ffprobe; byte storage unchanged. Pinned SDK media-ticket POST and credential-free, no-redirect storage PUT; explicit host allowlist and expiration guard. Offline HappyWan mixed reference candidate plus exact measured duration quote and upstream usage comparison; mismatches stay held for reconciliation. Seedance 2.5 transport-only candidate, no guessed edit or input-video billing. No real routes enabled. Full native special-model editor bindings, large-file object storage and verified production billing remain further work.

### Refund reconciliation
Independent, disabled-by-default T-Bank full refund read-only status worker,
source-based monotonic proportional accounting, original immutable payment
ledger proof and separate credit/referral debt events. Missing exact partial
or chargeback evidence remains review-only; Lava authenticated v3 event
adapter pending. No real refunds/settlement/deployment.

### Lava signed refund events
Isolated HMAC v3 signed normalized inbox, replay/identity dedup, paid
confirmation fence, independent read-only payment-intent corroboration, exact
full-only settlement. Unresolved partial/disputes remain review holds, not
fabricated reversals. No live registration, money or server action.

### Feed author rewards
Independent source-derived 500-kopek default and audited policy, immutable
repeat admission intent referencing the original root creator, exactly-once
local terminal captured-payment settlement into the common referral balance.
No self/curated/failed/free payout, no private remixer identity disclosed.
Real reward admission and worker disabled pending funding/anti-fraud review.

### Referral antifraud
Source 60m/25 L1/95% inactive/no net paid threshold, revisioned policy,
parent-serialized first touch, one durable scoped review hold, role-separated
review release/keep with audit, no automatic ban or wallet confiscation.
Disabled defaults and bounded local catch-up worker; no actual activation.

### Expanded model candidates
19 mode-specific offline candidates / 43 price-tier proofs; Seedream 5 Pro
text/edit, GPT Image 2 text/edit and GPT2.5 Sunburst exact documented sizes,
Wan3/Prime, MiniMax H3 and Kling4 text-only conservative routes. Native controls
reflect confirmed options, no legacy quote for staged routes, Kling usage
seconds required. Not actual activation or full advanced model parity.

### KIE Market independent transport
Seedream 4.5 text-to-image candidate adds exact source 2K/4K retail tiers
and eight verified ratios, public KIE credit cost separately documented.
One submit, durable task ID, authenticated exact read-only status, bounded
private original result bytes via separate reviewed CDN hosts; no automatic
retry/refund on uncertainty or terminal failure without billing proof.
Separate hard-closed worker and local-only staging. See KIE-MARKET-CONTRACT.md.
No live provider call, activation, or deployment.

### KIE Market image edit
Seedream 4.5 Edit: ordered owner-only three source slots, 2K/4K, verified
binary upload, random temporary URL and filename binding; no public upload
link, no automatic retry after durable claim. Exact ordered receipt digests
before paid POST and verified original input echo on status. Separate
upload review gate remains closed; no production call or deployment.

### Resumable private media ingress
Owner-scoped bounded 2 MiB chunks, exact manifest, atomic finalize/idempotent
private reference, server duration/original bytes, bounded admission/expiry.
Native large audio/video resumes after reselect; original raw path unchanged.
20 MiB default, opt-in local cap up to 100 MiB; source general video 200 MiB.
DB development storage only, separate disabled sweep, no provider activation.

### MAX account administration
Source admin directory and access-review parity: separate user-admin role,
bounded cursor search and page-local aggregates, confirmed paid minus refunds,
revisioned explicit block/unblock and immutable audit. Protected admins cannot
be modified, no wallet or existing generation changes, no customer message,
no source account migration. Existing blocked-account HTTP/webhook checks
apply; real provisioning and deployment remain separate.

### MAX operations queue
Separate read-only operations role, native dashboard with account/queue
sections gated independently; cursor filters and recent 1000-job overview.
Exact same-statement owner/job reserve/debit/refund evidence with safe
diagnostic codes, unknown and overdue indicators. No payload, source user
data, provider ID, retries, status changes, or balance manipulation.

### Manual credit correction (synthetic only)
Source manual adjustment reproduced as a separate review role, exact minor
units, immutable preview and one-time receipt, stale balance/debt/ledger
and access checks, no self or service account changes. Debt-aware positive
credit, available-only debit, no reserves affected, manual non-cash funding
marker, no referral/payment events. Native confirmation and recovery of
same attempt; no live app factory/environment admission.

### Conservative shadow funding provenance
Exact verified paid invoice + corresponding wallet credit; no historical
lot reconstruction or payout eligibility. Worst-case prior cash depletion,
noncash-first target lower bound, releases not counted as new funding,
all incomplete ledger/debt/refund/dispute histories fail closed. Read-only
operations detail and hard-closed live feed reward worker.

### Forward repeat funding observation
New inserted public feed repeats only, after exact reserved debit under the
same account lock: full conservative paid-credit lower bound, immutable
root/remixer/debit cutoff and hash of the wallet prefix. No backfill on
idempotent replay, no claim from partial/bonus/ambiguous funding. Read-only
operations rechecks current capture, prefix and refund/dispute evidence;
returns candidate/review only, never payout authorization or live reward.

### Read-only finance administration
Separate default-off finance role and native 1/7/30 calendar-day MSK report.
Exact paid invoice + original wallet credit; confirmed refund deltas by
receipt date; current unresolved cohort counts separate. Exact integer
minor-unit strings, captured generation credits are not rubles, supplier
profit unavailable. No provider requests, user identities, manual/bonus/
exchange revenue, or financial action. Bounded consistent snapshots.

### Grok Imagine Video 1.5 references
Dedicated source 1.5 card, 1–15 seconds, two existing 480p/720p rates,
five exact fixed ratios. Native typed owner-only seven ordered images,
conservative per-file/aggregate bounds; canonical labels translate to
zero-based provider syntax only in transport. Captured output requires
exact billed seconds; no audio/video/frames/edit or 1080p. Explicit disabled
local upgrade, no live provider call or deployment.

### Grok Imagine two-image task
Source exact task price 2 credits, two results in one standard KIE task,
not per-image multiplication; fixed bundle contract across quote, native
estimate/submit, bot and settlement. Exact 4 KIE credits and two distinct
reviewed ordered results before capture, no pro or reference mode. Local
staging disabled, original media preserved, no live provider call.

### Legacy Grok Video KIE text candidate
Exact source normal text-only video, five source durations 6–30 seconds,
480p/720p existing per-second tiers and five fixed ratios. Separate typed
Market video route in hard-closed worker; exact request/receipt and KIE
credits-consumed arithmetic, bounded private MP4 with measured output
length before capture. Disabled local staging; no live call or deployment.

### Legacy Grok Animate KIE image candidate
1–7 original owned ordered image references, 10 MiB/file and 48 MiB total,
conditional ratio (one derives from source, multi uses explicit fixed ratio),
canonical @Image labels translated only in transport. Durable upload binding
now also supports exact typed video job identity; no external source URL or
source task ID. Exact per-second receipt and bounded measured original MP4;
local disabled route; native/bot/own recipe/trend conditional ratio support.

### Pending local review fixes (after Grok Animate candidate)

- Private reference preview checks declared length before reading and bounds streamed bytes at 20 MiB; large accepted files retain their original reference and show an explicit original-download action instead of an endless spinner.
- Typed video editor surfaces restored legacy upload records without URLs and clears them after confirmation; replacing an existing reference parks its preceding original rather than deleting it.
- Text bot reset checks the same canonical marker parser used at admission, including adjacent @Image 1@Audio 1, plus conservative legacy labels.
- Synthetic-only manual credit per-request status checks exact monotonic wallet/access revision under the target lock; a definitively stale quote can be discarded after authenticated lookup, while transport ambiguity retains the same key. No real admission enabled.
- Local changes pending publication; nothing here constitutes a deployed or device-verified change.

- Kling V3 Turbo T2V offline: exact source 5/7 APIX credits/sec, provider 20.2/25.2 KIE credits/sec, source duration choices 3/5/8/10/15, three aspect ratios, 2500-character cap. Native sound fixed; strict exact provider input and receipt, bounded original MP4, local disabled staging; no live generation or deployment. Kling 2.6 mismatch remains blocked.

- Kling V3 Turbo I2V offline: 1 owner-scoped JPEG/PNG up to 10 MiB, source 3/5 credits/sec, real KIE vendor rates separately 20.2/25.2, original framing and fixed audio. No hidden ratio, unsupported markers, conversion, live upload or deployment. Quote and exact upload binding both enforce the documented route.

- Wan 2.7 T2V offline: 3/5 APIX credits/sec, 16/24 KIE credits/sec, 2/3/5/8/10/12/15 seconds, five ratios, integer provider duration and ratio field, exact source defaults. No audio URL, seed, unsupported marker or live provider action.

- Wan 2.7 I2V offline: source bot/miniapp cap explicitly defaults to one initial photo; KIE separately supports additional final-frame/continuation modes, not exposed by this source route. Owner-scoped JPEG/PNG/WebP ≤20 MiB local, exact scalar first_frame_url and receipt binding, fixed source defaults, 3/5 source credits/sec vs 16/24 KIE, disabled staging and no live generation.

- Wan 2.7 Image Base and Pro T2I offline: standard n=1/2/4 with flat original APIX price per task (verified source bot + Mini App), upstream 4.8/12 KIE credits per returned image. Exact tier options, no hidden sequential/thinking or references, exact usage and all output originals atomically. No enabling until actual cost/margin/account review; no live generation.

- Wan 2.7 Image / Pro unified photo editing (v2 offline): 1–9 ordered own photos, source text-only ratio and 4K restrictions, original-byte bound dimensions and size at quote and transport, exact input_urls proof and flat task pricing. Old disabled v1 can upgrade with no jobs and preserve edited prices. No activation or deployment.

- HappyHorse 1.0 source text/photo routes (offline): exact 4/8 and 5/10 APIX credits/sec, separate upstream 28/48 KIE credits/sec, source duration choices 3/5/8/10/12/15, fixed original seed zero, text ratios only, one private source photo with original byte/dimension/aspect constraints. Exact receipt and bounded original MP4; no live deployment or generation.

- Kling 3.0 single-shot offline: same source card, 3–15s std/pro/4K, 6/8/10 source credits/sec regardless of sound. Text or ordered first/last own photo(s) with source-derived image-mode framing; explicit audio control, exact sound-dependent supplier receipt, bounded original MP4 and local 10MiB/photo. Multi-shot/elements remain closed. No activation or deployment.

- 26.12 15:01 MSK owner scope changed to Neironych-only. Public /v1/models observed 60 IDs (14 images, 13 videos, 33 text), verified existing 18 distinct upstream IDs incl Qwen4 assistant/analysis, 22 local keys, 33 exact route versions. Production app default filters and admits only verified Neironych mappings found in reviewed snapshot, public catalog/admin excludes archived direct providers; KIE staging commands rejected and worker retired unconditionally, source audit preserved. Continue only remaining Neironych media routes. Existing media/wallet/old results untouched, no deployment.

- Neironych-only catalog completed offline base coverage: all public 14 image and 13 video model IDs map to reviewed routes, plus Qwen4 assistant/analysis. New ten use exact gateway/SDK dimensions, pending null retail price (not free), audited full-tier admin price assignment and disabled generation. No advanced tariff is invented; models with unverified keyframe/draft/input-video or per-reference fee remain limited to reviewed modes. No live calls, credentials, payments or deployment.

- Native MAX catalog price editor: dedicated CatalogAdmin role advertised for authenticated profile; complete tier validation, exact positive minor-unit input, explicit confirmation, optimistic revision, authoritative refresh on uncertain save. Shows pending retail tiers and upstream public price evidence only within authorized admin UI. No model activation, account grant, wallet change, production or paid requests.

- Testable public catalog now shared by text bot /models and Mini App. Read-only list shows reviewed photo/video model names and actual active vs unavailable state; no direct-provider or music offers, no fake price/admission. Text catalog preserves any generation draft; clicking an unavailable category displays that category instead of a dead-end menu. Mini App shows retryable catalog fetch state and only supported photo/video categories.

- Reproducible dedicated Linux test runtime/poller in the repository: explicit
  opt-in, separate absolute SQLite, verified MAX identity and empty webhook
  subscriptions, private local API identity, bounded response bodies, durable
  atomic cursor under exclusive lock, organic events only and existing durable
  reply idempotency. Paid admission and payment/referral features remain off
  even if environment flags are accidentally set. No test provider charges.

### 27.12: parity of the MAX text menu with APIX Telegram
Baseline `002e918a`, source `lena_bot@c310c499` main_menu.py and navigation_v2.py,
owner screenshots confirm real MAX start. Preserve source title, eight user
entries and two-column order; admin rows require explicit independent MAX role.
Reuse existing draft, catalog, payment, referral and analysis handlers; add
Create/More navigation and allowlisted MAX launch payloads for existing native
feed, trends, library and admin views. Preserve all prior callback IDs and paid
admission gates; do not advertise music or activate provider routes absent in
Neironych. Pinterest is a separate source workflow not yet ported: retain the
entry and explain availability rather than fake a generation. Test webhook
entry, row ordering, admin denial and read-only routing with actual payloads;
verify frontend launch targets and run tests before PR and isolated test deploy.
Local pre-PR verification: 197 Python tests passed (24 PostgreSQL-only skipped),
227 JS unit tests passed; typecheck and production frontend build succeeded.
Mobile E2E cases cover signed section navigation and unsigned privilege denial;
local Chromium launcher is installed without its binary, so CI must run them.

- Native content parity: MAX text feed/trends/library navigation and exact view-only feed links; same-session public/owner service checks; no new generation admission. See MAX-UX-PARITY.md.

- Pinterest service parity: Nano Banana Pro 2K, ordered owner references, source measurement bounds, standalone local-only test UI and synthetic quote/run contract; private recipe external, no real launch. Native language settings now shared with MAX Mini App profile.

- Native media card parity: dedicated test poller, revocable feed/trend aliases and owner-only results, official reviewed MAX upload hosts, bounded unchanged bytes, ordered attachments, exact Mini App fallback, no paid call. See MAX-UX-PARITY.md.

- Model-first photo parity: source-order model picker, direct editable controls and quick Nano Banana switcher; explicit test reference slots on bot and local in-memory photo selection in Mini App; preserve prompt/parameters across switching and analysis return, no quote/upload/admission.

- Task-first video parity: exact Neironych controls for all 13 video IDs, direct HappyWan settings/long prompt, typed numbered test slots and protected audio reset, local image/video/audio Mini App preview, no paid admission. Unsupported source routes remain closed.

- Hotfix native reference acceptance (baseline #74): isolated real MAX attachment origin i.oneme.ru verified by bounded read; real image refs accepted in both photo/video composers with modeled limits, private queue/status and no debit/job. Existing preview-only and production modes unchanged; other storage hosts require explicit review. Mini App remains local-only.

- Owner-only preproduction (requested after #75): exact authenticated Neironych catalog returned all 60 public identities, no new models invented. A synthetic upload-ticket request confirmed a private HTTPS storage origin, no file uploaded/no generation. The separate MAX account's 11 admin roles are provisioned; real provider execution is restricted to that one verified owner and versioned, explicitly priced routes. Existing source retail prices retained; the ten new pending price tiers require owner's price choice or catalog admin review. Dedicated worker uses separate provider credentials only, bounded scoped leases, no retry of uncertain submissions and definitive receipt recovery. Bot retains native editors and uses actual quote/confirm; existing original-byte MAX reference queue remains, reviewed result delivery origins confirmed via upload ticket metadata. APIX Telegram and default-disabled live runtime unchanged. Actual sales/withdrawals remain closed pending merchant provisioning and shared-liability review; manual preprod owner funding is audited non-cash credit only. Physical real user/provider test remains to be verified.

## 2026-12-27 Native administrator panel
- Baseline #76, 475e4a7b. User requested administration inside the MAX bot, not an app-only link. Native admin entry and /admin render actual role-gated catalog, queue, user counts and finance views. Owner-only preproduction test-credit presets use existing audited preview/confirm, wallet and role checks in one webhook transaction. No generation/payment action or unrelated Telegram changes. Existing Mini App admin remains available; price editing, moderation, and other complex admin operations are not ported in this slice.

## 2026-12-27 Native admin actions
- Baseline #77. Add native catalog selection and explicit /adminprice preview/confirm for active reviewed models; all tier rates required in sorted order, positive prices only, revision guards and existing immutable price audit. Add recent-user directory and explicit block/unblock with revision and protected-account checks. Pending prompt moderation requires own role, complete text (no truncated/cover-only decision), separate confirmation and existing service state checks. No new role grants, provider overrides, broadcasting, merchant or payouts. Long/cover-bearing moderation and additional advanced admin policy screens remain unported; no paid probes.

## T-Bank notification callback (2026-12-28)
Baseline fb3dd4a; Igor requested a standalone bank callback for MAX. Source Telegram `lena_bot` c310c499 uses `/webhook/tbank`, root SHA-256 token, and atomic settlement. MAX keeps its separate store, authenticated GetState settlement and existing fiscal/admission gates. Add `POST /api/v1/max-payments/tbank/events`, disabled by default, token/terminal/amount/order/payment identity checks, durable deduplication and a reconciliation wake-up only. HTTPS endpoint belongs to the MAX domain; no bank credentials, real payments, Telegram modification, or server deployment in this PR. Test route, replay, unknown creation, wrong signature/terminal/amount, terminal/refund status and authenticated read settlement. Skills: payment-integrity, tdd; official T-Bank notification and token contracts.

Public MAX vhost and internal test nginx route only `/api/v1/`; callback path includes v1 to avoid modifying the shared Telegram nginx. Host inspection confirmed both proxies before the authorized isolated rollout.

## 2026-12-29 T-Bank preproduction admission
Igor explicitly approved the normal checkout flow in the isolated MAX owner contour using the DEMO merchant. A separate `MAX_DEDICATED_PREPROD_TBANK=1` opt-in passes the reviewed T-Bank runtime to the existing normal checkout service; owner auth, exact binding, fiscal, worker and admission gates remain mandatory. Default test mode, Lava, Telegram and referrals remain unchanged. No merchant secrets in source. Bank settlement and refund reconciliation use the existing independent authenticated read workers. Do not copy DEMO balances or tax assumptions to a real-merchant contour.

## 30 December: native chat repeat / share compatibility
Baseline aa53aac and Telegram #453. Audit details and remaining release blockers: [MAX-RELEASE-GAP-AUDIT-20261230.md](MAX-RELEASE-GAP-AUDIT-20261230.md). Existing feed/trend repeat services own exact recipe, attribution, ACL and wallet logic; extracted same-session helpers for the bot's atomic event transaction. New native chat draft accepts only exact ordered owned image slots, explicit current quote and confirmation, no source prompt or private reference exposure. MAX `?start=feedview_ID` and `?start=trendview_ID` use verified bot_started payload to open exact card without spending; native share has a read-only public visibility endpoint and copy fallback. Keep all existing owner, provider and financial admission gates unchanged. Physical device and actual paid path remain pending.
## 2026-12-30 Native long-paste parity (P0)
Baseline aa53aac16051a206ba1ebcf41afd639af43b2f20; Telegram HappyWan compose concatenates raw split messages, not separators. The MAX editor previously stripped chunk whitespace and inserted a newline at each boundary, rejecting the final piece of an exact 20,000-character prompt. Preserve raw MAX message chunks when explicit long-paste mode or near-platform-limit chunk is received, retain independent-message newline behavior, and refuse confirmation after overflow until explicitly clearing/replacing the prompt. No API/provider model limit or security policy is relaxed. Photo uses the same composer. Reference captions participate atomically with the media queue, and deduplication remains at the trusted webhook. MAX official message limit is 4,000; model limits are separate.
- Live read-only owner dialog check confirmed the existing reviewed photo host i.oneme.ru (two incoming images). No owner video/audio attachment was available to discover a trusted download host. Dedicated preprod poller already runs reference and result worker futures, with documented reviewed upload origins; no extra worker is required. Native media 20 MiB storage/transport cap remains separate from the prompt fix; larger-storage parity and real video download host verification are follow-ups.
- Test-first native editor reproduced the exact 20k corruption. Synthetic trusted webhook regressions cover literal chunk content, whitespace, overflow, replace, reference caption, deduplicated confirmation, and private output bytes. No live paid generation or deployment in this slice.

## 2026-12-30 Native reference streaming (stage 1, isolated owner only)
Baseline long-paste patch tree c4bb5c1. The native MAX 20 MiB limit was below the documented platform bounds (MAX /uploads: images 50 MB/7680px, video 250 MB, audio 256 MB/60 minutes). Neironych MAX video-reference transport retains its verified 96 MiB total, so a higher platform cap is not a model entitlement. Reproduced actual import failure on valid 21 MiB MP4. Stream bounded HTTP chunks into private temporary file, validate media signature/metadata and digest, write verified bytes to SQLite incrementally with zeroblob + blobopen in the existing owner/draft transaction, rehash exact bytes and roll back on mismatch. No network protocol in ffprobe, no public path, redirects or credentials to storage. MAX token fallback cannot fetch an unknown direct CDN host; official GET videos metadata still requires an explicitly reviewed returned host. Default 20 MiB remains unchanged in all deployments; configurable dedicated owner AV-only cap 20–96 MiB, same value in API/poll, with conservative pending reservation and unchanged model totals. PostgreSQL path remains old bounded implementation. Output streaming and live inbound video host validation remain stage 2, no paid calls or production deployment.

## 30 December: native owner trend manager and T-Bank plan access
Baseline #83 cc311fe, preserve the preproduction owner-only boundary. Separate native management screens require existing TrendManager or PaymentAdminRole and the verified preprod owner (explicit isolated synthetic tests exercise role separation). The trend editor uses existing private recipe validation and optimistic revision transitions for create, edit/model selection, mode/parameters, ordered photo slot labels, owner-private cover selection, complete paged prompt preview, explicit save/publish/archive, and stale confirmation rejection. It does not silently alter settings when switching to an incompatible model, and existing published trends must be explicitly archived before editing as in the canonical service. New cover upload transport remains in the Mini App; chat chooses an already owned reference by metadata, not media copying. T-Bank plan list and positive precise price/credits edit preserve current binding, merchant, activation state and immutable invoice snapshots; no activation, payment, refund or customer detail operation. Existing services support same-session use to commit native admin confirmation and mutation together; HTTP entry points are unchanged. No new grants; no production gate or credential modification.

## 2026-12-30 Native large video results (stage 2)
Baseline stage1 private SQLite streaming; valid 21 MiB result remained processing on the old 20 MiB cap even after confirmed provider billing. Dedicated generation worker and result delivery may opt into the same bounded 20–200 MiB result video cap (default 20 MiB; source TG video capacity 200 MiB, documented MAX upload 250 MB). Read exact original accepted-provider content URL, spill chunks to private temp, validate video signature and SHA, persist exact BLOB atomically with existing owner job settlement and wallet capture, close temporary file even on CAS race/rollback. Native MAX delivery reads BLOB incrementally into private temporary file, validates digest/duration and uploads file stream to the exact reviewed MAX origin; existing token and ambiguous-send policy unchanged. No new paid submission, no altered historical records, no new migration. Disk reserve check before download/export and DB allocation; transient insufficient disk before MAX upload safely defers the same delivery. Provider read interruption keeps accepted task for ordinary read-only reconciliation, never resubmits. Physical MAX media limits and large-result transport still require actual account verification; no paid generation or deployment performed here.
- Mini App authenticated media/download routes use the same SQLite incremental private export for >20 MiB and close the DB session before streaming a FileResponse. Background cleanup removes the temporary file; low disk returns retryable 503, ownership checked before any export. Raw upload policy is unchanged.

## 2026-12-30 Native original image result delivery (stage 3)
Baseline stage2 streaming. A valid synthetic 10880x6120 8-bit BMP (>20 MiB) previously remained unknown despite upstream 200. Dedicated owner worker now parses only bounded image JSON (aggregate 128 MiB, matching upstream image transport), decodes strict base64 incrementally into private disk, verifies format/header and safely decodes first frame using bounded ffmpeg/protocol/pixel/time controls, preserves the original bytes and extension in transactional SQLite BLOB storage. Explicit matching image-result cap 20–96 MiB defaults to 20; effective aggregate JSON envelope includes metadata/multiple outputs. No model resolution-based rejection or resampling. MAX docs allow native images up to 50 MB and max edge 7680; larger originals or non-native MIME go as native file (4 GB MAX ceiling) through exact reviewed file upload host. Same owner/ACL, wallet settlement and no-retry policy, no historical mutations or paid test. Both Mini App private streaming and native file send retain SHA-256. Add absolute upload read deadline around streamed multipart file, retaining existing socket limits and uncertainty handling. Physical large image receipt remains separate.

## 30 December: native work history, public prompt use and deep feed pagination
Native `Мои работы` no longer stops at newest 12: owner-filtered stable job-id seek with previous/next and existing exact-status ACL, fetching only list metadata. Approved library card opens a new exact-model editable composer in chat, leaves existing draft/ordered owner material untouched, does not copy cover/reference or author private data. Canonical library visibility, enabled model/verified route, prompt cap and idempotent usage are checked in the same event transaction/savepoint. No charge/job before explicit normal confirmation. Mini App public feed requests 96-row bounded pages with offset instead of unbounded cumulative limit; dedup and abort/identity guard reject stale filter/account responses. Stable ordering on a fixed dataset; concurrent changes to rankings can shift offsets, explicit refresh starts from page one. API also accepts offset on own feed; own-publications app UI remains bounded to 500. Synthetic webhook/API regressions cover 31 own jobs interleaved with another user's, new-work insertion, 512 visible publications, private/disabled/blocked prompt rejection and no spend. No production config, access or paid request changes.

## 30 December: library search, pending submission, own recipe and own publications
Native library now offers public metadata search (title, description, model and tags, literal wildcard escaping, Unicode casefold for SQLite) and arbitrary own text submission with reviewed model, title/description, text and optional tags, paged visible preview and explicit nonce confirmation. Submission uses the same canonical pending/moderator service and actor transaction; no direct publication, cover/ref copying, paid job or replacement of an existing generation draft. Library output remains approved-only to others. Native original completed-work recipe restores exact own model, options and ordered historical references via canonical OwnMedia ACL; hidden service/trend/repeat recipes rejected, incompatible mode/parameters/ordering fail closed to app. References are borrowed immutable IDs, tagged internally; clear/remove/cancel detach instead of deleting historical BLOBs. Model/metadata limits rechecked with the existing read-only quote validator, no charge until a user chooses the normal explicit price and confirmation. App own publications now uses bounded 96-row private pages with dedup/abort and incremental render. Actual physical device and result-to-reference clone/animate button remain pending; external channel posting and all paid/account/referral gates untouched.

## 30 December: own animation, selected library cover, release acceptance
Native original owned result can start a new editable video task: select exact image output, then current verified image-to-video model; canonical same-session deterministic reference clone, preprod reference budget, original and shared clone immutable on cancellation. Inherited source prompt is never copied, even where an own repeat result qualifies. Source identity rechecked when model selected, no launch until ordinary user price/confirmation. Canonical existing in-memory clone bound 20 MiB is checked before BLOB load; large streamed clone capability remains separate. Native library arbitrary submission now optionally selects existing eligible actor-owned image cover metadata; explicit preview explains cover becomes public only after moderator approval. No new chat upload transport, credential/access/payment change. `MAX-RELEASE-ACCEPTANCE-20261230.md` enumerates physical, merchant, catalog, privacy/referral, Pinterest, admin, channel and remaining UX release gates; global owner-only restriction remains.

## 2026-12-30 HappyWan aspect-ratio parity
Baseline 1b63a423. Live dedicated Neironych model catalog includes HappyWan and all 7 aspect ratios independently validated against the deployed Neironych app local request validator for text/photo/video; Telegram APIX source HappyWan contract accepts the same seven. MAX exposed only 9:16. Add a new immutable reviewed HappyWan ratio route (legacy retained), preserve 9:16 as existing MAX default and all existing tariff tiers, add adaptive, 1:1, 16:9, 4:3, 3:4, 21:9. Existing native bot and Mini App controls are catalog-derived. Explicit owner-only catalog upgrade preserves prior prices and refuses any unfinished HappyWan jobs, bumps revision and records CatalogChange. Quiesce owner bot admission/generation, retain old route environment until calling upgrade, then update exact happywan@route-version allowlist and restart; no new paid request or historical job mutation. Edit mode/70-total refs/other video modes intentionally remain separate.

### HappyWan fractional billing evidence (2026-12-30)
For newly admitted HappyWan jobs with measured video references only, reserve selected output plus measured input duration rounded **up** to 0.01 s, with documented source total <=45 s; retain configured retail tariff. The new server-generated immutable policy/rate/initial reserve snapshot distinguishes existing strict whole/exact billing jobs from this verified settlement path. Public Neironych authenticated GET usage billed_seconds must be finite, positive, exact hundredths, within the admitted cap and >=4 s; invalid or missing usage remains held for read-only reconciliation, with no second POST. Successful delivery and capture plus unused-credit release happen once in the same transaction; original debit/reservation and forward funding claim remain unchanged; job cost records actual verified capture. Admin, finance, funding audit and fixed original-author royalty use exact initial/actual ledger evidence. No edit route enabled and no historical changes or real paid calls. TG comparison: core/happywan_billing.py calculate_reserve/settle_reserve; Neironych app/catalog/happywan_pricing.py and app/inference/router.py public usage. TG's wallet precision differs (six decimals), MAX retains its existing integer minor unit. Existing tariffs unchanged. Synthetic regression includes overcap/malformed usage, rounded fractional quote, same provider job read-only recovery, actual capture, duplicate settlement and mismatched evidence.

## 30 December: synthetic-only MAX channel share contract
Official MAX API documents channel IDs from bot membership events, not a bulk list; `Update.bot_added/bot_removed` omits adding/removing user for channels (https://dev.max.ru/docs-api/objects/Update). A private registry stores only authenticated webhook `chat_id/is_channel/timestamp` membership, rejects old events (equal-time removal wins), never infers channel owner. Per-actor async discovery only exposes channels where current exact bot identity and signed actor are both entitled to write after fresh `GET /chats/{id}` type/status and `GET /chats/{id}/members/admins` checks (https://dev.max.ru/docs-api/methods/GET/chats/-chatId-/members/admins). Selection triggers a second fresh check and explicit private preview of title/id, public work metadata, exact native feedview button, no media attachment. One revision/nonce confirmation transitions a durable intent into claimed outbound post, fresh rights and exact publication public-key/preview check immediately before mock POST; timeout, malformed ack, crash/sending or 5xx never requeue, uncertainty blocks new same-actor/source post even after re-publication. No private source prompt or refs ever sent. MAX forwarding loses buttons; direct `POST /messages?chat_id` inline keyboard link is the documented route (https://dev.max.ru/docs-api/use-cases/sending-messages/keyboard/). Explicit synthetic-only factory flag default false; worker accepts only httpx.MockTransport, no actual post/permission/subscription/worker changes, no TG bridge. Existing runtime polling refuses active subscriptions and does not handle registry events; production webhook+reply/channel-worker migration, safe live permission acceptance and confirmed post remain separate, as do media attachments. Discovery bounds active registry to 16; docs return admin marker but do not describe marker request, so missing exact rights in returned page is denied rather than guessed. No money or customer access changes.

### HappyWan typed reference total (2026-12-30)
TG/APIX total parity and deployed Neironych model contract `video_reference_limits("happywan")` independently confirmed image=50, video=10, audio=10, total=70. v3 exposes this total only for HappyWan, preserving 96 MiB aggregate media, the 45 second input-video duration maximum, existing rates and all per-kind limits. Other model request schemas remain capped at 50; feed repeat's public photo-only slots stay capped at 50. The MAX owner webhook and Mini App retain all 70 IDs in Image→Video→Audio groups with original order within kind; mock transport validated 70 signed tickets, exactly one generation POST, no tickets for invalid counts/foreign media. No real paid jobs or live changes. v1/v2 remain registered. Deploy the reviewed v3 code to all dedicated services first with unchanged v2 allowlist; with owner admission/worker quiesced and no outstanding quote or incomplete HappyWan task, use `upgrade_happywan_reference_total(store, configuration(store, os.environ))` on current verified owner SQLite admin under v2. This changes only catalog capability/version/revision and inserts an audit row, invalidates stale quotes, leaves rates and historical jobs/wallet/media unchanged. Switch exact allowlist from `happywan@sdk-d27b658-omni-v2:happywan-ratios` to `happywan@sdk-d27b658-omni-v3:happywan-70-refs`, validate configuration and restart isolated services. Back up online before migration; no destructive restore after any accepted task or financial writes. Active/unverified edit, other model video inputs, physical MAX client delivery and higher media limits remain separate review.

### HappyWan edit v4 (2026-12-30)
Verified live Neironych `validate_request("videos/generations", ...)` without submitting a job: `omni_reference_task_type:"edit"` accepts one or multiple source videos with optional images/audio, same quality tiers and audio switch. It rejects missing video or explicitly provided duration/aspect_ratio. Supplier reserve upper bound is 45 output + 45 input = 90 s; public successful receipt's canonical billed_seconds uses verified hundredth-second usage (app/catalog/happywan_pricing.py; app/inference/router.py). TG/APIX source core/happywan_billing.py calculate_reserve(output_seconds=None) uses measured video refs plus 45 output, ceil hundredths, same retail rate; MAX integer minor credits retain their existing precision. v4 introduces model-scoped mode edit only, mandatory video, no inherited output parameters in wire, 96 MiB and 45 s total input guard. New quote explicitly displays a maximum refundable reserve, requires confirmation, and uses the immutable #92 exact partial capture/refund only on a verified authenticated result. Invalid/overcap/missing usage stays held and reconciles original job, never another paid request. Native webhook, Mini App mobile Chromium and own recipe restore verified with synthetic media/HTTP mocks. No real edit calls, no deployment or activation.
Opt-in migration: deploy all dedicated services supporting v3/v4 with unchanged v3 allowlist; quiesce owner admission and worker, no outstanding quotes/nonterminal HappyWan jobs; online SQLite backup; exact owner admin command `upgrade_happywan_edit(store,configuration(store,os.environ))`; switch exact allowlist from `happywan@sdk-d27b658-omni-v3:happywan-70-refs` to `happywan@sdk-d27b658-omni-v4:happywan-edit`, preflight and restart. Contract revision/audit only; prices, historical jobs, media and wallet unchanged. Old v1-v3 remain registered; edit rejected for every other route. Real provider output and physical MAX client still require separate controlled acceptance.

### Seedance 2.5 photo/audio default-mode subset (2026-12-30)
Live APIX TG caps confirmed Seedance2.5 text/multimodal, 30 photos and 10 audio files, local audio validation MP3/WAV original (15,000,000 bytes/file), 2–30 seconds/file and <=30 seconds cumulative (api/seedance25_audio.py). Live deployed Neironych validate_request independently accepts audio-only and photo+audio in ordinary default pricing mode, selected-output reserve 5 seconds at 5s selection; no video references in this slice. Dedicated key authenticated pricing/me verified default rates 12/23/57.13 ₽/s at 480p/720p/1080p. Existing MAX rates 4/7/13 credits/s and six active plans min 9 ₽/credit => 36/63/117 ₽/s local gross retail **at equal billed seconds only**. No tariff changes; preserve original media bytes and ownership. Model-specific audio checks in quote + transport before tickets; max 40 total, 96 MiB aggregate, canonical labels and exact selected output receipt. A differing or missing positive supplier usage remains held and read-only reconciliation; never charge extra or resubmit. The gateway's generic settlement does not independently bind actual usage to the reserve, so no claimed supplier-cost cap/procurement guarantee on arbitrary receipts. Seedance2.5 video input/edit/extend/draft remains closed: live gateway reserves selected output+30 and uses separate edit price 9.8853/19.062/43.3135 ₽/s; public billed_seconds lacks source/output decomposition. TG local retail for video references is output+ceil(measured input), which cannot safely be assumed equal to supplier billing; e.g. 4s+2s local at min retail36=216 ₽ vs potential 34s×9.8853=336.10 ₽. Seedance2.6's separate exact video-input tier/minimum-duration contract is not a TG analogue.
Opt-in owner-only audit migration `upgrade_seedance25_audio(store, configuration(store, os.environ))` from exact old `bytedance/seedance-2-5@sdk-d27b658-seedance-image-v2:seedance-2.5` to `bytedance/seedance-2-5@sdk-d27b658-seedance-audio-v3:seedance-2.5`. Deploy compatible code first, quiesce owner admission/worker, zero outstanding quotes/unfinished tasks, online backup, then upgrade and validate changed allowlist before restarting exact services. Both immutable routes remain registered, revision invalidates stale quotes, prices and historical data untouched. Native webhook, Mini App serializers, provider transport and pricing checks use synthetic files/mock responses, no paid calls/live changes.

### Paid smoke incident: NB2.1 lost synchronous response (2026-12-30)
Live owner-authorized single-image smoke confirmed provider accepted and charged 2.00 ₽, but the MAX synchronous response was lost and the job remained unknown/held. The authenticated exact by-client-request-id receipt was completed, both operation correlation IDs matched, model nano-banana-2.1, mode images/generations, resolution 1K, one authenticated result asset on official origin /api/v1/media/<UUID>/content; asset UUID differs from generation UUID. Owner read-only result fetch confirmed original JPEG 1024×1024, Content-Length 576384, SHA-256 verified; no repeated POST or historical job mutation. Neironych app/inference/router.py calls persist_single_image only for this model with exactly one result, app/inference/image_results.py stores validated original raster before completed settlement, and app/generations/router.py binds exact partner/client request receipt and exposes an authenticated asset URL. This narrow recovery accepts only reviewed NB2.1 single image-edit-v2 route with exact matching operation/model/mode/quality, completed positive actual charge (billing_status not in documented receipt schema; if supplied must be charged), one result and canonical HTTPS authenticated media UUID. Never fetch signed share/foreign URLs or retry POST; no redirects, required complete bounded Content-Length, original signature/MIME/decode and SHA-256 verification before existing atomic BLOB/job capture and native delivery. Other image/multi-output receipts lacking verified stored assets remain held. RED reproduced lost POST then valid result ignored; synthetic GREEN covers mismatches, missing/truncated/redirected/corrupt bytes, exactly one provider POST/capture/result/delivery, and original >20 MiB BMP file fallback. This PR itself does not mutate live job, money, or submit paid requests; deploy separately after exact CI to let existing reconciliation consume original receipt.

### Native MAX rotating video CDN import (2026-12-30)
Live owner-authorized MAX delivered videos' authenticated official token GET returned concrete rotating playback CDN hosts maxvd238.okcdn.ru, maxvd349.okcdn.ru, direct attachment maxvd639.okcdn.ru. Official https://dev.max.ru/docs-api/methods/GET/videos/-videoToken-/ documents authenticated token lookup and mp4_* playback variants. Actual read-only CDN GET 200 video/mp4 without MAX credentials/cookies/redirects, playback 360×640 (~4s/~2s), bytes/hash differ from original stored 480×854; it is a MAX-generated variant, not original. Independent real test pinned a globally routable DNS result to the TCP destination with original Host and TLS SNI, HTTP200 47379 bytes and identical SHA to prior readback. The numeric hostname family is observed from trusted token metadata, not advertised as a blanket domain allowlist.
Fix: retain existing reviewed direct i.oneme.ru behavior; rotating maxvd[0-9]{1,6}.okcdn.ru is never a direct download-origin, even if configured. Discard unknown direct URL when a valid attachment video token exists, fetch ONLY exact authenticated official token metadata and check token identity, choose highest reviewed MP4 (no HLS, no arbitrary host/URL). Numeric CDN branch requires canonical HTTPS hostname, no credentials/port/fragment/backslash, all DNS A/AAAA results public unicast; pin verified IP, original Host/TLS SNI, no auth/cookie/redirect (runtime client trust_env=False, TLS verification enabled). Bounded complete Content-Length/identity, signature MP4 and measured duration from actual bytes; preserve exact bytes/hash and label MAX variant in owner draft, never infer original byte equivalence or duration from supplied metadata. Negative tests token mismatch, direct URL without token, arbitrary host, userinfo/port/fragment/private/mixed DNS, redirect/truncation/oversize/non-MP4; native webhook synthetic 360p verified reference/quote and existing direct original untouched. No paid calls, no live re-import, no new host wildcard or configuration changes. Physical incoming user's actual upload still needs acceptance; output playback readback alone is not that proof.

## 2026-12-31 Native Back navigation

Baseline `b3e98643`. Telegram native photo editor provides `← Назад` to Create; MAX's generic input/confirmation lacked explicit Back, and initial photo/video menus used a Home label. Scope: explicit Back without cancellation, current draft/refs retained where present, stale quote cannot launch after return. Native photo/video editor navigation remains separate from cancellation; no provider, tariff, schema, transport, or Telegram changes. Acceptance: signed synthetic webhook callbacks for input and quote, no debit/job; existing editor/navigation regressions remain green. Physical MAX client verification remains for rollout.
- Verified RED: generic prompt had no Back button. GREEN: 18 focused tests in the bot-flow/photo/video suites plus the regression; second focused run 2/2 new regressions including native entry/back/draft and stale controls. No paid calls.


### Native photo prompt immediate admission (2026-12-31)
Owner explicitly requested launching ordinary photo generation on sending the prompt. Active native paid photo editor uses the existing validated quote and transactional confirm on the same MAX event; the event receipt deduplicates replay. Explicit long-paste assembly, captions and incomplete references stay drafts; previews and video retain explicit confirmation. Insufficient funds opens available payment plans with the original quote preserved and no invoice creation. No migration, merchant, model, route, or price change. Verification: native preproduction webhook regressions, duplicate event, exact selected aspect ratio, ordered reference readiness and payment admission without invoice; no live paid request.

## 2026-12-31 Native /start resets all conversation state

Baseline 6888c951. Telegram `CommandStart` clears FSM before public deep-link routing; MAX redisplayed drafts or intercepted /start in payment, repeat, management and other nested flows. Scope: atomic reset before any state dispatch, abandon current/nested draft import slots without deleting media assets, preserve accepted jobs/invoices/wallets and published items. Old nonce and detached admin confirmations may not admit an operation after reset. Signed webhook regression for reset during quote, nested flows, duplicate /start, stale confirmations and recognized deep links. No production/generation calls.
- Verified RED: /start displayed the active quote instead of home. GREEN: 49 focused tests passed (all nested drafts, payment/invoice retention, stale admin preview, native and typed deep links, repeat, channel draft reset, accepted job and reservation). Existing manual-credit replay remains idempotent. No paid calls.


### Native checkout handoff and acquiring TLS (2026-12-31)
Observed isolated owner invoice `unknown_create` without a checkout URL. Signed read-only CheckOrder failed before HTTP with certificate-chain verification; DNS and TCP were healthy. T-Bank acquiring documentation requires additional reviewed CA trust (https://developer.tbank.ru/eacq/intro/certificates/); the worker accepts an optional operator-reviewed PEM mounted read-only at `/app/config/tbank-ca.pem` via `MAX_PAYMENT_TBANK_CA_BUNDLE`, extending only that worker/refund client's default certifi roots, hostname and chain checks intact. Invalid files fail closed, no retry of uncertain Init. Native bot emits the official MAX link button only for a valid current owner checkout; Mini App opens the authorized URL once for its freshly confirmed invoice when bank checkout becomes ready via MAX Bridge `openLink`, retaining the manual fallback. Historical/recovered invoices do not automatically open; customer copy is provider-neutral. No migration/payment credential or callback change. Synthetic tests validate strict trust, native link and no duplicate POST; no paid call made by development.

Exact CheckOrder ErrorCode 335 is accepted only with `Success=false`, exact published order/terminal error-message echo (any structured echo must match), no PaymentId, checkout or payment list; after a two-minute age grace and once `unknown_create` is durable. Any callback blocks release. It marks the local order failed, clears the active slot and never retries Init or changes wallet/ledger. (https://developer.tbank.ru/ecosystembundle/intro/errors/error-codes.)

### MAX native slash commands (31 Dec 2026)
Telegram registers seven public commands on startup. MAX uses a distinct
profile endpoint; the dedicated test bot's authenticated GET /me returned
commands=null, explaining the missing native suggestions. Implemented the
same seven public commands and the native /prompts alias for /library.
The explicit command `python -m apix_max.max_commands` checks the configured
MAX identity and command profile without writes; `--apply` registers only
an empty profile and verifies its readback, refusing mismatched identities
and existing non-identical commands. Admin stays role-gated in the bot, not
advertised globally. Run the command only after a release with all native
content flows is deployed, using the intended MAX-only runtime environment.
No automatic profile writes, webhook changes, paid calls or Telegram
changes. Official contract:
https://dev.max.ru/docs-api/methods/PATCH/me/commands/

### Direct payment entry (2026-12-31)
Native MAX package buttons use the official open_app payload contract (https://dev.max.ru/docs-api/objects/NewMessageBody); the payment selection is a navigation hint only. The signed Mini App fetches current allowed plans, re-quotes the exact provider/key and requires a valid receipt email plus explicit «Оплатить» before issuing an idempotent invoice. Existing active payments take priority over new packages. READY native checkout uses exactly one link button; pending/unknown shows only an open_app continuation, no new invoice, manual check or cancel offer. Mini App background refresh handles settlement, existing safe cancel/reconciliation API stays unchanged. Native continuation may attempt bridge openLink once for its selected existing invoice; documented bridge click requirement means the explicit same-invoice payment link remains the reliable fallback, no claimed silent redirect (https://dev.max.ru/docs/webapps/bridge). Tests mock the real native /balance entry and explicit bridge click. The accepted NEW payment lacking URL was already unknown_payment at Init; GetState/CheckOrder have no checkout URL to recover. Log sanitized Init missing-link reason, never URLs, payment/order IDs or provider bodies. No broadening URL trust or repeated Init.

### MAX command registration optional BotInfo field (31 Dec 2026)
The deployed test bot returned a valid HTTP200 BotInfo with expected username,
is_bot=true, positive user_id, first_name, and no commands key. Official BotInfo
declares commands nullable/optional. Accept this documented unconfigured form
along with null/empty lists, only after validating required identity fields;
preserve refusal for malformed/different existing lists or mismatched identities.
The initial deployed CLI correctly made no PATCH when it saw the omitted field.
Regression covers absent, null, empty, malformed and differing profiles.
https://dev.max.ru/docs-api/objects/BotInfo/

### APIX TG canonical read foundation (2026-12-31)
Opt-in `APIX_MAX_CANONICAL_READ_ENABLED=1` selects isolated MAX ASGI read/link application before legacy services. Default 0 preserves independent legacy bot/app; no direct access to Telegram database, assets or bot credentials. Set fixed `APIX_MAX_CANONICAL_ORIGIN` HTTPS origin, scoped key id and secret >=32 bytes separately on MAX (never browser). HMAC contract: UTF8 newline-separated apix-internal-v1, METHOD, exact raw path+query, key ID, positive decimal int64 MAX actor, timestamp, 32-hex nonce, body SHA256, no trailing LF. JSON POST link requests exact `{}`; signed fresh requests with verified MAX launch / trusted webhook only. Both native and Mini App explicitly start challenge, TG private /link <one-use code>, TG confirms, then MAX confirms; status and cancel owner-scoped. No fabricated tg_id or automatic matching/migration. Existing local balance shown separately, local history/work/invoice unchanged; shared snapshot strings credits/referral_balance_rub are distinct units.
Canonical read app mounts only signed canonical endpoints + health/config/webhook/static; legacy generation, payments/callbacks, wallet, admin, publishing/reaction/repeat/trends etc not mounted. Native command claim commits before remote HTTP, no replay of uncertain action; pending native code scrubbed at dispatch claim including expiry with five-minute reply TTL. Separate poller canonical reply marker excludes legacy outgoing queue, disables reference/result tasks, payment/generation/refund/reward worker entrypoints stop in read mode. Before any future cutover, quiesce all legacy workers and reconcile outstanding legacy invoices/jobs/reservations; no activation in this PR. Existing MAX owner balance/jobs/unknown payment remain separate and unresolved.
Public feed recent only, opaque signed central cursor, exact result DTO filtered; no prompts/private refs/provider URLs. Each approved result URL must be exact configured canonical HTTPS origin + /internal/v1/feed/{generation_id}/media/{0..5}. Browser receives actor-bound expiring HMAC media handle, not URL, in JSON. Authenticated local POST is read-only and signs central GET on every view, central publication ACL rechecked; no redirect or external origin, 20 MiB image/100 MiB video temporary bounded spool then streamed, no Range in first slice (browser blob allows seek once loaded). Tokens in JSON body not access-log paths. UI and native explicitly read-only. Synthetic MAX webhook/launch and mock TG services only; no live payment/provider/network tests, physical client and cross-service deployment not verified.

### Canonical Nano Banana 2 owner pilot (stacked, 2026-12-31)
Separate disabled flag `APIX_MAX_CANONICAL_NB2_PILOT_ENABLED=0`, explicit `APIX_MAX_CANONICAL_NB2_OWNER_MAX_ID` and canonical read mode required. Separate delivery flag `APIX_MAX_CANONICAL_NB2_DELIVERY_ENABLED=0` plus normal MAX send flag. Additive migration 0035 creates transport intents and native photo draft only; no legacy balance/history/receipts copied or changed. Native /photo -> a single MAX text message (up to 4000 chars) -> verified quote -> explicit confirm. Mini App text up to 20000 characters and exact signed central JSON <=64 KiB; no silently truncated prompts, refs, multiple outputs or other settings. Only NB2 1K 1:1 count=1.
Owner-linked canonical account checked before quote, submit, status, media, upload and delivery. Central quote ID & original credit decimal string stored, stable locally-created request_key persisted before admission. One active intent per owner via partial unique SQL index; one compare-and-swap claim commits before remote POST; concurrent, crashed, malformed or 5xx/409/rate/unknown responses never repeat POST or generate new keys, only signed GET-by-request/status. Recognized definitive 402/422/413 exact detail code pre-admission rejections may release slot; 409 and owner/lookup ambiguity hold. Canonical TG sole reserve/capture/refund and job writer; no MAX ledger/provider/invoice/job writes. Accepted terminal failure receipt retained and no implied settled charge. No local prompt archive.
Separate worker `python -m apix_max.canonical_pilot_worker` only polls signed central receipts and optional owner-scoped MAX delivery. Private exact job media path verified, no redirect, <=20 MiB image preserved. Mini App authenticated media view remains available after send unknown. Delivery claim commits before upload/send; no ambiguous retry or duplicate delivery; central owner validated again immediately before send. No automatic live provider invocation or deployment in this PR. Native /start and /menu abandon only pilot text draft, never canonical accepted intent.

### Canonical finite model catalog foundation (stacked, 2026-12-31)
Internal-only `CanonicalCatalogClient` disabled by default, canonical owner pilot and active link required. Signed GET /internal/v1/catalog uses existing scoped MAX HMAC. Strict central DTO revision SHA256 over exact ordered items JSON (UTF8, sorted keys, compact), finite explicit text variant settings, no Cartesian options, malformed/duplicate/revision mismatch fails closed, no local catalog fallback. Initial reviewed compatibility ONLY canonical revision `canonical-nb2-text-1k-1to1-v1` + exact Neironych model `nano-banana-2` ↔ MAX reviewed `sdk-d27b658-image-edit-v2:nano-banana-2` text 1K/1:1/count1. The older matched-v1 route lacks explicit aspect ratio and is not suitable. Registry verifies actual route is in NeironychOnly public snapshot and typed reviewed image candidate. Every other provider/model/variant/version omitted until independently reviewed; no provider identity in public view. Central raw prompt byte cap (16000) intersected with verified MAX local 4000 chars; actual prepared exact NB2 JSON <=65536 bytes, no truncation. Pure prepared request keeps revision/variant identity; existing #107 admission and UI are unchanged, no mounted generic route or generic provider/model support, no deployment. Future central adapters must review exact route+tariff+receipt+mode/media before adding explicit manifest variants.

### Canonical payment fake-only MAX transport/UI (stacked, 2026-12-31)
Code-level live verified remains false: an environment flag cannot activate merchant checkout; factory accepts explicit disposable SQLite synthetic owner client injection only. Signed central plans/quote/admit/status use exact TG DTO; no direct bank API, merchant settings or legacy PaymentInvoice/wallet mutation. Separate additive 0036 durable transport record contains owner/account, exact amount and quote token until one CAS claim + stable request key. Token scrubbed at claim before external HTTP; receipt email validated same bounded ASCII and never persisted/logged, checkout URL never stored locally. Any uncertain/409/transport/5xx outcome keeps original unresolved intent, only signed GET-by-request/status; no new quote/invoice, exact 422 invalid_body can release. Pending legacy MAX invoice independently blocks new canonical purchase, no cancellation/migration. Native plan open_app signed launch preselects exact current server package; existing awaiting invoice emits one provider-neutral verified HTTPS link, pending one continuation. Mini App requires explicit receipt email+pay action then best-effort one bridge openLink after validated awaiting response, explicit payment link fallback, background status; no check/cancel payment buttons, canonical /me refresh on confirmed paid. Exact allowed host/no credentials/fragment/port/redirect, no bank provider names. No real merchant/live adapter, funds, payment or deployment; synthetic real TG fake runtime cross-contract only.
### Canonical owner pilot: reactions, publications and private works (2026-12-31)
Separate default-off gates `APIX_MAX_CANONICAL_FEED_WRITE_ENABLED=1` and `APIX_MAX_CANONICAL_WORKS_READ_ENABLED=1` require canonical read mode and explicit authenticated MAX test owner (same dedicated owner identity as canonical read). The signed /canonical/me result exposes capabilities only to the linked owner; unavailable routes are absent. No inferred Telegram ID, local counters, feed reward writes, local jobs, payment or legacy fallback.
Native feed reaction detail reads central GET /internal/v1/feed/{id}/like ({id,liked,likes_count}); explicit desired-state PUT with exact signed JSON {liked} (no optimistic toggle). Native claimed webhook duplicate is not replayed. Mini App lazy-checks actor state before offering the button; uncertain failures require fresh explicit GET. No share or repeat buttons without an approved canonical link/admission contract.
GET /internal/v1/works uses actor ownership and opaque cursor, strict safe DTO without prompt/raw references; decimal central work_id is separate from local MAX IDs and pilot UUIDs. Private media paths /internal/v1/works/{work_id}/media/{0..5} produce separate actor-bound HMAC handles and require current linked actor and central media ACL for every view. Public handles cannot access private media or vice versa; no redirects, no public cache. GET /feed/{id}/publication checks central ownership and current revision before explicit desired-state PUT {published,expected_revision}; stale revision is rejected, no automatic retry. Publish is offered from approved owned work, unpublish only current publication; central enforces eligibility and ownership at mutation. Public feed card is removed immediately on confirmed unpublish; refresh reloads authoritative list. Native and Mini App do not expose share/paid repeat. Tests use synthetic signed launch/webhook and HMAC mock central service. No deployment, no paid requests, no physical MAX client verification; turn both gates off to disable independently.

### Canonical public trends read (2026-12-31)
Separate `APIX_MAX_CANONICAL_TRENDS_READ_ENABLED=1` (default 0, requires canonical mode) mounts signed GET /canonical/trends and /canonical/trends/{id}, plus authenticated read-only POST /canonical/trends/media. Matches TG #460 card projection exactly: current numeric canonical trend ID, kind, category/title, public description, timestamp, likes/uses and can_run:false. Signed unlinked actors may browse approved public trends; linked banned actors are rejected by central policy on list/detail/preview. Preview must point to exact /internal/v1/trends/{id}/preview, converted into its own actor-bound expiring HMAC media handle namespace (not works/feed); each access signs a fresh central GET and rechecks visibility, no redirects or external URL. Native /trends and detail callbacks and independent Mini App section use only central data, no hidden prompt, local fallback, share, run, pay or repeat. Browser detail reads current card before showing preview and clears it on failure; no paid or production call. Physical MAX client remains unverified. Disable gate for immediate removal of routes and UI.

Cross-repository contract regression (actual TG integrated tree `4274f5598fb1c6bf996715240b2cc9a3b4b294cf`, remote head `42a7b64364a7f0df86ca456639257ec8939306d2`): TG feed mutation/status DTO IDs are JSON integers (unlike string card IDs). MAX verifies exact positive integer identity and normalizes to the card's decimal string; malformed, mismatching or boolean IDs rejected. An opt-in test `backend/integration_tests/canonical_tg_contract.py` imports the exact TG synthetic PG `sessions` fixture and sends the real MAX client's HMAC through actual TG ASGI routers, with no mocked endpoint response and no external network. Run explicitly with Python environment containing TG/backend test dependencies, TG `artflow` and `artflow/tests` first on PYTHONPATH before MAX `backend`, TG synthetic test settings (from its test conftest) and `TEST_RECONCILIATION_POSTGRES_DSN=postgresql://fixture@127.0.0.1:<isolated_port>/fixture`. The fixture refuses non-local DB and creates/drops its test schema. Do not point at live systems. Passed: linked owner history/foreign denial, exact private/public media bytes, revisioned publish/unpublish and live revocation, desired-state like duplicate count, unlinked trend visibility, linked banned denial and hidden category preview revocation. No production calls or generation/payment activity.

### Integrated MAX canonical baseline (non-main 2026-12-31)
Stacked read/link, owner NB2 pilot, finite catalog, feed reactions/own works/publication/trends, fake-only canonical checkout. All new feature flags default OFF. Catalog flag requires explicit owner NB2 pilot and linked account; signed central GET exposed only under that flag. Native /photo verifies fresh finite catalog before showing exact NB2; Mini App displays only reviewed NB2 returned, no fallback on empty/failed catalog. Explicit quote carries catalog revision + local approved variant ID to MAX gate (not sent as extra TG NB2 fields); server re-fetches signed catalog, checks exact variant and prompt limits, then sends original exact NB2 wire body. Fresh catalog required for new admission while merely quoted; already attempted/accepted status/media/settlement unaffected by later catalog/model removal. Payment live gate remains hard closed, no canonical funds copied or legacy unknown invoice replaced. No NB2.1 or repeat admission in baseline, no deployment.
### Protected canonical NB2 repeat owner pilot
Separate `APIX_MAX_CANONICAL_REPEAT_ENABLED=0` (requires canonical read and existing explicit NB2 pilot owner with its receipt worker). MAX shows only a check on possible NB2 image cards; central GET /internal/v1/feed/{source_id}/repeat/availability authoritatively determines exact eligible immutable source and revision. POST repeat/quote sends only {expected_revision}; no raw prompt, references, local generation, local amount or reward. Exact central quote ID, price and int source/revision checked; durable local source_id/source_revision bound in the existing one-active CanonicalGenerationIntent. Explicit owner confirmation revalidates availability before once-claim and central repeat/admit {quote_id,request_key}, atomically rechecked by TG. No generic NB2 admission route for repeats. Stale/revoked before claim closes quote without POST; exact central revision conflict terminal, ambiguous transport/error holds request and only canonical GET by-request/status recovery (even with repeat gate off). Existing worker/delivery remains unchanged. Mini App navigates to the single durable active generation panel for confirmation; native menu checks then calculates price before explicit confirm. No derived publication in MAX; canonical works policy remains authoritative. Local schema migration `0037_max_canonical_repeat` is chained after `0036_max_canonical_payment` on this integrated stack; single Alembic head verified before release, no deployment here.

Exact TG #468 head `2d08f310c85907051b53c23b95b4a5294164293f`, tree `c58c7405099c733d14ea1bea5a2fa74d53c41113`. Actual cross-ASGI smoke harness `backend/integration_tests/canonical_tg_repeat.py` imports TG synthetic PG fixture and uses real MAX CanonicalPilot + SQLite transport store, actual TG HMAC routings/PG migrations and fake no-network provider. Run explicitly like the earlier canonical_tg_contract.py, using TG #468 test dependencies and loopback isolated fixture DSN. Passed source hidden before confirm (0 admission, TG reader balance unchanged), republished revision, one actual accepted repeat with synthetic response loss, GET-only recovery and no extra debit/POST despite source withdrawn, fake provider one submit, exact result PNG through real signed media, derived work cannot publish, canonical reader debit 2 from 3 to 1, original author fixed 5 rub reward despite configuration changed to 9, duplicate settlement zero. MAX local balance unchanged, no legacy job/wallet/invoice, no real provider or prod.

Integrated repeat stack rebased onto MAX #112 exact `0efb36a334ead295e1170ebf65068ea7ca3b7887`; catalog and payment routes/flags preserved, 0037 now descends from 0036. Repeat availability/quote/confirm checks the reviewed NB2 catalog variant if canonical catalog gate is enabled; disappearing catalog variant rejects before any paid POST; already admitted receipt recovery still bypasses current catalog/repeat admission gates. 37 focused Python tests and 7 real Chromium mobile mocked journeys passed (payment, catalog, standalone NB2, pairing, feed/works, trends, repeat); TS/Vite green. Fresh separate loopback PostgreSQL MAX database upgraded through the entire Alembic chain to single `0037_max_canonical_repeat`, verified source columns and version (local psycopg 3.3.10; CI pinned driver). Actual TG #468 cross-ASGI smoke repeated with both real canonical catalog and repeat gates active; 1/1 green. Separate synthetic TG and MAX databases cleaned up, no production deployment or real paid call.
