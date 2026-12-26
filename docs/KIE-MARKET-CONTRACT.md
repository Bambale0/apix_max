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
