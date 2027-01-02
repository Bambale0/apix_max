"""Single dedicated owner-scoped worker. No MAX/Telegram/merchant credential."""
import os
import time
import httpx
from .db import Store
from .generation_worker import cycle_once
from .preprod_runtime import configuration
from .neironych import NeironychAdapter
from .media import MediaStore,native_video_result_limit,native_image_result_limit
from .upload_tickets import UploadTicketTransport


def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    store=Store(os.environ['APIX_MAX_DATABASE_URL'])
    cfg=configuration(store,os.environ)
    video_cap=native_video_result_limit();image_cap=native_image_result_limit()
    key=os.environ.get('MAX_GENERATION_NEIRONYCH_API_KEY','')
    if not key or '\r' in key or '\n' in key:raise ValueError('Separate provider API key required')
    with httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False) as api,httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False) as raw:
        adapter=NeironychAdapter(api,key,dict(cfg.runtime.routes),MediaStore(store),enabled=True,video_result_max_bytes=video_cap,image_result_max_bytes=image_cap,stream_image_results=True,
            upload_transport=UploadTicketTransport(raw,cfg.runtime.upload_hosts) if cfg.runtime.upload_hosts else None)
        print('Dedicated owner-scoped preproduction generation worker ready',flush=True)
        while True:
            try:
                result=cycle_once(store,adapter,cfg.runtime.scope,dispatch=True,recovery=True,owner_scope=cfg.owner_id,video_result_max_bytes=video_cap,image_result_max_bytes=image_cap)
                if any(result.values()):print('Preproduction worker',result,flush=True)
            except Exception as exc:
                print('Preproduction worker cycle held',type(exc).__name__,flush=True)
            time.sleep(2)

if __name__=='__main__':main()
