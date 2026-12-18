#!/usr/bin/env python3
"""Check that recorded resource headroom compares like with like.

Offline and read-only. Each resource has one basis for `used`: the transaction's
declared resources (what the network limit applies to) or the measured metrics.
A row that takes the other basis, or another resource's limit, is rejected.
"""

import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATHS = (
    ROOT / "evidence" / "testnet-resource-headroom.json",
    ROOT / "evidence" / "testnet-migration-resources.json",
)
THRESHOLD_PERCENT = 20
FLAG = "allMeasuredLimitsHaveAtLeast20PercentHeadroom"

# resource -> (basis, field, limit settings group, limit field)
RESOURCES = {
    "instructions": ("declared", "instructions", "contract_compute_v0", "tx_max_instructions"),
    "memoryBytes": ("measured", "mem_byte", "contract_compute_v0", "tx_memory_limit"),
    "diskReadBytes": ("declared", "disk_read_bytes", "contract_ledger_cost_v0", "tx_max_disk_read_bytes"),
    "writeBytes": ("declared", "write_bytes", "contract_ledger_cost_v0", "tx_max_write_bytes"),
    "footprintEntries": ("declared", "footprint", "contract_ledger_cost_ext_v0", "tx_max_footprint_entries"),
    "writeEntries": ("declared", "read_write", "contract_ledger_cost_v0", "tx_max_write_ledger_entries"),
    # Includes the return value, which the metrics do not record separately.
    "eventsAndReturnBytes": ("lower-bound", "emit_event_byte", "contract_events_v0",
                             "tx_max_contract_events_size_bytes"),
    # Serialized envelope size; the record holds no second copy to compare.
    "transactionBytes": ("recorded", None, "contract_bandwidth_v0", "tx_max_size_bytes"),
    "largestDataKeyBytes": ("measured", "max_rw_key_byte", None, "contract_data_key_size_bytes"),
    "largestDataEntryBytes": ("measured", "max_rw_data_byte", None, "contract_data_entry_size_bytes"),
}
# Declared budgets that the measured usage of the same quantity must fit within.
MEASURED_WITHIN_DECLARED = (
    ("cpu_insn", "instructions"),
    ("ledger_read_byte", "disk_read_bytes"),
    ("ledger_write_byte", "write_bytes"),
)


def _count(value) -> int:
    """A non-negative integer, given as a number or a decimal string."""
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError(f"not a non-negative integer: {value!r}")
    return value


def declared_usage(sample: dict) -> dict:
    declared = sample["declaredResources"]
    footprint = declared["footprint"]
    return {
        **{key: declared[key] for key in ("instructions", "disk_read_bytes", "write_bytes")},
        "footprint": len(footprint["read_only"]) + len(footprint["read_write"]),
        "read_write": len(footprint["read_write"]),
    }


def check_sample(sample: dict) -> list[str]:
    errors = []
    declared = declared_usage(sample)
    metrics, settings = sample["metrics"], sample["settings"]

    for measured, budget in MEASURED_WITHIN_DECLARED:
        if _count(metrics[measured]) > _count(declared[budget]):
            errors.append(f"measured {measured} exceeds declared {budget}")

    rows = sample["comparisons"]
    names = [row["resource"] for row in rows]
    if sorted(names) != sorted(RESOURCES):
        errors.append("comparisons must list each known resource exactly once")

    for row in rows:
        name = row["resource"]
        if name not in RESOURCES:
            errors.append(f"{name}: unknown resource, so its unit and basis are undefined")
            continue
        basis, field, group, limit_field = RESOURCES[name]
        used, limit = _count(row["used"]), _count(row["limit"])
        expected_limit = _count((settings[group] if group else settings)[limit_field])
        if limit != expected_limit or limit == 0:
            errors.append(f"{name}: limit {limit} is not {limit_field} ({expected_limit})")
            continue
        if basis in ("declared", "measured"):
            source = declared if basis == "declared" else metrics
            expected_used = _count(source[field])
            if used != expected_used:
                errors.append(f"{name}: used {used} is not the {basis} {field} ({expected_used})")
        elif basis == "lower-bound" and used < _count(metrics[field]):
            errors.append(f"{name}: used {used} is below the measured {field}")

        headroom = (limit - used) / limit * 100
        if not math.isclose(row["headroomPercent"], headroom, abs_tol=1e-6):
            errors.append(f"{name}: headroomPercent does not follow from used and limit")
        if row["passes"] is not (headroom >= THRESHOLD_PERCENT):
            errors.append(f"{name}: passes does not follow from the {THRESHOLD_PERCENT}% threshold")

    if sample[FLAG] is not all(row["passes"] is True for row in rows):
        errors.append(f"{FLAG} disagrees with the rows")
    return errors


def check_evidence(data) -> dict:
    """Check one sample or a list of samples; samples are never combined."""
    samples = data if isinstance(data, list) else [data]
    errors = [] if samples else ["no resource samples recorded"]
    for index, sample in enumerate(samples):
        try:
            found = check_sample(sample)
        except (KeyError, TypeError, ValueError) as error:
            found = [f"incomplete or malformed sample ({type(error).__name__}: {error})"]
        errors.extend(f"sample {index}: {message}" for message in found)
    return {"ok": not errors, "samples": len(samples), "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, action="append", help="Resource evidence (repeatable)")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    reports = {str(path): check_evidence(json.loads(path.read_text(encoding="utf-8")))
               for path in args.file or DEFAULT_PATHS}
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        for path, report in reports.items():
            print(f"Resource headroom ({path}): ok={report['ok']} samples={report['samples']}")
            for error in report["errors"]:
                print(f"  ERROR: {error}", file=sys.stderr)
    return 0 if all(report["ok"] for report in reports.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
