"""Read-only central receipt polling and owner-scoped MAX delivery only."""
import os
import time
import re
import httpx
from .app import Settings
from .db import Store
from .canonical_client import Config,enabled
from .canonical_pilot_client import CanonicalPilotClient,gpt_image_limit
from .canonical_pilot import CanonicalPilot
from .max_results import MaxResultTransport,MAX_NATIVE_IMAGE_BYTES
from .media import MAX_VIDEO_RESULT_BYTES
from .card_preview import UPLOAD_HOSTS

def main():
    if not enabled() or os.environ.get("APIX_MAX_CANONICAL_NB2_PILOT_ENABLED")!="1":
        print("Canonical NB2 pilot worker disabled",flush=True);return
    raw=os.environ.get("APIX_MAX_CANONICAL_NB2_OWNER_MAX_ID","")
    if not re.fullmatch(r"[1-9][0-9]{0,18}",raw) or not 1<=int(raw)<2**63:raise ValueError("Explicit NB2 pilot owner required")
    if os.environ.get("MAX_DEDICATED_PREPROD")=="1" and os.environ.get("MAX_PREPROD_OWNER_MAX_ID")!=raw:raise ValueError("Conflicting pilot owner")
    settings=Settings.from_env();store=Store(settings.database_url)
    central=CanonicalPilotClient(Config.from_env(os.environ))
    pilot=CanonicalPilot(store,central,int(raw))
    send=os.environ.get("APIX_MAX_CANONICAL_NB2_DELIVERY_ENABLED")=="1" and os.environ.get("MAX_ENABLE_BOT_SENDS")=="1"
    try:
        with httpx.Client(timeout=httpx.Timeout(30,connect=5),trust_env=False,follow_redirects=False,verify=os.environ.get("SSL_CERT_FILE") or True) as max_client:
            transport=MaxResultTransport(max_client,settings.bot_token,upload_hosts={"image":UPLOAD_HOSTS["image"],"video":UPLOAD_HOSTS["video"]},enabled=send,video_result_max_bytes=MAX_VIDEO_RESULT_BYTES,image_result_max_bytes=min(gpt_image_limit(),MAX_NATIVE_IMAGE_BYTES))
            print("Canonical NB2 read-only receipt worker ready",flush=True)
            while True:
                try:
                    state=pilot.poll_once()
                    delivered=pilot.deliver_once(transport) if send else "disabled"
                    if delivered not in ("idle","disabled"):print("Canonical NB2 delivery:",delivered,flush=True)
                except Exception as exc:
                    print("Canonical NB2 receipt held:",type(exc).__name__,flush=True)
                time.sleep(5)
    finally:central.close();store.engine.dispose()

if __name__=="__main__":main()
