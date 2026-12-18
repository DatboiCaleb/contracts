#!/usr/bin/env python3
"""Check recorded migration routes against their deployed profile identities.

Offline and read-only. A pass shows that the public record is complete and
self-consistent; it does not show that a route works on testnet today.
"""

import argparse
import json
from pathlib import Path
import sys

import migration_identity as identity

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROUTES_PATH = ROOT / "evidence" / "testnet-migration-routes.json"
TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
UPLOAD_OPERATION = "upload_migration"

_DUAL_VAULT = "CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX"
_MKOUT_VAULT = "CCBNJ4BD3TT6A3ZTUXT2IRGZ2ONUQ3KVQLGOTLF4W5DLCKDU7LUPEJIG"
# Reviewed (source vault, destination vault) of every recorded epoch. A new
# deployment is added here deliberately, after route admission.
EXPECTED_ROUTES = {
    "migration-dual-to-mkout-v1": (_DUAL_VAULT, _MKOUT_VAULT),
    "migration-mkout-to-dual-v1": (_MKOUT_VAULT, _DUAL_VAULT),
}


def operation_name(epoch: str) -> str:
    """`migration-a-to-b-v1` is deployed by the operation `migration_a_to_b`."""
    return epoch.rsplit("-v", 1)[0].replace("-", "_")


def _is_reference(operation) -> bool:
    if not isinstance(operation, dict):
        return False
    ledger = operation.get("ledger")
    return identity.is_sha256(operation.get("hash")) and type(ledger) is int and ledger > 0


def check_entry(bundle: dict, operations: dict) -> tuple[list[str], list[str]]:
    """Return (identity errors, missing transaction references) for one row.

    An absent operation is only a missing reference; a recorded one must match.
    """
    errors: list[str] = []
    missing: list[str] = []
    epoch = bundle["epoch"]
    digest = bundle["guardWasmHash"]

    if bundle["environment"] != "testnet" or bundle["networkPassphrase"] != TESTNET_PASSPHRASE:
        errors.append("route is not recorded as Stellar testnet")
    if bundle["profile"]["vault"]["address"] == bundle["migration"]["destination"]["address"]:
        errors.append("source and destination vaults are the same")
    if identity.profile_hash(bundle) != bundle["profileHash"]:
        errors.append("profileHash does not match the recorded profile fields")

    upload = operations.get(UPLOAD_OPERATION)
    if not _is_reference(upload):
        missing.append(UPLOAD_OPERATION)
    if upload is not None and identity.returned_hash(upload["returnValue"]) != digest:
        errors.append("guardWasmHash differs from the uploaded executable digest")

    name = operation_name(epoch)
    deploy = operations.get(name)
    if not _is_reference(deploy):
        missing.append(name)
    if deploy is not None and (identity.returned_contract(deploy["returnValue"])
                               != identity.contract_bytes(bundle["guard"])):
        errors.append("guard differs from the contract returned by its deployment")
    return errors, missing


def check_routes(data: dict, expected: dict = EXPECTED_ROUTES) -> dict:
    errors: list[str] = []
    rows: list[dict] = []
    bundles = data.get("bundles") if isinstance(data, dict) else None
    operations = data.get("operations") if isinstance(data, dict) else None
    if not isinstance(bundles, list) or not bundles or not isinstance(operations, dict):
        return {"ok": False, "rows": [], "errors": ["Expected non-empty 'bundles' and 'operations'."]}

    seen: dict[str, set] = {"epoch": set(), "guard": set(), "profileHash": set(), "route": set()}
    for index, bundle in enumerate(bundles):
        label = f"row {index}"
        try:
            label = str(bundle["epoch"])
            route = (bundle["profile"]["vault"]["address"],
                     bundle["migration"]["destination"]["address"])
            for kind, value in (("epoch", bundle["epoch"]), ("guard", bundle["guard"]),
                                ("profileHash", bundle["profileHash"]), ("route", route)):
                if value in seen[kind]:
                    errors.append(f"{label}: duplicate {kind}")
                seen[kind].add(value)
            if expected.get(bundle["epoch"]) != route:
                errors.append(f"{label}: source/destination differ from the expected route")
            entry_errors, missing = check_entry(bundle, operations)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            errors.append(f"{label}: malformed entry ({type(error).__name__}: {error})")
            continue
        errors.extend(f"{label}: {message}" for message in entry_errors)
        errors.extend(f"{label}: missing transaction reference '{name}'" for name in missing)
        rows.append({"epoch": label, "missingTransactionReferences": missing})

    for epoch in sorted(set(expected) - seen["epoch"]):
        errors.append(f"{epoch}: expected route is not recorded")
    return {"ok": not errors, "rows": rows, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_ROUTES_PATH, help="Route evidence JSON")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    report = check_routes(json.loads(args.file.read_text(encoding="utf-8")))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Migration route evidence ({args.file}): ok={report['ok']}")
        for row in report["rows"]:
            references = ", ".join(row["missingTransactionReferences"]) or "none"
            print(f"  {row['epoch']}: missing transaction references: {references}")
        for error in report["errors"]:
            print(f"  ERROR: {error}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
