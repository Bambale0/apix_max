"""MAX launch credential verification. No Telegram identity or browser trust."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qsl

MAX_AGE = 3600
FUTURE_SKEW = 60
MAX_INT64 = 2**63 - 1
MAX_DATA_BYTES = 16384


class InvalidLaunch(ValueError):
    """Invalid or expired MAX launch credentials."""


@dataclass(frozen=True)
class Identity:
    max_user_id: int
    first_name: str
    last_name: str
    username: str | None
    language: str
    chat_id: int | None = None
    start_param: str | None = None


def positive_id(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_INT64:
        raise InvalidLaunch("Invalid identity")
    return value


def text(value: object, max_len: int = 128) -> str:
    return value.strip()[:max_len] if isinstance(value, str) else ""


def verify_launch(raw: str, token: str, *, now: int | None = None) -> Identity:
    if not token or not raw or len(raw.encode("utf-8")) > MAX_DATA_BYTES:
        raise InvalidLaunch("Invalid launch")
    try:
        # Invalid %-escapes and repeated keys must never be accepted.
        if re.search(r"%(?![0-9a-fA-F]{2})", raw):
            raise InvalidLaunch("Invalid launch encoding")
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=32)
        fields = dict(pairs)
        if len(fields) != len(pairs) or any(not re.fullmatch(r"[a-zA-Z0-9_]+", k) for k in fields):
            raise InvalidLaunch("Invalid launch fields")
        if any("\r" in value or "\n" in value for value in fields.values()) or not fields.get("query_id"):
            raise InvalidLaunch("Invalid launch fields")
        supplied = fields.pop("hash")
        if not re.fullmatch(r"[0-9a-f]{64}", supplied):
            raise InvalidLaunch("Invalid hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied, expected):
            raise InvalidLaunch("Invalid signature")
        date = fields["auth_date"]
        if not re.fullmatch(r"[0-9]{1,12}", date):
            raise InvalidLaunch("Invalid timestamp")
        now = int(time.time()) if now is None else now
        issued = int(date)
        if issued <= 0 or issued > now + FUTURE_SKEW or now - issued > MAX_AGE:
            raise InvalidLaunch("Expired launch")
        user = json.loads(fields["user"])
        if not isinstance(user, dict):
            raise InvalidLaunch("Invalid user")
        chat_id = None
        if "chat" in fields:
            chat = json.loads(fields["chat"])
            if isinstance(chat, dict) and chat.get("type") == "DIALOG":
                value = chat.get("id")
                if type(value) is int and -MAX_INT64 <= value <= MAX_INT64 and value != 0:
                    chat_id = value
        return Identity(
            positive_id(user.get("id")), text(user.get("first_name")),
            text(user.get("last_name")), text(user.get("username")) or None,
            "en" if user.get("language_code") == "en" else "ru", chat_id,
            fields.get("start_param") if re.fullmatch(r"[A-Za-z0-9_-]{1,128}",fields.get("start_param","")) else None,
        )
    except (KeyError, ValueError, UnicodeError, TypeError) as exc:
        raise InvalidLaunch("Invalid or expired MAX launch") from exc
