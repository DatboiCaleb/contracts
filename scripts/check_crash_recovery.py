#!/usr/bin/env python3
"""Check that crash recovery evidence preserves one public transaction identity.

The check is offline and never rewrites the record. A pass means the committed
fields agree with each other, not that a new live recovery was run.
"""

import argparse
from pathlib import Path
import sys

from evidence_fields import NETWORK, check_observation, is_digest, load_json

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "evidence" / "testnet-crash-recovery.json"
REQUIRED_ASSERTIONS = (
    "killedWithSigkillBeforeSend",
    "rpcNotFoundBeforeRestart",
    "restartRecoveredSameHash",
    "unchangedSignedDigest",
)


def validate(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["(root): record must be a JSON object"]
    errors: list[str] = []
    if data.get("network") != NETWORK:
        errors.append("network: not the Stellar testnet passphrase")
    check_observation(data, "", errors)
    if not is_digest(data.get("signedEnvelopeDigest")):
        errors.append("signedEnvelopeDigest: missing or not a 64-character hex digest")
    assertions = data.get("assertions")
    assertions = assertions if isinstance(assertions, dict) else {}
    for name in REQUIRED_ASSERTIONS:
        if assertions.get(name) is not True:
            errors.append(f"assertions.{name}: must be true for a recovered attempt")
    observation = data.get("observation")
    if isinstance(observation, dict) and observation.get("rawStatus") == "FAILED":
        errors.append("observation.rawStatus: a failed transaction is not a confirmed recovery")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="Crash recovery evidence")
    args = parser.parse_args(argv)
    try:
        errors = validate(load_json(args.file))
    except (OSError, ValueError) as error:
        errors = [f"(root): {error}"]
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if not errors:
        print(f"PASS: {args.file.name} reports one reconciled transaction identity")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
