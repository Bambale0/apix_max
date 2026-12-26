# Shadow cash-funding audit — no authorization to pay rewards

Source `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`,
`artflow/db/repository.py` lines 115 and 3684 uses the configured fixed
feed remix reward for positive spent credits. MAX default reward is 500
kopecks; debit/capture alone cannot establish that the credits were
purchased rather than promotional or referral-exchange credits.

This slice is bounded read-only shadow evidence, not a balance migration,
historical allocation, profit calculation, or reward authorization.
Operations-admin GET on one exact job, transaction-consistent snapshot
(PostgreSQL repeatable-read read-only, SQLite explicit read transaction).
Replay at most 2,000 wallet entries ordered by ID from zero, at most
1,000 verified-invoice candidates; compare each resulting balance and
current available balance exactly. Larger histories are review-only,
not truncated approximations. Never expose source data, user/provider
identity, invoice identifiers, prompts or result files.

Only exact same-account payment credit key/amount and locally reconciled
paid invoice with known provider, external/merchant binding, and no
refund/dispute qualify as cash inflow. Missing or unmatched payment
credit blocks proof. Manual adjustments, generic credits, first referral
bonus, exchanged referral credits, and returned reservations do not
increase the cash lower bound. If a debt entry or balance, confirmed
refund, refund review, reversal, or authentic linked Lava notice is
present, the historical ordering/finality is insufficient and shadow
proof is suspended; no retrospective claim about those credits.

For the target reservation, earlier negative entries are pessimistically
assumed to use cash first. At the target, available noncash is assumed
used first; the amount exceeding the maximum possible noncash is the
minimum cash-funded part. Later topups never improve an earlier debit.
All later ledger rows are still reconciled. A completed job requires
exact captured reservation and original debit, and no refund of that
reservation. Pending, unaccepted or ambiguous outcomes never count
as captured evidence. A failed, exactly released reservation is not
applicable. These lower bounds are conservative; they are not FIFO
lots or account provenance proven at admission and may undercount
valid paid spending. A full lower bound does not prove supplier profit,
future refund finality or absence of collusion.

The existing live reward worker now has an independent code-level hard
gate; both environment flags cannot enable settlement. Existing local
synthetic settlement tests still exercise the source fixed reward.
No cashout or reward is authorized by this audit (response hardcoded
false), no payment/referral/balance mutation and no deployment.
A next step is immutable forward funding allocation, margin and
clawback/review policy, plus anti-farming and payout admission review.

## New repeat admission evidence (forward-only)

For **newly inserted** public feed repeat jobs only, after the exact wallet
reserve in the same transaction, the admission callback may store one
immutable observation. The remixer account lock serializes wallet mutations;
SQLite serializes writes. The claim requires a full conservative cash lower
bound, eligible original root, matching user/source/root attribution,
and the exact debit as the final ledger row. The debit ID is the cutoff;
a SHA-256 digest binds the complete bounded ledger prefix through that debit.
The immutable database record binds cost, root, source, author and remixer.
No claim is created for partial/zero/ambiguous funding or old/idempotently
replayed jobs. No historical backfill. This does not assign individual
credits to invoice lots; a concurrent or later refund notice can invalidate
this observation.

The operations GET rechecks the immutable claim, exact ledger prefix, root
attribution and current conservative audit. Only a captured positive debit
with current full lower bound returns `captured_candidate_only`; pending,
failed, missing, mismatched and refund/dispute histories cannot qualify.
The response always has `payout_authorized: false`. Existing direct synthetic
reward settlement contract tests remain isolated; the live admission and
worker gates remain closed. No financial award is made from the new table.
Actual supplier margin, linked-account farming, repeat caps, allocation and
refund clawback must each be designed and reviewed before real release.
