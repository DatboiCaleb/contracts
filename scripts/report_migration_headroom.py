#!/usr/bin/env python3
"""Report the tightest resource headroom for each recorded migration profile.

Headroom is recomputed from each comparison row's 'used' and 'limit'. Stored
percentages and pass flags are only checked against that result. The report is
derived offline from checked-in evidence and does not modify it.
"""

import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "evidence" / "testnet-migration-resources.json"
THRESHOLD_PERCENT = 20

# resource -> (unit, settings section or None, settings field)
RESOURCES = {
    "instructions": ("instructions", "contract_compute_v0", "tx_max_instructions"),
    "memoryBytes": ("bytes", "contract_compute_v0", "tx_memory_limit"),
    "diskReadBytes": ("bytes", "contract_ledger_cost_v0", "tx_max_disk_read_bytes"),
    "writeBytes": ("bytes", "contract_ledger_cost_v0", "tx_max_write_bytes"),
    "footprintEntries": ("entries", "contract_ledger_cost_ext_v0", "tx_max_footprint_entries"),
    "writeEntries": ("entries", "contract_ledger_cost_v0", "tx_max_write_ledger_entries"),
    "eventsAndReturnBytes": ("bytes", "contract_events_v0", "tx_max_contract_events_size_bytes"),
    "transactionBytes": ("bytes", "contract_bandwidth_v0", "tx_max_size_bytes"),
    "largestDataKeyBytes": ("bytes", None, "contract_data_key_size_bytes"),
    "largestDataEntryBytes": ("bytes", None, "contract_data_entry_size_bytes"),
}
ROUTE_FIELDS = ("assets", "sourceSwaps", "destinationAssets", "destinationSwaps")


def _number(value: object) -> float | None:
    """Accept JSON integers and the decimal strings used by network settings."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _setting(settings: object, section: str | None, field: str) -> float | None:
    container = settings if isinstance(settings, dict) else {}
    if section is not None:
        container = container.get(section) if isinstance(container.get(section), dict) else {}
    return _number(container.get(field))


def evaluate_profile(sample: object, label: str) -> dict:
    """Return the limiting resource of one sample, or 'inconclusive' if it cannot be derived."""
    errors: list[str] = []
    sample = sample if isinstance(sample, dict) else {}
    route = sample.get("route")
    if not isinstance(route, dict) or any(type(route.get(k)) is not int for k in ROUTE_FIELDS):
        errors.append(f"{label}: route must record integer {', '.join(ROUTE_FIELDS)}.")
        route = None
    for field in ("transactionLedger", "settingsLedger"):
        if type(sample.get(field)) is not int:
            errors.append(f"{label}: missing integer {field}.")

    rows = sample.get("comparisons")
    if not isinstance(rows, list):
        errors.append(f"{label}: 'comparisons' must be a list.")
        rows = []

    derived: dict[str, dict] = {}
    for index, row in enumerate(rows):
        row = row if isinstance(row, dict) else {}
        name = row.get("resource")
        if not isinstance(name, str) or name not in RESOURCES:
            errors.append(f"{label}: comparisons[{index}] has unknown resource {name!r}.")
            continue
        if name in derived:
            errors.append(f"{label}: duplicate comparison row for {name}.")
            continue
        unit, section, field = RESOURCES[name]
        used, limit = row.get("used"), row.get("limit")
        if type(used) is not int or used < 0 or type(limit) is not int or limit <= 0:
            errors.append(f"{label}: {name} needs a non-negative 'used' and a positive 'limit'.")
            continue

        headroom = (limit - used) * 100 / limit
        stored = row.get("headroomPercent")
        if type(stored) not in (int, float) or not math.isclose(stored, headroom, rel_tol=0, abs_tol=1e-6):
            errors.append(f"{label}: {name} headroomPercent {stored!r} does not follow from used and limit.")
        if row.get("passes") is not (headroom >= THRESHOLD_PERCENT):
            errors.append(f"{label}: {name} 'passes' disagrees with the {THRESHOLD_PERCENT} percent threshold.")
        setting = _setting(sample.get("settings"), section, field)
        if setting != limit:
            errors.append(f"{label}: {name} limit {limit} differs from the recorded setting {field} ({setting!r}).")
        derived[name] = {
            "resource": name,
            "unit": unit,
            "used": used,
            "limit": limit,
            "remaining": limit - used,
            "headroomPercent": headroom,
        }

    absent = [name for name in RESOURCES if name not in derived]
    if absent:
        errors.append(f"{label}: no usable comparison for {', '.join(absent)}.")
    flag = sample.get("allMeasuredLimitsHaveAtLeast20PercentHeadroom")
    if derived and not absent and flag is not all(d["headroomPercent"] >= THRESHOLD_PERCENT for d in derived.values()):
        errors.append(f"{label}: allMeasuredLimitsHaveAtLeast20PercentHeadroom disagrees with the rows.")

    # A minimum over an incomplete or contradictory sample could name the wrong resource.
    tightest = []
    if not errors:
        lowest = min(d["headroomPercent"] for d in derived.values())
        tightest = [d for d in derived.values() if d["headroomPercent"] == lowest]
    return {
        "profile": label,
        "route": route,
        "transactionHash": sample.get("transactionHash"),
        "transactionLedger": sample.get("transactionLedger"),
        "settingsLedger": sample.get("settingsLedger"),
        "status": "inconclusive" if errors else "reported",
        "tightest": tightest,
        "errors": errors,
    }


def evaluate(data: object) -> dict:
    if not isinstance(data, list) or not data:
        return {"ok": False, "profiles": [], "errors": ["Evidence must be a non-empty list of samples."]}
    profiles = []
    for index, sample in enumerate(data):
        route = sample.get("route") if isinstance(sample, dict) else None
        label = f"sample[{index}]"
        if isinstance(route, dict):
            label += " " + " ".join(f"{k}={route.get(k)}" for k in ROUTE_FIELDS)
        profiles.append(evaluate_profile(sample, label))
    errors = [error for profile in profiles for error in profile["errors"]]
    return {"ok": not errors, "profiles": profiles, "errors": errors}


def render(report: dict) -> str:
    lines = []
    for profile in report["profiles"]:
        lines.append(f"{profile['profile']}: {profile['status']}")
        lines.append(
            f"  evidence: transaction ledger {profile['transactionLedger']}, "
            f"settings ledger {profile['settingsLedger']}, hash {profile['transactionHash']}"
        )
        for item in profile["tightest"]:
            lines.append(
                f"  limiting resource: {item['resource']}, {item['remaining']} {item['unit']} remaining "
                f"({item['used']} of {item['limit']} {item['unit']}, {item['headroomPercent']:.2f}% headroom)"
            )
    lines += [f"ERROR: {error}" for error in report["errors"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="Migration resource evidence")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    try:
        report = evaluate(json.loads(args.file.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        report = {"ok": False, "profiles": [], "errors": [str(error)]}

    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
