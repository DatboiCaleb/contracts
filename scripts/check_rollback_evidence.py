#!/usr/bin/env python3
"""Validate the recorded migration rollback and its conservation proof.

Offline and read-only. The record stores the `before` ledger entries and one
digest of the `after` entries, so conservation is proven by every footprint key
being captured and both digests matching the captured values.
"""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

import migration_identity as identity

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROLLBACK_PATH = ROOT / "evidence" / "testnet-migration-rollback.json"
DEFAULT_ROUTES_PATH = ROOT / "evidence" / "testnet-migration-routes.json"
SCHEMA_PATH = ROOT / "docs" / "schemas" / "migration-rollback.schema.json"
# The destination-share minimum: `OutcomeBelowMinimum`.
EXPECTED_ERRORS = [1012]

_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
_KEYWORDS = {"$schema", "title", "description", "type", "required", "properties",
             "additionalProperties", "pattern", "items", "minItems", "uniqueItems",
             "minProperties", "minimum"}
# LedgerKey::ContractData for a contract address.
_CONTRACT_DATA_PREFIX = struct.pack(">II", 6, 1)


def schema_errors(value, schema: dict, where: str = "record") -> list[str]:
    """Evaluate the JSON Schema keywords used by the rollback schema."""
    unknown = set(schema) - _KEYWORDS
    if unknown:
        raise ValueError(f"Schema keyword not enforced by this checker: {sorted(unknown)}")
    kind = schema.get("type")
    if kind and (not isinstance(value, _TYPES[kind]) or (kind == "integer" and type(value) is bool)):
        return [f"{where} must be {kind}"]
    errors = []
    if "pattern" in schema and re.fullmatch(schema["pattern"].strip("^$"), value) is None:
        errors.append(f"{where} has an invalid format")
    if "minimum" in schema and value < schema["minimum"]:
        errors.append(f"{where} is below {schema['minimum']}")
    if kind == "array":
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{where} has too few items")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(f"{where} repeats an item")
        for index, item in enumerate(value):
            errors.extend(schema_errors(item, schema.get("items", {}), f"{where}[{index}]"))
    if kind == "object":
        if len(value) < schema.get("minProperties", 0):
            errors.append(f"{where} is empty")
        errors.extend(f"{where} is missing '{key}'" for key in schema.get("required", [])
                      if key not in value)
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", {})
        for key, item in value.items():
            if key in properties:
                errors.extend(schema_errors(item, properties[key], f"{where}.{key}"))
            elif extra is False:
                errors.append(f"{where} has unknown field '{key}'")
            else:
                errors.extend(schema_errors(item, extra, f"{where} entry"))
    return errors


def entries_digest(entries: dict) -> str:
    """SHA-256 of the compact JSON object, in recorded key order."""
    encoded = json.dumps(entries, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def identity_errors(record: dict, routes: dict) -> list[str]:
    """Tie the footprint to the source, destination and guard of the recorded epoch."""
    bundle = next((b for b in routes["bundles"] if b["epoch"] == record["epoch"]), None)
    if bundle is None:
        return [f"epoch '{record['epoch']}' is not a recorded migration route"]
    errors = []
    keys = [base64.b64decode(key, validate=True) for key in record["keys"]]
    guard = identity.contract_bytes(bundle["guard"])
    for label, address in (("guard", bundle["guard"]),
                           ("source vault", bundle["profile"]["vault"]["address"]),
                           ("destination vault", bundle["migration"]["destination"]["address"])):
        prefix = _CONTRACT_DATA_PREFIX + identity.contract_bytes(address)
        if not any(key.startswith(prefix) for key in keys):
            errors.append(f"footprint has no ledger entry of the {label}")

    instance = [value for key, value in record["before"].items()
                if base64.b64decode(key).startswith(_CONTRACT_DATA_PREFIX + guard)]
    profile_hash = bytes.fromhex(bundle["profileHash"])
    if not any(profile_hash in base64.b64decode(value) for value in instance):
        errors.append("captured guard state does not carry the route's profile hash")
    return errors


def conservation_errors(record: dict, bundle_guard: bytes | None) -> list[str]:
    errors = []
    keys, before = record["keys"], record["before"]
    footprint = record["resources"]["resources"]["footprint"]
    if len(keys) != len(footprint["read_only"]) + len(footprint["read_write"]):
        errors.append("keys do not cover the declared footprint")
    if set(before) - set(keys):
        errors.append("'before' holds entries outside the footprint")

    # Only the replay marker may be absent: it does not exist before or after a rollback.
    absent = [base64.b64decode(key) for key in keys if key not in before]
    marker = None if bundle_guard is None else _CONTRACT_DATA_PREFIX + bundle_guard
    if len(absent) != 1 or marker is None or not (absent[0].startswith(marker) and b"Used" in absent[0]):
        errors.append("conservation proof is incomplete: only the replay marker may lack a "
                      f"'before' value ({len(absent)} footprint entries have none)")

    digest = entries_digest(before)
    if record["beforeDigest"] != digest:
        errors.append("beforeDigest does not match the captured entries")
    if record["afterDigest"] != digest:
        errors.append("afterDigest differs: balances after the failure are not shown to be equal")
    if record["everyEntryEqual"] is not True:
        errors.append("everyEntryEqual is not true")
    return errors


def validate_rollback(record: dict, routes: dict) -> dict:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = schema_errors(record, schema)
    if errors:
        return {"ok": False, "errors": errors}
    try:
        if record["observedErrors"] != EXPECTED_ERRORS:
            errors.append(f"result status must be exactly the contract errors {EXPECTED_ERRORS}")
        errors.extend(identity_errors(record, routes))
        guard = next((identity.contract_bytes(b["guard"]) for b in routes["bundles"]
                      if b["epoch"] == record["epoch"]), None)
        errors.extend(conservation_errors(record, guard))
    except (KeyError, TypeError, ValueError) as error:
        errors.append(f"malformed record ({type(error).__name__}: {error})")
    return {"ok": not errors, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_ROLLBACK_PATH, help="Rollback record")
    parser.add_argument("--routes", type=Path, default=DEFAULT_ROUTES_PATH, help="Route evidence")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    record = json.loads(args.file.read_text(encoding="utf-8"))
    report = validate_rollback(record, json.loads(args.routes.read_text(encoding="utf-8")))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Migration rollback evidence ({args.file}): ok={report['ok']}")
        for error in report["errors"]:
            print(f"  ERROR: {error}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
