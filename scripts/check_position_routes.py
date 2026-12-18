#!/usr/bin/env python3
"""Check that separate output profiles over one vault use one share token.

Reads the checked-in public evidence and guard source. It makes no network
requests and does not execute or deploy a contract.
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ROOT / "evidence" / "testnet-position-routes.json"
FREIGHTER = ROOT / "evidence" / "freighter-position-routes.json"
GUARD_LIB = ROOT / "guard" / "src" / "lib.rs"
GUARD_TYPES = ROOT / "guard" / "src" / "types.rs"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def bundle_by_epoch(routes, epoch):
    matches = [b for b in routes.get("bundles", []) if b.get("epoch") == epoch]
    check(len(matches) == 1, f"expected one bundle for {epoch}, found {len(matches)}")
    return matches[0]


def struct_fields(source, name):
    body = re.search(r"pub struct " + name + r"\s*\{(.*?)\n\}", source, re.S)
    check(body, f"{name} not found in guard types")
    return re.findall(r"pub\s+(\w+)\s*:", body[1])


def validate(routes, freighter, guard_lib, guard_types):
    mka = bundle_by_epoch(routes, "positions-dual-mka-v1")
    mkb = bundle_by_epoch(routes, "positions-dual-mkb-v1")

    vault = mka["profile"]["vault"]["address"]
    check(
        mkb["profile"]["vault"]["address"] == vault,
        "the two output profiles do not use the same vault",
    )
    check(
        mka["profile"]["vault"]["wasm_hash"] == mkb["profile"]["vault"]["wasm_hash"],
        "the two output profiles do not pin the same vault WASM",
    )
    check(mka["guard"] != mkb["guard"], "the two output profiles share one guard")
    check(
        mka["profileHash"] != mkb["profileHash"],
        "the two output profiles share one profile hash",
    )
    check(
        mka["profile"]["settlement"] != mkb["profile"]["settlement"],
        "the two output profiles do not have different settlement outputs",
    )

    symbols_by_bundle = {}
    for bundle in (mka, mkb):
        symbols = {t["address"]: t["symbol"] for t in bundle["tokens"]}
        settlement = bundle["profile"]["settlement"]
        check(settlement in symbols, f"settlement {settlement} is not in bundle tokens")
        symbols_by_bundle[bundle["epoch"]] = symbols[settlement]
    check(symbols_by_bundle["positions-dual-mka-v1"] == "MKA", "first output is not MKA")
    check(symbols_by_bundle["positions-dual-mkb-v1"] == "MKB", "second output is not MKB")

    # The profile has one vault pin and no separate share-token field.
    fields = struct_fields(guard_types, "RouteProfile")
    check("vault" in fields, "RouteProfile has no vault field")
    check(
        not any("share" in field for field in fields),
        "RouteProfile declares a separate share-token field",
    )

    # Checked-in guard code uses the vault address as the share-token contract.
    required_guard_source = [
        "let s0 = balance(&env, &p.vault.address, &intent.owner);",
        "let shares = token::Client::new(&env, &p.vault.address);",
        "shares.transfer(&intent.owner, &me, &intent.shares);",
        "let withdrawn = VaultClient::new(&env, &p.vault.address).withdraw(",
    ]
    for snippet in required_guard_source:
        check(snippet in guard_lib, f"guard source is missing: {snippet}")

    profile_epochs = {
        "positions-dual-mka-v1": mka["profileHash"],
        "positions-dual-mkb-v1": mkb["profileHash"],
    }
    owner = freighter["owner"]
    walk = []
    seen_epochs = set()
    for name, operation in freighter.get("operations", {}).items():
        epoch = operation.get("epoch")
        if epoch not in profile_epochs:
            continue
        seen_epochs.add(epoch)
        expected_hash = profile_epochs[epoch]
        check(
            operation.get("profileHash") == expected_hash,
            f"{name} profileHash does not match {epoch}",
        )
        receipt = operation["observation"]["receipt"]
        check(
            receipt["profileHash"] == expected_hash,
            f"{name} receipt profileHash does not match {epoch}",
        )
        check(receipt["owner"] == owner, f"{name} receipt owner differs from evidence owner")
        check(int(receipt["sharesSpent"]) > 0, f"{name} sharesSpent is not positive")
        check(int(receipt["received"]) > 0, f"{name} received is not positive")
        walk.append(
            {
                "operation": name,
                "epoch": epoch,
                "profileHash": expected_hash,
                "shareToken": vault,
                "sharesSpent": int(receipt["sharesSpent"]),
                "received": int(receipt["received"]),
                "balanceBeforeSharesRaw": operation.get("balanceBefore", {}).get("sharesRaw"),
            }
        )
    check(
        seen_epochs == set(profile_epochs),
        "Freighter evidence does not contain operations for both output profiles",
    )

    by_vault = {}
    for bundle in routes.get("bundles", []):
        by_vault.setdefault(bundle["profile"]["vault"]["address"], []).append(
            {
                "epoch": bundle["epoch"],
                "guard": bundle["guard"],
                "profileHash": bundle["profileHash"],
                "settlement": bundle["profile"]["settlement"],
                "settlementSymbol": {
                    t["address"]: t["symbol"] for t in bundle["tokens"]
                }.get(bundle["profile"]["settlement"]),
            }
        )
    check(
        len(by_vault.get(vault, [])) == 2,
        "expected two output profiles over the selected vault",
    )

    return {
        "vault": vault,
        "shareToken": vault,
        "profiles": by_vault[vault],
        "operations": walk,
        "vaultGroups": by_vault,
        "recordedAssertion": freighter.get("assertions", {}).get(
            "onePositionPerVaultDespiteThreeOutputs"
        ),
    }


def main():
    routes = json.loads(ROUTES.read_text(encoding="utf-8"))
    freighter = json.loads(FREIGHTER.read_text(encoding="utf-8"))
    report = validate(
        routes,
        freighter,
        GUARD_LIB.read_text(encoding="utf-8"),
        GUARD_TYPES.read_text(encoding="utf-8"),
    )

    print("PASS: output profiles use one vault share token")
    print(f"Vault / share token: {report['shareToken']}")
    print("Profiles over this vault:")
    for profile in report["profiles"]:
        print(
            f"  {profile['epoch']}: settlement={profile['settlementSymbol']} "
            f"({profile['settlement']}) guard={profile['guard']} "
            f"profileHash={profile['profileHash']}"
        )
    print("Public Freighter evidence sharing this token:")
    for item in report["operations"]:
        before = item["balanceBeforeSharesRaw"]
        before_text = f" balanceBefore.sharesRaw={before}" if before is not None else ""
        print(
            f"  {item['operation']}: epoch={item['epoch']} "
            f"profileHash={item['profileHash']} sharesSpent={item['sharesSpent']} "
            f"received={item['received']}{before_text}"
        )
    print("Vault profile groups in testnet-position-routes.json:")
    for vault, profiles in report["vaultGroups"].items():
        names = ", ".join(p["epoch"] for p in profiles)
        print(f"  {vault} ({len(profiles)} profiles): {names}")
    print(
        "Recorded assertion onePositionPerVaultDespiteThreeOutputs: "
        f"{report['recordedAssertion']}"
    )
    print("Scope: checked-in JSON and source only; no network lookup or contract execution.")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
