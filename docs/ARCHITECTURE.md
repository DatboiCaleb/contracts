# Contract architecture

The constructor pins a strategy-free DeFindex vault, ordered SAC assets, settlement token, Soroswap router/factory and direct pair executables. There are one or two assets and at most two direct swaps. An underlying already equal to settlement needs no pair. Different profiles require separate review and evidence.

`execute_exit` binds the profile/network domain, owner/recipient, exact shares, per-asset withdrawal/conversion bounds, total settlement minimum, intent identity and exclusive time/ledger deadlines. The owner authenticates the complete arguments. There is no administrator, upgrade, arbitrary call, sweep, approval or pause entry point.

The guard temporarily holds exactly the redeemed shares, receives the withdrawal, authorizes only required nested calls and sends only the new settlement delta to the owner. Executable and vault/pair identities are checked. Existing owner underlying balances and guard donations cannot make up a signed minimum shortfall.

## Exit lifecycle: validation, withdrawal, settlement and rollback

`execute_exit` is one call, but it runs in four phases a reader has to keep
apart: checks that only read, the replay-marker write, the asset-moving calls,
and post-checks that either confirm the balances or abort the transaction.
Everything the caller signed is bound before a token moves, so a rejected intent
never reaches the vault, the router or the pairs.

```mermaid
flowchart TD
    P["off-chain: build ExitIntent, simulate, sign"] --> V1{"phase 1: intent gates, auth, pins, snapshot"}
    V1 -- "fail" --> R1["revert: BadSchema, WrongDomain, UnsupportedRecipient, UnsupportedIdentity, Expired, DeadlineTooFar, BadAmount, AlreadyExecuted, InsufficientShares"]
    V1 -- "pass" --> M1["phase 2: write replay marker, extend its TTL"]
    M1 -- "TTL too long" --> R2["revert: DeadlineTooFar"]
    M1 --> A1["phase 3: transfer shares owner to guard"]
    A1 --> A2["withdraw shares from the vault"]
    A2 --> A3["measure every withdrawn asset"]
    A3 --> A4{"one direct swap per non-settlement asset"}
    A4 -- "wrong amount or short" --> R3["revert: SwapMismatch, and every earlier ledger change with it"]
    A4 -- "ok" --> A5{"final minimum met"}
    A5 -- "short" --> R4["revert: OutcomeBelowMinimum"]
    A5 -- "ok" --> A6["transfer the settlement delta to the owner"]
    A6 --> C1{"phase 4: balance post-checks, dependency re-read"}
    C1 -- "drift" --> R5["revert: UnexpectedBalance, WithdrawalMismatch, DependencyChanged"]
    C1 -- "clean" --> S1["write ExitReceipt and exit_v1 event"]
    S1 --> S2["transaction commits: receipt is valid"]
```

### Invocation and authorization: a confirmed testnet exit

The outer call is `guard.execute_exit(intent)`. The owner authorizes that exact
call and intent; in the executable fixture, the owner's authorization tree
contains one nested authorization for the vault share-token transfer from the
owner to the guard. It does **not** authorize the later asset conversion. For
each non-settlement asset, the guard instead delegates one precise nested token
transfer to the router: that asset's
`transfer(guard, pinned_pair, measured_amount)`. The guard does not give the
router general authority, and neither authorization is an allowance.

In the diagram, those authorization scopes are the ones enforced by
`execute_exit` and exercised by the strict-auth host fixture; the quantities
are from the separate successful public testnet execution below.

```mermaid
sequenceDiagram
    actor O as Owner
    participant G as Guard
    participant V as Vault / share token
    participant A as MKA token
    participant B as MKB token
    participant R as Soroswap router
    participant PA as MKA/MKOUT pair
    participant PB as MKB/MKOUT pair
    participant S as MKOUT token

    O->>G: execute_exit(intent)
    Note over O,G: Owner authorizes this exact intent; the fixture's owner auth tree has one child: V.transfer(O, G, 500,000,000 shares).
    G->>V: transfer(O, G, 500,000,000 shares)
    Note over G,V: This share transfer is authorized by the owner, not by guard delegation.
    G->>V: withdraw(500,000,000 shares, min_amounts, from=G)
    V->>A: transfer(V, G, 250,000,000 MKA)
    V->>B: transfer(V, G, 250,000,000 MKB)
    V-->>G: [250,000,000, 250,000,000]
    Note over V,G: Vault withdrawal consumes the guard-held shares; the vault moves its underlyings to the guard.

    G->>R: swap_exact_tokens_for_tokens(MKA, MKOUT, 250,000,000, to=G)
    Note over G,R: Guard delegates only nested A.transfer(G, PA, 250,000,000) via authorize_as_current_contract.
    R->>A: transfer(G, PA, 250,000,000)
    R->>PA: swap MKA for MKOUT
    PA->>S: transfer(PA, G, 243,744,548 MKOUT)
    S-->>G: 243,744,548 MKOUT

    G->>R: swap_exact_tokens_for_tokens(MKB, MKOUT, 250,000,000, to=G)
    Note over G,R: Guard delegates only nested B.transfer(G, PB, 250,000,000) via authorize_as_current_contract.
    R->>B: transfer(G, PB, 250,000,000)
    R->>PB: swap MKB for MKOUT
    PB->>S: transfer(PB, G, 243,744,548 MKOUT)
    S-->>G: 243,744,548 MKOUT

    G->>S: transfer(G, O, 487,489,096 MKOUT)
    S-->>O: 487,489,096 MKOUT
    Note over G,S: Guard sends the measured settlement delta to the owner; no owner authorization is reused here.
```

The amounts are raw token units (7 decimals). This successful public testnet
example is recorded in [testnet-journey.json](../evidence/testnet-journey.json):
transaction `c2c0daa727beb8ae74e8a14abea6ad124da2f2ee23905cb4e337cc6ce6ba608e`
confirmed at ledger 5,413,948. Its receipt reports `sharesSpent = 500,000,000`,
`withdrawn = [250,000,000, 250,000,000]`,
`swappedOut = [243,744,548, 243,744,548]`, and
`received = 487,489,096`. The evidence records the owner share balance changing
from 500,000,000 to zero, MKA and MKB remaining at 9,750,000,000 each, and
MKOUT increasing from 10,000,000,000 to 10,487,489,096. Thus the owner's
pre-existing underlying balances did not fund the swaps.

The authorization paths and balance assertions are independently executable
in the compiled-WASM host fixture:
`cargo test -p mierkhat-fixtures --locked composed_real_wasm_preserves_balances_and_authorization`.
Its `authorize()` helper in `fixtures/src/tests.rs` supplies exactly the owner
authorization tree shown above, while strict mock authorization is enabled;
the guard's `authorize_as_current_contract` call in `guard/src/lib.rs` supplies
the nested router transfer authorization. Follow the artifact prerequisites in
[the fixture README](../fixtures/README.md). This command exercises the host
fixture, not the public network transaction; the latter's confirmed status,
receipt, and balance snapshots are the separate evidence cited above.

Contract balance effects are distinct from transaction accounting. In the
same testnet record, native balance fell from 99,999,732,900 to 99,999,677,176
stroops, exactly the recorded 55,724-stroop network fee; the account sequence
advanced from 23,251,943,623,229,442 to 23,251,943,623,229,443. Neither is an
asset movement performed by the guard. The transaction's receipt ledger is
5,413,948; the later `afterExit` snapshot was taken at ledger 5,413,995.

### Which checks run before any asset moves

Phase 1 touches read-only state, the owner authorization and the guard's own
storage, so a failure there cannot move a token. Phase 2 writes the replay
marker and extends its TTL; that is a storage write, not an asset movement, and
it rolls back with everything else when a later phase aborts. The first
asset-moving call in the function is the share transfer out of the owner's
account; every gate below it is either a measurement of a call that already
moved assets or a condition that reverts the whole transaction.

| # | Phase | Check | Error | Asset moved before it | Coverage | Test |
| ---: | ---: | --- | --- | --- | --- | --- |
| 1 | 1 | schema is 1 and both per-asset vectors match the route length | `BadSchema` | no | exact error | `replay_deadlines_vectors_and_donations` |
| 2 | 1 | network id, guard address and profile hash bind the intent to this deployment | `WrongDomain` | no | rejection only | `signed_field_mutations_reject_and_do_not_write` |
| 3 | 1 | owner and recipient are the same address | `UnsupportedRecipient` | no | rejection only | `signed_field_mutations_reject_and_do_not_write` |
| 4 | 1 | owner is not the guard, the vault, the router or the factory | `UnsupportedIdentity` | no | no dedicated host test | none |
| 5 | 1 | both deadlines are still in the future | `Expired` | no | exact error | `exclusive_deadlines_and_expired_marker_cannot_revive_an_intent` |
| 6 | 1 | both deadlines stay inside the profile maxima | `DeadlineTooFar` | no | rejection only | `signed_field_mutations_reject_and_do_not_write` |
| 7 | 1 | shares and the total minimum are positive | `BadAmount` | no | rejection only | `signed_field_mutations_reject_and_do_not_write` |
| 8 | 1 | every signed withdrawal minimum is positive | `BadAmount` | no | no dedicated host test | none |
| 9 | 1 | a zero swap minimum only on the route whose asset is the settlement token | `BadAmount` | no | rejection only | `signed_field_mutations_reject_and_do_not_write` |
| 10 | 1 | the replay marker for this owner and intent id is unused | `AlreadyExecuted` | no | exact error | `replay_deadlines_vectors_and_donations` |
| 11 | 1 | the owner holds at least the signed shares | `InsufficientShares` | no | no dedicated host test | none |
| 12 | 2 | the marker TTL fits the host maximum | `DeadlineTooFar` | no | no dedicated host test | none |
| 13 | 3 | the guard received exactly the signed shares | `UnexpectedBalance` | yes, the share transfer | success path | `composed_real_wasm_preserves_balances_and_authorization` |
| 14 | 3 | the vault returned one amount per route | `WithdrawalMismatch` | yes, the withdrawal | rejection only | `corrupted_pair_asset_state_rolls_back_all_touched_state` |
| 15 | 3 | the guard spent all the shares it received | `UnexpectedBalance` | yes, the withdrawal | success path | `composed_real_wasm_preserves_balances_and_authorization` |
| 16 | 3 | each measured withdrawal matches the reported amount and the signed minimum | `WithdrawalMismatch` | yes, the withdrawal | no dedicated host test | none |
| 17 | 3 | each swap consumed the measured amount, returned the measured delta and met its minimum | `SwapMismatch` | yes, the swap | rejection only | `second_swap_failure_restores_full_state_and_donations_cannot_fund_minimum` |
| 18 | 3 | the settlement delta reaches the signed total minimum | `OutcomeBelowMinimum` | yes, all swaps | exact error | `final_minimum_rolls_back_every_ledger_entry_after_both_swaps` |
| 19 | 4 | the owner received exactly the settlement delta | `UnexpectedBalance` | yes, the settlement transfer | success path | `composed_real_wasm_preserves_balances_and_authorization` |
| 20 | 4 | the guard holds no shares and the owner paid exactly the signed shares | `UnexpectedBalance` | yes, all of them | success path | `composed_real_wasm_preserves_balances_and_authorization` |
| 21 | 4 | the guard holds no residue of any routed token | `UnexpectedBalance` | yes, all of them | success path | `composed_real_wasm_preserves_balances_and_authorization` |
| 22 | 4 | the owner's balances of the other routed tokens are untouched | `UnexpectedBalance` | yes, all of them | success path | `composed_real_wasm_preserves_balances_and_authorization` |

"Rejection only" means the fixture asserts that the call fails and that the
ledger is unchanged, without asserting which error fired. Rows 4, 8, 11, 12 and
16 have no dedicated host test. Those are gaps in the test suite, not gaps in
the contract: the runtime checks exist in `guard/src/lib.rs` in exactly the order
of this table.

The gate order, error names, phase numbers and coverage claims are checked
against `guard/src/lib.rs`, `guard/src/types.rs` and `fixtures/src/tests.rs` by
`python3 -B scripts/check_lifecycle_gates.py`. It fails if a gate is added,
removed or reordered, if an error name does not exist, if a named test does not
exist, and if a coverage claim does not match what the test body actually
asserts. The owner `require_auth` and the two dependency checks are part of
phases 1 and 4; they are described below rather than as separate rows here.

### When dependencies are checked

Both dependency checks call the same `check_dependencies` helper, in a separate
named function so the ordering is visible at the call sites:

| Point | Call | Runs after | Runs before | Failure |
| --- | --- | --- | --- | --- |
| Pre-execution | `pre_execution_dependencies` | owner `require_auth` | replay marker write and share transfer | `DependencyChanged`, `UnsupportedIdentity`, `BadSchema`, `WrongDomain` or `DeadlineTooFar`, with no asset moved |
| Post-execution | `post_execution_dependencies` | settlement transfer and balance assertions | receipt construction and the `exit_v1` event | same errors, with every earlier ledger change reverted |

The constructor also calls `check_dependencies` once. The helper's internal
check order and error variants are unchanged. The fixture cases whose names
start with `pre_execution_` change a pinned dependency before invocation and
assert `DependencyChanged` with a full ledger rollback. They are Soroban host
checks, not evidence about the currently deployed executable; the post-execution
path is ordered in source and checked by `scripts/check_lifecycle_gates.py`.

This refactor only names existing checks. It changes no entry point, type,
error code, authorized call, amount bound or profile hash, so it does not change
the ABI and does not require redeployment. Any later contract change must pass
`scripts/check_abi_shapes.py`, regenerate and compare the public vectors, and
publish rebuilt artifact digests and client pins as described in
[OPERATIONS.md](OPERATIONS.md) before redeployment is considered.

### When a receipt becomes valid

The receipt is built after the phase 4 post-checks and published after they
pass, so a returned `ExitReceipt` means the balances were re-read and matched,
not that the swaps merely looked plausible. It is never a promise made before
the work: `received` and `swapped_out` are measurements, `ledger` and `timestamp`
are the values the transaction executed at, and `intent_hash` and `profile_hash`
let a reader rebuild the exact arguments and deployment. A simulation result, an
`exit_v1` event seen without the transaction committing, or a receipt from
another guard instance proves nothing.

### Receipt amount units and array order

Receipt amounts are raw integer token units, not decimal-normalized values.
Format each amount with the decimals of the token named below; the guard does
not rescale between tokens. Both receipt vectors use the immutable
`profile.assets` order, including when those assets have different decimals:
index `i` always refers to `profile.assets[i]`. Intent vectors
`min_withdraw` and `min_swap` use that same order.

| Receipt field | Unit |
| --- | --- |
| `shares_spent` | Raw units of the vault share token; it is the signed `intent.shares`. |
| `withdrawn[i]` | Raw units of `profile.assets[i]`; the vault-reported amount is checked against the measured balance delta and `min_withdraw[i]`. |
| `swapped_out[i]` | Raw units of the settlement token received by swapping `profile.assets[i]`. It is `0` when that profile asset is already the settlement token and no swap is made. |
| `received` | Raw units of the settlement token: the guard's settlement balance increase during the exit, before transferring that delta to the owner. It includes direct settlement withdrawn when settlement is itself a profile asset, as well as swap outputs. |

For a reproducible real receipt, `evidence/testnet-fixture.json` records profile
order `[MKA, MKB]`, `MKOUT` settlement, and 7 decimals for each token, including
the shares. The successful receipt in `evidence/testnet-journey.json` reports
`sharesSpent: 500000000` (50 share tokens),
`withdrawn: [250000000, 250000000]` (25 MKA, then 25 MKB),
`swappedOut: [243744548, 243744548]` (24.3744548 MKOUT from MKA, then the same
from MKB), and `received: 487489096` (48.7489096 MKOUT). The fixture test
`composed_real_wasm_preserves_balances_and_authorization` exercises the same
receipt fields, verifies the vector lengths match the profile asset count, and
checks the owner's settlement balance increases by exactly `received`; the
executable builds `withdrawn` and `swapped_out` by iterating the profile assets
in order.

For a different-decimal illustration, suppose the profile order is
`[ASSET6, ASSET9]`, the share token has 7 decimals, and settlement has 8.
`shares_spent: 12345678` means 1.2345678 shares;
`withdrawn: [1234567, 123456789]` means 1.234567 ASSET6 followed by
0.123456789 ASSET9; `swapped_out: [987654321, 1234567890]` means
9.87654321 settlement from ASSET6 followed by 12.34567890 settlement from
ASSET9; and `received: 2222222211` means 22.22222211 settlement. The vector
positions do not change to sort or group amounts by decimal precision.

The testnet record also reports an actual network fee of 55,724 stroops, and
the source account sequence increases by one across the successful exit. Neither
is a receipt amount or part of the guard's balance-delta guarantee. As described
above, a failed transaction likewise does not refund its network fee or restore
its source sequence number, even though its contract state and token movements
roll back.

### What rollback does not cover

Rollback restores contract storage, the balances the guard touched and the
events it emitted. It does not restore:

- the network fee, charged for the failed attempt;
- the source account sequence number, which advanced even though the exit failed;
- ledger time and sequence, which keep moving, so a retry needs its own deadlines;
- the replay marker's TTL once a later transaction commits, which is why the marker deliberately outlives the intent validity;
- archived dependencies, which may need a separately reviewed restore transaction before a retry can be prepared;
- the liquidity and prices observed during simulation, which a retry cannot assume.

## Signed deadlines: final valid and first excluded

An `ExitIntent` carries two signed deadlines, `valid_before_ledger` and
`valid_before_time`. Both are exclusive, and both must hold. The guard checks
them against the ledger in which the transaction is applied, not against the
submitter's clock (`guard/src/lib.rs`, rows 5 and 6 above):

| Check | Condition, with `L = env.ledger().sequence()` and `T = env.ledger().timestamp()` | Error |
| --- | --- | --- |
| still valid | `L < valid_before_ledger` **and** `T < valid_before_time` | `Expired` |
| not too far ahead | `valid_before_ledger <= L + max_ledgers` **and** `valid_before_time <= T + max_seconds` | `DeadlineTooFar` |

So the final valid ledger is `valid_before_ledger - 1` and the final valid
timestamp is `valid_before_time - 1`. The deadline value itself is the first
excluded boundary. The two limits are independent, and whichever one is reached
first ends the intent. Both immutable profiles pin `max_ledgers = 64` and
`max_seconds = 300`.

### Ledger example (host test)

The host fixture starts at ledger 100, timestamp 1,000, and signs
`valid_before_ledger = 124` and `valid_before_time = 1_120`.
`signed_deadline_boundaries_final_valid_and_first_excluded` in
`fixtures/src/tests.rs` pins every boundary below. Each rejection asserts the
exact error and an unchanged ledger snapshot:

| Applied at ledger `L`, time `T` | Intent deadlines (ledger, time) | Result |
| --- | --- | --- |
| 123, 1,119 | 124, 1,120 | succeeds: final valid ledger and final valid timestamp; the receipt reports `ledger = 123`, `timestamp = 1119` |
| 124, 1,119 | 124, 1,120 | `Expired`: first excluded ledger |
| 123, 1,120 | 124, 1,120 | `Expired`: first excluded timestamp |
| 100, 1,000 | 164, 1,300 | succeeds: the furthest deadlines the profile admits (`100 + 64`, `1000 + 300`) |
| 100, 1,000 | 165, 1,120 | `DeadlineTooFar`: one ledger past `max_ledgers` |
| 100, 1,000 | 124, 1,301 | `DeadlineTooFar`: one second past `max_seconds` |

Two existing cases cover the same boundaries from the other side:
`exclusive_deadlines_and_expired_marker_cannot_revive_an_intent` signs
`valid_before_ledger = 101` and is refused with `Expired` once the ledger
reaches 101, even after the replay marker is removed. It also refuses
`valid_before_time = 1000` at time 1,000. `signed_field_mutations_reject_and_do_not_write`
rejects ledger deadlines 100 and 165 and time deadline 1,301 without writing
anything.

Reproduce with the artifacts from `fixtures/README.md` in place:

```bash
cargo test -p mierkhat-fixtures --locked signed_deadline_boundaries
```

### Wall-clock example (testnet record)

`evidence/testnet-fixture.json` records a real exit for intent `77d4e6c7…`.
Ledger timestamps are Unix seconds of the ledger close time, shown here in UTC:

| Point | Ledger | Timestamp | UTC |
| --- | ---: | ---: | --- |
| applied (`receipt.ledger`, `receipt.receipt.timestamp`) | 5,400,050 | 1,793,023,837 | 2026-10-26 14:10:37 |
| final valid | 5,400,069 | 1,793,023,936 | 2026-10-26 14:12:16 |
| first excluded (`authFixture.intent.valid_before_*`) | 5,400,070 | 1,793,023,937 | 2026-10-26 14:12:17 |

The exit committed with 20 ledgers and 100 seconds to spare, well inside the
64-ledger and 300-second maxima. Testnet closed about one ledger every
5 seconds here, so 64 ledgers is roughly 320 seconds, and the time limit
usually binds first. Do not rely on that: the guard enforces both limits.
`observedAt` (14:10:38.720Z) is when the client saw the result. It is not an
input to the contract.

### Contract deadlines versus envelope bounds, fees and sequence

The transaction in `authFixture.unsignedXdr` also carries network
preconditions: `timeBounds.maxTime = 1793023936` and
`ledgerBounds.maxLedger = 5400070`. The network treats `maxTime` as inclusive
and `maxLedger` as exclusive, so the envelope expires at exactly the same final
valid ledger and second as the signed intent. The two layers have different
effects:

- **Envelope bounds** are enforced by the network. A late envelope is refused
  as too late and never reaches the guard, so it has no contract effect.
- **Signed intent deadlines** are enforced by the guard inside an applied
  transaction. `Expired` or `DeadlineTooFar` reverts all contract state, and
  no shares, tokens, replay marker or event remain. As described under "What
  rollback does not cover", the applied transaction still pays its network fee
  and consumes its source sequence number. The recorded success above paid
  `actualFee = 581691` stroops; that fee is not a receipt amount.

Because the intent is the authorization, the envelope bounds are a convenience
for submitters and give no protection on their own. A different envelope that
carries the same signed intent is still limited by the guard's own deadline
check, and by the replay marker, whose TTL runs through `valid_before_ledger`.
A retry after the boundary needs a new intent with new deadlines.

## Atomicity and replay

A failing condition reverses all contract state, including earlier swaps. Fees and source sequence are outside that guarantee. The replay marker stays live beyond intent validity, so another envelope with the same intent cannot commit a second exit. Host tests compare touched ledger state for rollback; actual testnet evidence records independent success, minimum failure and replay rejection.

## ABI and restoration

`guard/src/types.rs` is authoritative. `AssetRoute.pair` is a bounded zero-or-one vector; the SDK's JSON transport uses a nullable pin. This avoids SDK 29 optional-UDT conversion issues. Generate client types from the CLI-built WASM, rather than editing generated types.

Archived dependencies can require a separate reviewed RestoreFootprint transaction before fresh preparation. A restore is never silently appended to an exit. Protocol-native auto-restoration can also occur. Executable checks, resource bounds and measured headroom still apply. [Release status](RELEASE_STATUS.md) distinguishes live-entry observations from pending expired-state/cold-restoration checks.

## Withdrawal receipt (`ExitReceipt`)

Source of truth: `guard/src/types.rs`. Fields: `intent_id`, `intent_hash`, `profile_hash`, `owner`, `shares_spent`, `received`, `withdrawn`, `swapped_out`, `ledger`, `timestamp`. All amounts are raw `i128` integers in the smallest indivisible unit; `withdrawn[i]` and `swapped_out[i]` are indexed by `RouteProfile.assets` order. `intent_hash` is SHA-256 over `ExitIntent` XDR and `profile_hash` is SHA-256 over `RouteProfile` XDR. The guard emits the receipt as `exit_v1` event data and returns it. See `docs/WITHDRAWAL_RECEIPT.md` for the full reference sheet.
