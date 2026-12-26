# MAX operational queue (read-only)

Source audited: `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`,
`artflow/api/web/admin.py` /admin/overview (785), /admin/generations
(924–967), and /admin/generations/{id}/fail (969 onward).
MAX intentionally does not carry over manual fail/refund; without a
definitive upstream receipt this could duplicate charge or lose a result.

Separate disabled operations-admin role, local synthetic grant CLI
`grant-local-operations-admin --max-user-id <synthetic admin>`.
Native owner screen: one separately gated operations panel; account
administration remains separately gated, no legacy admin route. All data
is read-only. Exact filters on status (including internal submitting and
unknown), kind, model, job ID, cursor descending ID; maximum 100 per page.
Overview explicitly samples most recent up to 1000 jobs, not all-time or
all outstanding jobs; query older specific jobs with filters/cursor.

Each row uses a single joined SQL statement for consistent local snapshot:
exact user + generation operation key reservation, original debit and
refund ledger entries. A capture requires matching held-to-captured status
and original debit; refund also requires exact matching credit. Zero-cost
sponsored text is not applicable only without monetary entries. Missing or
mismatched entries are reported, never corrected through this interface.
Local evidence is not an authoritative supplier billing receipt. Only the
presence of provider task/operation IDs is returned, never actual values.
No private prompts, media, results, external links, user identities, or
unclassified raw error text. Unknown outcome and conservative stale
thresholds are review indicators, not inferred terminal failures.
Real role provisioning and live operations remain off; no deploy.
