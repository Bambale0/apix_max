# APIX MAX: Neironych only

Owner direction on 26 December 2026 at 15:01 MSK supersedes the earlier full original-provider parity roadmap. Only models actually listed by the Neironych public API may be offered in the separate MAX bot and Mini App. No alternate direct KIE routes or fallback. Source audit and historical candidates are retained as development evidence only; no source product, wallet, user or existing result is deleted. Server deployment remains forbidden.

The public unauthenticated GET `https://api.xn--e1aikcel5c5a.online/v1/models` returned 60 unique Neironych model IDs on 26 December 2026. Match against the pinned SDK category registry: 14 image, 13 video, 33 text (no music). The checked snapshot is `backend/apix_max/data/neironych_public_models.json`. This is a catalog observation, not proof of account entitlement or actual paid billing. Refresh before any release; no live dispatch on stale data.

## Existing offline coverage

17 distinct media upstream IDs plus Qwen4 Max for assistant/photo/video analysis (18 total), corresponding to 22 local base keys and 33 versioned typed routes. Only exact reviewed provider mapping, route version, kind and a matching current catalog ID can be admitted. The public preview and tariff admin list contain reviewed Neironych source-model keys and exact matching source tariff variants, never unrelated/retired keys. The DB may retain original source seed rows for history; they are not public product models. Both bot and app check policy; quotes/runs, repeat/trend admissions and prompt actions fail closed even if an old direct-provider catalog row was accidentally enabled. Existing jobs, stored media, wallet history and publications remain intact. The direct KIE worker is retired unconditionally and no KIE credential is in the runtime example.

## Additional Neironych media models

The following 10 public media IDs now have initial typed MAX candidates against the pinned Neironych contracts. Unsupported advanced scenarios remain closed. The original APIX catalog lacks exact retail tariffs for these models; therefore each is seeded disabled until reviewed pricing is explicitly entered.

Image:
- gpt-image-2.5-flare
- gpt-image-2.6-flare
- gpt-image-2.6-sunburst
- seedream-5.0-flash
- seedream-5.5

Video:
- gemini-omni-1.2-flash
- kling-4.5-preview
- seedance-2.5-flash
- seedance-2.6
- seedance-2.6-flash

The existing text assistant uses Qwen4 Max. Other chat models in the public API are not image/video generators; they should not appear in the generation composer. Additional independently priced text choice may be implemented as a separate assistant feature rather than pretending it is a media model. No real generation, provider activation, payments, MAX messages, or server deployment.

### Additional public models without an inherited retail price

Seedream 5.0 Flash (1K/2K, text and up to eight image refs, one result),
Seedream 5.5 (1K/2K text; image edits held because the gateway adds a
separate per-reference fee), and Gemini Omni 1.2 Flash (text video,
3–15 s, 720p/1080p/4k, 16:9 or 9:16, audio switch) now have offline routes.
Evidence: pinned SDK d27b658 and gateway 66b7564, contracts/catalog.json,
contracts/registry.py, inference/router.py and inference/service.py.
Public RUB upstream prices are not retail credits. Seeded cards have a null
price, disabled status and exact tariff dimensions; an authorized catalog
admin must specify all positive credit prices via the existing versioned
price endpoint. This does not enable generation, and live gates remain closed.

The same registry also covers GPT Image 2.5 Flare / 2.6 Flare /
2.6 Sunburst (1K/2K/4K exact nine-ratio size matrix, default auto effort,
up to four outputs and 16 original image references), Kling 4.5 Preview
(finished 1080p text video, 4–45 s, sound switch), Seedance 2.5 Flash,
Seedance 2.6 and Seedance 2.6 Flash (4–30 s text and typed image references,
documented default output-second resolution tiers, optional generated sound).
Drafts, keyframes, input-video pricing, separate audio-ref pricing or
unconfirmed settlement semantics are not imitated. Every admitted new
model requires an explicit complete retail tariff and independent release
review. All 27 public Neironych media model IDs are represented offline;
no direct-provider route and no deployment.
