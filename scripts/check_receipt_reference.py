#!/usr/bin/env python3
"""Verify the withdrawal receipt reference sheet against guard/src/types.rs."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES = ROOT / "guard/src/types.rs"
DOC = ROOT / "docs/WITHDRAWAL_RECEIPT.md"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def struct_fields(source, name):
    body = re.search(r"pub struct " + name + r"\s*\{(.*?)\n\}", source, re.S)
    check(body, f"{name} not found")
    return re.findall(r"pub\s+(\w+)\s*:", body.group(1))


def verify(doc_text, types_text=None):
    if types_text is None:
        types_text = TYPES.read_text()
    fields = struct_fields(types_text, "ExitReceipt")
    for field in fields:
        check(field in doc_text, f"Receipt field {field} is missing from the reference sheet")
    lowered = doc_text.lower()
    for word in ("unit", "index", "hash"):
        check(word in lowered, f"Reference sheet must mention {word}s")
    return True


def main():
    verify(DOC.read_text(), TYPES.read_text())
    print("PASS: withdrawal receipt reference covers all ExitReceipt fields")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
