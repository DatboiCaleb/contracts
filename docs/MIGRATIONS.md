# Immutable partial vault migration

`migration/` is a separate executable from `guard/`. The original withdrawal artifact is unchanged. The migration WASM SHA-256 is `849e722114e5d48c3f4768590e3d6636045da8f5d3877aaafe71add36f834f6c`; both enabled testnet migration profiles use it. Their addresses, exact source/destination pins and deployment transactions are in [testnet-migration-routes.json](../evidence/testnet-migration-routes.json) and the backend SDK registry.

## Profile and intent

A profile fixes the source withdrawal route, destination vault and up to two destination assets/direct conversion pairs. Source and destination must differ. Both vaults must have the exact configured strategy-free asset sets. Assets are SACs and every external executable/pair identity is checked before and after execution. The current code does not approve strategy-bearing or queued vaults.

The migration intent wraps the existing source-share and withdrawal/conversion conditions. It adds exact intermediary-token conversion inputs, positive per-asset deposit minima and a positive minimum destination-share receipt. Network, guard, profile, owner/recipient, expiry and intent ID are bound into authorization and replay protection. Only the owner receives the result.

## Execution and invariants

1. Snapshot owner/guard balances, including both share tokens and every tracked underlying/intermediary/destination asset. Reserve the bounded replay marker.
2. Collect exactly the authorized source shares. Withdraw and convert the actual newly released assets into the intermediary token using the existing source route checks.
3. Spend only the reviewed conversion inputs, never pre-existing guard donations. Check actual input/output deltas against router results and deposit floors.
4. Derive exact deposit transfers using the pinned strategy-free vault's proportional arithmetic, including upward rounding for non-enforced assets. Authorize only these exact nested transfers. Execute the deposit and verify actual asset consumption.
5. Measure newly minted destination shares, require the signed destination minimum and transfer only that delta to the owner.
6. Refund every residual tracked token. Require all guard baselines restored, exact source-share spending, exact destination-share delivery and owner token deltas equal to the recorded refunds. Recheck dependencies and emit the migration receipt.

There are no approvals, mutable registries, upgrades, pause, fee collection or sweeping methods. Failed conditions propagate to the root invocation and revert action state. Network fees/source sequence can still be consumed. A migration preserves the source remainder; it does not create another cosmetic deposit position.

## Route admission checklist

Apply this to every new migration profile. It does not enable a route or widen what the executable accepts: admission is limited to testnet and to the assets, pairs, router, factory and executables already in [testnet-migration-routes.json](../evidence/testnet-migration-routes.json). Anything outside that set is a separate, reviewed scope change.

Planning, signed review and committed evidence are separate stages with separate artifacts. None stands in for another.

**Stage 1: migration planning** (a candidate file with the layout of the route evidence)

- [ ] Supported source assets: one or two distinct admitted SACs, each listed in `tokens`; a direct admitted pair for every asset except the settlement token.
- [ ] Supported destination assets: the same rules.
- [ ] Separate vaults: the source and destination vaults differ, and neither is the router, factory or migration executable.
- [ ] Pinned executables: the migration WASM digest, both vault digests, router, factory and pairs match admitted pins.
- [ ] No scope expansion: testnet passphrase and network ID, schema 1, 300 seconds, 64 ledgers, and a `profileHash` that matches the planned fields.

**Stage 2: signed review** (a person's approval, recorded outside the candidate file)

- [ ] A maintainer approves the exact `profileHash`. The `reviewed` flag in a bundle is not that approval.

**Stage 3: committed migration evidence** (what the ledger recorded)

- [ ] The upload and deployment transactions have a hash and ledger, and their return values match the executable digest and contract ID.
- [ ] The new epoch and its (source, destination) pair are added to `EXPECTED_ROUTES` in [check_migration_routes.py](../scripts/check_migration_routes.py).
- [ ] The evidence is reproducible offline with the commands below.

`python3 -B scripts/check_route_admission.py --file <candidate.json>` checks stages 1 and 3 and reports each bundle as `rejected`, `evidence-pending` (a sound plan with no transactions yet; omit `guard` until it is deployed) or `eligible-for-review`. It exits non-zero unless every bundle is eligible, and it cannot check stage 2. Without `--file` it checks the committed profiles. Synthetic passing and failing candidates are in [test_route_admission.py](../scripts/test_route_admission.py): run `python3 -B -m unittest discover -s scripts -p test_route_admission.py`.

## ABI and receipts

The root is `execute_migration(MigrationIntent)`, with an independently generated SDK specification. The profile hash encodes `MigrationProfile`; it must not be replaced with the source `RouteProfile` hash. Receipt fields include the source share spend, internal settlement quantity, destination identity/shares, deposits, conversions, ordered refund assets/amounts, intent/profile hashes and ledger/time.

`python3 -B scripts/check_abi_shapes.py` compares the guard and migration type definitions. Shared types must match exactly in field names, types, order and error codes. The reviewed differences are the guard-only `ExitReceipt`, the migration-only `MigrationReceipt`, `MigrationProfile` and `MigrationIntent`, and the extra `DepositMismatch` 1016 error. Any other field, type or code change fails, and so does a change to the shared receipt fields. The check also decodes the committed public vectors in [host-fixture.json](../evidence/host-fixture.json) and fails if their fields or value kinds differ from the declared guard types. It reads sources and committed vectors only; it does not read the compiled WASM specification, and a deliberate contract-surface change must be recorded separately, not made by editing the reviewed lists to pass.

The internal settlement quantity is not the wallet payout. Consumers must show destination shares and refunds and verify the receipt against the actual root method, profile and signed intent.

## Verification

`./scripts/build-guard.sh` builds both executables with the pinned CLI and lock. `cargo test --workspace --locked` runs the original thirteen withdrawal cases and six migration cases against actual compiled upstream WASM with strict execution authorization. Migration cases exercise one/two-asset destinations, two conversion legs, partial source spending, donated balances, refunds, replay, the exact destination-share floor and a one-unit larger signed minimum on fresh deterministic fixtures, destination-floor full-state rollback, absent authority, expiry, excessive conversion input, changed destination code/strategies, malformed vectors and wrong recipient.

Artifact verification reproduces the original withdrawal hash and both migration profile pins. The frontend's genuine Freighter acceptance records both migration directions and exact observed source/destination/refund balance deltas. The separate signed testnet rollback helper verifies failure at the destination minimum and compares all non-account footprint values. These engineering results do not constitute an independent security audit or mainnet approval.

## Worked example: intermediary, deposit and refund totals

[migration-example.json](examples/migration-example.json) is a synthetic example. It is not a ledger observation, a migration plan, a signed review or committed migration evidence. All amounts are integers in the smallest indivisible unit of the named token. The profile has source assets `A` and `S`, intermediary (settlement) token `S`, and destination assets `S` and `B`. The refund order is the source assets, then the settlement token if it is not already listed, then any destination-only asset, so it is `A`, `S`, `B`.

| Quantity | Amount | Denomination | Field |
| --- | ---: | --- | --- |
| Source shares spent | 2,000,000 | `SRC` shares | signed `exit.shares`, receipt `shares_spent` |
| Source withdrawal, asset `A` | 1,000,000 | `A` | receipt `withdrawn[0]` |
| Source withdrawal, asset `S` | 400,000 | `S` | receipt `withdrawn[1]` |
| `A` swapped into the intermediary token | 950,000 | `S` | receipt `swapped_out[0]` |
| Internal settlement quantity (400,000 + 950,000) | 1,350,000 | `S` | receipt `received`; floor is signed `exit.min_receive` (1,300,000) |
| Intermediary token spent to convert into `B` | 300,000 | `S` | signed `convert_inputs[1]` |
| `B` obtained by conversion | 290,000 | `B` | receipt `converted[1]`; floor is signed `min_deposit[1]` (250,000) |
| Deposited, destination asset 0 | 1,000,000 | `S` | receipt `deposited[0]` |
| Deposited, destination asset 1 | 290,000 | `B` | receipt `deposited[1]` |
| Destination shares minted and delivered | 1,200,000 | `DST` shares | receipt `destination_shares`; floor is signed `min_destination_shares` (1,000,000) |
| Refund of `A` | 0 | `A` | receipt `refunds[0]` |
| Refund of `S` (1,350,000 - 300,000 - 1,000,000) | 50,000 | `S` | receipt `refunds[1]` |
| Refund of `B` (290,000 - 290,000) | 0 | `B` | receipt `refunds[2]` |

The vault deposits proportionally, so `B` is the limiting asset and the unused 50,000 `S` is refunded rather than kept by the migration executable. The owner's net change is -2,000,000 `SRC`, +1,200,000 `DST` and +50,000 `S`. The settlement quantity 1,350,000 is an internal total; the owner never receives it as a payout. Donations already held by the executable are excluded from every field.

Reproduce the reconciliation with `python3 -B scripts/check_migration_example.py` and its failure cases with `python3 -B -m unittest discover -s scripts -p test_migration_example.py`. They check the arithmetic, that each named field exists in `MigrationReceipt`, and that these amounts appear in this table. They do not run the contract; the real executable is exercised by `partial_migrations_preserve_remainders_and_refund_every_asset` in [migrations.rs](../fixtures/src/tests/migrations.rs).

## Event evidence versus verified return data

The root return value of `execute_migration` is the `MigrationReceipt`. The executable emits the same receipt as the data of a contract event whose first topic is the symbol `migrate_v1`, immediately before returning it.

- The return value is verified data only when the transaction invoked the pinned migration contract's `execute_migration` as its root call, the contract ID and executable hash match the deployment pins, and the decoded `MigrationReceipt` carries the signed intent's `intent_id`, `intent_hash` and `profile_hash`. An unsigned or differently routed transaction that returns a similar value proves nothing about a migration.
- An event counts as migration evidence only when it is a contract event emitted by that same pinned contract ID, its first topic is `migrate_v1`, and its data decodes as `MigrationReceipt` with the expected intent. A topic name alone is not evidence, because any contract can publish the same symbol. Diagnostic output is not a receipt.
- When both are available they must be equal. A mismatch means one was decoded against the wrong specification or the transaction is not the expected one, and neither is to be shown as a result.
- A successful status alone does not say how much moved. Do not infer deposits, refunds or destination shares from status, from the signed minimums or from `received`. Take them from the verified receipt, and cross-check against the owner's actual balance deltas, which the executable also requires to equal the recorded refunds and destination shares before it returns.
- A failed invocation has no receipt. Do not construct one from the signed intent.

Migration planning (what was proposed), a signed review (what a person approved) and committed migration evidence (what the ledger recorded) are separate artifacts. A receipt belongs only to the third.

## Failures that leave positions unchanged

Any failed condition fails the root invocation, which reverts all contract state, balances and the replay marker. The owner's source and destination positions are then exactly as before. The expected failures fall into two groups, both leaving positions unchanged.

**Planning and validation failures** happen before the replay marker is written or any share moves:

| Error | Code | Typical cause |
| --- | ---: | --- |
| `BadSchema` | 1001 | Wrong schema, vector lengths that do not match the profile, or a non-positive destination minimum |
| `WrongDomain` | 1002 | Wrong network, guard address or profile hash |
| `Expired` | 1003 | Current time or ledger has reached the exclusive deadline |
| `DeadlineTooFar` | 1004 | Deadline beyond the profile's time or ledger window; the replay-marker lifetime check can also raise it after the marker is reserved, and that also reverts in full |
| `BadAmount` | 1005 | Non-positive shares or minimum, or a minimum that breaks the settlement/non-settlement rule |
| `UnsupportedRecipient`, `UnsupportedIdentity` | 1006, 1015 | Recipient is not the owner, or the owner is a protocol address |
| `AlreadyExecuted` | 1008 | The intent ID is already reserved |
| `DependencyChanged` | 1007 | A pinned executable, pair or strategy configuration differs from the profile |
| `InsufficientShares` | 1009 | The owner holds fewer source shares than the intent spends |

A missing owner authorization also fails here, in the host rather than with a contract error code.

**Signed-minimum and post-condition failures** happen after shares have moved and swaps have run, and are reverted in full: `WithdrawalMismatch` 1010, `SwapMismatch` 1011, `OutcomeBelowMinimum` 1012 for `min_receive` or `min_destination_shares`, `UnexpectedBalance` 1013, `Arithmetic` 1014 for checked-arithmetic overflow, and `DepositMismatch` 1016. The deposit-stage `BadAmount` for conversion inputs and deposit floors is also raised late and also reverts in full. Because the marker reverts too, the same intent ID can be executed after a rolled-back attempt once the signed minimum is satisfiable; `destination_minimum_failure_reverts_every_ledger_entry` in [migrations.rs](../fixtures/src/tests/migrations.rs) demonstrates this.

**Not reverted** by either group: the network fee and the source account's sequence number. A failed transaction can still consume both, so a failure must be reported as "positions unchanged, fee possibly charged", never as free.

Rollback fixture reference: the host test above compares the full ledger before and after the `1012` failure, and [testnet-migration-rollback.json](../evidence/testnet-migration-rollback.json) records the signed testnet attempt, with error `1012` and `everyEntryEqual` over all 31 non-account footprint values. Neither is an independent audit.
