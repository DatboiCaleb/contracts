#!/usr/bin/env python3
"""Index tested exit routes by vault and output asset, and check the committed index.

A route is identified by (vault address, output asset address). Vault names, token
symbols and epoch labels are never used as keys. The index is derived offline from
checked-in evidence; it does not query testnet and does not modify any evidence.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = ROOT / "docs" / "exit-route-index.json"
ROUTES_FILE = "evidence/testnet-position-routes.json"
FIXTURE_FILE = "evidence/testnet-fixture.json"
EXITS_FILE = "evidence/freighter-position-routes.json"


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _route(bundle: object, source: str, errors: list[str]) -> dict | None:
    """Extract the identity fields of one deployed route profile."""
    bundle = bundle if isinstance(bundle, dict) else {}
    profile = bundle.get("profile") if isinstance(bundle.get("profile"), dict) else {}
    vault = profile.get("vault") if isinstance(profile.get("vault"), dict) else {}
    fields = {
        "vault": _text(vault.get("address")),
        "outputAsset": _text(profile.get("settlement")),
        "epoch": _text(bundle.get("epoch")),
        "profileHash": _text(bundle.get("profileHash")),
        "guard": _text(bundle.get("guard")),
    }
    missing = [name for name, value in fields.items() if value is None]
    if missing:
        errors.append(f"{source}: route profile is missing {', '.join(missing)}.")
        return None
    return fields


def _exit_receipts(exits: object, errors: list[str]) -> list[dict]:
    """Return successful exit receipts. Operations without a decoded receipt are not exits."""
    operations = exits.get("operations") if isinstance(exits, dict) else None
    if not isinstance(operations, dict):
        errors.append(f"{EXITS_FILE}: 'operations' must be an object.")
        return []

    receipts = []
    for name, operation in operations.items():
        operation = operation if isinstance(operation, dict) else {}
        observation = operation.get("observation")
        observation = observation if isinstance(observation, dict) else {}
        receipt = observation.get("receipt")
        epoch = _text(operation.get("epoch"))
        if not isinstance(receipt, dict):
            # An operation named after a route epoch is that route's exit evidence.
            if name == epoch:
                errors.append(f"{name}: exit row has no decoded receipt.")
            continue
        verified = operation.get("verified", {})
        if not isinstance(verified, dict) or any(value is not True for value in verified.values()):
            errors.append(f"{name}: exit receipt has a failed verification flag.")
            continue
        tx_hash = _text(operation.get("hash"))
        ledger = observation.get("ledger")
        if tx_hash is None or observation.get("hash") != tx_hash:
            errors.append(f"{name}: operation and observation transaction hashes differ.")
        elif observation.get("state") != "succeeded":
            errors.append(f"{name}: exit receipt is not recorded as succeeded.")
        elif type(ledger) is not int:
            errors.append(f"{name}: exit receipt has no ledger.")
        elif receipt.get("profileHash") != operation.get("profileHash"):
            errors.append(f"{name}: receipt profileHash differs from the operation profileHash.")
        else:
            receipts.append(
                {
                    "operation": name,
                    "epoch": epoch,
                    "profileHash": operation.get("profileHash"),
                    "hash": tx_hash,
                    "ledger": ledger,
                }
            )
    return receipts


def build_index(routes: object, fixture: object, exits: object) -> tuple[list[dict], list[str]]:
    """Join route profiles to their exit receipts and report missing or duplicate rows."""
    errors: list[str] = []
    bundles = routes.get("bundles") if isinstance(routes, dict) else None
    if not isinstance(bundles, list):
        errors.append(f"{ROUTES_FILE}: 'bundles' must be a list.")
        bundles = []
    sources = [(bundle, f"{ROUTES_FILE} bundles[{i}]") for i, bundle in enumerate(bundles)]
    sources.append((fixture.get("bundle") if isinstance(fixture, dict) else None, f"{FIXTURE_FILE} bundle"))

    rows: dict[tuple[str, str], dict] = {}
    by_epoch: dict[str, dict] = {}
    for bundle, source in sources:
        route = _route(bundle, source, errors)
        if route is None:
            continue
        key = (route["vault"], route["outputAsset"])
        if key in rows:
            errors.append(f"Duplicate route row for vault {key[0]} output {key[1]} ({source}).")
            continue
        if route["epoch"] in by_epoch:
            errors.append(f"Duplicate epoch '{route['epoch']}' ({source}).")
            continue
        rows[key] = by_epoch[route["epoch"]] = {**route, "exitReceipts": []}

    seen_hashes: set[str] = set()
    for receipt in _exit_receipts(exits, errors):
        name = receipt["operation"]
        if receipt["hash"] in seen_hashes:
            errors.append(f"{name}: duplicate evidence row for transaction {receipt['hash']}.")
            continue
        seen_hashes.add(receipt["hash"])
        row = by_epoch.get(receipt["epoch"])
        if row is None:
            errors.append(f"{name}: no route profile for epoch {receipt['epoch']!r}.")
        elif row["profileHash"] != receipt["profileHash"]:
            errors.append(f"{name}: profileHash differs from the route profile for {receipt['epoch']}.")
        else:
            row["exitReceipts"].append({k: receipt[k] for k in ("operation", "hash", "ledger")})

    # Every vault is expected to redeem into every output asset that appears in the evidence.
    for vault in sorted({vault for vault, _ in rows}):
        for output in sorted({output for _, output in rows}):
            if (vault, output) not in rows:
                errors.append(f"Missing route row for vault {vault} output {output}.")
    for row in rows.values():
        if not row["exitReceipts"]:
            errors.append(f"Missing exit evidence for vault {row['vault']} output {row['outputAsset']}.")
        row["exitReceipts"].sort(key=lambda item: (item["ledger"], item["hash"]))

    return [rows[key] for key in sorted(rows)], errors


def document(rows: list[dict]) -> dict:
    return {
        "schemaVersion": 1,
        "key": ["vault", "outputAsset"],
        "sources": [ROUTES_FILE, FIXTURE_FILE, EXITS_FILE],
        "routes": rows,
    }


def compare_index(committed: object, rows: list[dict]) -> list[str]:
    """Explain how a committed index differs from the one derived from evidence."""
    expected = document(rows)
    if committed == expected:
        return []
    listed = committed.get("routes") if isinstance(committed, dict) else None
    if not isinstance(listed, list):
        return ["Committed index has no 'routes' list."]

    errors = []
    found: dict[tuple, object] = {}
    for row in listed:
        key = (row.get("vault"), row.get("outputAsset")) if isinstance(row, dict) else (None, None)
        if key in found:
            errors.append(f"Committed index has a duplicate row for vault {key[0]} output {key[1]}.")
        found[key] = row
    wanted = {(row["vault"], row["outputAsset"]): row for row in rows}
    for key in wanted:
        if key not in found:
            errors.append(f"Committed index is missing vault {key[0]} output {key[1]}.")
        elif found[key] != wanted[key]:
            errors.append(f"Committed index row is stale for vault {key[0]} output {key[1]}.")
    errors += [f"Committed index has an unknown row for vault {k[0]} output {k[1]}." for k in found if k not in wanted]
    return errors or ["Committed index header or row order differs; regenerate with --write."]


def _load(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes", type=Path, default=ROOT / ROUTES_FILE)
    parser.add_argument("--fixture", type=Path, default=ROOT / FIXTURE_FILE)
    parser.add_argument("--exits", type=Path, default=ROOT / EXITS_FILE)
    parser.add_argument("--index", type=Path, default=INDEX_PATH)
    parser.add_argument("--write", action="store_true", help="Regenerate the index from evidence")
    args = parser.parse_args(argv)

    try:
        rows, errors = build_index(_load(args.routes), _load(args.fixture), _load(args.exits))
        if not errors:
            if args.write:
                args.index.write_text(json.dumps(document(rows), indent=2) + "\n", encoding="utf-8", newline="\n")
            else:
                errors = compare_index(_load(args.index), rows)
    except (OSError, ValueError) as error:
        rows, errors = [], [str(error)]

    print(json.dumps({"ok": not errors, "routes": len(rows), "errors": errors}, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
