# Testnet vaults and redemption outputs

The deployment now has two actual strategy-free DeFindex vaults: the original MKA/MKB vault and an MKOUT vault. Both vaults can redeem into MKA and MKB, the MKOUT vault can also redeem into MKOUT, and the MKA/MKB vault has no committed profile that redeems into MKOUT; the matrix below lists all six vault-order/output-token combinations and marks the uncovered one. A separate immutable guard profile binds every deployed vault/output combination to the exact vault, router, factory, settlement asset and required direct pairs. The original guard and profile remain valid; guard WASM and ABI are unchanged.

`evidence/testnet-position-routes.json` records the actual MKA/MKB liquidity transaction, second vault deployment/seed and five additional guard deployments. Bundle fields were verified against actual testnet instances, executable hashes, metadata and on-chain profiles before both application registries were updated. The original two MKA/MKOUT and MKB/MKOUT pairs remain in use.

An output equal to an underlying asset is returned directly; the other withdrawn assets are converted into it. The single-asset MKOUT vault can return MKOUT without a swap. Neither case may spend the owner's existing token balances to satisfy the final minimum. Positions are share balances grouped by vault, not by deposit or output profile.

## Why separate output routes do not create a new position

A position is the owner's balance of one vault's share token. The guard profile has one `vault: CodePin` and no separate share-token field (`guard/src/types.rs`, `RouteProfile`). In `guard/src/lib.rs`, `execute_exit` reads and transfers shares through the token client at `p.vault.address` and calls `withdraw` on that same address. The vault address in a profile is therefore also the share-token address.

Two checked-in testnet profiles use the same MKA/MKB vault:

| Field | `positions-dual-mka-v1` | `positions-dual-mkb-v1` |
| --- | --- | --- |
| Vault and share token | `CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX` | `CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX` |
| Vault WASM hash | `e2786bd6693a117ec0d9c4acfab940d74a99687ea26e5273342adbd802a68dd9` | `e2786bd6693a117ec0d9c4acfab940d74a99687ea26e5273342adbd802a68dd9` |
| Guard contract | `CA3664JODNPNR6XR4KYRVKG7EVNLOKQ4MTJYLK6C723N3KTHI2BCJD3C` | `CCM2MM6LAJMKLXNHW3THA7Z7IYHSS3I3JL5CEDCJKBTZKTQ2C73EDDFB` |
| Profile hash | `24c9ae09590df80f59754482dda5938e7d78c455ec72ae2a5d4c9a4c439408b5` | `92c88838eb6c3c0100ebae8d3dfa919af3f43d5cbaa593a3de2b9077cf89d4d8` |
| Settlement output | MKA `CCECTMZ4PJIIHUVCUTGFVOBNJ5WA5JQSCTHJIQCXILMU2WKYWGFNJ45G` | MKB `CBNVWZ5GBPOEISLJDBIVZS5MQASTX3ZK773CGXYBB2KN42GY2YS3JL5W` |

Both profiles refer to the same share token `CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX` (the vault contract address from `evidence/testnet-position-routes.json`). The guard and profile hash differ because each output route is a separate immutable profile, but neither profile defines another vault or another share token. An exit under either profile spends shares of that vault and delivers the profile's settlement token.

`evidence/freighter-position-routes.json` links both routes back to those profile hashes and to the same owner `GAKBD3QFS4XCFEJJRCBO6BIKMZA7DUKYXA27JKS5QMDCE3UEIQCZFX2I`:

| Operation | Epoch | Profile hash | Shares spent | Output received |
| --- | --- | --- | ---: | ---: |
| `positions-dual-mka-v1` | `positions-dual-mka-v1` | `24c9ae09590df80f59754482dda5938e7d78c455ec72ae2a5d4c9a4c439408b5` | 940500 | 938842 |
| `positions-dual-mkb-v1` | `positions-dual-mkb-v1` | `92c88838eb6c3c0100ebae8d3dfa919af3f43d5cbaa593a3de2b9077cf89d4d8` | 893475 | 892379 |
| `positions-dual-mkb-v1-receipt-regression` | `positions-dual-mkb-v1` | `92c88838eb6c3c0100ebae8d3dfa919af3f43d5cbaa593a3de2b9077cf89d4d8` | 848801 | 847347 |

The two `positions-dual-mka-v1` and `positions-dual-mkb-v1` receipts spend the same vault share token because their profile hashes resolve to profiles with the same `profile.vault.address`. The regression operation also records `balanceBefore.sharesRaw = 16976025` for the same owner, but the file does not include a separate after-balance snapshot. The `onePositionPerVaultDespiteThreeOutputs: true` value is an assertion recorded in that evidence file; it was not independently observed again here.

Reproduce this offline check against the checked-in evidence and source:

```sh
python3 -B scripts/check_position_routes.py
python3 -B -m unittest discover -s scripts -p "test_position_routes.py"
```

The check verifies the two profiles share one vault and share-token address, their guards, profile hashes and settlement outputs differ, the guard source uses `p.vault.address` for share transfer and withdrawal, and each Freighter operation and receipt matches its epoch's profile hash. It performs no network requests and does not execute or deploy a contract. **Not reproduced:** live testnet state, current transaction availability, historical Horizon/Soroban RPC lookups, and on-chain balances beyond the values recorded in the checked-in JSON.

Reproduce deployment from the combined workspace with `./scripts/pnpm --filter @mierkhat/sdk exec tsx scripts/testnet-position-routes.ts`. It needs the existing dedicated testnet fixture keys in the ignored local source and actual token balances. It checkpoints public transaction hashes before submission and retains exact signed retry bytes only in the ignored private directory. An uncertain operation is reconciled using the same hash and bytes.

## Route matrix by vault asset order and output token

A profile is identified by two things: the positional vault asset order in `profile.assets`, and the output token, which is always `profile.settlement`. The order matters because `ExitIntent.min_withdraw` and `ExitIntent.min_swap` are signed as parallel vectors over that order, and because the settlement entry must be the one that carries no conversion pair.

The rule that produces the route, stated once so the rows are reproducible: an asset equal to the output token is returned directly and has `pair: null`; every other withdrawn asset is converted into the output token through exactly one direct pair, so the number of conversion pairs equals the number of vault assets that differ from the output token. Two assets with one differing gives one pair, two differing gives two pairs, and an output equal to the only asset gives none.

<!-- route-matrix:start -->
| Vault asset order (positional) | Output token | Conversion pairs | Route | Committed bundle |
| --- | --- | ---: | --- | --- |
| MKA, MKB | MKA | 1 | MKA direct (no swap); MKB→MKA via CBZZUUXYF5IXJ3E46E66IUJP3M6C6HT3I5E3LUSQKRY2W65FSKRJ5OF2 | positions-dual-mka-v1 |
| MKA, MKB | MKB | 1 | MKA→MKB via CBZZUUXYF5IXJ3E46E66IUJP3M6C6HT3I5E3LUSQKRY2W65FSKRJ5OF2; MKB direct (no swap) | positions-dual-mkb-v1 |
| MKA, MKB | MKOUT | 2 | MKA→MKOUT and MKB→MKOUT (not deployed) | not reproduced |
| MKOUT | MKA | 1 | MKOUT→MKA via CAAROB2VSLSORTRLQ7OSND5YXFYQWOI4ZYQ5VHOXHGFINZCOVHAT4FD4 | positions-mkout-mka-v1 |
| MKOUT | MKB | 1 | MKOUT→MKB via CDFKGGP5SRNNNCEAZ4ECGWAQT4O3BU3IUY65VF6QU5MYN4Z5Q7KYELZH | positions-mkout-mkb-v1 |
| MKOUT | MKOUT | 0 | MKOUT direct (no swap) | positions-mkout-mkout-v1 |
<!-- route-matrix:end -->

The row marked `not reproduced` is the combination the guard allows but that has no committed deployment: the MKA/MKB vault converting both underlyings into MKOUT needs two direct pairs (MKA/MKOUT and MKB/MKOUT), and `README.md` describes at most two direct swaps, but `evidence/testnet-position-routes.json` contains no such profile, guard deployment or liquidity transaction. The table shows it so the gap is visible, not to claim it works: treat that row as unsupported until a deployment and its hashes are committed.

Every other row is an actual guard deployment with a verified on-chain profile: five rows, one distinct immutable guard executable per row, all sharing guard WASM hash `515bcffd6ee75c51cf4ff65b054751e562a5f6ad8814cce4c9b9572942e91269`. The MKA/MKB vault therefore has two committed output routes (MKA and MKB) and the MKOUT vault has three (MKOUT, MKA, MKB), which is what the five bundles show.

Reproduce the table with `python3 -B scripts/check_position_routes.py` and its failure cases with `python3 -B -m unittest discover -s scripts -p test_position_routes.py`. The check reads the committed evidence, validates each profile (settlement route without a pair, every other asset with a distinct pair address and hash, at most two assets, no duplicate combination), regenerates the rows and fails if this section differs by one character. `--write` regenerates the block. It does not contact the network, and it does not prove the deployments still respond: it proves only that the document matches what was recorded.

These self-issued testnet assets have no monetary value. The deployment does not establish support for strategy-bearing production vaults or authorize mainnet.
