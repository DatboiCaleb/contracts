#!/usr/bin/env python3
"""Match the network settings observation to the ledger context of each measurement.

A measurement is 'bound' to the observation only when both record the same network
and settings ledger and their values agree. Equal values alone do not identify
which ledger an observation describes, so such samples are 'inconclusive'.
The check is offline and does not modify any evidence.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SETTINGS_PATH = ROOT / "evidence" / "testnet-network-settings.json"
DEFAULT_SAMPLE_PATHS = (
    ROOT / "evidence" / "testnet-resource-headroom.json",
    ROOT / "evidence" / "testnet-migration-resources.json",
)


def parse_observation(data: object) -> tuple[dict, list[str]]:
    """Flatten 'updated_entry' into {setting name: value}."""
    errors: list[str] = []
    values: dict = {}
    entries = data.get("updated_entry") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        return values, ["Settings observation needs a non-empty 'updated_entry' list."]
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or len(entry) != 1:
            errors.append(f"updated_entry[{index}] must be an object with exactly one setting.")
            continue
        (name, value), = entry.items()
        if name in values:
            errors.append(f"Settings observation repeats {name}.")
        values[name] = value
    return values, errors


def compare_values(recorded: object, observed: object, path: str = "") -> tuple[list[str], list[str]]:
    """Return (absent, differing) for the values recorded with a sample."""
    if isinstance(recorded, dict) and isinstance(observed, dict):
        absent: list[str] = []
        differing: list[str] = []
        for key, value in recorded.items():
            name = f"{path}.{key}" if path else key
            if key not in observed:
                absent.append(f"{name}: not in the observation")
                continue
            more_absent, more_differing = compare_values(value, observed[key], name)
            absent += more_absent
            differing += more_differing
        return absent, differing
    if type(recorded) is type(observed) and recorded == observed:
        return [], []
    return [], [f"{path}: sample {recorded!r}, observation {observed!r}"]


def evaluate_sample(sample: object, label: str, observation: object, values: dict) -> dict:
    """Classify one sample as bound, inconclusive or mismatched."""
    sample = sample if isinstance(sample, dict) else {}
    observation = observation if isinstance(observation, dict) else {}
    unbound: list[str] = []
    absent: list[str] = []
    differing: list[str] = []

    for field, kind in (("network", str), ("protocol", int), ("settingsLedger", int), ("transactionLedger", int)):
        if type(sample.get(field)) is not kind:
            unbound.append(f"sample records no {field}")
    settings = sample.get("settings")
    if not isinstance(settings, dict) or not settings:
        unbound.append("sample records no settings values")
    else:
        absent, differing = compare_values(settings, values)

    for field in ("network", "settingsLedger"):
        if observation.get(field) is None:
            unbound.append(f"observation records no {field}")
        elif sample.get(field) is not None and observation[field] != sample[field]:
            unbound.append(f"observation {field} {observation[field]!r} is not the sample's {sample[field]!r}")
    if observation.get("protocol") is not None and observation["protocol"] != sample.get("protocol"):
        unbound.append("observation protocol differs from the sample")

    # Different values at a different ledger are expected; they only contradict at the same ledger.
    if unbound:
        status = "inconclusive"
    elif differing:
        status = "mismatched"
    else:
        status = "inconclusive" if absent else "bound"
    return {
        "sample": label,
        "status": status,
        "settingsLedger": sample.get("settingsLedger"),
        "transactionLedger": sample.get("transactionLedger"),
        "valuesAgree": bool(settings) and not absent and not differing,
        "reasons": unbound + absent + differing,
    }


def evaluate(observation: object, documents: list[tuple[str, object]]) -> dict:
    values, errors = parse_observation(observation)
    results = []
    for name, document in documents:
        samples = document if isinstance(document, list) else [document]
        if not samples:
            errors.append(f"{name}: no samples.")
        for index, sample in enumerate(samples):
            label = f"{name}[{index}]" if isinstance(document, list) else name
            result = evaluate_sample(sample, label, observation, values)
            results.append(result)
            if result["status"] == "mismatched":
                errors.append(f"{label}: settings values contradict the observation for the same ledger.")
    return {
        "ok": not errors,
        "allBound": not errors and bool(results) and all(r["status"] == "bound" for r in results),
        "samples": results,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS_PATH, help="Settings observation")
    parser.add_argument("--sample", type=Path, action="append", help="Measurement file (repeatable)")
    parser.add_argument("--require-bound", action="store_true", help="Exit non-zero unless every sample is bound")
    args = parser.parse_args(argv)

    try:
        observation = json.loads(args.settings.read_text(encoding="utf-8"))
        documents = [
            (path.name, json.loads(path.read_text(encoding="utf-8")))
            for path in args.sample or DEFAULT_SAMPLE_PATHS
        ]
        report = evaluate(observation, documents)
    except (OSError, ValueError) as error:
        report = {"ok": False, "allBound": False, "samples": [], "errors": [str(error)]}

    print(json.dumps(report, indent=2))
    if not report["ok"] or (args.require_bound and not report["allBound"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
