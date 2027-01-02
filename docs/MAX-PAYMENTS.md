# MAX-only top-ups (offline contract)
The independent MAX database has no imported Telegram accounts, merchant credentials,
payments or Stars. All packages and merchant bindings remain disabled. No payment
worker is started by the API, and no webhook or deployment is included.

Lava.TOP: reviewed public [OpenAPI](https://gate.lava.top/docs/documentation.yaml)
and [documentation](https://developers.lava.top/ru), schema snapshot SHA256
`de0bf6289e94c053bc3cbdec9da06a0807253c0da236c0d6316dc1697ea61323`.
Use a separate reviewed merchant author/API key, dynamic-price one-time offer,
exact plan and product/offer binding, and specific checkout host allowlist.
Do not reuse the Telegram merchant without separate review. Explicit email from
buyer, not a fabricated fallback. All amounts use integer kopecks internally.

A quote hashes exact plan price/credits and binding identity/version. The owner
explicitly confirms this quote; one active invoice across methods, one idempotent
intent per owner. The 30-minute local checkout limit hides old URLs, never makes
an uncertain or provider-created invoice disappear. Only unsent intents can be
cancelled. Create POST once; interrupted creation remains active and can be found
through bounded read-only email/date/UTM search. No new POST on timeout.

Only the authenticated provider GET of an exact one-time invoice, matching
order UTM, buyer, merchant binding, product/offer and exact RUB receipt, can
credit the wallet. A create response, return page or webhook cannot credit.
Wallet ledger and paid invoice transition are one transaction. Terminal failed
receipts release the slot; mismatches stay held. Unknown status requires recovery.
Raw email is cleared when an external ID is bound or invoice cancelled, except
for unknown creates where it is necessary for narrow recovery. No provider JSON
or card details are persisted. Before activation review retention, merchant
configuration, checkout URL host and live test separately. Native checkout UI,
other payment methods, referrals and operational worker wiring are subsequent work.

## Checkout UI and text bot
Both surfaces use the same owner-bound invoice and wallet. Mini App asks for
an exact fresh quote and real email, saves only an actor-scoped request UUID
before submission, restores by active invoice/request key, and never opens
a checkout without a separate deliberate tap. The status/amount are read from
the backend; terminal paid triggers wallet refresh, not a balance heuristic.
A failed/missing lookup never clears an uncertain request identity.
The text bot can suspend and resume an existing generation draft: /topup or
/balance, choose package, enter email, confirm exact amount, check status.
The email is not echoed; it is removed from the bot draft after submit/exit,
and expired confirmation is rejected and scrubbed on next bot activity.
No real messages or payment links were sent during testing. The provider
worker is still separately disabled. A periodic abandoned-draft email
purge and actual provider/merchant/host verification remain before activation.

## Operational switches and administration
Default off; no deployment or live provider call was made.
The web process reads `MAX_PAYMENT_MERCHANT_REF`, the exact reviewed
`MAX_PAYMENT_LAVA_CHECKOUT_HOSTS`, and the four independent gates
`MAX_PAYMENT_LAVA_REVIEWED`, `MAX_PAYMENT_WORKER_ENABLED`,
`MAX_PAYMENT_CREATE_ENABLED`, `MAX_PAYMENT_ADMISSION_ENABLED`.
All must be explicitly 1 with a valid merchant reference and host list before
the HTTP app can admit real invoices. `MAX_PAYMENT_ADMIN_ENABLED` is separate;
a distinct payment admin role is granted only by reviewed provisioning
(local SQLite: `python -m apix_max.cli grant-local-payment-admin --max-user-id ...`).
No secrets or buyer details are returned by config endpoints. Stage or modify
one package through `GET/PATCH /api/v1/max-admin/payments[/plan_key]`;
both expected revisions must match and every change writes before/after audit.
An accepted invoice retains its original price/credits and binding.
Activation is forbidden unless the explicit admission gate is open. An old
merchant with outstanding invoices cannot be reassigned to a new one.

Worker: `python -m apix_max.payment_worker` runs one bounded create and one
read-only reconcile pass, not an automatic scheduler. Only the worker gets
`MAX_PAYMENT_LAVA_API_KEY`; absent credentials means no provider call.
Disabling creation/admission allows outstanding invoices to continue read-only
reconciliation with the same merchant. The worker scrubs expired bot draft
emails (without logging them) and invalidates their stale confirmation nonce.
No live merchant or hosting setup has been performed. Real activation requires
separate verified author, offer, host, recurring worker setup and a permitted
end-to-end test.
For privacy-only maintenance with all provider access disabled, explicitly set
`MAX_PAYMENT_SCRUB_ENABLED=1` and run the same one-shot worker. Old uncertain
invoices are checked less frequently after expiry/one day rather than blindly
retried. History uses owner-scoped /api/v1/payments/history, omits payment links,
and Mini App exposes the separate role-gated configuration panel from Balance.

## T-Bank (isolated candidate)
Official public documentation reviewed 2026-12-26 Moscow:
[Init](https://developer.tbank.ru/eacq/api/init),
[GetState](https://developer.tbank.ru/eacq/api/get-state),
[CheckOrder](https://developer.tbank.ru/eacq/api/check-order),
[request signing](https://developer.tbank.ru/eacq/intro/developer/token),
[status lifecycle](https://developer.tbank.ru/funding/intro/developer/operation-statuses),
[specification overview](https://developer.tbank.ru/eacq/intro/developer/openapi).
The downloadable full specification returned HTTP 503 in this environment.
Provider response contract is deliberately conservative; verify real response
schemas against the current OpenAPI and the dedicated merchant before activation.

Existing source used v2/Init and GetState with a root-parameter SHA256 token.
New adapter sends integer kopecks, one-stage O, stable 32-character OrderId,
one reviewed receipt item (exact amount, quantity 1), real buyer email (max 64).
Uses only reviewed HTTPS bank host; checks exact bound terminal hash/order/payment ID
and integer amount. Acquiring runs in RUB per official overview; a returned
currency, if present, must match RUB. No credit from Init, redirects, notifications,
AUTHORIZED, partial/refunded status, or unmatched identifiers/amount.
Only the authenticated GetState response with CONFIRMED and exact proof credits.
Ambiguous POST is never retried. Read-only CheckOrder can adopt exactly one
matched PaymentId, then independent GetState must settle it. Multiple matches
or uncertain results keep the invoice active, including across Lava.TOP/T-Bank.

Separate merchant, checkout hosts, terminal SHA-256 fingerprint, fiscal
parameters and explicit review flags in .env.example; all disabled by default.
Only the worker reads the actual terminal key/password (and optional bearer
if the merchant contract requires it). Dedicated review must establish the
terminal is RUB, the fiscal profile really is FFD 1.05/full payment and the
classification/taxation/receipt delivery is correct. The implementation
intentionally does not pretend a prepaid-credit product qualifies for full
payment: if the accountant/merchant needs advance/prepayment/closing receipts,
activation is blocked until that flow is implemented and reviewed. No real
terminal, API request, payment, notification, refund or deployment performed.

The native Mini App and text bot choose the method explicitly with a shared
one-active-invoice constraint and receipt history. T-Bank configuration uses
the same independent PaymentAdminRole and a separate /max-admin/tbank route;
its offer UUID is a local binding identifier, not a bank product identifier.
The common package price is shared by methods; editing either invalidates old
quotes, but already accepted invoices retain their own terms and fiscal snapshot.

## Cumulative refunds (offline candidate)
Source at c310c499: artflow/db/payment_refunds.py derives cumulative credits
and commission reversals from original paid amounts, rounds half up and
ignores duplicate/stale cumulative receipts. MAX uses integer kopecks and
0.01 credit precision, immutable receipt/reversal events, invoice lock and
atomic original-credit verification. A reversal consumes available credits;
spent credits become explicit nonnegative debt, and new credits or reservation
releases first repay debt. Paid generation reservations aren't edited.
Original accrual records remain unchanged; referral reversals consume available
RUB then create debt, never release an outstanding withdrawal hold automatically.
No second first-paid bonus after any refund; source does not reverse the bonus.

Official T-Bank docs https://developer.tbank.ru/eacq/scenarios/cancel_confirm/
distinguish REFUNDED (full return), PARTIAL_REFUNDED, and in-progress refunds;
https://developer.tbank.ru/eacq/api/get-state defines the authenticated status
read. Only a paid invoice's exact terminal/order/payment identity and a full
REFUNDED status (Amount 0 or the original paid amount) are admitted by the
new separate read-only worker. A partial response, ambiguous amount,
unconfirmed payment, mismatched terminal or chargeback without exact proof
does not reverse funds. The public GetState response does not establish a
safe partial Amount interpretation here. The original source's signed partial
notification uses remaining amount; no equivalent MAX notification is active.
Lava.TOP OpenAPI reviewed 2026-12-25 (SHA256
de0bf6289e94c053bc3cbdec9da06a0807253c0da236c0d6316dc1697ea61323)
explicitly excludes refunds from invoice listing; authenticated v3 HMAC refund
events exist, but exact incremental/cumulative reconciliation and dispute finality
are a separate adapter task. No unverified notification changes financial state.
Both MAX_PAYMENT_TBANK_REFUND_REVIEWED and MAX_PAYMENT_TBANK_REFUND_WORKER_ENABLED
are default 0. No external refund/cancel/transfer request, no webhook registration,
no real money, no deployment. Actual activation requires provider/accountant review.

## Lava v3 signed refund inbox
The versioned official OpenAPI (https://developers.lava.top/ru, reviewed
2026-12-25, SHA256 noted above) defines raw-body HMAC-SHA256 with a whole
whsec_ secret, t timestamp, v1 signatures, five-minute tolerance, event IDs and
a signed refund.success or chargeback.initiated object. The dormant route
/api/max-payments/lava/refund-events verifies the original bytes, exact event
ID/type headers, duplicate JSON keys, timestamp and all presented signatures.
Only minimal normalized receipt evidence is retained (buyer email hash, offer
and payment/refund IDs, exact integer amount, digests). No raw card/buyer data
or secret is stored. Signed delivery alone never touches the wallet. Duplicate
event/object IDs cannot overwrite original evidence. An authenticated GET
/api/v1/payment-intents/{id} (the schema explicitly equates this ID with v3
invoice ID) must corroborate API/ONE_TIME/COMPLETED, exact original RUB amount,
buyer hash, product/offer ID/name and order UTM. Only refund.success FULL with
the original exact amount and a previously verified paid invoice becomes the
internal cumulative receipt. Partial amounts and chargeback initiation stay
review-only, because increment/cumulative basis or dispute finality is not
established. A notice preceding payment confirmation blocks new credit pending
manual reconciliation; no imaginary reversal or accidental credit. PostgreSQL
serializes notice intake and payment confirmation by provider payment identity.
Matching disputed/refund-pending notices stop referral exchange/withdrawal
admission and approval; existing holds remain reserved, rejection is allowed.
No server configuration, live request, webhook registration or refund performed.
The inbox and separate reconciliation worker all require explicit review and
enable flags; default off. Partial and dispute final accounting remain blocked
until exact authoritative evidence is available.

## T-Bank HTTP notification callback (MAX only)

Configure the dedicated MAX terminal's **NotificationURL** to
`https://max.apixbotai.com/api/v1/max-payments/tbank/events` **after the route is deployed and configured**.
Do not use the Telegram merchant callback. The [official notification contract](https://developer.tbank.ru/eacq/intro/developer/notification)
requires a signed JSON POST and exact `200 OK` (body `OK`). The API verifies
SHA-256 of sorted scalar root parameters with the terminal password, rejects
duplicate JSON keys, mismatched terminal/order/payment/amount/currency, and
bounds the body. `MAX_PAYMENT_TBANK_WEBHOOK_ENABLED=1` plus reviewed worker
configuration and `MAX_PAYMENT_TBANK_WEBHOOK_PASSWORD` (same terminal password,
API-side verification secret) permit the endpoint. Disabled by default; no
bearer or account access is needed in the web process. Never log/store the raw
body or card data. Migration 0033 stores only invoice/status/digest/timestamp.
Repeated status deliveries return `OK` without resetting worker backoff.
A matching callback accelerates a scheduled read of the order or payment;
only exact authenticated GetState authorizes a credit/refund. No callback
adopts PaymentId, posts a payment, changes credits, or bypasses fiscal gates.
The separately scheduled T-Bank payment and refund workers must run when
payments/refunds are activated; webhook alone does not credit. Optional
`MAX_PAYMENT_TBANK_NOTIFICATION_URL` on the worker explicitly sets the same
HTTPS callback URI in Init (otherwise uses the bank's terminal setting).
Dedicated preprod can configure callback verification independently of disabled
payment admission. No real payment or bank terminal setup was performed.


### Exact current hosted form origin

On 2027-01-02 a signed DEMO Init returned a form at `pay.tbank-online.com` (confirmed by the sanitized hostname digest; HTTPS root returned the T-Bank payment-page title). The official developer portal is also at https://developer.tbank-online.com/eacq/scenarios/payments/nonPCI/. The API endpoint remains `https://securepay.tinkoff.ru`. Review the explicit merchant checkout subset and include `pay.tbank-online.com` if approved for this terminal; do not broaden to wildcard domains or guess a replacement URL. Existing documented/previous reviewed origins remain exact and available as explicit configuration options. A rejected historical Init whose original URL was discarded cannot be reconstructed by payment ID. A bank-proven terminal failure releases that invoice; the next user-requested invoice is separate.

In the native MAX conversation, the callback is labelled «Создать счёт». Only the ready, verified URL button is labelled «Оплатить» and uses MAX's external `link` button type. The bot cannot force the MAX client to open an external site without a user click. Consent, receipt, exact amount and one-Init guarantees stay intact.


### Native reply sender deployment contract

The isolated Compose `poll` service runs `apix_max.test_poller` and sends
the durable reply outbox. It rechecks current T-Bank merchant and reviewed
checkout origins immediately before delivering every payment link. Supplying
reviewed configuration only to `api` and `tbank` is insufficient: an accepted
invoice remains active and a valid ready link can be withheld by the sender.

Merge the optional [poller configuration overlay](../deploy/poll-payment-delivery.compose.yaml)
with the existing operator-owned Compose file, from the same authorized
configuration source used by the API and payment worker:

```bash
docker compose --env-file /path/to/authorized-config.env -f /path/to/existing-compose.yml -f deploy/poll-payment-delivery.compose.yaml config --quiet
```

This is a validation command, not a deployment. If the base Compose injects
values directly into `api.environment`, use the exact same reviewed values in
the interpolation source for the overlay; do not expose a rendered Compose
configuration with secrets. Merge only the `poll.environment` mapping into
the effective deployment. The exact nonsecret fields are
`MAX_PAYMENT_TBANK_MERCHANT_REF`, `MAX_PAYMENT_TBANK_CHECKOUT_HOSTS`,
`MAX_PAYMENT_TBANK_TERMINAL_HASH`, `MAX_PAYMENT_TBANK_TAXATION`,
`MAX_PAYMENT_TBANK_TAX`, `MAX_PAYMENT_TBANK_PAYMENT_OBJECT`,
`MAX_PAYMENT_TBANK_PAYMENT_METHOD`, `MAX_PAYMENT_TBANK_FFD`,
`MAX_PAYMENT_TBANK_REVIEWED` and `MAX_PAYMENT_TBANK_FISCAL_REVIEWED`.
Default review flags remain zero. Never give the poller terminal key/password,
bearer token, webhook password, worker/create/admission/admin/refund gates, or
an unreviewed host. The sender needs no bank access and must not run a payment
worker. Ordinary one-shot reply senders have the same delivery-context contract.

For the approved dedicated test deployment, recreate only the poll service
after configuration review, preserving the existing SQLite database, persistent
poll cursor and application image. Confirm the sender's effective merchant
and exact reviewed origin subset agree with the API/worker; report only booleans
and reviewed hostnames, no checkout URLs, credential values, or raw env.
Do not reset the outbox or recreate the invoice. If an earlier delivery was
rejected before the MAX send, the user can run `/start` and tap «💳 Пополнить»
(or use `/topup`) to retrieve the same active, unexpired, owner-bound invoice's
verified native «Оплатить» link. `/start` itself resets conversation drafts
and displays the menu. No new Init, no duplicate charge, and no retry of an
ambiguous MAX network send. An expired or terminal invoice follows the normal
reconciliation path. Verify the outlet through the actual poller with mocked
MAX and bank transports before any permitted live checkout test.
