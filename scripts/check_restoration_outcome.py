#!/usr/bin/env python3
"""Classify restoration evidence as live, observed_missing, verified_restored or inconclusive.

Readiness is not restoration. 'verified_restored' requires entries that were seen
missing, a later successful restore transaction, the same keys live afterwards and
a successful follow-up invocation. The check is offline and does not modify evidence.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "evidence" / "restoration-readiness.json"
OUTCOMES = ("live", "observed_missing", "verified_restored", "inconclusive")
MISSING_STATUSES = {"missing", "archived", "expired"}
WAITING_STATUS = "waiting_for_actual_entry_expiry"


def classify_entry(entry: object, ledger: int) -> str:
    """An entry is live through its liveUntilLedger, inclusive."""
    entry = entry if isinstance(entry, dict) else {}
    until = entry.get("liveUntilLedger")
    if entry.get("status") == "live":
        return "live" if type(until) is int and until >= ledger else "inconclusive"
    if entry.get("status") in MISSING_STATUSES:
        return "observed_missing" if type(until) is not int or until < ledger else "inconclusive"
    return "inconclusive"


def _snapshot(value: object, label: str, errors: list[str]) -> tuple[int | None, dict[str, str], dict[str, dict]]:
    """Return (ledger, {key: outcome}, {key: entry}) for a 'before' or 'after' observation."""
    value = value if isinstance(value, dict) else {}
    ledger = value.get("ledger")
    entries = value.get("entries")
    if type(ledger) is not int or not isinstance(entries, list) or not entries:
        errors.append(f"'{label}' needs an integer ledger and a non-empty entries list.")
        return None, {}, {}
    outcomes: dict[str, str] = {}
    raw: dict[str, dict] = {}
    for index, entry in enumerate(entries):
        key = entry.get("key") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not key:
            errors.append(f"{label}.entries[{index}] has no ledger key.")
        elif key in outcomes:
            errors.append(f"{label}.entries[{index}] repeats a ledger key.")
        else:
            outcomes[key] = classify_entry(entry, ledger)
            raw[key] = entry
            if outcomes[key] == "inconclusive":
                errors.append(f"{label}.entries[{index}] status and liveUntilLedger are contradictory or unknown.")
    return ledger, outcomes, raw


def _restoration_proof(data: dict, before_ledger: int, missing: list[str]) -> list[str]:
    """Return what is still absent from a completed restoration."""
    gaps: list[str] = []
    restore = data.get("restoration")
    restore = restore if isinstance(restore, dict) else {}
    restored_at = restore.get("ledger")
    if not (restore.get("rawStatus") == "SUCCESS" and restore.get("hash") and type(restored_at) is int
            and restored_at > before_ledger):
        gaps.append("no successful restore transaction after the 'before' ledger")

    scratch: list[str] = []
    after_ledger, after, _ = _snapshot(data.get("after"), "after", scratch)
    if scratch:
        gaps += scratch
    elif type(restored_at) is int and after_ledger < restored_at:
        gaps.append("'after' was observed before the restore transaction")
    if any(after.get(key) != "live" for key in missing):
        gaps.append("not every missing key is live in 'after'")

    follow_up = data.get("followUpReceipt")
    follow_up = follow_up if isinstance(follow_up, dict) else {}
    if not (follow_up.get("rawStatus") == "SUCCESS" and follow_up.get("hash")
            and follow_up.get("hash") != restore.get("hash") and type(follow_up.get("ledger")) is int
            and type(restored_at) is int and follow_up["ledger"] >= restored_at):
        gaps.append("no successful follow-up invocation receipt after the restore")
    return gaps


def evaluate(data: object) -> dict:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"outcome": "inconclusive", "entries": {}, "errors": ["Root JSON must be an object."]}

    ledger, outcomes, raw = _snapshot(data.get("before"), "before", errors)
    missing = [key for key, outcome in outcomes.items() if outcome == "observed_missing"]
    counts = {outcome: list(outcomes.values()).count(outcome) for outcome in OUTCOMES if outcome != "verified_restored"}

    if "missingCount" in data and data["missingCount"] != len(missing):
        errors.append(f"missingCount {data['missingCount']!r} does not match {len(missing)} missing entries.")
    untils = [entry.get("liveUntilLedger") for entry in raw.values()]
    if "earliestExpiryLedger" in data and untils and all(type(u) is int for u in untils):
        if data["earliestExpiryLedger"] != min(untils) + 1:
            errors.append("earliestExpiryLedger is not one ledger after the earliest liveUntilLedger.")

    claimed = data.get("archivedToLiveTransitionVerified")
    if type(claimed) is not bool:
        errors.append("archivedToLiveTransitionVerified must be true or false.")
    if data.get("status") == WAITING_STATUS and missing:
        errors.append(f"status '{WAITING_STATUS}' contradicts missing entries.")

    outcome = "inconclusive"
    gaps: list[str] = []
    if ledger is not None and not errors:
        if missing:
            gaps = _restoration_proof(data, ledger, missing)
            outcome = "observed_missing" if gaps else "verified_restored"
        else:
            outcome = "live"
        if claimed is not (outcome == "verified_restored"):
            errors.append(
                f"archivedToLiveTransitionVerified is {claimed} but the recorded evidence shows '{outcome}'."
            )
            outcome = "inconclusive"

    return {"outcome": outcome, "entries": counts, "restorationGaps": gaps, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="Restoration evidence")
    parser.add_argument("--require-restored", action="store_true", help="Exit non-zero unless verified_restored")
    args = parser.parse_args(argv)

    try:
        report = evaluate(json.loads(args.file.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        report = {"outcome": "inconclusive", "entries": {}, "errors": [str(error)]}

    print(json.dumps(report, indent=2))
    if report["errors"] or (args.require_restored and report["outcome"] != "verified_restored"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
