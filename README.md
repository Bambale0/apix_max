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

Реальные генерации, платежи, UGC и массовые уведомления не включены. Неподключённые маршруты закрыты. Вся миграция по docs/CONTEXT.md. CI только тесты; автоматического деплоя нет.

Локальный каталог: 27 поддержанных Нейронычем публичных медиамоделей (14 фото, 13 видео), включая новые контракты с ещё не назначенными розничными ценами. 180 тарифных вариантов и 6 пакетов-образцов импортируются отключёнными, включая сохранённые архивные записи; прямые провайдеры не допускаются политикой текущего продукта. Запуск генерации и платёжные операции закрыты. Для синтетического пользователя можно явно выдать роль редактора каталога командой `python -m apix_max.cli grant-local-catalog-admin --max-user-id <id>` (только SQLite); защищённый `/api/v1/max-admin/catalog` поддерживает просмотр и версионированное изменение цены. `/api/v1/wallet/ledger` читает только собственный ledger; мутации кошелька внутренние до реализации платежей/генераций.

### Generation core (development)

The `GenerationService` supports transactional generation intents with explicit model-specific quotes, per-user request keys, durable submit claims and owner-scoped history. A mock adapter may be injected **only in tests**; default FastAPI construction leaves generation and reference upload disabled. A successful outcome stores original result bytes and settles the reservation atomically. An uncertain submit is not retried; its reservation is retained pending reconciliation. The local raw reference endpoint accepts preserved bytes up to 20 MiB and requires signed MAX identity. The bounded database byte store is a development implementation, not a production storage design. Existing generation forms and real provider integration are intentionally not switched on yet.

### Отдельный тестовый запуск MAX (Linux)

При наличии согласованного отдельного тестового бота можно запустить
неплатные разделы Mini App и штатные ответы на входящие сообщения без
регистрации публичного webhook.

1. Собрать UI по инструкции выше. Подготовить **отдельный** абсолютный
   SQLite-путь, например `sqlite:////data/max.db`, и постоянный каталог
   `/data`, доступный непривилегированному пользователю. Миграции и seed
   выполнять только в этой отдельной БД.
2. Передать отдельные секреты через окружение/защищённый env-файл,
   не в репозиторий. Для API задать `MAX_DEDICATED_TEST_RUNTIME=1`,
   запустить `uvicorn apix_max.test_runtime:app --factory --host 127.0.0.1 --port 8000`.
   Для отдельных контейнеров слушать только приватную сеть; публичный
   reverse proxy не должен публиковать `/api/max/webhook`.
3. Для единственного poller-процесса явно задать
   `MAX_DEDICATED_TEST_RUNTIME=1`, `MAX_DEDICATED_TEST_POLLING=1`,
   `MAX_ENABLE_BOT_SENDS=1`, тот же SQLite-путь и
   `MAX_TEST_CURSOR=/data/poll-marker.json`. Запустить
   `python -m apix_max.test_poller`. В одном namespace задать
   `MAX_TEST_LOCAL_API=http://127.0.0.1:8000`; между контейнерами
   использовать `http://api:8000`.
4. Poller проверяет точный username бота, отсутствие webhook-подписок,
   локальное здоровье и идентичность API; не меняет подписки. Только после
   подтверждения всей порции локальным webhook сохраняется курсор.
   Повторы обрабатываются существующей идемпотентной очередью.
   Неопределённый ответ MAX не отправляется повторно. Не запускать двух
   poller с разными каталогами для одного бота.
5. Все реальные генерации, платежи, начисления и выдача привилегий
   остаются закрыты. Этот контур не является production deployment.

Для отдельно согласованного теста платежей poller должен получить тот же
проверенный **несекретный** контекст доставки checkout, что API и платёжный
worker. Использовать [overlay](deploy/poll-payment-delivery.compose.yaml) только
поверх действующего Compose и [контракт доставки](docs/MAX-PAYMENTS.md#native-reply-sender-deployment-contract).
Не передавать poller банковские секреты и флаги платежных операций.
