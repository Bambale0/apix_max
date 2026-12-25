# APIX MAX

Отдельный бот и Mini App для MAX. Telegram APIX и его инфраструктуру не изменяем.

## Исходная база

В main сохранён полный React/Vite UI из Bambale0/lena_bot, коммит c310c499d9a5717c71b58d4edd941d07503c667f. Все исходные экраны, тесты, медиа и lockfile сохранены. MAX branch использует собственный Bridge, валидацию и хранилище; старые Telegram/standalone entry points не подключены к текущему runtime, но сохранены в исходниках как материал для переноса функций.

## Локальная разработка

Только отдельная БД и синтетические настройки. В корне выполнить:
```bash
cd artflow/webapp
npm ci
npm run build
cd ../../backend
python -m venv .venv
# активировать .venv в текущей shell
pip install -r requirements.txt
# Задать APIX_MAX_DATABASE_URL=sqlite:///./apix-max-local.db,
# MAX_BOT_TOKEN, MAX_BOT_USERNAME, MAX_WEBHOOK_SECRET в окружении.
# Использовать тестовые значения, не копировать секреты APIX.
alembic upgrade head
python -m apix_max.cli seed-local-catalog
uvicorn apix_max.app:create_app --factory --host 127.0.0.1 --port 8000
```

Mini App: /app/; API: /api/v1/. В обычном браузере вход закрыт без подписанной строки MAX. Для интеграционных тестов: cd backend; python -m pytest -q.
Webhook MAX: POST /api/max/webhook, заголовок X-Max-Bot-Api-Secret. Полученные команды кладут ответы в durable очередь. У отправки нет автоматического запуска; one-shot worker python -m apix_max.worker по умолчанию ничего не отправляет. Включение MAX_ENABLE_BOT_SENDS=1 — только после отдельного согласования условий платформы, на отдельном тестовом боте.

Реальные генерации, платежи, UGC и массовые уведомления не включены. В текущем фундаменте отсутствующие маршруты возвращают 404, каталог/история нового продукта пустые. Вся миграция по docs/CONTEXT.md. CI только тесты; деплоя нет.

Локальный каталог: 44 публичные карточки, 170 тарифных вариантов и 6 пакетов-образцов импортируются отключёнными. Запуск генерации и платёжные операции закрыты. Для синтетического пользователя можно явно выдать роль редактора каталога командой `python -m apix_max.cli grant-local-catalog-admin --max-user-id <id>` (только SQLite); защищённый `/api/v1/max-admin/catalog` поддерживает просмотр и версионированное изменение цены. `/api/v1/wallet/ledger` читает только собственный ledger; мутации кошелька внутренние до реализации платежей/генераций.

### Generation core (development)

The `GenerationService` supports transactional generation intents with explicit model-specific quotes, per-user request keys, durable submit claims and owner-scoped history. A mock adapter may be injected **only in tests**; default FastAPI construction leaves generation and reference upload disabled. A successful outcome stores original result bytes and settles the reservation atomically. An uncertain submit is not retried; its reservation is retained pending reconciliation. The local raw reference endpoint accepts preserved bytes up to 20 MiB and requires signed MAX identity. The bounded database byte store is a development implementation, not a production storage design. Existing generation forms and real provider integration are intentionally not switched on yet.
