"""Explicit one-shot Market worker. No live dispatch or recovery approved."""
import os
import httpx
from .db import Store
from .generation_worker import cycle_once
from .kie_market import MarketAdapter
from .kie_runtime import KieRuntime
from .media import MediaStore


def main():
    runtime=KieRuntime.from_env(os.environ)
    if not (runtime.live_dispatch or runtime.live_recovery):
        print('MAX KIE live worker disabled; offline contract only')
        return
    token=os.environ.get('MAX_GENERATION_KIE_API_KEY','')
    if not token:raise ValueError('Separate KIE credential required')
    store=Store(os.environ['APIX_MAX_DATABASE_URL'])
    timeout=httpx.Timeout(30,connect=5)
    with httpx.Client(timeout=timeout,trust_env=False,follow_redirects=False) as api,httpx.Client(timeout=timeout,trust_env=False,follow_redirects=False) as raw:
        adapter=MarketAdapter(api,raw,token,runtime.routes,MediaStore(store),result_hosts=runtime.result_hosts,enabled=True,upload_reviewed=runtime.upload_reviewed)
        print(cycle_once(store,adapter,runtime.scope,dispatch=runtime.live_dispatch,recovery=runtime.live_recovery))


if __name__=='__main__':main()
