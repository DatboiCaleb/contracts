#!/usr/bin/env python3
"""Fail on unreviewed ABI drift between the guard and migration contract types.

Both executables expose independently compiled `#[contracttype]` / `#[contracterror]`
definitions that clients encode against. Shared definitions must stay identical in
field names, field types, field order and error codes. Intentional differences are
listed below; anything else fails. The check also decodes the committed public XDR
vectors in evidence/host-fixture.json and compares their map keys and value kinds
with the declared guard types.
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]

# Reviewed differences. Changing any of these is a contract-surface change that
# must be recorded separately, not absorbed by editing this file silently.
GUARD_ONLY_TYPES = {"ExitReceipt"}
MIGRATION_ONLY_TYPES = {"MigrationReceipt", "MigrationProfile", "MigrationIntent"}
MIGRATION_EXTRA_ERRORS = {"DepositMismatch": 1016}
# MigrationReceipt reuses these ExitReceipt fields; their types must agree.
RECEIPT_SHARED_FIELDS = (
    "intent_id", "intent_hash", "profile_hash", "owner", "shares_spent",
    "received", "withdrawn", "swapped_out", "ledger", "timestamp",
)
# Public vectors currently exist only for the guard; map vector name to type.
VECTORS = {"profile_xdr_hex": "RouteProfile", "intent_xdr_hex": "ExitIntent", "receipt_xdr_hex": "ExitReceipt"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def parse_types(source):
    """Return {name: ("struct", [(field, type)]) | ("error", {variant: code}) | ("enum", [variant])}."""
    source = re.sub(r"//[^\n]*", "", source)
    found = {}
    pattern = re.compile(r"#\[(contracttype|contracterror)\]((?:\s*#\[[^\]]*\])*)\s*pub\s+(struct|enum)\s+(\w+)\s*\{(.*?)\n\}", re.S)
    for attribute, _, kind, name, body in pattern.findall(source):
        check(name not in found, f"Duplicate type {name}")
        body = " ".join(body.split())
        if kind == "struct":
            fields = []
            for match in re.finditer(r"pub\s+(\w+)\s*:\s*(.+?)\s*(?:,\s*(?=pub\s)|,?\s*$)", body):
                fields.append((match[1], re.sub(r"\s+", "", match[2])))
            check(fields, f"No fields parsed for {name}")
            found[name] = ("struct", fields)
        elif attribute == "contracterror":
            codes = {m[1]: int(m[2]) for m in re.finditer(r"(\w+)\s*=\s*(\d+)", body)}
            check(codes, f"No error codes parsed for {name}")
            found[name] = ("error", codes)
        else:
            found[name] = ("enum", [re.sub(r"\s+", "", v) for v in re.findall(r"\w+(?:\([^)]*\))?", body)])
    return found


def compare_shapes(guard, migration):
    """Return nothing; raise ValueError on any unreviewed difference."""
    check(set(guard) - set(migration) == GUARD_ONLY_TYPES, f"Unreviewed guard-only types: {sorted(set(guard) - set(migration) - GUARD_ONLY_TYPES)}")
    check(set(migration) - set(guard) == MIGRATION_ONLY_TYPES, f"Unreviewed migration-only types: {sorted(set(migration) - set(guard) - MIGRATION_ONLY_TYPES)}")
    for name in sorted(set(guard) & set(migration)):
        g, m = guard[name], migration[name]
        if name == "Error":
            check(g[0] == m[0] == "error", "Error must be a contract error in both specs")
            check(len(set(g[1].values())) == len(g[1]) and len(set(m[1].values())) == len(m[1]), "Duplicate error code")
            extra = {k: v for k, v in m[1].items() if k not in g[1]}
            check(extra == MIGRATION_EXTRA_ERRORS, f"Unreviewed migration error codes: {extra}")
            changed = {k for k in g[1] if m[1].get(k) != g[1][k]}
            check(not changed, f"Shared error codes changed or removed: {sorted(changed)}")
            continue
        check(g == m, f"ABI drift in shared type {name}: guard={g[1]} migration={m[1]}")
    exit_fields = dict(guard["ExitReceipt"][1])
    receipt_fields = dict(migration["MigrationReceipt"][1])
    for field in RECEIPT_SHARED_FIELDS:
        check(field in exit_fields and field in receipt_fields, f"Receipt field {field} missing")
        check(exit_fields[field] == receipt_fields[field], f"Receipt field {field} type differs: {exit_fields[field]} vs {receipt_fields[field]}")
    check(set(exit_fields) == set(RECEIPT_SHARED_FIELDS), "ExitReceipt gained or lost an unreviewed field")


# Minimal XDR ScVal decoder, enough for the committed vectors.
SCV_BOOL, SCV_VOID, SCV_U32, SCV_I32, SCV_U64, SCV_I64 = 0, 1, 3, 4, 5, 6
SCV_I128, SCV_BYTES, SCV_STRING, SCV_SYMBOL, SCV_VEC, SCV_MAP, SCV_ADDRESS = 10, 13, 14, 15, 16, 17, 18
SCALAR_KINDS = {"bool": SCV_BOOL, "u32": SCV_U32, "i32": SCV_I32, "u64": SCV_U64, "i64": SCV_I64,
                "i128": SCV_I128, "Address": SCV_ADDRESS, "String": SCV_STRING}


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, n):
        check(self.pos + n <= len(self.data), "Truncated XDR")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u32(self):
        return int.from_bytes(self.take(4), "big")

    def opaque(self):
        n = self.u32()
        value = self.take(n)
        self.take((-n) % 4)
        return value

    def value(self):
        kind = self.u32()
        if kind == SCV_BOOL or kind in (SCV_U32, SCV_I32):
            self.take(4)
        elif kind == SCV_VOID:
            pass
        elif kind in (SCV_U64, SCV_I64):
            self.take(8)
        elif kind == SCV_I128:
            self.take(16)
        elif kind in (SCV_BYTES, SCV_STRING, SCV_SYMBOL):
            payload = self.opaque()
            return kind, payload.decode() if kind == SCV_SYMBOL else payload
        elif kind == SCV_VEC:
            check(self.u32() == 1, "Absent vec")
            return kind, [self.value() for _ in range(self.u32())]
        elif kind == SCV_MAP:
            check(self.u32() == 1, "Absent map")
            return kind, [(self.value(), self.value()) for _ in range(self.u32())]
        elif kind == SCV_ADDRESS:
            address_type = self.u32()
            check(address_type in (0, 1), "Unsupported address type in vector")
            if address_type == 0:
                check(self.u32() == 0, "Unsupported account key type")
            payload = self.take(32)
            return kind, (address_type, payload)
        else:
            raise ValueError(f"Unsupported ScVal kind {kind}")
        return kind, None


def check_value(types, type_name, value, path):
    """Match a decoded value to a declared Rust type, recursing through structs and Vecs."""
    kind, payload = value
    vec = re.fullmatch(r"Vec<(.+)>", type_name)
    if vec:
        check(kind == SCV_VEC, f"{path}: expected Vec")
        for index, item in enumerate(payload):
            check_value(types, vec[1], item, f"{path}[{index}]")
    elif type_name.startswith("BytesN<"):
        check(kind == SCV_BYTES, f"{path}: expected bytes")
    elif type_name in SCALAR_KINDS:
        check(kind == SCALAR_KINDS[type_name], f"{path}: expected {type_name}")
    else:
        check(type_name in types and types[type_name][0] == "struct", f"{path}: undeclared type {type_name}")
        check(kind == SCV_MAP, f"{path}: expected struct map")
        keys = [k[1] for k, _ in payload]
        fields = types[type_name][1]
        check(keys == sorted(keys), f"{path}: struct keys are not in canonical order")
        check(sorted(keys) == sorted(name for name, _ in fields), f"{path}: field set differs from {type_name}: {keys}")
        decoded = {k[1]: v for k, v in payload}
        for name, field_type in fields:
            check_value(types, field_type, decoded[name], f"{path}.{name}")


def check_vectors(types, vectors):
    for key, type_name in VECTORS.items():
        check(key in vectors, f"Public vector {key} missing")
        reader = Reader(bytes.fromhex(vectors[key]))
        check_value(types, type_name, reader.value(), type_name)
        check(reader.pos == len(reader.data), f"{key}: trailing bytes")
    check_direct_settlement_vector(types)


def struct_fields(value, path):
    kind, entries = value
    check(kind == SCV_MAP, f"{path}: expected struct map")
    fields = {}
    for key, item in entries:
        check(key[0] == SCV_SYMBOL, f"{path}: struct key is not a symbol")
        fields[key[1]] = item
    return fields


def check_direct_settlement_vector(types, vector=None):
    path = ROOT / "evidence/direct-settlement-profile.json"
    vector = json.loads(path.read_text()) if vector is None else vector
    asset_route_fields = dict(types["AssetRoute"][1])
    check(
        asset_route_fields.get("pair") == "Vec<CodePin>",
        "AssetRoute.pair must remain Vec<CodePin>",
    )
    check(
        vector.get("kind") == "direct-settlement ABI vector; not a host or network observation",
        "direct settlement vector: unexpected evidence kind",
    )
    reader = Reader(bytes.fromhex(vector["profile_xdr_hex"]))
    profile = reader.value()
    check_value(types, "RouteProfile", profile, "direct settlement profile")
    check(reader.pos == len(reader.data), "direct settlement profile: trailing bytes")

    fields = struct_fields(profile, "direct settlement profile")
    check(fields["assets"][0] == SCV_VEC, "direct settlement profile.assets: expected Vec")
    assets = fields["assets"][1]
    check(len(assets) == 1, "direct settlement transport must have exactly one asset")
    route = struct_fields(assets[0], "direct settlement profile.assets[0]")
    check(route["asset"] == fields["settlement"], "direct settlement route asset must equal settlement")
    check(route["pair"] == (SCV_VEC, []), "compiled AssetRoute.pair must be an empty Vec<CodePin>")

    transport = vector["sdk_transport"]
    check(transport["settlement"] == "settlement", "transport settlement label changed")
    check(len(transport["assets"]) == 1, "direct settlement transport must have exactly one asset")
    transport_route = transport["assets"][0]
    check(transport_route["asset"] == transport["settlement"], "transport route asset must equal settlement")
    check(transport_route["pair"] is None, "direct settlement SDK transport pair must be null")


def main():
    guard = parse_types((ROOT / "guard/src/types.rs").read_text())
    migration = parse_types((ROOT / "migration/src/types.rs").read_text())
    compare_shapes(guard, migration)
    check_vectors(guard, json.loads((ROOT / "evidence/host-fixture.json").read_text()))
    print(
        f"PASS: {len(set(guard) & set(migration))} shared ABI types identical, reviewed differences only, "
        "public vectors match; nullable SDK pair matches the compiled empty Vec"
    )


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
