"""Dedicated MAX test bot long polling; explicit opt-in, no paid operations.

This never changes subscriptions or sends broadcasts. One process owns the
persistent cursor and only the durable user-requested reply queue is drained.
"""
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from .app import Settings
from .bot import parse_command
from .db import Store
from .worker import MAX_API, drain_once
from .card_preview import UPLOAD_HOSTS
from .max_results import MaxResultTransport, materialize_once, drain_result_once
from .max_media import MaxMediaTransport, import_once
from .preview_reference import download_hosts

TYPES = 'bot_started,message_created,message_callback'
LIMIT = 30
MAX_UPDATE = 256 * 1024
MAX_BATCH = LIMIT * MAX_UPDATE + 65536
LOCAL_API = 'http://api:8000'


class PollHeld(RuntimeError):
    """No cursor advancement until a whole batch is acknowledged."""


@contextmanager
def exclusive_cursor(path: Path):
    with path.with_suffix('.lock').open('a', encoding='utf-8') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PollHeld('Cursor already owned') from None
        yield


def read_marker(path):
    if not path.exists():
        return None
    with path.open('rb') as cursor:
        raw = cursor.read(129)
    if len(raw) > 128:
        raise PollHeld('Oversized durable cursor')
    marker = json.loads(raw)
    if type(marker) is not int:
        raise PollHeld('Malformed durable cursor')
    return marker


def persist_marker(path, marker):
    if type(marker) is not int:
        raise PollHeld('Invalid cursor')
    fd, tmp = tempfile.mkstemp(prefix='.poll-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(marker, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def bounded_json(client, method, url, *, limit, **kwargs):
    with client.stream(method, url, follow_redirects=False, **kwargs) as result:
        if result.status_code != 200:
            raise PollHeld(f'HTTP {result.status_code}')
        raw = bytearray()
        for chunk in result.iter_bytes(chunk_size=65536):
            if len(raw) + len(chunk) > limit:
                raise PollHeld('Oversized response')
            raw.extend(chunk)
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise PollHeld('Invalid response')
    return value


class TestPoller:
    __test__ = False

    def __init__(self, settings, store, client, cursor, local_api=LOCAL_API, *, card_previews=False, reference_worker=None, preprod_results=False, result_flow=None, canonical_only=False, shared_feed_client=None):
        if local_api not in (LOCAL_API, 'http://127.0.0.1:8000'):
            raise ValueError('Local webhook must use the dedicated service or loopback')
        self.settings, self.store, self.client, self.cursor = settings, store, client, cursor
        self.local_api = local_api
        self.auth = {'Authorization': settings.bot_token}
        self.marker = read_marker(cursor)
        self.canonical_only=canonical_only
        self.reference_worker=None if canonical_only else reference_worker
        self.reference_future=None
        self.preprod_results=preprod_results and not canonical_only
        self.result_flow=None if canonical_only else result_flow
        self.result_future=None
        self.card_preview_transport = MaxResultTransport(client,settings.bot_token,upload_hosts=UPLOAD_HOSTS,enabled=True) if card_previews and not canonical_only else None
        self.shared_feed_client=shared_feed_client if not canonical_only else None
        self.shared_feed_transport=None
        if self.shared_feed_client is not None and card_previews:
            from .media import native_image_result_limit
            from .canonical_client import PUBLIC_VIDEO_CAP
            self.shared_feed_transport=MaxResultTransport(client,settings.bot_token,upload_hosts=UPLOAD_HOSTS,
                enabled=True,video_result_max_bytes=PUBLIC_VIDEO_CAP,image_result_max_bytes=native_image_result_limit())

    def import_reference(self):
        with httpx.Client(timeout=httpx.Timeout(20,connect=5),trust_env=False,follow_redirects=False,verify=os.environ.get('SSL_CERT_FILE') or True) as client:
            from .media import native_av_reference_limit,MAX_MEDIA_BYTES
            transport=MaxMediaTransport(client,self.settings.bot_token,download_hosts=download_hosts(),enabled=True,
                av_max_bytes=native_av_reference_limit() if self.preprod_results else MAX_MEDIA_BYTES)
            states=[]
            for _ in range(12):
                result=import_once(self.store,transport,enabled=True)
                if result=='idle':break
                states.append(result)
            return ",".join(states) if states else "idle"

    def deliver_results(self):
        with httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False,verify=os.environ.get('SSL_CERT_FILE') or True) as client:
            hosts={'image':('iu.oneme.ru',),'video':('omub.okcdn.ru',),'audio':('omu.okcdn.ru',),'file':('fu.oneme.ru',)}
            from .media import native_video_result_limit,native_image_result_limit
            transport=MaxResultTransport(client,self.settings.bot_token,upload_hosts=hosts,enabled=True,video_result_max_bytes=native_video_result_limit(),image_result_max_bytes=native_image_result_limit())
            return (materialize_once(self.store,enabled=True),drain_result_once(self.store,transport,enabled=True,flow=self.result_flow))

    def ready(self):
        info = bounded_json(self.client, 'GET', MAX_API+'/me', limit=65536, headers=self.auth)
        if info.get('username') != self.settings.bot_username or info.get('is_bot') is not True:
            raise PollHeld('Unexpected MAX identity')
        subscriptions = bounded_json(self.client, 'GET', MAX_API+'/subscriptions', limit=65536, headers=self.auth)
        if subscriptions.get('subscriptions') != []:
            raise PollHeld('Polling refused while webhook status is not clear')
        health = bounded_json(self.client, 'GET', self.local_api+'/health', limit=4096)
        if health.get('status') != 'ok':
            raise PollHeld('Local API is not ready')
        config = bounded_json(self.client, 'GET', self.local_api+'/api/v1/auth/config', limit=4096)
        if config.get('platform') != 'max' or config.get('bot_username') != self.settings.bot_username or bool(config.get('canonical_read'))!=self.canonical_only:
            raise PollHeld('Local MAX API identity mismatch')

    def poll_once(self):
        params = {'timeout': 15, 'limit': LIMIT, 'types': TYPES}
        if self.marker is not None:
            params['marker'] = self.marker
        body = bounded_json(self.client, 'GET', MAX_API+'/updates', limit=MAX_BATCH,
                            params=params, headers=self.auth)
        updates, next_marker = body.get('updates'), body.get('marker')
        if not isinstance(updates, list) or len(updates) > LIMIT or type(next_marker) is not int:
            raise PollHeld('Invalid poll batch')
        for update in updates:
            if not isinstance(update, dict):
                raise PollHeld('Malformed update')
            if update.get('update_type') not in TYPES.split(','):
                continue
            stamp = update.get('timestamp')
            now = int(time.time()*1000)
            if type(stamp) is not int or not now-300000 <= stamp <= now+60000:
                continue
            if update.get('update_type') == 'bot_started' and update.get('chat_type', 'dialog') != 'dialog':
                continue
            if parse_command(update, native=True,canonical=self.canonical_only) is None:
                continue
            if len(json.dumps(update, ensure_ascii=False).encode()) > MAX_UPDATE:
                raise PollHeld('Oversized update')
            ack = bounded_json(self.client, 'POST', self.local_api+'/api/max/webhook', limit=4096,
                               headers={'X-Max-Bot-Api-Secret': self.settings.webhook_secret}, json=update)
            if ack.get('ok') is not True:
                raise PollHeld('Local admission not acknowledged')
        persist_marker(self.cursor, next_marker)
        self.marker = next_marker
        for _ in range(40):
            state = drain_once(self.store, self.client, token=self.settings.bot_token, enabled=True,preview_transport=self.card_preview_transport,canonical_only=self.canonical_only,shared_feed_client=self.shared_feed_client,shared_feed_transport=self.shared_feed_transport)
            if state == 'idle':
                break
            if state in ('rate_limited', 'busy'):
                time.sleep(0.55)
            elif state in ('sent', 'unknown', 'rejected'):
                print('Reply state', state, flush=True)
        if self.reference_worker and (self.reference_future is None or self.reference_future.done()):
            if self.reference_future is not None:
                try:
                    status=self.reference_future.result()
                    if status!='idle': print('Reference import state',status,flush=True)
                except Exception as error: print('Reference import held:',type(error).__name__,flush=True)
            self.reference_future=self.reference_worker.submit(self.import_reference)
        if self.preprod_results and self.reference_worker and (self.result_future is None or self.result_future.done()):
            if self.result_future is not None:
                try:
                    status=self.result_future.result()
                    if status!=('idle','idle'):print('Result delivery state',status,flush=True)
                except Exception as error:print('Result delivery held:',type(error).__name__,flush=True)
            self.result_future=self.reference_worker.submit(self.deliver_results)


def main():
    if (os.environ.get('MAX_DEDICATED_TEST_RUNTIME') != '1' or
            os.environ.get('MAX_DEDICATED_TEST_POLLING') != '1' or
            os.environ.get('MAX_ENABLE_BOT_SENDS') != '1'):
        print('Dedicated MAX test polling disabled', flush=True)
        return
    settings = Settings.from_env()
    if not settings.database_url.startswith('sqlite:////'):
        raise ValueError('Dedicated MAX testing requires separate absolute SQLite path')
    cursor = Path(os.environ.get('MAX_TEST_CURSOR', '/data/poll-marker.json'))
    if not cursor.is_absolute() or not cursor.parent.is_dir():
        raise ValueError('Dedicated persistent cursor directory required')
    with exclusive_cursor(cursor), ThreadPoolExecutor(max_workers=2) as reference_worker, httpx.Client(timeout=httpx.Timeout(40, connect=5), follow_redirects=False, trust_env=False, verify=os.environ.get('SSL_CERT_FILE') or True) as client:
        from .model_policy import NeironychOnly
        store=Store(settings.database_url);store.model_policy=NeironychOnly()
        from .canonical_client import enabled
        canonical_only=enabled()
        preprod_results=os.environ.get('MAX_DEDICATED_PREPROD')=='1' and not canonical_only
        shared_feed_client=None
        if os.environ.get('APIX_MAX_CANONICAL_PREVIEW_ALL_ENABLED')=='1':
            from .canonical_preview import preview_configuration
            # Reuse the same configuration fences as the API, rather than
            # accidentally opening central read from an independent poller.
            from .preprod_runtime import configuration
            if not preprod_results:raise ValueError('Shared feed requires dedicated MAX preproduction')
            _,shared_feed_client=preview_configuration(store,configuration(store,os.environ),None,None)
        result_flow=None
        if preprod_results:
            from .preprod_runtime import configuration
            from .native_result_actions import dedicated_flow
            result_flow=dedicated_flow(store,settings.bot_username,configuration(store,os.environ),download_hosts())
        poller = TestPoller(settings, store, client, cursor,
                            os.environ.get('MAX_TEST_LOCAL_API', LOCAL_API),card_previews=True,reference_worker=reference_worker,preprod_results=preprod_results,result_flow=result_flow,canonical_only=canonical_only,shared_feed_client=shared_feed_client)
        last_check = None
        while True:
            try:
                if last_check is None or time.monotonic() - last_check >= 300:
                    poller.ready()
                    last_check = time.monotonic()
                    print('Dedicated MAX test polling ready', flush=True)
                poller.poll_once()
                time.sleep(0.2)
            except Exception as error:
                # Never log payloads, headers or URLs containing private data.
                print('Poll cycle held:', type(error).__name__, flush=True)
                last_check = None
                time.sleep(10)


if __name__ == '__main__':
    main()
