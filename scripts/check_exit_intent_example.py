#!/usr/bin/env python3
"""Check the two-underlying exit intent example against the committed XDR vector.

`evidence/host-fixture.json` holds a public `intent_xdr_hex` plus the matching
`profile_xdr_hex` produced by the fixture suite running the compiled guard. This
check decodes both, validates the positional alignment the ABI leaves implicit
(`min_withdraw[i]` and `min_swap[i]` belong to `profile.assets[i]`), compares the
decoded field set with the declared `ExitIntent` in `guard/src/types.rs`, and
fails when the generated example in `docs/ABI_INTENT.md` drifts from it.

Run with `--write` to regenerate the example block.
"""
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import check_abi_shapes as abi  # noqa: E402  (declared-type parser)

DOC = ROOT / "docs/ABI_INTENT.md"
EVIDENCE = ROOT / "evidence/host-fixture.json"
START, END = "<!-- intent-example:start -->", "<!-- intent-example:end -->"

SCV_TRUE, SCV_FALSE, SCV_VOID = 1, 0, 2
SCV_U32, SCV_I32, SCV_U64, SCV_I64 = 3, 4, 5, 6
SCV_I128, SCV_BYTES, SCV_STRING, SCV_SYMBOL = 10, 13, 14, 15
SCV_VEC, SCV_MAP, SCV_ADDRESS = 16, 17, 18


class Decoder:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, n):
        if self.pos + n > len(self.data):
            raise ValueError("truncated XDR")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u32(self):
        return int.from_bytes(self.take(4), "big")

    def u64(self):
        return int.from_bytes(self.take(8), "big")

    def opaque(self):
        n = self.u32()
        value = self.take(n)
        self.take((-n) % 4)
        return value

    def value(self):
        kind = self.u32()
        if kind == SCV_TRUE:
            return True
        if kind == SCV_FALSE:
            return False
        if kind == SCV_VOID:
            return None
        if kind in (SCV_U32, SCV_I32):
            return self.u32()
        if kind in (SCV_U64, SCV_I64):
            return self.u64()
        if kind == SCV_I128:
            return int.from_bytes(self.take(16), "big", signed=True)
        if kind in (SCV_BYTES, SCV_STRING, SCV_SYMBOL):
            payload = self.opaque()
            return payload.hex() if kind == SCV_BYTES else payload.decode()
        if kind == SCV_VEC:
            if self.u32() == 0:
                return None
            return [self.value() for _ in range(self.u32())]
        if kind == SCV_MAP:
            if self.u32() == 0:
                return None
            return [(self.value(), self.value()) for _ in range(self.u32())]
        if kind == SCV_ADDRESS:
            address_type = self.u32()
            key = self.take(32).hex()
            if address_type == 0:
                return f"account:{key}"
            if address_type == 1:
                return f"contract:{key}"
            raise ValueError(f"unsupported address type {address_type}")
        raise ValueError(f"unsupported ScVal kind {kind}")


def decode_struct(hex_string):
    """Decode a contracttype struct: an ScVal map with sorted field keys."""
    decoder = Decoder(bytes.fromhex(hex_string))
    pairs = decoder.value()
    if not isinstance(pairs, list):
        raise ValueError("struct is not an ScVal map")
    keys = []
    decoded = {}
    for name, value in pairs:
        if not isinstance(name, str):
            raise ValueError("struct field name is not a symbol")
        keys.append(name)
        decoded[name] = value
    return decoded, keys


def as_struct(value):
    """Turn a decoded ScVal map into a dict so nested contracttype values read as records."""
    if isinstance(value, dict):
        return {name: as_struct(item) for name, item in value.items()}
    if isinstance(value, list):
        if value and all(isinstance(pair, tuple) and isinstance(pair[0], str) for pair in value):
            return {name: as_struct(item) for name, item in value}
        return [as_struct(item) for item in value]
    return value


def load_evidence():
    vector = json.loads(EVIDENCE.read_text())
    intent, intent_keys = decode_struct(vector["intent_xdr_hex"])
    profile, profile_keys = decode_struct(vector["profile_xdr_hex"])
    intent, profile = as_struct(intent), as_struct(profile)
    return vector, intent, intent_keys, profile, profile_keys


def check_alignment(intent, profile):
    assets = profile["assets"]
    if len(assets) != 2:
        raise ValueError(f"example must have two underlyings, evidence has {len(assets)}")
    if len(intent["min_withdraw"]) != len(assets) or len(intent["min_swap"]) != len(assets):
        raise ValueError(
            "per-asset vector length disagrees with the route: "
            f"min_withdraw={len(intent['min_withdraw'])} min_swap={len(intent['min_swap'])} routes={len(assets)}"
        )
    settlement = profile["settlement"]
    for index, route in enumerate(assets):
        if route["asset"] == settlement:
            raise ValueError(
                f"route {index} is the settlement token itself; the two-underlying example converts both"
            )
        if intent["min_withdraw"][index] <= 0:
            raise ValueError(f"route {index}: min_withdraw must be positive, got {intent['min_withdraw'][index]}")
        if intent["min_swap"][index] <= 0:
            raise ValueError(
                f"route {index}: a converted route needs a positive min_swap, got {intent['min_swap'][index]}"
            )
        if len(route["pair"]) != 1:
            raise ValueError(f"route {index}: expected exactly one direct pair, found {len(route['pair'])}")
    if intent["shares"] <= 0 or intent["min_receive"] <= 0:
        raise ValueError("shares and min_receive must be positive")
    if len({route["asset"] for route in assets}) != len(assets):
        raise ValueError("duplicate asset address in the route")


def check_declared_fields(intent_keys, intent):
    declared = abi.parse_types((ROOT / "guard/src/types.rs").read_text())["ExitIntent"][1]
    names = [field for field, _ in declared]
    if intent_keys != sorted(names):
        raise ValueError(
            "XDR field order is not the canonical sorted order of the declared fields: "
            f"{intent_keys} vs {sorted(names)}"
        )
    if set(intent) != set(names):
        raise ValueError(f"decoded fields {sorted(intent)} differ from declared {sorted(names)}")


def render(intent, profile):
    pretty = {
        name: intent[name]
        for name in intent
    }
    body = json.dumps(pretty, indent=2, sort_keys=False)
    lines = [
        START,
        "",
        "Decoded from `intent_xdr_hex` in [host-fixture.json](../evidence/host-fixture.json),",
        "the vector the fixture suite writes while running the compiled guard:",
        "",
        "```json",
        body,
        "```",
        "",
        "| index | `profile.assets[i]` | `min_withdraw[i]` | `min_swap[i]` | pair | what the guard does |",
        "| ---: | --- | ---: | ---: | --- | --- |",
    ]
    settlement = profile["settlement"]
    for index, route in enumerate(profile["assets"]):
        pair = route["pair"][0]["address"]
        outcome = "converted into the settlement token" if route["asset"] != settlement else "kept as settlement"
        lines.append(
            f"| {index} | `{route['asset']}` | {intent['min_withdraw'][index]} | "
            f"{intent['min_swap'][index]} | `{pair}` | {outcome} |"
        )
    lines += ["", END]
    return "\n".join(lines)


def check_document(document, block):
    if START not in document or END not in document:
        raise ValueError("docs/ABI_INTENT.md is missing the example markers")
    current = document.split(START, 1)[1].split(END, 1)[0]
    if START + current + END != block:
        raise ValueError("the documented example differs from the committed vector; run --write")


def main(write):
    _, intent, intent_keys, profile, _ = load_evidence()
    check_alignment(intent, profile)
    check_declared_fields(intent_keys, intent)
    block = render(intent, profile)
    document = DOC.read_text()
    if write:
        start = document.split(START, 1)[0]
        end = document.split(END, 1)[1]
        DOC.write_text(start + block + end)
        document = DOC.read_text()
    check_document(document, block)
    print(
        "PASS: two-underlying intent decoded from the committed vector, "
        f"{len(profile['assets'])} routes aligned with {len(intent['min_withdraw'])} withdrawal and "
        f"{len(intent['min_swap'])} swap minima, {len(intent)} declared fields in canonical order, document matches"
    )


if __name__ == "__main__":
    try:
        main("--write" in sys.argv[1:])
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
