"""One-shot scoped generation worker: no implicit execution or retries.

All external gates remain locked pending separately reviewed live billing
finality. The injected cycle is also used by disposable mock tests.
"""
from datetime import timedelta
import os
import httpx
from .db import Store
from .generation import GenerationService,Provider
from .generation_runtime import GenerationRuntime
from .media import MediaStore,MAX_MEDIA_BYTES
from .neironych import NeironychAdapter
from .upload_tickets import UploadTicketTransport


def cycle_once(store:Store,provider:Provider,scope,*,dispatch=False,recovery=False,now=None,owner_scope=None,video_result_max_bytes=MAX_MEDIA_BYTES,image_result_max_bytes=MAX_MEDIA_BYTES):
    scope=frozenset(scope)
    result={'submitted':False,'polled_terminal':False,'recovered':False,'stale_marked':0}
    if not scope or not (dispatch or recovery):return result
    svc=GenerationService(store,enabled=True,route_scope=scope,owner_scope=owner_scope,video_result_max_bytes=video_result_max_bytes,image_result_max_bytes=image_result_max_bytes)
    if recovery:
        # A multi-file ticket+PUT can take much longer than a text call; never
        # mark an actually running submission stale after only two minutes.
        # Even a genuinely stale submit is moved to UNKNOWN, never requeued.
        result['stale_marked']=svc.mark_stale_submissions(now,stale_after=timedelta(hours=2))
        result['polled_terminal']=svc.poll_once(provider,now=now)
        result['recovered']=svc.reconcile_unknown_once(provider,now=now)
    if dispatch:result['submitted']=svc.run_once(provider)
    return result


def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    runtime=GenerationRuntime.from_env(os.environ)
    # No database opening, credential access, client creation or network
    # request until the independent code-level release gates permit it.
    if not(runtime.live_dispatch or runtime.live_recovery):
        print('MAX generation live worker disabled; offline contract only')
        return
    token=os.environ.get('MAX_GENERATION_NEIRONYCH_API_KEY','')
    if not token or '\r' in token or '\n' in token:raise ValueError('Separate provider credential required')
    # No MAX bot token, source Telegram key or merchant credential needed.
    store=Store(os.environ['APIX_MAX_DATABASE_URL'])
    with httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False) as api,httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False) as raw:
        uploader=UploadTicketTransport(raw,runtime.upload_hosts) if runtime.upload_hosts else None
        adapter=NeironychAdapter(api,token,dict(runtime.routes),MediaStore(store),enabled=True,upload_transport=uploader)
        print(cycle_once(store,adapter,runtime.scope,dispatch=runtime.live_dispatch,recovery=runtime.live_recovery))


if __name__=='__main__':main()
