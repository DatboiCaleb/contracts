#!/usr/bin/env python3
"""Read-only evidence status report.

An artifact's presence in evidence/ does not prove a fresh, successful live run.
This tool derives, without writing to or mutating any evidence file:

* a per-stage table separating wallet interaction observations, submitted
  hashes and independently verified committed outcomes (journey records);
* a separation of read-only advisory checks (readiness, plan, watch, review)
  from signed guarded actions, counting a receipt only for a confirmed
  guarded operation;
* a schema category for wallet identity-change observations, which are never
  migration receipts;
* a freshness label (recent / historical) relative to an explicit reference
  date, preserving exact ledgers and hashes.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = ROOT / "evidence"
DEFAULT_FILES = (
    "freighter-journey.json",
    "freighter-exit-tools.json",
    "freighter-migration-identity-change.json",
    "testnet-journey.json",
)

HASH_RE = re.compile(r"[0-9a-f]{64}")
TIME_KEYS = ("startedAt", "observedAt", "checkedAt", "completedAt", "verifiedAt")
# Assertion sections that only read, quote or preview; they sign nothing.
ADVISORY_SECTIONS = ("readiness", "plan", "smallestTokenUnitPlan", "watch", "watchReview", "sharedMigrationReview")
IDENTITY_REQUIRED = ("actualAccountSwitchDuringPendingPrompt", "zeroSubmissionsAfterSwitch")

STAGE_WALLET = "wallet_observation"
STAGE_SUBMITTED = "submitted_hash"
STAGE_VERIFIED = "verified_outcome"
STAGE_INCONSISTENT = "inconsistent"


def parse_time(value):
    """Parse an ISO-8601 timestamp to an aware UTC datetime, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def classify_operation(name, op):
    """Classify one signed operation by the independent evidence it carries."""
    if not isinstance(op, dict):
        return {"name": name, "stage": STAGE_INCONSISTENT, "hash": None, "ledger": None,
                "guarded": False, "problems": ["operation is not an object"]}
    obs = op.get("observation") if isinstance(op.get("observation"), dict) else op
    tx_hash = op.get("hash")
    problems = []
    guarded = isinstance(obs.get("receipt"), dict)

    if tx_hash is None:
        stage = STAGE_WALLET
    elif not isinstance(tx_hash, str) or not HASH_RE.fullmatch(tx_hash):
        stage = STAGE_INCONSISTENT
        problems.append("hash is not a 64-character lowercase hex digest")
    else:
        has_outcome = any(k in obs for k in ("state", "rawStatus", "ledger"))
        if not has_outcome:
            stage = STAGE_SUBMITTED
        else:
            stage = STAGE_VERIFIED
            if obs.get("hash", tx_hash) != tx_hash:
                problems.append("observation hash differs from submitted hash")
            if obs.get("state") != "succeeded" or obs.get("rawStatus") != "SUCCESS":
                problems.append("state/rawStatus is not a committed success")
            if not _is_int(obs.get("ledger")) or obs.get("ledger") <= 0:
                problems.append("missing or invalid ledger")
            if guarded:
                receipt = obs["receipt"]
                if receipt.get("ledger") != obs.get("ledger"):
                    problems.append("receipt ledger differs from transaction ledger")
                if not receipt.get("owner") or not receipt.get("intentHash"):
                    problems.append("receipt lacks owner or intentHash")
            if problems:
                stage = STAGE_INCONSISTENT
        stage_field = op.get("stage")
        if stage_field is not None and stage_field != "confirmed" and stage == STAGE_VERIFIED:
            stage = STAGE_INCONSISTENT
            problems.append(f"stage is {stage_field!r}, not confirmed")
    return {
        "name": name,
        "stage": stage,
        "hash": tx_hash if isinstance(tx_hash, str) else None,
        "ledger": obs.get("ledger") if _is_int(obs.get("ledger")) else None,
        "guarded": guarded,
        "problems": problems,
    }


def classify_identity_change(record):
    """Schema category for an exercised wallet identity change.

    Such a record documents a cancellation/discard observation. It carries no
    transaction and is never a successful migration receipt.
    """
    problems = []
    if not isinstance(record, dict):
        return {"category": "invalid", "counts_as_migration_receipt": False,
                "problems": ["record is not an object"]}
    assertions = record.get("assertions") if isinstance(record.get("assertions"), dict) else {}
    for key in IDENTITY_REQUIRED:
        if assertions.get(key) is not True:
            problems.append(f"assertion {key} is not true")
    if any(k in record for k in ("hash", "transactionHash", "receipt", "operations")):
        problems.append("identity-change record carries transaction data inconsistent with zero submissions")
    if not parse_time(record.get("checkedAt")):
        problems.append("missing or invalid checkedAt")
    if not record.get("observedOwners"):
        problems.append("no observed owners recorded")
    return {
        "category": "wallet_cancellation_observation" if not problems else "incomplete_or_inconsistent",
        "counts_as_migration_receipt": False,
        "problems": problems,
    }


def journey_report(record):
    """Stage table and receipt count for a journey or exit-tools record."""
    ops = record.get("operations") if isinstance(record, dict) else None
    rows = [classify_operation(n, o) for n, o in (ops or {}).items()]
    assertions = record.get("assertions") if isinstance(record, dict) and isinstance(record.get("assertions"), dict) else {}
    advisory = sorted(k for k in assertions if k in ADVISORY_SECTIONS)
    unclassified = sorted(k for k, v in assertions.items() if isinstance(v, dict) and k not in ADVISORY_SECTIONS)
    receipts = [r["name"] for r in rows if r["guarded"] and r["stage"] == STAGE_VERIFIED]
    wallet_flags = sorted(k for k, v in assertions.items() if v is True)
    return {
        "wallet": record.get("wallet") if isinstance(record, dict) else None,
        "operations": rows,
        "read_only_advisory": advisory,
        "unclassified_assertions": unclassified,
        "wallet_assertions_true": wallet_flags,
        "guarded_receipts_counted": receipts,
    }


def _walk(obj, found):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in TIME_KEYS and isinstance(value, str):
                found["times"].append(value)
            elif key in ("hash", "transactionHash") and isinstance(value, str):
                found["hashes"].append(value)
            elif key in ("ledger", "transactionLedger") and _is_int(value):
                found["ledgers"].append(value)
            _walk(value, found)
    elif isinstance(obj, list):
        for item in obj:
            _walk(item, found)


def freshness(record, reference, max_age_days):
    """Label a record recent/historical against a reference date, unmodified."""
    found = {"times": [], "hashes": [], "ledgers": []}
    _walk(record, found)
    parsed = [(t, parse_time(t)) for t in found["times"]]
    invalid = [t for t, p in parsed if p is None]
    valid = [p for _, p in parsed if p is not None]
    latest = max(valid) if valid else None
    if latest is None:
        label, age = "undated", None
    elif latest > reference:
        label, age = "inconsistent", None
    else:
        age = (reference - latest) / timedelta(days=1)
        label = "recent" if age <= max_age_days else "historical"
    return {
        "label": label,
        "reference_date": reference.isoformat(),
        "max_age_days": max_age_days,
        "latest_observation": latest.isoformat() if latest else None,
        "age_days": round(age, 2) if age is not None else None,
        "invalid_timestamps": invalid,
        "hashes": list(dict.fromkeys(found["hashes"])),
        "ledgers": sorted(set(found["ledgers"])),
    }


def build_report(path, reference, max_age_days):
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    report = {"file": Path(path).name, "freshness": freshness(record, reference, max_age_days)}
    if isinstance(record, dict) and "observedOwners" in record and "operations" not in record:
        report["identity_change"] = classify_identity_change(record)
    else:
        report["journey"] = journey_report(record)
    return report


def render_table(report):
    lines = [f"== {report['file']}"]
    fr = report["freshness"]
    lines.append(f"freshness: {fr['label']} (latest {fr['latest_observation']}, reference {fr['reference_date']})")
    if "identity_change" in report:
        ic = report["identity_change"]
        lines.append(f"category: {ic['category']}; counts as migration receipt: {ic['counts_as_migration_receipt']}")
        lines.extend(f"  problem: {p}" for p in ic["problems"])
    else:
        j = report["journey"]
        lines.append(f"wallet interaction observed: {j['wallet'] or 'not recorded'}; true assertions: {len(j['wallet_assertions_true'])}")
        lines.append(f"{'step':<28}{'evidence level':<18}{'ledger':<10}{'guarded':<8}hash")
        for r in j["operations"]:
            lines.append(f"{r['name']:<28}{r['stage']:<18}{str(r['ledger'] or '-'):<10}{str(r['guarded']):<8}{r['hash'] or '-'}")
            lines.extend(f"  problem: {p}" for p in r["problems"])
        lines.append(f"read-only advisory checks (not receipts): {', '.join(j['read_only_advisory']) or 'none'}")
        lines.append(f"guarded receipts counted: {len(j['guarded_receipts_counted'])} {j['guarded_receipts_counted']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", help="evidence JSON files (default: the four journey/identity records)")
    parser.add_argument("--reference-date", required=True, help="ISO date or timestamp; no wall clock is used")
    parser.add_argument("--max-age-days", type=float, default=30.0)
    parser.add_argument("--format", choices=("table", "json"), default="table")
    args = parser.parse_args(argv)
    reference = parse_time(args.reference_date if "T" in args.reference_date else args.reference_date + "T00:00:00Z")
    if reference is None:
        parser.error("--reference-date is not a valid ISO-8601 date")
    paths = args.files or [EVIDENCE_DIR / n for n in DEFAULT_FILES]
    reports = [build_report(p, reference, args.max_age_days) for p in paths]
    if args.format == "json":
        print(json.dumps(reports, indent=2))
    else:
        print("\n\n".join(render_table(r) for r in reports))
    return 0


if __name__ == "__main__":
    sys.exit(main())
