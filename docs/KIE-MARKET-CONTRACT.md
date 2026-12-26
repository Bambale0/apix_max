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
