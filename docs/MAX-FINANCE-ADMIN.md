# MAX native finance report (read only)

Source `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`:
`artflow/api/web/admin.py` 619–690 overview totals, Moscow today and 7/30-day
revenue, credits spent; lines 1117–1144 ledger. MAX does not copy Telegram
identity, transactions or credit notes. Finance is independently granted
(`max_finance_admins`, default `MAX_FINANCE_ADMIN_ENABLED=0`); even catalog,
operations or user-admin permission alone does not grant finance. Finance
accounts are protected from account block/manual credit operations.

`GET /api/v1/max-admin/finance?days=1|7|30`: local Moscow calendar dates
(including the current partial day) with explicit half-open UTC timestamps.
Consistent PostgreSQL repeatable-read read-only or SQLite explicit read
snapshot. At most 20,000 matching rows per payment/refund/completed-job
section; larger sections fail with 422, never silently truncate. Date
indexes support bounded scans. No PII, provider identifiers, prompt, media,
URLs, notes or money actions. Monetary/credit minor units are decimal
strings, not floating point or unsafe JavaScript integers.

Gross cash receipts require exact paid timestamp, known bound provider,
inactive paid/refunded invoice and same-user exact `credit/payment:<id>`
ledger row. Refunds use verified local refund event delta and event date,
check known proof kind, digest, original payment credit and current
cumulative totals. Refunds from previous-period payments count in current
period, so net receipts may be negative. This is local reconciliation time,
not bank settlement time or tax/accounting profit. Unverified records are
counted separately, not booked as cash. Active pending/unknown invoices and
review flags are a **current snapshot of the created-in-period cohort**;
unresolved notices a separate received-in-period count. No assumption an
unresolved notice is a real refund.

Completed-job local usage requires exact owner/job captured reservation,
positive matching debit and no released entry. Sponsored zero tasks are
separate. Manual credit, bonuses and referral exchanges are not RUB cash
receipts. No supplier price/expense claim, no computed margin, no payout.
This is not a full bank reconciliation or export of individual ledger
entries, and does not replace authoritative merchant/bank records.
