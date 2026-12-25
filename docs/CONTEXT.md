# Execution ledger

Baseline: empty apix_max repository; APIX source c310c499d9a5717c71b58d4edd941d07503c667f. Audit covers 257 API operations, 671 handler registrations, 25 FSM groups, 52 DB tables, 44 public model cards.

Scope: independent MAX bot and Mini App, no server deployment. The existing React UI must be carried over in full. Source import is not a running MAX application.

## Milestones
- [x] Inventory and import exact full frontend (including all tests, assets and lock file).
- [x] MAX-only identity foundation, verified WebAppData, secret-protected webhook intake, explicit reply worker, local API bootstrap, separate MAX bridge. Production/device checks remain deferred.
- [ ] Initial schema/migration exists for independent users, reply outbox and catalog. PostgreSQL integration, ledger, catalog admin and pricing still needed; payments remain off.
- [ ] Image, video, music, analysis, assistant: unified provider routes, durable tasks and settlement, owner-scoped references.
- [ ] User works, media delivery, feed, trends, repeat plans, Pinterest, prompt library.
- [ ] Partners, settings, moderation, admin operations, full parity of flows and permissions.
- [ ] All local/CI regression checks and actual MAX device checks; production separately authorized.

## Security / release boundaries
No Telegram identity, keys or shared databases. MAX initData verified server side; platform chat ID separate from user ID; no unsolicited notification or broadcast. No real generation, real provider credentials, payment, webhook registration, cloud hosting or server actions during development.

Source docs: https://dev.max.ru/docs/webapps/validation, https://dev.max.ru/docs/webapps/bridge, https://dev.max.ru/docs-api/objects/Update, https://dev.max.ru/docs/legal/requirements. Existing frontend's Telegram transport, old URLs and pricing paths are pending migration and must not be used in a real MAX release.

## Foundation implementation
Secret-validated MAX launch payloads only; no unsafe client identity. HMAC issued within 1 hour, duplicate keys rejected. Original UI sources retained, new active entry point uses MAX SDK and same-origin APIs, old standalone entry points inactive. Reply outbox claims before send; timeout unknown, no auto retry. Initial migration is explicit, never automatically applied to the server.

## Ledger & catalog slice
Initial isolated wallet: integer minor units, atomic reserve/capture/refund and credit claims, immutable entries, owner-scoped read API. Seed contains only public APIX display card names and active catalog variants, not technical provider keys or user data. All 170 variants and six plans disabled; repeated local seed does not overwrite admin prices. MAX catalog UI shows planned models without a generation action. Separate local catalog admin can edit price with optimistic revision and audit entries. Payment provider, provider capabilities/quote contracts and actual generation remain future work.
