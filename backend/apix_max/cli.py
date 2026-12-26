"""Explicit local schema initialization only. Never registers webhooks or deploys."""
import argparse
from .app import Settings
from .db import Store
from .catalog import Catalog
from .library import LibraryService
from .trends import TrendService
from .generation import GenerationService
from .model_registry import ModelRegistry
from .omni_candidates import upgrade_local_references
from .image_candidates import upgrade_local_images
from .payment_admin import PaymentAdmin
from .referrals import ReferralService
from .referral_cashout import CashoutService
from .referral_risk import ReferralRiskService
from .text_candidates import stage_local as stage_text_local
from .kie_candidates import stage_local as stage_kie_local
from .kie_market import EDIT_KEY,GROK_TEXT_KEY,GROK_VIDEO_KEY,GROK_ANIMATE_KEY,KLING_TURBO_TEXT_KEY,KLING_TURBO_IMAGE_KEY,WAN27_TEXT_KEY,WAN27_IMAGE_KEY,WAN27_PHOTO_KEY,WAN27_PHOTO_PRO_KEY,HAPPYHORSE_TEXT_KEY,HAPPYHORSE_IMAGE_KEY,KLING30_KEY
from .user_admin import UserAdmin
from .operations_admin import OperationsAdmin
from .manual_credit import ManualCredit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init-local-db", "seed-local-catalog", "grant-local-catalog-admin", "grant-local-user-admin", "grant-local-operations-admin", "grant-local-manual-credit-admin", "grant-local-prompt-moderator", "grant-local-trend-manager", "stage-local-model-contracts", "stage-local-kie-contracts", "stage-local-kie-edit-contracts", "stage-local-kie-grok-bundle", "stage-local-kie-grok-video", "stage-local-kie-grok-animate", "stage-local-kie-kling-turbo-text", "stage-local-kie-kling-turbo-image", "stage-local-kie-wan27-text", "stage-local-kie-kling30-single", "stage-local-kie-happyhorse-text", "stage-local-kie-happyhorse-image", "stage-local-kie-wan27-image", "stage-local-kie-wan27-photo", "stage-local-kie-wan27-photo-pro", "stage-local-video-references", "stage-local-image-references", "stage-local-text-contracts", "grant-local-payment-admin", "stage-local-referral-policy", "grant-local-referral-admin", "grant-local-referral-payout-reviewer","grant-local-referral-risk-reviewer"])
    parser.add_argument("--max-user-id", type=int)
    parser.add_argument("--sponsored-actor-limit",type=int)
    parser.add_argument("--sponsored-global-limit",type=int)
    args = parser.parse_args()
    if args.command.startswith("stage-local-kie-"):parser.error("Direct KIE staging retired: APIX MAX uses Neironych only")
    store = Store(Settings.from_env().database_url)
    if store.engine.dialect.name != "sqlite":
        parser.error("This CLI is restricted to local SQLite development")
    if args.command == "init-local-db":
        store.initialize_local_schema()
        print("Independent local MAX schema initialized")
    elif args.command == "seed-local-catalog":
        print(Catalog(store).seed())
    elif args.command == "grant-local-catalog-admin":
        if args.max_user_id is None:
            parser.error("Provide an existing synthetic MAX user ID")
        Catalog(store).grant_local_admin(args.max_user_id)
        print("Local catalog admin granted")
    elif args.command == "grant-local-user-admin":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        UserAdmin(store).grant_local(args.max_user_id)
        print("Local user admin granted")
    elif args.command == "grant-local-operations-admin":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        print(OperationsAdmin(store).grant_local(args.max_user_id) or "Local operations admin granted")
    elif args.command == "grant-local-manual-credit-admin":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        ManualCredit(store).grant_local(args.max_user_id)
        print("Local manual-credit role granted; admission remains disabled")
    elif args.command == "grant-local-prompt-moderator":
        if args.max_user_id is None:
            parser.error("Provide an existing synthetic MAX user ID")
        LibraryService(store).grant_local_moderator(args.max_user_id)
        print("Local prompt moderator granted")
    elif args.command == "grant-local-trend-manager":
        if args.max_user_id is None:
            parser.error("Provide an existing synthetic MAX user ID")
        TrendService(store,GenerationService(store)).grant_local_manager(args.max_user_id)
        print("Local trend manager granted")
    elif args.command == "stage-local-referral-policy":
        ReferralService(store).seed_local()
        print("Local referral policy staged; accrual disabled")
    elif args.command == "grant-local-referral-payout-reviewer":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        CashoutService(store).grant_local(args.max_user_id)
        print("Local referral payout reviewer granted")
    elif args.command == "grant-local-referral-risk-reviewer":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        ReferralRiskService(store).grant_local(args.max_user_id)
        print("Local referral risk reviewer granted")
    elif args.command == "grant-local-referral-admin":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        ReferralService(store).grant_local(args.max_user_id)
        print("Local referral admin granted")
    elif args.command == "grant-local-payment-admin":
        if args.max_user_id is None:parser.error("Provide an existing synthetic MAX user ID")
        PaymentAdmin(store).grant_local(args.max_user_id)
        print("Local payment admin granted")
    elif args.command == "stage-local-model-contracts":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(ModelRegistry(store).stage_local(args.max_user_id))
    elif args.command=="stage-local-kie-contracts":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id))
    elif args.command=="stage-local-kie-edit-contracts":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=EDIT_KEY))
    elif args.command=="stage-local-kie-grok-bundle":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=GROK_TEXT_KEY))
    elif args.command=="stage-local-kie-grok-video":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=GROK_VIDEO_KEY))
    elif args.command=="stage-local-kie-grok-animate":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=GROK_ANIMATE_KEY))
    elif args.command=='stage-local-kie-kling-turbo-text':
        if args.max_user_id is None:parser.error('--max-user-id is required')
        print(stage_kie_local(store,args.max_user_id,key=KLING_TURBO_TEXT_KEY))
    elif args.command=="stage-local-kie-kling-turbo-image":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=KLING_TURBO_IMAGE_KEY))
    elif args.command=="stage-local-kie-kling30-single":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=KLING30_KEY))
    elif args.command=="stage-local-kie-happyhorse-text":
        if args.max_user_id is None:parser.error("--max-user-id is required")
        print(stage_kie_local(store,args.max_user_id,key=HAPPYHORSE_TEXT_KEY))
    elif args.command=="stage-local-kie-happyhorse-image":
        if args.max_user_id is None:parser.error("--max-user-id is required")
        print(stage_kie_local(store,args.max_user_id,key=HAPPYHORSE_IMAGE_KEY))
    elif args.command=="stage-local-kie-wan27-text":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=WAN27_TEXT_KEY))
    elif args.command=="stage-local-kie-wan27-image":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=WAN27_IMAGE_KEY))
    elif args.command=="stage-local-kie-wan27-photo":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=WAN27_PHOTO_KEY))
    elif args.command=="stage-local-kie-wan27-photo-pro":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(stage_kie_local(store,args.max_user_id,key=WAN27_PHOTO_PRO_KEY))
    elif args.command=="stage-local-image-references":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(upgrade_local_images(store,args.max_user_id))
    elif args.command=="stage-local-video-references":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(upgrade_local_references(store,args.max_user_id))
    elif args.command=="stage-local-text-contracts":
        if args.max_user_id is None or args.sponsored_actor_limit is None or args.sponsored_global_limit is None:parser.error("Provide catalog admin and explicit sponsored daily limits")
        print(stage_text_local(store,args.max_user_id,actor_limit=args.sponsored_actor_limit,global_limit=args.sponsored_global_limit))


if __name__ == "__main__":
    main()
