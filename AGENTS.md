# Engineering instructions

- This repository is MAX-only. Do not edit or deploy APIX Telegram and do not reuse its production database, keys, wallets, users, assets belonging to users, storage or webhooks.
- Develop via reviewable PRs. No server deployment or production API calls until Igor explicitly authorizes them. CI is local/build/test only.
- Read applicable guidance from Bambale0/.agents and source project skills before material changes. Keep private skills as references, not copied into this public repository.
- Keep docs/CONTEXT.md as the execution ledger. Test real seams with synthetic signed MAX launch data and mocked providers; preserve the full Mini App UI and behavior.
- MAX-specific auth, webhook, and message delivery contracts must match official docs. Fail closed, no Telegram bridge shims, no fabricated generation success, no payment or notifications by default.
- All business settings should be configurable; all server-side access and debit operations owner scoped and idempotent. No hardcoded credentials or production data.
