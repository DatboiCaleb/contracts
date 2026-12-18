#!/usr/bin/env python3
"""Derive the vault-order/output-token route matrix from committed testnet evidence.

`evidence/testnet-position-routes.json` records the profiles that were actually
deployed. This check turns each profile into one matrix row keyed by

    (vault asset order, output token)

and compares the rendered rows with the table committed in
`docs/POSITION_ROUTES.md`, so the document cannot drift from the evidence.
Combinations that the evidence does not cover are rendered explicitly as
"not reproduced" instead of being dropped or inferred from the existing rows.

Run with `--write` to regenerate the table between the markers.
"""
import itertools
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/testnet-position-routes.json"
DOC = ROOT / "docs/POSITION_ROUTES.md"
START = "<!-- route-matrix:start -->"
END = "<!-- route-matrix:end -->"
# Output tokens a strategy-free vault may redeem into. Derived from the tokens
# committed with the bundles, so a new asset cannot appear only in the document.
HEADER = (
    "| Vault asset order (positional) | Output token | Conversion pairs | Route | Committed bundle |\n"
    "| --- | --- | ---: | --- | --- |"
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def token_symbols(bundles):
    """Map every committed token address to its symbol, rejecting conflicts."""
    symbols = {}
    for bundle in bundles:
        for token in bundle["tokens"]:
            known = symbols.setdefault(token["address"], token["symbol"])
            check(known == token["symbol"], f"Token {token['address']} is both {known} and {token['symbol']}")
    return symbols


def check_profile(bundle, symbols):
    """Validate one committed profile and return (vault order, output, routes)."""
    profile = bundle["profile"]
    settlement = profile["settlement"]
    check(settlement in symbols, f"{bundle['epoch']}: settlement {settlement} is not a committed token")
    check(profile["assets"], f"{bundle['epoch']}: profile has no assets")
    order, routes, pairs = [], [], []
    for index, route in enumerate(profile["assets"]):
        asset = route["asset"]
        check(asset in symbols, f"{bundle['epoch']}: asset {asset} is not a committed token")
        order.append(symbols[asset])
        pair = route["pair"]
        if asset == settlement:
            check(pair is None, f"{bundle['epoch']}: settlement route {index} carries a direct pair")
            routes.append(f"{symbols[asset]} direct (no swap)")
        else:
            check(pair is not None, f"{bundle['epoch']}: asset {index} ({symbols[asset]}) needs a conversion pair")
            check(pair.get("address"), f"{bundle['epoch']}: pair for {symbols[asset]} has no address")
            check(pair.get("wasm_hash"), f"{bundle['epoch']}: pair for {symbols[asset]} has no wasm hash")
            pairs.append(pair["address"])
            routes.append(f"{symbols[asset]}\u2192{symbols[settlement]} via {pair['address']}")
    check(len(pairs) == len(set(pairs)), f"{bundle['epoch']}: duplicate conversion pair in one profile")
    check(len(order) <= 2, f"{bundle['epoch']}: guard profiles hold at most two assets")
    return tuple(order), symbols[settlement], routes, len(pairs)


def matrix(evidence):
    """Return one row per (vault asset order, output token) combination."""
    bundles = evidence["bundles"]
    check(bundles, "No committed bundles")
    symbols = token_symbols(bundles)
    outputs = sorted(set(symbols.values()))
    committed, orders = {}, []
    for bundle in bundles:
        order, output, routes, pairs = check_profile(bundle, symbols)
        if order not in orders:
            orders.append(order)
        key = (order, output)
        check(key not in committed, f"{bundle['epoch']}: duplicate combination {key}")
        committed[key] = {
            "pairs": pairs,
            "route": "; ".join(routes),
            "bundle": bundle["epoch"],
        }
    rows = []
    for order, output in itertools.product(orders, outputs):
        observed = committed.get((order, output))
        if observed:
            check(observed["pairs"] == len([asset for asset in order if asset != output]),
                  f"{observed['bundle']}: conversion pair count disagrees with the asset order")
            rows.append({"order": order, "output": output, **observed})
            continue
        # Not observed: derive only what the guard requires, never a route or an address.
        swaps = [asset for asset in order if asset != output]
        route = " and ".join(f"{asset}\u2192{output}" for asset in swaps) if swaps else f"{output} direct (no swap)"
        rows.append({"order": order, "output": output, "pairs": len(swaps), "route": f"{route} (not deployed)", "bundle": "not reproduced"})
    check(len(rows) >= len(committed), "Matrix lost a committed combination")
    return rows


def render(rows):
    lines = [HEADER]
    for row in rows:
        lines.append(
            "| {order} | {output} | {pairs} | {route} | {bundle} |".format(
                order=", ".join(row["order"]), output=row["output"], pairs=row["pairs"],
                route=row["route"], bundle=row["bundle"],
            )
        )
    return "\n".join(lines)


def committed_table(doc):
    check(START in doc and END in doc, "docs/POSITION_ROUTES.md is missing the route matrix markers")
    return doc.split(START, 1)[1].split(END, 1)[0].strip("\n")


def compare(doc, rows):
    expected = render(rows)
    actual = committed_table(doc)
    if actual != expected:
        raise ValueError("docs/POSITION_ROUTES.md route matrix differs from the evidence; run --write\n" f"expected:\n{expected}\nactual:\n{actual}")


def write(doc, rows):
    head, rest = doc.split(START, 1)
    tail = rest.split(END, 1)[1]
    return f"{head}{START}\n{render(rows)}\n{END}{tail}"


def main(write_doc=False):
    rows = matrix(json.loads(EVIDENCE.read_text()))
    if write_doc:
        DOC.write_text(write(DOC.read_text(), rows))
    compare(DOC.read_text(), rows)
    committed = [row for row in rows if row["bundle"] != "not reproduced"]
    uncovered = [row for row in rows if row["bundle"] == "not reproduced"]
    print(
        f"PASS: {len(committed)} committed profiles cover {len(committed)} of {len(rows)} "
        f"vault-order/output-token combinations; {len(uncovered)} combination(s) have no committed deployment"
    )


if __name__ == "__main__":
    try:
        main(write_doc="--write" in sys.argv[1:])
    except ValueError as error:
        sys.exit(f"FAIL: {error}")
