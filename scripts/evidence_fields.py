"""Shared offline field checks for public testnet evidence records."""

import json
from pathlib import Path
import re

NETWORK = "Test SDF Network ; September 2015"
# Each recorded Horizon/RPC status has exactly one application state.
STATUS_STATES = {"SUCCESS": "succeeded", "FAILED": "failed"}


def is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def is_ledger(value: object) -> bool:
    return type(value) is int and value > 0


def load_json(path: Path) -> object:
    """Read a record without ever writing to it."""
    return json.loads(path.read_text(encoding="utf-8"))


def check_observation(record: dict, path: str, errors: list[str]) -> None:
    """Require the observation to confirm the hash that the record reports."""
    prefix = f"{path}." if path else ""
    reported = record.get("hash")
    if not is_digest(reported):
        errors.append(f"{prefix}hash: missing or not a 64-character hex hash")
    observation = record.get("observation")
    if not isinstance(observation, dict):
        errors.append(f"{prefix}observation: missing observed record")
        return
    observed = observation.get("hash")
    if not is_digest(observed):
        errors.append(f"{prefix}observation.hash: missing observed hash reference")
    elif observed != reported:
        errors.append(f"{prefix}observation.hash: does not match {prefix}hash")
    status = observation.get("rawStatus")
    if status not in STATUS_STATES:
        errors.append(f"{prefix}observation.rawStatus: unknown status {status!r}")
    elif observation.get("state") != STATUS_STATES[status]:
        errors.append(
            f"{prefix}observation.state: {observation.get('state')!r} does not match rawStatus {status!r}"
        )
    if not is_ledger(observation.get("ledger")):
        errors.append(f"{prefix}observation.ledger: missing positive ledger number")
