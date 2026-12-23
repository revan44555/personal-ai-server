"""Local administration for the persistent tenant credential registry."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from tenant_credentials import CredentialError, TenantCredentialStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        default=os.environ.get(
            "TENANT_CREDENTIAL_DB_PATH",
            str(Path(__file__).resolve().parents[1] / "data" / "tenant_credentials.sqlite3"),
        ),
        help="Credential database path (default: TENANT_CREDENTIAL_DB_PATH or data/tenant_credentials.sqlite3)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="Create a credential; its API key is displayed only once.")
    add.add_argument("--tenant", required=True, help="Tenant ID.")
    add.add_argument("--label", default="", help="Optional non-secret label (max 80 characters).")
    revoke = sub.add_parser("revoke", help="Revoke a credential immediately.")
    revoke.add_argument("credential_id", help="Credential ID returned by add/list.")
    listing = sub.add_parser("list", help="List credential metadata without revealing API keys.")
    listing.add_argument("--tenant", help="Optionally filter by tenant ID.")
    usage = sub.add_parser("usage", help="Show daily tenant request counts by service category.")
    usage.add_argument("--tenant", help="Optionally filter by tenant ID.")
    usage.add_argument("--since", help="First UTC date to include (YYYY-MM-DD).")
    usage.add_argument("--until", help="Last UTC date to include (YYYY-MM-DD).")
    args = parser.parse_args(argv)

    hmac_key = os.environ.get("TENANT_CREDENTIAL_HMAC_KEY", "")
    try:
        store = TenantCredentialStore(args.db, hmac_key)
    except CredentialError as exc:
        parser.error(str(exc))
    try:
        if args.command == "add":
            result = store.create(args.tenant, args.label)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print("Store this api_key now; it cannot be displayed again.", file=sys.stderr)
        elif args.command == "revoke":
            if not store.revoke(args.credential_id):
                print("Credential not found or already revoked.", file=sys.stderr)
                return 1
            print("Credential revoked.")
        elif args.command == "list":
            print(json.dumps(store.list_credentials(args.tenant), ensure_ascii=False, indent=2))
        else:
            print(json.dumps(
                store.usage_summary(args.tenant, args.since, args.until),
                ensure_ascii=False, indent=2,
            ))
        return 0
    except CredentialError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
