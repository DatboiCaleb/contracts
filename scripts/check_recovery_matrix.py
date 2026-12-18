#!/usr/bin/env python3
"""Check case IDs and observed public evidence in the recovery matrix.

The check is offline and never rewrites the record or reruns a live test. A pass
means the committed cases are complete and consistent with each other.
"""

import argparse
from pathlib import Path
import sys

from evidence_fields import NETWORK, check_observation, is_digest, load_json

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "evidence" / "testnet-recovery-matrix.json"
# Values that identify one attempt and so must not repeat between cases.
UNIQUE_FIELDS = ("name", "hash", "signedEnvelopeDigest")


def validate(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["(root): record must be a JSON object"]
    errors: list[str] = []
    if data.get("network") != NETWORK:
        errors.append("network: not the Stellar testnet passphrase")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        return errors + ["cases: must be a non-empty list"]

    seen: dict[tuple[str, str], int] = {}
    for index, case in enumerate(cases):
        path = f"cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{path}: must be an object")
            continue
        if not isinstance(case.get("name"), str) or not case["name"]:
            errors.append(f"{path}.name: missing case ID")
        for field in UNIQUE_FIELDS:
            value = case.get(field)
            if isinstance(value, str) and value:
                first = seen.setdefault((field, value), index)
                if first != index:
                    errors.append(f"{path}.{field}: duplicates cases[{first}].{field}")
        if not is_digest(case.get("signedEnvelopeDigest")):
            errors.append(f"{path}.signedEnvelopeDigest: missing or not a 64-character hex digest")
        check_observation(case, path, errors)

        observation = case.get("observation")
        observation = observation if isinstance(observation, dict) else {}
        status = observation.get("rawStatus")
        receipt = observation.get("receipt")
        if status == "SUCCESS":
            if not isinstance(receipt, dict):
                errors.append(f"{path}.observation.receipt: missing for a successful case")
            elif receipt.get("ledger") != observation.get("ledger"):
                errors.append(f"{path}.observation.receipt.ledger: does not match observation.ledger")
        elif status == "FAILED" and receipt is not None:
            errors.append(f"{path}.observation.receipt: a failed case cannot carry a receipt")

    assertions = data.get("assertions")
    if isinstance(assertions, dict) and assertions.get("allFourFaultBoundariesConfirmed") is True:
        confirmed = {
            case.get("name")
            for case in cases
            if isinstance(case, dict)
            and isinstance(case.get("observation"), dict)
            and case["observation"].get("state") == "succeeded"
            and isinstance(case.get("name"), str)
        }
        if len(confirmed) != 4:
            errors.append(
                f"assertions.allFourFaultBoundariesConfirmed: {len(confirmed)} distinct confirmed cases, expected 4"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="Recovery matrix evidence")
    args = parser.parse_args(argv)
    try:
        errors = validate(load_json(args.file))
    except (OSError, ValueError) as error:
        errors = [f"(root): {error}"]
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if not errors:
        print(f"PASS: {args.file.name} case IDs, observed hashes and statuses agree")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
