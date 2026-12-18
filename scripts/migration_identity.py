"""Offline decoding of the public identities recorded in migration evidence.

Covers only the Stellar XDR shapes these checks read: contract addresses, 32-byte
values and the `MigrationProfile` struct whose SHA-256 the executable stores as its
profile hash. Nothing here contacts a network.
"""

import base64
import hashlib
import re
import struct

SHA256_HEX = re.compile(r"[0-9a-f]{64}")
CONTRACT_ID = re.compile(r"C[A-Z2-7]{55}")

# XDR ScVal discriminants.
_U32, _U64, _BYTES, _SYMBOL, _VEC, _MAP, _ADDRESS = 3, 5, 13, 15, 16, 17, 18
_CONTRACT_ADDRESS = 1
_CONTRACT_STRKEY_VERSION = 2 << 3


def is_sha256(value) -> bool:
    return isinstance(value, str) and SHA256_HEX.fullmatch(value) is not None


def _crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def contract_bytes(address) -> bytes:
    """Return the 32-byte identifier of a `C...` contract strkey, verifying its checksum."""
    if not isinstance(address, str) or CONTRACT_ID.fullmatch(address) is None:
        raise ValueError(f"not a contract ID: {address!r}")
    raw = base64.b32decode(address)
    if raw[0] != _CONTRACT_STRKEY_VERSION or _crc16(raw[:-2]) != int.from_bytes(raw[-2:], "little"):
        raise ValueError(f"contract ID checksum mismatch: {address}")
    return raw[1:-2]


def _uint(layout: str, value) -> bytes:
    try:
        return struct.pack(layout, value)
    except struct.error as error:
        raise ValueError(f"not an unsigned integer in range: {value!r}") from error


def _u32(value: int) -> bytes:
    return _uint(">I", value)


def _opaque(data: bytes) -> bytes:
    return _u32(len(data)) + data + b"\0" * (-len(data) % 4)


def _address(address: str) -> bytes:
    return _u32(_ADDRESS) + _u32(_CONTRACT_ADDRESS) + contract_bytes(address)


def _bytes32(value: str) -> bytes:
    if not is_sha256(value):
        raise ValueError(f"not a 32-byte hex value: {value!r}")
    return _u32(_BYTES) + _opaque(bytes.fromhex(value))


def _vec(items: list[bytes]) -> bytes:
    return _u32(_VEC) + _u32(1) + _u32(len(items)) + b"".join(items)


def _struct(fields: dict[str, bytes]) -> bytes:
    """Encode a `#[contracttype]` struct: a map with symbol keys in sorted order."""
    entries = b"".join(
        _u32(_SYMBOL) + _opaque(name.encode("ascii")) + fields[name] for name in sorted(fields)
    )
    return _u32(_MAP) + _u32(1) + _u32(len(fields)) + entries


def _pin(pin: dict) -> bytes:
    return _struct({"address": _address(pin["address"]), "wasm_hash": _bytes32(pin["wasm_hash"])})


def _asset_route(route: dict) -> bytes:
    pair = [] if route["pair"] is None else [_pin(route["pair"])]
    return _struct({"asset": _address(route["asset"]), "pair": _vec(pair)})


def profile_hash(bundle: dict) -> str:
    """Recompute the profile hash of a deployment bundle from its recorded fields."""
    source = bundle["profile"]
    migration = bundle["migration"]
    route_profile = _struct({
        "schema": _u32(_U32) + _u32(source["schema"]),
        "network_id": _bytes32(source["network_id"]),
        "vault": _pin(source["vault"]),
        "router": _pin(source["router"]),
        "factory": _pin(source["factory"]),
        "settlement": _address(source["settlement"]),
        "assets": _vec([_asset_route(route) for route in source["assets"]]),
        "max_seconds": _u32(_U64) + _uint(">Q", source["max_seconds"]),
        "max_ledgers": _u32(_U32) + _u32(source["max_ledgers"]),
    })
    encoded = _struct({
        "source": route_profile,
        "destination": _pin(migration["destination"]),
        "destination_assets": _vec([_asset_route(r) for r in migration["destination_assets"]]),
    })
    return hashlib.sha256(encoded).hexdigest()


def returned_contract(value: str) -> bytes:
    """Decode a recorded return value that must be a contract address."""
    raw = base64.b64decode(value, validate=True)
    if len(raw) != 40 or raw[:8] != _u32(_ADDRESS) + _u32(_CONTRACT_ADDRESS):
        raise ValueError("return value is not a contract address")
    return raw[8:]


def returned_hash(value: str) -> str:
    """Decode a recorded return value that must be a 32-byte hash."""
    raw = base64.b64decode(value, validate=True)
    if len(raw) != 40 or raw[:8] != _u32(_BYTES) + _u32(32):
        raise ValueError("return value is not a 32-byte hash")
    return raw[8:].hex()
