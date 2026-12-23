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
    sub.add_parser(
        "import-env",
        help="Import existing TENANT_API_KEYS_JSON credentials without printing their API keys.",
    )
    audit = sub.add_parser("audit", help="Show recent tenant request outcome events.")
    audit.add_argument("--tenant", help="Optionally filter by tenant ID.")
    audit.add_argument("--since", help="First UTC date to include (YYYY-MM-DD).")
    audit.add_argument("--limit", type=int, default=200, help="Maximum rows (1-1000).")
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
        elif args.command == "usage":
            print(json.dumps(
                store.usage_summary(args.tenant, args.since, args.until),
                ensure_ascii=False, indent=2,
            ))
        elif args.command == "audit":
            print(json.dumps(
                store.list_audit_events(args.tenant, args.since, args.limit),
                ensure_ascii=False, indent=2,
            ))
        else:
            raw_map = os.environ.get("TENANT_API_KEYS_JSON", "")
            try:
                key_map = json.loads(raw_map)
            except (TypeError, ValueError) as exc:
                raise CredentialError("TENANT_API_KEYS_JSON must contain a valid JSON object.") from exc
            if (not isinstance(key_map, dict) or not key_map
                    or any(not isinstance(key, str) for key in key_map)
                    or any(not isinstance(tenant, str) for tenant in key_map.values())
                    or len(set(key_map.values())) != len(key_map)):
                raise CredentialError("TENANT_API_KEYS_JSON must map bearer keys to unique tenant IDs.")
            imported = [
                store.import_credential(key, tenant)
                for key, tenant in key_map.items()
            ]
            print(json.dumps({
                "imported_count": sum(1 for item in imported if item["imported"]),
                "already_present_count": sum(1 for item in imported if not item["imported"]),
                "credentials": imported,
            }, ensure_ascii=False, indent=2))
        return 0
    except CredentialError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
