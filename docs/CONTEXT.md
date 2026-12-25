# Execution ledger

Baseline: empty apix_max repository; APIX source c310c499d9a5717c71b58d4edd941d07503c667f. Audit covers 257 API operations, 671 handler registrations, 25 FSM groups, 52 DB tables, 44 public model cards.

Scope: independent MAX bot and Mini App, no server deployment. The existing React UI must be carried over in full. Source import is not a running MAX application.

## Milestones
- [x] Inventory and import exact full frontend (including all tests, assets and lock file).
- [ ] MAX-only backend identity, verified WebAppData, webhook intake, bot navigation, local API bootstrap; replace Telegram launch and bridge.
- [ ] Separate PostgreSQL schema, migrations, ledger and admin-configurable catalog/pricing, payments off until separate contract.
- [ ] Image, video, music, analysis, assistant: unified provider routes, durable tasks and settlement, owner-scoped references.
- [ ] User works, media delivery, feed, trends, repeat plans, Pinterest, prompt library.
- [ ] Partners, settings, moderation, admin operations, full parity of flows and permissions.
- [ ] All local/CI regression checks and actual MAX device checks; production separately authorized.

## Security / release boundaries
No Telegram identity, keys or shared databases. MAX initData verified server side; platform chat ID separate from user ID; no unsolicited notification or broadcast. No real generation, real provider credentials, payment, webhook registration, cloud hosting or server actions during development.

Source docs: https://dev.max.ru/docs/webapps/validation, https://dev.max.ru/docs/webapps/bridge, https://dev.max.ru/docs-api/objects/Update, https://dev.max.ru/docs/legal/requirements. Existing frontend's Telegram transport, old URLs and pricing paths are pending migration and must not be used in a real MAX release.
