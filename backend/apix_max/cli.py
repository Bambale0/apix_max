"""Explicit local schema initialization only. Never registers webhooks or deploys."""
import argparse
from .app import Settings
from .db import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init-local-db"])
    args = parser.parse_args()
    if args.command == "init-local-db":
        store = Store(Settings.from_env().database_url)
        store.initialize_local_schema()
        print("Independent local MAX schema initialized")


if __name__ == "__main__":
    main()
