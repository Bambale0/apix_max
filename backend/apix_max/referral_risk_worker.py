"""Disabled one-shot local risk catch-up; no external calls or account bans."""
import argparse
import os
from .db import Store
from .referral_risk import ReferralRiskService

def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    parser=argparse.ArgumentParser()
    parser.add_argument("--after-id",type=int,default=0)
    args=parser.parse_args()
    if any(os.environ.get(key)!="1" for key in ("MAX_REFERRAL_RISK_REVIEWED","MAX_REFERRAL_RISK_DETECTOR_ENABLED","MAX_REFERRAL_RISK_SCAN_ENABLED")):
        print("MAX referral risk scan disabled")
        return
    store=Store(os.environ["APIX_MAX_DATABASE_URL"])
    try:print(ReferralRiskService(store,detector_enabled=True).scan_page(after_id=args.after_id))
    finally:store.engine.dispose()

if __name__=="__main__":main()
