# Exit intent ABI example

`ExitIntent` is what a client signs and what the guard decodes. The struct has
no asset names: the per-asset vectors are positional, so an independent client
has to keep the same order the profile used when it built the route. This page
records that binding with one real vector instead of a schema description.

## The two-underlying shape

The exit takes shares out of the vault, and the vault returns one amount per
route. A route whose asset is already the settlement token carries no pair; a
route whose asset has to be converted carries exactly one direct pair. The
fixture with two non-settlement underlyings therefore produces an intent with
two positive withdrawal minima, two positive swap minima, and two pairs in the
profile, which is the widest shape the guard accepts.

The example below is not hand-written. It is decoded from `intent_xdr_hex` in
[host-fixture.json](../evidence/host-fixture.json), the public vector the
fixture suite emits while executing the compiled guard, and the pair column is
read from the matching `profile_xdr_hex`. `python3 -B
scripts/check_exit_intent_example.py --write` regenerates it; running the script
without `--write` fails if the document and the vector disagree.

## How the positions bind

- `min_withdraw[i]` is the minimum amount of `profile.assets[i].asset` the vault
  must return for route `i`.
- `min_swap[i]` is the minimum settlement amount route `i` must produce. For a
  route whose asset is the settlement token the value is `0`, because nothing is
  converted; every other route needs a positive value, and the guard rejects the
  intent with `BadAmount` when a converted route signs zero.
- `profile_hash` pins the route the positions refer to. A client that reorders
  its own copy of the assets signs a different intent than the one it simulates,
  and the guard rejects it: the hash is computed over the profile in its signed
  order, so positions cannot be reinterpreted after signing.
- The vectors must be the same length as `profile.assets`; `BadSchema` fires
  otherwise. That length check is what makes an omitted asset a hard error
  rather than a silently smaller exit.

<!-- intent-example:start -->

Decoded from `intent_xdr_hex` in [host-fixture.json](../evidence/host-fixture.json),
the vector the fixture suite writes while running the compiled guard:

```json
{
  "guard": "contract:c2d19c159e597830b2d18295722149411a1710c8ad9cdb015a4d7cac3d54c8d7",
  "intent_id": "0707070707070707070707070707070707070707070707070707070707070707",
  "min_receive": 1,
  "min_swap": [
    1,
    1
  ],
  "min_withdraw": [
    1,
    1
  ],
  "network_id": "0000000000000000000000000000000000000000000000000000000000000000",
  "owner": "contract:0000000000000000000000000000000000000000000000000000000000000002",
  "profile_hash": "685da37bd958dad174d23e37b6d74549043df3f0cbc5735106a936eec86c7bb2",
  "recipient": "contract:0000000000000000000000000000000000000000000000000000000000000002",
  "schema": 1,
  "shares": 1000000000,
  "valid_before_ledger": 124,
  "valid_before_time": 1120
}
```

| index | `profile.assets[i]` | `min_withdraw[i]` | `min_swap[i]` | pair | what the guard does |
| ---: | --- | ---: | ---: | --- | --- |
| 0 | `contract:692c360a04a982db02db346a106cbf008ad9e058c384bdaaf77bc0c48799b3a4` | 1 | 1 | `contract:981a6ce176706d05ae858b8d9c794e0cf4a715deb4500b2f2c6a11d101dbf33c` | converted into the settlement token |
| 1 | `contract:8011bbf4cdf04e5bc6ac886935b99aa4b2c0cabde133f9d7fb3e656799f0a896` | 1 | 1 | `contract:9c74720908493975fe2f34cdd72cfb471e08942783d73f239fcb73d5094caa24` | converted into the settlement token |

<!-- intent-example:end -->

## Encoding notes

`#[contracttype]` structs encode as an XDR `ScVal` map, and the keys are sorted,
so the wire order is not the declaration order in `guard/src/types.rs`. A client
must key by field name (or use the generated bindings) and must not assume the
map arrives in declaration order. The decoded key order above is checked against
the declared fields on every run, which is also what catches a field added to the
struct without regenerating this example.

The committed vector is a host fixture: `soroban-env-host` running the compiled
guard against a mock host, not a signed testnet transaction. It proves encoding
agreement between the Rust type definitions, the fixture suite and this
document; it does not prove anything about network execution, and
[EVIDENCE.md](EVIDENCE.md) keeps that distinction.

## Regenerating and comparing against the spec

```
cargo test -p mierkhat-fixtures cross_language_vectors_and_host_resource_observation
MIERKHAT_REGENERATE_HOST_FIXTURE=1 cargo test -p mierkhat-fixtures cross_language_vectors_and_host_resource_observation
python3 -B scripts/check_exit_intent_example.py
python3 -B scripts/check_abi_shapes.py
```

The first run writes `.tooling/host-fixture.json`; the second, with the
environment variable set, rewrites the committed `evidence/host-fixture.json`
from the compiled guard. `scripts/check_abi_shapes.py` is the cross-language
check: it compares the guard and migration type declarations and the value kinds
in the committed vectors. This page adds what that check cannot see, namely that
the decoded values themselves line up with the route order and with this
document. A contract-surface change is recorded as a reviewed ABI change in
[MIGRATIONS.md](MIGRATIONS.md), not absorbed by regenerating this example.
