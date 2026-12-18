#!/usr/bin/env python3
"""Print a timestamped ledger-entry archival summary from committed evidence.

The summary reads the archive observation (a historical transaction) and the
recorded ledger entries. Each timestamp is the one stored in the source record.
Seeing that something is absent never produces a successful transition: a
transition needs the entry missing, a later successful restore and the same entry
live afterwards. The script is offline and never rewrites a record.
"""

import argparse
import base64
import binascii
from datetime import datetime
import json
from pathlib import Path
import sys

from evidence_fields import NETWORK, check_observation, is_digest, is_ledger, load_json

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"
DEFAULT_ARCHIVE = EVIDENCE / "archive-observation.json"
DEFAULT_ENTRIES = EVIDENCE / "restoration-readiness.json"
DEFAULT_ROLES = EVIDENCE / "testnet-fixture.json"
MISSING_STATUSES = {"missing", "archived", "expired"}
# XDR discriminants of the two ledger key types that carry a TTL here.
CONTRACT_DATA = 6
CONTRACT_CODE = 7
# ScAddress contract, then the ScVal key LedgerKeyContractInstance with persistent durability.
CONTRACT_ADDRESS = (1).to_bytes(4, "big")
INSTANCE_SUFFIX = (20).to_bytes(4, "big") + (1).to_bytes(4, "big")


def contract_id(raw: bytes) -> str:
    """Encode 32 bytes as a public contract strkey."""
    payload = bytes([2 << 3]) + raw
    checksum = binascii.crc_hqx(payload, 0).to_bytes(2, "little")
    return base64.b32encode(payload + checksum).decode()


def role_names(fixture: object) -> dict[str, str]:
    """Map public contract IDs and code hashes to the names the fixture gives them."""
    fixture = fixture if isinstance(fixture, dict) else {}
    names: dict[str, str] = {}
    for name, digest in (fixture.get("artifacts") or {}).items():
        names[digest] = name
    bundle = fixture.get("bundle") or {}
    profile = bundle.get("profile") or {}
    names[bundle.get("guard")] = "guard"
    for name in ("vault", "router", "factory"):
        names[(profile.get(name) or {}).get("address")] = name
    names[profile.get("settlement")] = "settlement token"
    for index, route in enumerate(profile.get("assets") or []):
        names[route.get("asset")] = f"asset {index} token"
        names[(route.get("pair") or {}).get("address")] = f"asset {index} pair"
    names.pop(None, None)
    return names


def describe_key(key: str, names: dict[str, str]) -> str:
    """Return the public role of a base64 ledger key."""
    raw = base64.b64decode(key, validate=True)
    kind = int.from_bytes(raw[:4], "big")
    if kind == CONTRACT_CODE and len(raw) == 36:
        digest = raw[4:].hex()
        return f"{names.get(digest, 'unrecognized')} contract code"
    if kind == CONTRACT_DATA and raw[4:8] == CONTRACT_ADDRESS and len(raw) >= 40:
        name = names.get(contract_id(raw[8:40]), "unrecognized")
        return f"{name} contract {'instance' if raw[40:] == INSTANCE_SUFFIX else 'data'}"
    raise ValueError("not a contract data or contract code ledger key")


def check_header(data: object, label: str, errors: list[str]) -> dict:
    if not isinstance(data, dict):
        errors.append(f"{label}: record must be a JSON object")
        return {}
    if data.get("network") != NETWORK:
        errors.append(f"{label}.network: not the Stellar testnet passphrase")
    try:
        stamp = datetime.fromisoformat(data["checkedAt"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("no time zone")
    except (KeyError, AttributeError, ValueError):
        errors.append(f"{label}.checkedAt: missing or not a timestamp with a time zone")
    return data


def summarize_transaction(data: object, errors: list[str]) -> dict:
    record = check_header(data, "archive", errors)
    if not is_digest(record.get("hash")):
        errors.append("archive.hash: missing or not a 64-character hex hash")
    observation = record.get("observation")
    rpc = record.get("rpcStatus")
    assertions = record.get("assertions")
    assertions = assertions if isinstance(assertions, dict) else {}
    ledger = None
    outcome = "absent_from_rpc_only"
    if rpc != "NOT_FOUND":
        errors.append("archive.rpcStatus: an archive observation must record NOT_FOUND")
    if observation is None:
        if assertions.get("hashAndResultXdrVerified") is True:
            errors.append("archive.observation: verification is claimed without an observed record")
    else:
        found: list[str] = []
        check_observation(record, "", found)
        errors.extend(f"archive.{error}" for error in found)
        if not found:
            ledger = observation["ledger"]
            outcome = f"historical_transaction_{observation['state']}_outside_rpc_retention"
    return {
        "observedAt": record.get("checkedAt"),
        "key": record.get("hash"),
        "role": "historical transaction hash",
        "ledgers": {"transaction": ledger},
        "rpcStatus": rpc,
        "outcome": outcome,
    }


def _entries(snapshot: object, label: str, errors: list[str]) -> tuple[int | None, dict[str, dict]]:
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    ledger = snapshot.get("ledger")
    entries = snapshot.get("entries")
    if not is_ledger(ledger) or not isinstance(entries, list) or not entries:
        errors.append(f"{label}: needs a ledger number and a non-empty entries list")
        return None, {}
    found: dict[str, dict] = {}
    for index, entry in enumerate(entries):
        path = f"{label}.entries[{index}]"
        entry = entry if isinstance(entry, dict) else {}
        key, status, until = entry.get("key"), entry.get("status"), entry.get("liveUntilLedger")
        if not isinstance(key, str) or not key:
            errors.append(f"{path}.key: missing ledger key")
        elif key in found:
            errors.append(f"{path}.key: duplicate ledger key")
        elif status == "live" and not (is_ledger(until) and until >= ledger):
            errors.append(f"{path}.liveUntilLedger: a live entry must not have expired")
        elif status != "live" and status not in MISSING_STATUSES:
            errors.append(f"{path}.status: unknown status {status!r}")
        else:
            found[key] = entry
    return ledger, found


def summarize_entries(data: object, names: dict[str, str], errors: list[str]) -> tuple[list, list]:
    record = check_header(data, "entries", errors)
    ledger, before = _entries(record.get("before"), "entries.before", errors)
    if ledger is None:
        return [], []
    restore = record.get("restoration")
    restored_at = None
    if isinstance(restore, dict) and restore.get("rawStatus") == "SUCCESS" and is_digest(restore.get("hash")):
        if is_ledger(restore.get("ledger")) and restore["ledger"] > ledger:
            restored_at = restore["ledger"]
    after_ledger, after = None, {}
    if record.get("after") is not None:
        after_ledger, after = _entries(record["after"], "entries.after", errors)

    observations: list[dict] = []
    transitions: list[dict] = []
    for key, entry in before.items():
        try:
            role = describe_key(key, names)
        except ValueError:
            errors.append(f"entries.before: unreadable ledger key {key!r}")
            continue
        live = entry["status"] == "live"
        observations.append({
            "observedAt": record.get("checkedAt"),
            "key": key,
            "role": role,
            "ledgers": {"observed": ledger, "liveUntil": entry.get("liveUntilLedger")},
            "outcome": "live" if live else "observed_absent",
        })
        later = after.get(key)
        if (not live and restored_at is not None and later and later["status"] == "live"
                and after_ledger >= restored_at):
            transitions.append({
                "key": key,
                "role": role,
                "from": "observed_absent",
                "to": "live",
                "ledgers": {"absent": ledger, "restored": restored_at, "live": after_ledger},
            })
    return observations, transitions


def summarize(archive: object, entries: object, fixture: object) -> tuple[dict, list[str]]:
    errors: list[str] = []
    transaction = summarize_transaction(archive, errors)
    observations, transitions = summarize_entries(entries, role_names(fixture), errors)
    summary = {
        "network": NETWORK,
        "transaction": transaction,
        "ledgerEntries": observations,
        "successfulTransitions": transitions,
    }
    return summary, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_ARCHIVE, help="Archive observation")
    parser.add_argument("--entries", type=Path, default=DEFAULT_ENTRIES, help="Ledger entry observations")
    parser.add_argument("--roles", type=Path, default=DEFAULT_ROLES, help="Fixture naming public contracts")
    args = parser.parse_args(argv)
    try:
        summary, errors = summarize(load_json(args.file), load_json(args.entries), load_json(args.roles))
    except (OSError, ValueError) as error:
        summary, errors = {}, [f"(root): {error}"]
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
