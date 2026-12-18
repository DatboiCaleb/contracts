#!/usr/bin/env python3
"""Apply the migration route admission checklist in docs/MIGRATIONS.md.

A candidate file has the layout of evidence/testnet-migration-routes.json:
`bundles` holds planned profiles and `operations` their committed transactions.
Scope is taken from the committed record, so a candidate cannot widen it. The
result says whether a profile may go to review; it is not a signed review.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import check_migration_routes as routes
import migration_identity as identity

EVIDENCE_PENDING = "evidence-pending"
ELIGIBLE = "eligible-for-review"
REJECTED = "rejected"


def admitted_scope(baseline: dict) -> dict:
    """Collect the assets and executables already covered by committed evidence."""
    scope: dict = {"assets": set(), "settlement": set(), "vault_wasm": set(), "pairs": set(),
                   "router": set(), "factory": set(), "migration_wasm": set()}
    for bundle in baseline["bundles"]:
        profile, migration = bundle["profile"], bundle["migration"]
        scope["migration_wasm"].add(bundle["guardWasmHash"])
        scope["settlement"].add(profile["settlement"])
        for key in ("router", "factory"):
            scope[key].add((profile[key]["address"], profile[key]["wasm_hash"]))
        for vault in (profile["vault"], migration["destination"]):
            scope["vault_wasm"].add(vault["wasm_hash"])
        for route in profile["assets"] + migration["destination_assets"]:
            scope["assets"].add(route["asset"])
            if route["pair"] is not None:
                scope["pairs"].add((route["asset"], route["pair"]["address"],
                                    route["pair"]["wasm_hash"]))
    return scope


def check_assets(bundle: dict, scope: dict) -> list[str]:
    errors = []
    settlement = bundle["profile"]["settlement"]
    listed = {token["address"] for token in bundle.get("tokens", [])}
    if settlement not in scope["settlement"]:
        errors.append("settlement token is not admitted")
    for side, assets in (("source", bundle["profile"]["assets"]),
                         ("destination", bundle["migration"]["destination_assets"])):
        if not 1 <= len(assets) <= 2:
            errors.append(f"{side} must have one or two assets")
        if len({route["asset"] for route in assets}) != len(assets):
            errors.append(f"{side} repeats an asset")
        for route in assets:
            asset, pair = route["asset"], route["pair"]
            if asset not in scope["assets"]:
                errors.append(f"{side} asset {asset} is not supported")
            if asset not in listed:
                errors.append(f"{side} asset {asset} has no token metadata")
            if (pair is None) != (asset == settlement):
                errors.append(f"{side} asset {asset} needs a direct pair unless it is settlement")
            elif pair is not None and (asset, pair["address"], pair["wasm_hash"]) not in scope["pairs"]:
                errors.append(f"{side} asset {asset} uses a pair that is not admitted")
    return errors


def check_vaults(bundle: dict) -> list[str]:
    profile = bundle["profile"]
    source = profile["vault"]["address"]
    destination = bundle["migration"]["destination"]["address"]
    identities = [source, destination,
                  profile["router"]["address"], profile["factory"]["address"]]
    if "guard" in bundle:  # Unknown until the planned profile is deployed.
        identities.append(bundle["guard"])
    for address in identities:
        identity.contract_bytes(address)
    errors = []
    if source == destination:
        errors.append("source and destination vaults are the same")
    elif len(set(identities)) != len(identities):
        errors.append("migration executable, vaults, router and factory must be distinct")
    return errors


def check_executables(bundle: dict, scope: dict) -> list[str]:
    errors = []
    profile = bundle["profile"]
    if bundle["guardWasmHash"] not in scope["migration_wasm"]:
        errors.append("migration executable digest is not the admitted build")
    for side, vault in (("source", profile["vault"]),
                        ("destination", bundle["migration"]["destination"])):
        if vault["wasm_hash"] not in scope["vault_wasm"]:
            errors.append(f"{side} vault executable is not admitted")
    for key in ("router", "factory"):
        if (profile[key]["address"], profile[key]["wasm_hash"]) not in scope[key]:
            errors.append(f"{key} identity or executable is not admitted")
    return errors


def check_deployment_scope(bundle: dict) -> list[str]:
    errors = []
    profile = bundle["profile"]
    if bundle["environment"] != "testnet" or bundle["networkPassphrase"] != routes.TESTNET_PASSPHRASE:
        errors.append("only Stellar testnet profiles are admitted")
    if profile["network_id"] != hashlib.sha256(routes.TESTNET_PASSPHRASE.encode()).hexdigest():
        errors.append("network_id is not the testnet network ID")
    if (profile["schema"], profile["max_seconds"], profile["max_ledgers"]) != (1, 300, 64):
        errors.append("schema and deadline limits must be 1, 300 seconds and 64 ledgers")
    if identity.profile_hash(bundle) != bundle["profileHash"]:
        errors.append("profileHash does not match the planned profile fields")
    return errors


def admit(bundle: dict, operations: dict, scope: dict) -> dict:
    """Evaluate one candidate bundle against every checklist item."""
    checks: dict[str, list[str]] = {}
    pending: list[str] = []
    try:
        checks["supportedAssets"] = check_assets(bundle, scope)
        checks["separateVaults"] = check_vaults(bundle)
        checks["pinnedExecutables"] = check_executables(bundle, scope)
        checks["deploymentScope"] = check_deployment_scope(bundle)
        # A plan has no transactions yet; only contradictions of recorded ones fail.
        checks["testnetEvidence"], pending = routes.check_entry(bundle, operations)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        checks["wellFormed"] = [f"malformed candidate ({type(error).__name__}: {error})"]

    if any(checks.values()):
        status = REJECTED
    else:
        status = EVIDENCE_PENDING if pending else ELIGIBLE
    return {"status": status, "checks": checks, "pendingEvidence": pending}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=routes.DEFAULT_ROUTES_PATH,
                        help="Candidate bundles and operations")
    args = parser.parse_args()

    scope = admitted_scope(json.loads(routes.DEFAULT_ROUTES_PATH.read_text(encoding="utf-8")))
    candidate = json.loads(args.file.read_text(encoding="utf-8"))
    bundles = candidate.get("bundles") or []
    if not bundles:
        print("No candidate bundles found.", file=sys.stderr)
        return 1
    results = [{"epoch": b.get("epoch") if isinstance(b, dict) else None,
                **admit(b, candidate.get("operations") or {}, scope)} for b in bundles]
    print(json.dumps(results, indent=2))
    return 0 if all(result["status"] == ELIGIBLE for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
