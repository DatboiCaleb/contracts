#!/usr/bin/env python3
"""Reconcile docs/examples/withdrawal-example.json with the withdrawal receipt layout.

The example is synthetic. This check proves its quantities are internally
consistent, that every receipt field it names exists in `ExitReceipt`, and that
each amount is shown in the withdrawal receipt reference. It does not execute
the contract.
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "docs/examples/withdrawal-example.json"
DOC = ROOT / "docs/WITHDRAWAL_RECEIPT.md"
TYPES = ROOT / "guard/src/types.rs"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def struct_fields(source, name):
    body = re.search(r"pub struct " + name + r"\s*\{(.*?)\n\}", source, re.S)
    check(body, f"{name} not found")
    return re.findall(r"pub\s+(\w+)\s*:", body.group(1))


def verify(example, types_source, doc_text):
    profile = example["profile"]
    intent = example["intent"]
    receipt = example["receipt"]
    assets = profile["assets"]
    settlement = profile["settlement"]
    check(settlement in assets, "Settlement must be a profile asset here")

    receipt_fields = struct_fields(types_source, "ExitReceipt")
    for field in receipt:
        check(field in receipt_fields, f"Receipt field {field} does not exist in ExitReceipt")
    for field in receipt_fields:
        if field in ("intent_id", "intent_hash", "profile_hash", "owner", "ledger", "timestamp"):
            continue
        check(field in receipt, f"Quantity field {field} is not demonstrated")

    for name in ("withdrawn", "swapped_out"):
        check(len(receipt[name]) == len(assets), f"{name} length differs from its asset list")
    for name in ("min_withdraw", "min_swap"):
        check(len(intent[name]) == len(assets), f"{name} length differs from its asset list")

    si = assets.index(settlement)
    check(receipt["swapped_out"][si] == 0, "Settlement asset is never swapped")
    check(intent["min_swap"][si] == 0, "Settlement asset has no swap minimum")
    check(receipt["received"] == receipt["withdrawn"][si] + sum(receipt["swapped_out"]),
          "received differs from settlement withdrawal plus swap output")
    check(receipt["received"] >= intent["min_receive"], "received below signed minimum")
    check(receipt["shares_spent"] == intent["shares"], "shares spent differs from intent")

    for i in range(len(assets)):
        check(receipt["withdrawn"][i] >= intent["min_withdraw"][i], f"withdrawal of {assets[i]} below signed minimum")
        check(receipt["swapped_out"][i] >= intent["min_swap"][i], f"swap of {assets[i]} below signed minimum")

    amounts = {v for n in ("withdrawn", "swapped_out") for v in receipt[n] if v}
    amounts |= {receipt[k] for k in ("shares_spent", "received")}
    amounts |= {v for n in ("min_withdraw", "min_swap") for v in intent[n] if v}
    amounts |= {intent["min_receive"]}
    for amount in sorted(amounts):
        check(f"{amount:,}" in doc_text, f"{amount:,} is missing from the withdrawal receipt reference")

    return True


def main():
    verify(json.loads(EXAMPLE.read_text()), TYPES.read_text(), DOC.read_text())
    print("PASS: withdrawal example reconciles with receipt fields and documentation")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
