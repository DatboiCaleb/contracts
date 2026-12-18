#!/usr/bin/env python3
"""Validate the generation provenance attached to a host observation.

The checked-in host fixture predates provenance. It is accepted unchanged, and
only while its content still matches the historical digest below. Any other
observation must carry provenance that agrees with the generator and the pinned
toolchain. The check is offline and never rewrites a record.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from evidence_fields import is_digest, load_json

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "evidence" / "host-fixture.json"
DEFAULT_TOOLCHAIN = ROOT / "evidence" / "toolchain.json"
# SHA-256 of the historical record as compact JSON with sorted keys.
HISTORICAL_DIGEST = "b53b0397d17a46adb1b1244a623c188ddbc66a5372d6d3f30292c71f58ab5a24"
GENERATOR = "fixtures/src/tests.rs::cross_language_vectors_and_host_resource_observation"
EXECUTION = "soroban host with mocked owner authorization"
KIND = "strict owner mock host fixture, not a signed ledger transaction"
VECTORS = ("profile_xdr_hex", "intent_xdr_hex", "receipt_xdr_hex", "resources_debug")


def content_digest(data: object) -> str:
    compact = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(compact.encode()).hexdigest()


def validate(data: object, toolchain: dict) -> tuple[str, list[str]]:
    """Return (status, errors) where status is historical, attested or invalid."""
    if not isinstance(data, dict):
        return "invalid", ["(root): record must be a JSON object"]
    if content_digest(data) == HISTORICAL_DIGEST:
        return "historical", []
    errors: list[str] = []
    if data.get("kind") != KIND:
        errors.append("kind: does not describe the strict owner mock host fixture")
    for field in VECTORS:
        if not isinstance(data.get(field), str) or not data[field]:
            errors.append(f"{field}: missing observed value")
    provenance = data.get("provenance")
    if not isinstance(provenance, dict):
        return "invalid", errors + ["provenance: required for every new host observation"]
    if provenance.get("schema") != 1:
        errors.append("provenance.schema: must be 1")
    if provenance.get("generator") != GENERATOR:
        errors.append(f"provenance.generator: must be {GENERATOR}")

    used = provenance.get("toolchain")
    used = used if isinstance(used, dict) else {}
    for field, pin in (("rustc", "guard_rust"), ("soroban_sdk", "soroban_sdk")):
        if used.get(field) != toolchain.get(pin) or not used.get(field):
            errors.append(f"provenance.toolchain.{field}: {used.get(field)!r} does not match toolchain pin {pin}")

    scope = provenance.get("fixture_scope")
    scope = scope if isinstance(scope, dict) else {}
    if scope.get("execution") != EXECUTION:
        errors.append(f"provenance.fixture_scope.execution: must be '{EXECUTION}'")
    if scope.get("signed_ledger_transaction") is not False:
        errors.append("provenance.fixture_scope.signed_ledger_transaction: a host observation is never signed")
    if type(scope.get("route_assets")) is not int or scope["route_assets"] < 1:
        errors.append("provenance.fixture_scope.route_assets: missing positive asset count")
    if not is_digest(scope.get("guard_wasm_sha256")):
        errors.append("provenance.fixture_scope.guard_wasm_sha256: missing or not a SHA-256 digest")
    return ("invalid" if errors else "attested"), errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="Host observation")
    parser.add_argument("--toolchain", type=Path, default=DEFAULT_TOOLCHAIN, help="Pinned toolchain record")
    args = parser.parse_args(argv)
    try:
        status, errors = validate(load_json(args.file), load_json(args.toolchain))
    except (OSError, ValueError) as error:
        status, errors = "invalid", [f"(root): {error}"]
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if status == "historical":
        print(f"PASS: {args.file.name} is the unchanged historical record without provenance")
    elif status == "attested":
        print(f"PASS: {args.file.name} provenance matches the generator and toolchain pins")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
