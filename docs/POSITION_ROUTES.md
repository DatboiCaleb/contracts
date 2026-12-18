# Testnet vaults and redemption outputs

The deployment now has two actual strategy-free DeFindex vaults: the original MKA/MKB vault and an MKOUT vault. Each supports MKOUT, MKA and MKB redemption outputs. A separate immutable guard profile binds every vault/output combination to the exact vault, router, factory, settlement asset and required direct pairs. The original guard and profile remain valid; guard WASM and ABI are unchanged.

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

Both profiles refer to the same share token: `CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX`, the vault contract address from `evidence/testnet-position-routes.json`. The guard and profile hash differ because each output route is a separate immutable profile, but neither profile defines another vault or another share token. An exit under either profile spends shares of that vault and delivers the profile's settlement token.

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

These self-issued testnet assets have no monetary value. The deployment does not establish support for strategy-bearing production vaults or authorize mainnet.
