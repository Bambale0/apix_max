"""MAX inbound events and user-requested chat responses.
No automatic messages, broadcasts, paid calls or unsafe retries."""
import hashlib
import re
import time
from dataclasses import dataclass
from .auth import Identity, InvalidLaunch, positive_id, text


@dataclass(frozen=True)
class Command:
    event_key: str
    identity: Identity
    name: str
    value: str = ""
    callback_id: str | None = None
    timestamp: int = 0
    attachments: tuple = ()
    raw_text: str | None = None


def parse_command(data: dict, *, native=False,canonical=False) -> Command | None:
    try:
        kind = data.get("update_type")
        callback_id=None;value="";attachments=();start_param=None;raw_text=None
        stamp=positive_id(data["timestamp"])
        if native and not int(time.time()*1000)-600000<=stamp<=int(time.time()*1000)+60000:return None
        if kind == "bot_started":
            if native and data.get("chat_type","dialog")!="dialog":return None
            user = data["user"]
            chat_id = data["chat_id"]
            stamp = positive_id(data["timestamp"])
            identity_key = f"start:{user['user_id']}:{chat_id}:{stamp}"
            command = "/start"
            payload=data.get("payload")
            if isinstance(payload,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}",payload):start_param=payload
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
            if native and body.get("attachments") and command_text is None:command_text=""
            if not isinstance(command_text, str) or len(command_text) > (4000 if native else 512):
                return None
            command = command_text.strip().split(maxsplit=1)[0].lower() if command_text.strip() else ""
            if command not in {"/start", "/menu", "/help", "/balance"}:
                if not native:return None
                if command.startswith("/") and command not in {"/photo","/video","/assistant","/analysis","/models","/works","/status","/cancel","/resume","/quote","/prompt","/topup","/referrals","/withdraw","/exchange","/feed","/trends","/library","/prompts","/pinterest","/settings","/admin","/adminprice"} and not (canonical and command=="/linkmax"):return None
                if not command.startswith("/"):command="text"
            if native and command=="/prompts":command="/library"
            raw_text=command_text if command=="text" else None
            value=command_text.strip() if command=="text" else command_text.strip().partition(" ")[2].strip()
            if native and command=="/start" and re.fullmatch(r"[A-Za-z0-9_-]{1,128}",value):start_param=value
            if native and body.get("attachments"):
                command="attachment"
                raw_text=command_text
                value=command_text.strip()
                raw=body["attachments"]
                attachments=tuple(raw) if isinstance(raw,list) and 1<=len(raw)<=12 else ()
            identity_key = f"message:{mid}"
        elif native and kind=="message_callback":
            callback=data["callback"];user=callback["user"]
            callback_id=callback["callback_id"];value=callback.get("payload")
            if not isinstance(callback_id,str) or not 1<=len(callback_id)<=256 or not isinstance(value,str) or not value.startswith("apix:") or len(value)>256:return None
            message=data["message"];recipient=message["recipient"];sender=message["sender"]
            if recipient.get("chat_type")!="dialog" or sender.get("is_bot") is not True:return None
            if recipient.get("user_id") is not None and recipient["user_id"]!=user["user_id"]:return None
            chat_id=recipient["chat_id"];identity_key=f"callback:{user['user_id']}:{callback_id}";command="callback"
        else:
            return None
        if user.get("is_bot") is not False:
            return None
        if type(chat_id) is not int or not -(2**63 - 1) <= chat_id <= 2**63 - 1 or chat_id == 0:
            return None
        actor = Identity(positive_id(user["user_id"]), text(user.get("first_name")),
                         text(user.get("last_name")), text(user.get("username")) or None,
                         "en" if data.get("user_locale") == "en" else "ru", chat_id,start_param)
        return Command(hashlib.sha256(identity_key.encode()).hexdigest(), actor, command,value,callback_id,stamp,attachments,raw_text)
    except (KeyError, TypeError, AttributeError, InvalidLaunch):
        return None


def reply_payload(command: str, bot_username: str, credits_minor: int, credit_debt_minor: int = 0) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", bot_username):
        raise ValueError("Configure MAX bot username")
    message = "APIX MAX. Откройте студию для фото, видео, музыки и своих работ."
    if command == "/balance":
        message = f"Баланс: {credits_minor // 100}.{credits_minor % 100:02d} кредитов."
        if credit_debt_minor:message+=f" Долг после возврата: {credit_debt_minor//100}.{credit_debt_minor%100:02d} кредитов."
    elif command == "/help":
        message = "Команды: /menu — студия, /balance — баланс. Статус работ доступен в мини-приложении."
    return {
        "text": message,
        "attachments": [{
            "type": "inline_keyboard",
            "payload": {"buttons": [[{"type": "open_app", "text": "Открыть студию", "web_app": bot_username}]]},
        }],
    }
