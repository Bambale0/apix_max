import httpx
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.db import BotReply, Store
from apix_max.worker import drain_once


def test_outbox_does_not_send_without_explicit_enable_and_never_resends_unknown(tmp_path):
    store = Store("sqlite:///" + str(tmp_path / "outbox.db"))
    store.initialize_local_schema()
    with store.transaction() as s:
        user = store.get_or_create(s, Identity(91, "Test", "", None, "ru"))
        store.queue_reply(s, "a" * 64, user, {"text":"menu"})
    calls = []
    def handler(request):
        calls.append(request)
        assert request.url.host == "platform-api2.max.ru"
        assert request.url.params["user_id"] == "91"
        assert request.headers["Authorization"] == "synthetic-token"
        raise httpx.ReadTimeout("uncertain", request=request)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert drain_once(store, client, token="synthetic-token") == "disabled"
        assert len(calls) == 0
        assert drain_once(store, client, token="synthetic-token", enabled=True) == "unknown"
        assert drain_once(store, client, token="synthetic-token", enabled=True) == "idle"
    with store.transaction() as s:
        assert s.scalar(select(BotReply)).status == "unknown"
    assert len(calls) == 1


def test_confirmed_message_marked_sent(tmp_path):
    store = Store("sqlite:///" + str(tmp_path / "confirmed.db"))
    store.initialize_local_schema()
    with store.transaction() as s:
        user = store.get_or_create(s, Identity(91, "Test", "", None, "ru"))
        store.queue_reply(s, "a" * 64, user, {"text":"menu"})
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"message":{"body":{"mid":"m.1"}}}))) as client:
        assert drain_once(store, client, token="synthetic-token", enabled=True) == "sent"
        assert drain_once(store, client, token="synthetic-token", enabled=True) == "idle"
