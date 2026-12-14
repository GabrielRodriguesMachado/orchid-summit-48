import argparse
import json
import os
import secrets
from typing import get_args

from cryptography.fernet import Fernet

from app import accounts, auth, rag
from app.api import admin
from app.common import Role, migrate


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("migrate", "seed", "ingest", "keys"):
        commands.add_parser(command)
    token = commands.add_parser("token")
    token.add_argument("--role", required=True, choices=get_args(Role))
    token.add_argument("--subject", required=True)
    commands.add_parser("reset").add_argument("user_id")
    commands.add_parser("purge").add_argument("--days", required=True, type=int)
    args = parser.parse_args()
    match args.command:
        case "migrate":
            for version in migrate():
                print(version)
        case "seed":
            accounts.seed()
        case "ingest":
            print(rag.ingest())
        case "keys":
            private, public = auth.new_key_pair()
            print("PII_ENCRYPTION_KEY=" + Fernet.generate_key().decode())
            print("AUTH_PRIVATE_KEY=" + private)
            print("AUTH_PUBLIC_KEY=" + public)
            print("METRICS_TOKEN=" + secrets.token_urlsafe(32))
        case "token":
            key = os.getenv("AUTH_PRIVATE_KEY")
            if not key:
                parser.error("AUTH_PRIVATE_KEY is required")
            print(auth.issue_token(args.subject, args.role, key))
        case "reset":
            admin.erase(args.user_id, actor="cli")
        case "purge":
            if args.days < 1:
                parser.error("--days must be positive")
            print(json.dumps(admin.purge(args.days)))


if __name__ == "__main__":
    main()
