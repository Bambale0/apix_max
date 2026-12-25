"""Explicit local schema initialization only. Never registers webhooks or deploys."""
import argparse
from .app import Settings
from .db import Store
from .catalog import Catalog
from .library import LibraryService
from .trends import TrendService
from .generation import GenerationService
from .model_registry import ModelRegistry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init-local-db", "seed-local-catalog", "grant-local-catalog-admin", "grant-local-prompt-moderator", "grant-local-trend-manager", "stage-local-model-contracts"])
    parser.add_argument("--max-user-id", type=int)
    args = parser.parse_args()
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
    elif args.command == "stage-local-model-contracts":
        if args.max_user_id is None:parser.error("Provide an existing synthetic catalog admin")
        print(ModelRegistry(store).stage_local(args.max_user_id))


if __name__ == "__main__":
    main()
