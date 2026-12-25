"""MAX inbound events and user-requested chat responses.
No automatic messages, broadcasts, paid calls or unsafe retries."""
import hashlib
import re
from dataclasses import dataclass
from .auth import Identity, InvalidLaunch, positive_id, text


@dataclass(frozen=True)
class Command:
    event_key: str
    identity: Identity
    name: str


def parse_command(data: dict) -> Command | None:
    try:
        kind = data.get("update_type")
        if kind == "bot_started":
            user = data["user"]
            chat_id = data["chat_id"]
            stamp = positive_id(data["timestamp"])
            identity_key = f"start:{user['user_id']}:{chat_id}:{stamp}"
            command = "/start"
        elif kind == "message_created":
            message = data["message"]
            user = message["sender"]
            recipient = message["recipient"]
            if recipient.get("chat_type") != "dialog":
                return None
            chat_id = recipient["chat_id"]
            body = message["body"]
            mid = body["mid"]
            if not isinstance(mid, str) or not mid or len(mid) > 256:
                return None
            command_text = body.get("text")
            if not isinstance(command_text, str) or len(command_text) > 512:
                return None
            command = command_text.strip().split(maxsplit=1)[0].lower() if command_text.strip() else ""
            if command not in {"/start", "/menu", "/help", "/balance"}:
                return None
            identity_key = f"message:{mid}"
        else:
            return None
        if user.get("is_bot") is not False:
            return None
        if type(chat_id) is not int or not -(2**63 - 1) <= chat_id <= 2**63 - 1 or chat_id == 0:
            return None
        actor = Identity(positive_id(user["user_id"]), text(user.get("first_name")),
                         text(user.get("last_name")), text(user.get("username")) or None,
                         "en" if data.get("user_locale") == "en" else "ru", chat_id)
        return Command(hashlib.sha256(identity_key.encode()).hexdigest(), actor, command)
    except (KeyError, TypeError, AttributeError, InvalidLaunch):
        return None


def reply_payload(command: str, bot_username: str, credits_minor: int) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", bot_username):
        raise ValueError("Configure MAX bot username")
    message = "APIX MAX. Откройте студию для фото, видео, музыки и своих работ."
    if command == "/balance":
        message = f"Баланс: {credits_minor // 100}.{credits_minor % 100:02d} кредитов."
    elif command == "/help":
        message = "Команды: /menu — студия, /balance — баланс. Статус работ доступен в мини-приложении."
    return {
        "text": message,
        "attachments": [{
            "type": "inline_keyboard",
            "payload": {"buttons": [[{"type": "open_app", "text": "Открыть студию", "web_app": bot_username}]]},
        }],
    }
