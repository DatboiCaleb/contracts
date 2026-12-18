# Withdrawal receipt reference

Source of truth: `guard/src/types.rs` (`ExitReceipt`). The guard emits this struct as the data of the `exit_v1` event and returns it from `execute_exit`. Independent clients must encode and decode the same field names, types and order.

This sheet is checked against `guard/src/types.rs` and the committed public receipt vector in `evidence/host-fixture.json` (`receipt_xdr_hex`) via `python3 -B scripts/check_abi_shapes.py`. The contract surface is unchanged; any incompatible change must be recorded separately rather than silently made here.

## Fields

| Field | Type | Units / meaning |
| --- | --- | --- |
| `intent_id` | `BytesN<32>` | Signed intent identity. Replay key for `Key::Used(owner, intent_id)`. |
| `intent_hash` | `BytesN<32>` | SHA-256 over the XDR encoding of `ExitIntent`. |
| `profile_hash` | `BytesN<32>` | SHA-256 over the XDR encoding of the pinned `RouteProfile` (`Digest`). |
| `owner` | `Address` | Owner and recipient (recipient must equal owner). |
| `shares_spent` | `i128` | Vault share units redeemed. Equals the signed `ExitIntent.shares`. |
| `received` | `i128` | Settlement asset, smallest indivisible units. New settlement delivered to the owner. At least signed `min_receive`. |
| `withdrawn` | `Vec<i128>` | Underlying assets, smallest indivisible units. Vector indexed by `RouteProfile.assets` order. |
| `swapped_out` | `Vec<i128>` | Settlement asset, smallest indivisible units. Swap output per asset, same indexing; `0` for the settlement asset. |
| `ledger` | `u32` | Ledger sequence at execution. |
| `timestamp` | `u64` | Ledger timestamp at execution, seconds. |

## Asset indexing

`withdrawn[i]`, `swapped_out[i]`, and the signed `ExitIntent.min_withdraw[i]` and `min_swap[i]` all correspond to `RouteProfile.assets[i]` and the vault's asset order. A vector length mismatch is `BadSchema`. For an asset equal to the settlement, `min_swap[i]` must be `0` and `swapped_out[i]` is `0`; for a non-settlement asset, `min_swap[i]` must be positive.

## Hashes

- `intent_hash` is computed from the full signed `ExitIntent`.
- `profile_hash` is the stored profile digest and must equal the signed `ExitIntent.profile_hash`.
- `intent_id` is part of the signed intent and is not a hash of the whole intent.

## Event

The guard publishes the receipt as the data of a contract event whose first topic is the symbol `exit_v1`, immediately before returning it. The return value and the event data must agree.

## Units

All amount fields are raw integers in the smallest indivisible unit of the named token. No decimal scaling is applied by the contract. Share fields use vault share units.

## Worked example (synthetic)

All amounts are integers in the smallest indivisible unit of the named token.

| Quantity | Amount | Denomination | Field |
| --- | ---: | --- | --- |
| Shares spent | 2,000,000 | `VAULT` shares | `shares_spent` |
| Withdrawal, asset `A` | 1,000,000 | `A` | `withdrawn[0]` |
| Withdrawal, asset `S` | 400,000 | `S` | `withdrawn[1]` |
| `A` swapped into settlement | 950,000 | `S` | `swapped_out[0]` |
| Internal settlement quantity (400,000 + 950,000) | 1,350,000 | `S` | `received`; floor is signed `min_receive` (1,300,000) |
| Swap floor for `A` | 900,000 | `S` | signed `min_swap[0]` |
| Settlement asset is not swapped | 0 | `S` | `swapped_out[1]` |
| Ledger | 123,456 | ledger sequence | `ledger` |
| Timestamp | 1,700,000,000 | seconds | `timestamp` |
