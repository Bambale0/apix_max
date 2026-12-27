# APIX MAX — parity with Telegram APIX
Baseline: original APIX source `c310c499d9a5717c71b58d4edd941d07503c667f`. Independent MAX backend, database, bot and Mini App; no Telegram bridge. Only models in Neironych's reviewed catalog are offered; do not restore obsolete provider routes or an unsupported music section for visual parity.

| User journey | MAX implementation | Remaining parity work |
|---|---|---|
| Home, Create, More | Native MAX keyboard, role-sensitive admin rows; section routing | Physical-client comparison, exact ordering and copy review |
| Photo/video model selection | Native selectable model buttons in isolated test runtime: 14 photo and 13 video upstream identities; photo-only vs text-only variants distinctly labeled | Match source model-specific shortcuts and editable controls; review retail tariffs and admit only proven paid routes |
| Photo/video prompt, AI assistant | Native configuration steps and durable draft; preview mode supports parameters and prompt without quote, upload, or launch | Media acquisition/delivery readiness, exact source model behavior, real provider tests only with approval |
| My works | Native private job list and status, Mini App | Compare media cards and result action menus; verify physical delivery |
| Feed, trends, library | Mini App section deep links; private API/data functionality implemented | Native text-bot cards, folder selection, repeat/publish/share journeys |
| Pinterest | Explicit unavailable state | Implement original reference + identity + extra-angle scenario; no fabricated placeholder result |
| Balance, partners, settings | Native closed-state/payment/referral flows and section navigation | Verify independent tariffs/payment readiness, match full source flows and ACL |
| Mini App | Original app copied with independent MAX authentication/section navigation | Dedicated-test model selection and pricing-free photo/video editor with original layout, mode/parameter controls, actor-scoped preview drafts; verify binding, physical Android/iOS webviews and model-specific media controls |
| Admin | Independent roles and guarded endpoints | Match permitted MAX admin journeys; never infer or copy a Telegram role |

## Isolated test model selection
`test_model_preview_enabled` is a constructor-only opt-in in the dedicated test runtime, incompatible with generation admission, bot media ingestion, or a synthetic catalog. Preview shapes come exclusively from the reviewed Neironych route registry, including documented upgrades. Selecting a model does not enable catalog rows, set a price, reserve a wallet, send attachments, create a job, or call the provider. A separate confirmation rendering reports saved settings, never offers a launch button, and rejects forged/replayed launch callbacks. Existing paid routes, default runtime, and original Telegram installation are unchanged. Preview drafts fail closed if the runtime no longer permits previews.

The Mini App test profile exposes an explicit allowlist of reviewed media UI shapes, without prices, provider metadata, or paid model flags. The same catalogue styling and editor components render searchable selection, model switching, prompt, mode, ratios, quality, duration, resolution, counts and supported audio toggles. Preview drafts stay separate from normal generation drafts; no preview control calls upload, quote or submit. Normal profile/model endpoints and production flows remain unchanged outside the dedicated test flag.
