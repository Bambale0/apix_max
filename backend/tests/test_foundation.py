import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from apix_max.app import Settings, create_app
from apix_max.auth import InvalidLaunch, verify_launch
from apix_max.db import BotReply, Store, User

TOKEN = "synthetic-max-bot-token"
SECRET = "synthetic-webhook-secret"


def launch(uid=123, issued=None, **extra):
    fields = {
        "auth_date": str(issued if issued is not None else int(time.time())),
        "user": json.dumps({"id": uid, "first_name": "Test", "last_name": "User", "language_code": "en"}, separators=(",", ":")),
        "chat": json.dumps({"id": -40, "type": "DIALOG"}, separators=(",", ":")),
        "query_id": "test-q",
        **extra,
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


@pytest.fixture()
def env(tmp_path):
    url = "sqlite:///" + str(tmp_path / "max.db")
    store = Store(url)
    store.initialize_local_schema()
    settings = Settings(url, TOKEN, "test_max_bot", SECRET)
    with TestClient(create_app(settings, store)) as client:
        yield store, client
    store.engine.dispose()


def auth(uid=123):
    return {"X-Max-Init-Data": launch(uid)}


def test_verified_launch_and_int64():
    identity = verify_launch(launch(2**63-1), TOKEN)
    assert identity.max_user_id == 2**63-1
    assert identity.chat_id == -40


@pytest.mark.parametrize("data", [
    lambda: launch(issued=int(time.time())-3601),
    lambda: launch(issued=int(time.time())+61),
    lambda: launch() + "&auth_date=2",
    lambda: launch() + "&hash=" + "a"*64,
    lambda: launch().replace("Test", "Evil"),
    lambda: launch(0),
    lambda: launch(True),
    lambda: launch(2**63),
])
def test_bad_launch_rejected(data):
    with pytest.raises(InvalidLaunch):
        verify_launch(data(), TOKEN)


def test_wrong_token_and_telegram_header(env):
    _, client = env
    with pytest.raises(InvalidLaunch):
        verify_launch(launch(), "another-token")
    assert client.get("/api/v1/me", headers={"X-Telegram-Init-Data": launch()}).status_code == 401
    assert client.get("/api/v1/me").status_code == 401


def test_independent_profiles_and_preferences(env):
    store, client = env
    one = client.get("/api/v1/me", headers=auth(101)).json()
    again = client.get("/api/v1/me", headers=auth(101)).json()
    other = client.get("/api/v1/me", headers=auth(102)).json()
    assert one["id"] == again["id"] != other["id"]
    assert one["max_user_id"] == "101" and "tg_id" not in one
    assert one["credits"] == 0 and one["is_admin"] is False
    assert client.post("/api/v1/settings/language", headers=auth(101), json={"language":"ru"}).status_code == 200
    assert client.get("/api/v1/me", headers=auth(101)).json()["language"] == "ru"
    assert client.get("/api/v1/me", headers=auth(102)).json()["language"] == "en"
    with store.transaction() as session:
        assert session.scalar(select(func.count(User.id))) == 2


def test_empty_catalog_bootstrap_no_payments(env):
    _, client = env
    for route in ["models/image", "models/video", "history", "feed", "trends", "plans", "payment-methods"]:
        assert client.get("/api/v1/" + route, headers=auth()).json() == []
    assert client.get("/api/v1/capabilities", headers=auth()).json()["payments"] is False
    assert client.post("/api/v1/topup/tbank", headers=auth(), json={}).status_code == 404
    assert client.get("/api/v1/me", headers=auth()).headers["Cache-Control"] == "no-store"


def test_bot_start_dedup_webhook_and_identity(env):
    store, client = env
    update = {"update_type":"bot_started","timestamp":int(time.time()*1000),"chat_id":45,
              "user":{"user_id":123,"first_name":"Test","is_bot":False},"user_locale":"ru"}
    url = "/api/max/webhook"
    assert client.post(url, json=update).status_code == 401
    headers = {"X-Max-Bot-Api-Secret":SECRET}
    assert client.post(url, json=update, headers=headers).json()["queued"] is True
    assert client.post(url, json=update, headers=headers).json()["queued"] is False
    with store.transaction() as session:
        replies = session.scalars(select(BotReply)).all()
        assert len(replies) == 1
        assert replies[0].max_user_id == 123 and replies[0].status == "pending"
        button = replies[0].payload["attachments"][0]["payload"]["buttons"][0][0]
        assert button == {"type": "open_app", "text": "Открыть студию", "web_app": "test_max_bot"}
    assert client.get("/api/v1/me", headers=auth(123)).json()["max_user_id"] == "123"
    with store.transaction() as session:
        assert session.scalar(select(func.count(User.id))) == 1


def test_only_direct_explicit_commands(env):
    store, client = env
    update = {"update_type": "message_created", "timestamp": 1,
              "message": {"sender":{"user_id":13,"is_bot":False},
                          "recipient":{"chat_type":"chat","chat_id":45},
                          "body":{"mid":"m.1","text":"/balance"}}}
    h = {"X-Max-Bot-Api-Secret": SECRET}
    assert client.post("/api/max/webhook", json=update, headers=h).json()["queued"] is False
    update["message"]["recipient"]["chat_type"] = "dialog"
    update["message"]["body"]["text"] = "normal text"
    assert client.post("/api/max/webhook", json=update, headers=h).json()["queued"] is False
    update["message"]["body"]["text"] = "/balance"
    assert client.post("/api/max/webhook", json=update, headers=h).json()["queued"] is True
    with store.transaction() as session:
        assert session.scalar(select(func.count(BotReply.id))) == 1
