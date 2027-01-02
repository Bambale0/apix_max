"""One-shot local ledger settlement, explicitly disabled pending policy review."""
import os
from .db import Store
from .feed_rewards import FeedRewardService

# Funding audit is shadow-only. A later reviewed forward funding policy,
# refund clawback and anti-farming controls are required for live rewards.
LIVE_FEED_REWARD_SETTLEMENT_VERIFIED=False

def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    if not LIVE_FEED_REWARD_SETTLEMENT_VERIFIED or os.environ.get("MAX_FEED_REWARD_REVIEWED")!="1" or os.environ.get("MAX_FEED_REWARD_WORKER_ENABLED")!="1":
        print("MAX feed reward settlement disabled")
        return
    store=Store(os.environ["APIX_MAX_DATABASE_URL"])
    try:print(FeedRewardService(store).settle_once(enabled=True))
    finally:store.engine.dispose()

if __name__=="__main__":main()
