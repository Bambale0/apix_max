# MAX account administration

Source `Bambale0/lena_bot@c310c499d9a5717c71b58d4edd941d07503c667f`:
`artflow/api/web/admin.py` lines 795–863 (directory/search and account
aggregates) and 907–925 (ban); the source additionally permits direct
credit adjustment, which is intentionally not part of this slice.

Independent MAX role, disabled by default (MAX_USER_ADMIN_ENABLED=0).
Use `grant-local-user-admin --max-user-id <synthetic admin>` only on a
disposable local SQLite account. No Telegram ID, email, telephone, prompt,
reference, chat ID, external payment ID or secret is exposed. Display
limited signed MAX account identity, page-bounded generation counts, held
credits, credit/debt balances and net verified paid receipts after refunds.
Old creation dates remain unknown; newly created local users have actual
registration timestamps. Cursor-based descending internal ID, max 100/page,
escaped prefix query or exact numeric user/MAX ID.

Explicit two-step native admin confirmation and expected revision; only
an allowed reason code is stored. The server protects the actor and all
privileged account roles from this interface. Changes and immutable event
are atomic; concurrent stale revisions reject, not silently override.
Existing current-user authentication and MAX webhook checks deny new
access from blocked accounts; existing accepted operations and financial
settlement are not cancelled, refunded, or manipulated. Existing queued
bot replies/result delivery obey their existing blocked-user checks.
Unblock restores account access without changing wallet balances or records.

No real account blocked, no actual merchant call, no message or deployment.
