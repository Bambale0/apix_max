# Independent MAX partnerships (development only)
Source code snapshot Bambale0/lena_bot c310c499d9a5717c71b58d4edd941d07503c667f:
artflow/core/config.py (L1 3 credits after first verified paid top-up, 40/7/3
percent, withdrawal 1000 RUB, exchange minimum 100 RUB, 10 RUB per credit),
artflow/db/referral_reward_policy.py, artflow/db/repository.py and artflow/main.py
(three-level commission on paid transaction; round to kopecks, idempotent
accrual/reversal). Exact defaults are staged disabled, never imported from
Telegram user data or merchant records. Source feed-remix reward of 5 RUB is
a separate domain, not silently counted as a payment commission.

Official MAX links: [bot start payload](https://dev.max.ru/docs/chatbots/bots-coding/prepare/)
and [Mini App start_param](https://dev.max.ru/docs/webapps/introduction).
A random opaque code is unique to the MAX account. Only the original verified
account INSERT may attach a referrer, from HMAC-signed start_param or the
verified bot_started webhook payload. Unsigned URL hints, message text,
callback data and subsequent logins cannot change ancestry. Parent already
exists, self/duplicate/cycle rejected; L1/L2/L3 are snapshotted. Immutable
lineage triggers in PostgreSQL and SQLite migrations prevent later edits.
No registration bonus or synthetic grants.

Separate role can stage an audited policy revision and exact integer bps.
Activation is off unless explicitly reviewed and enabled in environment and
policy. Accepted invoice snapshots capture the rate and real ancestry;
no missing-level redistribution. The exact upstream receipt credits the
wallet and referral ledger in the same transaction. Each invoice/recipient/
level event is unique; money remains integer kopecks, nearest-even rounding.
First-paid bonus is unique per payer and credited once, only if the first
verified invoice has the eligible snapshot. Read-only owner stats show
aggregate counts and ledger without buyer emails/names or external identifiers.

No real commissions, notices or payments have been made. Real commission
activation remains blocked until provider refunds/chargeback reconciliation,
reversal accounting, withdrawal/exchange reservations, anti-fraud review and
terms are implemented and reviewed. Source burst rules (25 L1 registrations
in 60 minutes, 95% inactive) are offline evidence; no MAX auto-ban is copied.
No payout or actual withdrawal action is exposed in this slice.
For this slice the normal ASGI environment cannot turn on monetary accrual
even if future review flags are accidentally set: constructor injection
is for isolated synthetic tests. The native profile and bot can show
links/counts when attribution is separately enabled; admin may stage disabled
rates. No legacy Telegram referral routes are used by the active MAX profile.
