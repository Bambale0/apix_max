# Manual credit corrections — synthetic test admission only

Source `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`,
`artflow/api/web/admin.py` lines 865–906 applies admin_adjustment with
positive or negative amount to a selected account, separate from a paid
transaction. MAX preserves the accounting identity in integer minor
credits, not the source floating arithmetic.

Separate role grant is local SQLite only; granting it does **not** enable
the interface. No environment setting enables admission. Only explicitly
injected synthetic settings/store/test flag can exercise the HTTP flow;
PostgreSQL admission is additionally limited to localhost disposable
apix_max_test. Default ASGI factory stays closed. All tests are synthetic;
no real balance change or deployment.

An actor supplies exact decimal MAX ID (string safe for 64-bit IDs),
signed minor credit amount, reason enum and opaque request UUID.
Five-minute immutable preview captures target, current available balance,
credit debt, access revision and newest original wallet/debt entry IDs
(so balance ABA is detected). Preview never mutates funds. An explicit
confirmation of the same immutable intent locks the target, rechecks
snapshot and role, atomically writes exactly one admin_adjustment ledger
entry and immutable receipt. Exact replay returns that receipt; competing
or altered intent rejects. Credits first repay outstanding credit debt;
a debit cannot exceed available balance or touch reservations/debt.
Blocked users, actor itself and protected role accounts cannot be adjusted.
Recovery status reads serialize with the same target lock before returning
expired/prepared/applied. Browser saves only opaque request ID and whether
confirmation was attempted; lost response is checked and the same intent
can be recovered, no automatic new adjustment.

Manual corrections are tagged **manual_non_cash**, never introduced as
cash receipts, referral commission, sponsored bonus or reward entitlement.
Funded-credit provenance and anti-farming review remain a separate
production prerequisite. No merchant, provider or outbound message call.
