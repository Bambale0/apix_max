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

## Referral balance operations
Source converts referral balance at 10 RUB per credit and rounds credits to
0.001. The MAX ledger's canonical precision is 0.01 credits, so the exact
conversion accepts only ruble amounts that divide without loss at the
quoted rate (at the source rate, multiples of 0.10 RUB). No silent rounding.
Separate available, held and debt balances. Exchange admission claims an
owner idempotency key and debits available RUB + credits wallet atomically.
A withdrawal reserves the exact amount, at most one active request, and
records only a method and last four digits; full banking/phone details are
not accepted in the app. A separate reviewer role can approve the request
for manual review or reject it and release the reserve. Approval is not
a bank transfer. No mark-paid API or payout adapter exists; the eventual
verified settlement is a separate task. Owner may cancel an unreviewed
request; reviewer cannot review their own request. Each action is audited.
Any future referral debt is offset before new commission or released
withdrawal funds become available. Normal admission is hard-closed until
refund/reversal proof and safe payout policy are reviewed; synthetic tests
can inject an explicit isolated flag.
Text-bot /exchange and /withdraw use the same owner quote, exact confirmation,
single-operation claim and ledger in the webhook event transaction. A pending
request can also be cancelled from the owner's history. The Mini App stores
only an operation request UUID before submission and recovers it after an
uncertain result. Reviewer UI requires a separate deliberate review
confirmation; no transfer endpoint exists.

Verified cumulative refund accounting now records separate proportional
reversal events against original accruals (half-up kopeck rounding) and
subtracts them from net lifetime earnings. If the recipient no longer has
available RUB, the remaining reversal becomes debt; outstanding held funds
remain reserved and approval rejects indebted accounts. The original first
payment bonus is retained per source behavior and cannot be reissued after
a full refund. Actual payout/admissions remain closed: disputed/partial status
evidence and separate verified payout settlement and anti-fraud remain pending.

Authentic Lava refund/chargeback notices linked to an original invoice and
verified T-Bank partial/in-progress refund status also fence available referral
cashouts while unresolved. The current reviewer can reject a held withdrawal
and return unused reserve, but cannot approve during a dispute. A pending
notice does not alter commission or wallet totals; a verified full receipt
settles through the cumulative reversal ledger. No transfer or external
provider action occurs in tests.

## Original feed author bonus
The source c310c499 artflow/db/repository.py feed_remix_royalty_rub and
credit_feed_remix_payout award a fixed configured RUB amount for positive
credits spent, not the older 5% credit royalty function. Source
artflow/scripts/backfill_feed_remix_payouts.py qualifies completed, charged,
non-self feed repeats, with one payout per generation. Source default
FEED_REMIX_REWARD_RUB is 5 RUB; MAX stores 500 kopecks, with independent
revisioned audited reward terms. As requested, MAX attributes to the original
root prompt author, never the derivative publisher. Direct self repeats,
original-author self repeats and curated-trend-derived chains are excluded.
The private accepted public recipe ID, root/author, generation and policy
terms are snapshotted at admission; revocation or later tariff changes do
not rewrite accepted intents. A separate local terminal settlement worker
requires successful result metadata, exact captured positive reservation
and original debit ledger, or skips/reviews without affecting generation.
A unique payout per job updates the same debt-aware referral account, in
the same database transaction. The owner sees reward total and original work
ID, not remixer identity or another user's private generation ID.
Cashout still uses the shared balance with existing debt/dispute fences.
The source only requires credits spent; this does NOT establish cash-funded
credit provenance or sufficient product margin. Do not activate real
admission until anti-abuse, funding and payout policy review. Real admission
is hard-closed, and the one-shot worker is independently disabled default.
No automatic real-generation, bank transfer, migration of source user
balances or server deployment.

## Referral burst review
Source c310c499 artflow/core/referral_antifraud.py uses a 60-minute L1 window,
25 signups, no positive paid transactions and 95% inactive (any generation
counts as activity; distinct paying/generating users; max of both). MAX keeps
these editable revisioned defaults with exact integer threshold and verifies
net positive paid invoices (fully refunded invoices no longer exempt a burst).
The detector is disabled by default; no blanket role exemption and no
automatic account ban or notification. A threshold burst creates one durable
open review case. PostgreSQL NO KEY UPDATE on the parent serializes first-touch
attribution, existing case detection and exchange/withdrawal admission or
approval. The 25th accepted signup can create the case; later referrals
remain registered but are not attached. Existing immutable lineage and
ordinary wallet/generations are preserved; commissions are not confiscated
and an existing withdrawal reserve may be rejected/released. No account data
or money sent externally. A separate reviewer role cannot review their own
case; versioned keep/release and reason codes are audited. Releasing a case
starts a new observation window without retroactive attribution. Disabling
detection does not silently clear open holds. An independent disabled
bounded local catch-up scan can review recent existing bursts with a cursor;
normal runtime detection remains explicit. Native policy/reviewer screens and
the user profile/bot report the scoped hold. Funding-origin and feed reward
farming controls are separate; real reward accrual and payments remain closed.
