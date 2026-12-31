"""Explicit, separately authorized registration of public MAX slash commands.

No network calls from the ASGI startup, and no credentials in CLI arguments/logs.
Official API: https://dev.max.ru/docs-api/methods/PATCH/me/commands/
"""
import argparse
import json
import os

import httpx

# Exact public Telegram menu; admin is deliberately not advertised globally.
PUBLIC_COMMANDS = [
    {'name':'start','description':'Главное меню'},
    {'name':'menu','description':'Открыть меню'},
    {'name':'help','description':'Помощь'},
    {'name':'assistant','description':'AI-ассистент'},
    {'name':'feed','description':'Лента работ'},
    {'name':'trends','description':'Тренды от администратора'},
    {'name':'prompts','description':'Библиотека промптов'},
]
API = 'https://platform-api2.max.ru'


class CommandSyncError(RuntimeError):
    """Sanitized operator-facing failure; no remote response bodies."""


def ensure_commands(client, *, token, username, apply=False):
    if not token or not username:
        raise CommandSyncError('MAX bot identity is not configured')

    def request(method, path, **kwargs):
        try:
            with client.stream(method, API+path, headers={'Authorization':token},
                               follow_redirects=False, **kwargs) as result:
                if result.status_code != 200:
                    raise CommandSyncError(f'MAX command API HTTP {result.status_code}')
                raw=bytearray()
                for chunk in result.iter_bytes(chunk_size=4096):
                    if len(raw)+len(chunk)>65536:
                        raise CommandSyncError('Oversized MAX command response')
                    raw.extend(chunk)
                value=json.loads(raw)
        except (httpx.HTTPError,ValueError):
            raise CommandSyncError('MAX command API response uncertain; verify before retry') from None
        if not isinstance(value,dict) or value.get('success') is False:
            raise CommandSyncError('MAX command API rejected request')
        return value

    def current():
        info=request('GET','/me')
        if info.get('username')!=username or info.get('is_bot') is not True:
            raise CommandSyncError('MAX bot identity mismatch')
        # BotInfo.commands is explicitly nullable and optional. A new
        # profile may omit it entirely. Require the documented identity
        # fields, not just a partial/error-shaped response.
        bot_id=info.get('user_id')
        first_name=info.get('first_name')
        if type(bot_id) is not int or not 0<bot_id<2**63 or not isinstance(first_name,str) or not first_name.strip():
            raise CommandSyncError('Malformed MAX bot identity')
        return info.get('commands')

    previous=current()
    if previous==PUBLIC_COMMANDS:
        return 'unchanged'
    if previous not in (None,[]):
        raise CommandSyncError('Existing MAX commands differ; no changes made')
    if not apply:
        return 'not_configured'
    ack=request('PATCH','/me/commands',json={'commands':PUBLIC_COMMANDS})
    if ack.get('commands')!=PUBLIC_COMMANDS:
        raise CommandSyncError('MAX command registration not confirmed; verify before retry')
    if current()!=PUBLIC_COMMANDS:
        raise CommandSyncError('MAX command registration did not match readback')
    return 'registered'


def main():
    parser=argparse.ArgumentParser(description='Check or register MAX public commands (explicit apply only)')
    parser.add_argument('--apply',action='store_true',help='Register on verified empty MAX profile')
    args=parser.parse_args()
    try:
        with httpx.Client(timeout=httpx.Timeout(10,connect=3),trust_env=False,
                          verify=os.environ.get('SSL_CERT_FILE') or True,follow_redirects=False) as client:
            state=ensure_commands(client,token=os.environ.get('MAX_BOT_TOKEN'),
                                  username=os.environ.get('MAX_BOT_USERNAME'),apply=args.apply)
    except CommandSyncError as exc:
        print(str(exc))
        return 1
    print(json.dumps({'status':state,'commands':PUBLIC_COMMANDS},ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
