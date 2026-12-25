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
