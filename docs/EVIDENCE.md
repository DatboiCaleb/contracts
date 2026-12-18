# Public testnet evidence

These files contain public observations, never private keys or exact retry envelopes. They were checked against actual Stellar testnet. Later resets/entry expiry can change current availability without changing a historical observation.

| Evidence                                                                     | Observation                                                                                                                                                       |
| ---------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [testnet-position-routes.json](../evidence/testnet-position-routes.json)     | Actual second vault, direct-pair liquidity and immutable output-profile deployments                                                                               |
| [freighter-position-routes.json](../evidence/freighter-position-routes.json) | Two actual vault positions, all six output routes, genuine Freighter approvals, exact share/token balances, receipt recovery and six responsive/contrast captures |
| [testnet-fixture.json](../evidence/testnet-fixture.json)                     | Signed success, minimum error 1012 with touched-state rollback, replay error 1008 and marker TTL                                                                  |
| [testnet-journey.json](../evidence/testnet-journey.json)                     | Funding, trustlines, issuer payments, deposit, guarded exit and balance invariants                                                                                |
| [freighter-identity-change.json](../evidence/freighter-identity-change.json) | Actual account switch during a pending signing prompt, late original approval discarded, zero submissions and connected keyboard tabs                             |
| [freighter-journey.json](../evidence/freighter-journey.json)                 | Real extension approvals, receipt, separate restore and API outage retry                                                                                          |
| [testnet-recovery-matrix.json](../evidence/testnet-recovery-matrix.json)     | Four actual guarded-exit response-loss, provider-concurrency and post-send process-kill boundaries with full balance/digest checks                                |
| [restoration-readiness.json](../evidence/restoration-readiness.json)         | Actual fixed-entry TTLs and earliest expiry; explicitly waiting while entries remain live                                                                         |
| [testnet-crash-recovery.json](../evidence/testnet-crash-recovery.json)       | Durable admission, process kill, same-hash recovery and confirmation                                                                                              |
| [archive-observation.json](../evidence/archive-observation.json)             | Horizon recovery outside RPC retention                                                                                                                            |
| [testnet-resource-headroom.json](../evidence/testnet-resource-headroom.json) | Actual two-asset/two-swap metrics against network limits                                                                                                          |
| [upstream-build.json](../evidence/upstream-build.json)                       | Source commits, locks, sizes and SHA-256 provenance                                                                                                               |
| [toolchain.json](../evidence/toolchain.json)                                 | Tool pins and deployed guard hash                                                                                                                                 |

[Offline evidence checks](EVIDENCE_CHECKS.md) index tested exit routes, report migration headroom, state which network settings apply to a measurement and define restoration outcomes.

The Freighter exit hash is `295cc18416587e0551bb8f98630f593b3c13a4522c1208297ac1ff3559de6c9e`.

The restore confirmed while target entries were live; it does not prove an archived-to-live transition. Horizon lacks contract return metadata, so transaction success alone is not a decoded guard receipt. Positive tests do not replace independent security review. See [remaining gates](RELEASE_STATUS.md).

## Withdrawal tools extension

- [Two actual migration deployments](../evidence/testnet-migration-routes.json): independent immutable executable and exact source/destination profiles.
- [Official Freighter withdrawal tools](../evidence/freighter-exit-tools.json): target withdrawal, both migration directions, exact shares/refunds, responsive focus and durable notifications/restart.
- [Pending migration account change](../evidence/freighter-migration-identity-change.json): actual account switch, late approval and zero submissions.
- [Signed migration rollback](../evidence/testnet-migration-rollback.json): destination minimum error 1012 and equality of all 31 non-account footprint values.
- [Migration resource headroom](../evidence/testnet-migration-resources.json): both committed routes against current protocol limits, all ten measured limits with at least 20 percent headroom.

## Evidence status report

An artifact's presence does not establish a fresh, successful live run. `scripts/evidence_status.py` derives a read-only report from the checked-in records and never writes to `evidence/`:

```sh
python3 scripts/evidence_status.py --reference-date 2026-12-17 [--max-age-days 30] [--format json] [files...]
```

- **Evidence levels** (journey and exit-tools records): `wallet_observation` (no transaction hash), `submitted_hash` (valid hash, no outcome), `verified_outcome` (matching hash, `succeeded`/`SUCCESS`, ledger; a guarded receipt must also carry the same ledger, owner and intent hash) and `inconsistent` (listed with the failed check).
- **Advisory versus signed:** readiness, plan, watch, watch review and shared migration review sections are read-only checks. Only a confirmed guarded operation with a verified receipt is counted as a receipt.
- **Identity change:** `freighter-migration-identity-change.json` is categorized `wallet_cancellation_observation`. It is never a migration receipt; a record that lacks the switch/zero-submission assertions or carries transaction data is `incomplete_or_inconsistent`.
- **Freshness:** `--reference-date` is required (no wall clock). A record whose latest timestamp is within `--max-age-days` (default 30) is `recent`, otherwise `historical`; `recent` is not proof of a live run. Exact hashes and ledgers are echoed unchanged.

## Reproducing a read-only historical receipt check

You can verify a historical observation **without a wallet, funding, or uploading a signed envelope** by comparing four fields from the checked-in JSON records against read-only Horizon or Soroban RPC responses:

1. **Environment (`network`)**: Confirm the record targets `"Test SDF Network ; September 2015"` (never mix mainnet and testnet lookups).
2. **Transaction hash (`hash` / `transactionHash`)**:
   - Freighter exit receipt: `295cc18416587e0551bb8f98630f593b3c13a4522c1208297ac1ff3559de6c9e` ([freighter-journey.json](../evidence/freighter-journey.json))
   - Guarded integration fixture: `c5ad506f98baddd9a8d38a450d06ddd7eaf28d9a2419cae6aefd2bbe28ea14f9` ([freighter-position-routes.json](../evidence/freighter-position-routes.json))
   - Archive-only transaction outside RPC retention: `b9d0b2292c4e09e8eb22d036171491e87b8d2086bf8b265874c8d182cb9c9020` ([archive-observation.json](../evidence/archive-observation.json))
3. **Contract ID**: Compare the invoked guard contract ID (e.g. `CA42L7LDVJMI2BXBNRURXF6K6MVCTBZGND6RP5NYFEGIGWR3HTLNTT74` in [testnet-fixture.json](../evidence/testnet-fixture.json)) and `profileHash` (`34e6e0678f5f12715481a18137d811a7b4c58f65509de2bfeeeb284e1c2217ce` in [freighter-position-routes.json](../evidence/freighter-position-routes.json)).
4. **Ledger (`ledger` / `transactionLedger`)**: Compare the recorded ledger (e.g. `5419821` for `c5ad506f...`, or `162` for `b9d0b229...`).

### Reproducible local inspection

Inspect the recorded fields offline from the checked-in evidence files:

```bash
python3 -c '
import json
pos = json.load(open("evidence/freighter-position-routes.json"))["operations"]["integration-fixture-v1"]
fix = json.load(open("evidence/testnet-fixture.json"))
arc = json.load(open("evidence/archive-observation.json"))
print("integration-fixture-v1:", pos["hash"], pos["observation"]["ledger"], pos["profileHash"])
print("guard contract:", fix["bundle"]["guard"])
print("archive-observation:", arc["hash"], arc["observation"]["ledger"], arc["rpcStatus"])
'
```

To cross-check against public read-only endpoints (not reproduced offline during this documentation update):

- Query Horizon `GET https://horizon-testnet.stellar.org/transactions/<hash>` for `successful == true`, `ledger`, and `result_xdr`. Note that Horizon does not expose decoded Soroban return values (`noInventedGuardReceipt: true` in [archive-observation.json](../evidence/archive-observation.json)).
- Query Soroban RPC `getTransaction` for decoded return values only while the transaction remains within the RPC retention window; older transactions return `NOT_FOUND` on RPC and must be checked via Horizon.

## When a resource evidence sample is not comparable

Resource measurements must not be compared side-by-side when any of the following four context dimensions differ:

| Dimension | Example in checked-in evidence | Why samples are incomparable |
| --- | --- | --- |
| **Mismatched protocol** | `protocol: 29` in [testnet-resource-headroom.json](../evidence/testnet-resource-headroom.json) and [testnet-migration-resources.json](../evidence/testnet-migration-resources.json) | Protocol upgrades change instruction cost schedules, rent rates, and ledger limits. |
| **Settings ledger** | `settingsLedger: 5414123` vs `5433524` (tied to [testnet-network-settings.json](../evidence/testnet-network-settings.json)) | Network configuration upgrades between ledgers alter `tx_max_instructions`, `tx_memory_limit`, and footprint limits. |
| **Route shape** | Withdrawal `{ assets: 2, swaps: 2 }` vs migration `{ assets: 2, sourceSwaps: 2, destinationAssets: 1, destinationSwaps: 0 }` | Different asset counts, swap legs, and cross-vault transfers exercise different contract paths and footprint sizes. |
| **Host vs network context** | [host-fixture.json](../evidence/host-fixture.json) (`"kind": "strict owner mock host fixture, not a signed ledger transaction"`, `resources_debug`) vs signed testnet metrics | Local `soroban-env-host` simulations omit network/signature/fee-bump overhead and use synthetic ledger footprints. |

### Labeling incomparable rows

When tabulating resource rows across different contexts, mark non-matching rows explicitly as `INCOMPARABLE (<reason>)` rather than computing percentage deltas:

| Sample | Protocol | Settings Ledger | Route / Context | Status |
| --- | --- | --- | --- | --- |
| `testnet-resource-headroom.json` | `29` | `5414123` | Withdrawal (`assets=2, swaps=2`) | Baseline |
| `testnet-migration-resources.json[0]` | `29` | `5433524` | Migration (`assets=2, sourceSwaps=2, destAssets=1`) | `INCOMPARABLE (different settingsLedger and route shape)` |
| `host-fixture.json` | `—` | `—` | Mock host (`resources_debug`) | `INCOMPARABLE (host simulation vs signed network tx)` |

## Public evidence handling after a testnet reset

When Stellar testnet resets, previously recorded transaction hashes and contract IDs become unreachable on the new ledger, while existing historical evidence remains valid for the era in which it was captured:

1. **Keep old records immutable**: Never overwrite or delete historical `evidence/*.json` files in-place to make them appear as post-reset runs.
2. **Mark era boundaries**: Anchor every evidence file to its `network`, `checkedAt` timestamp, `ledger` / `settingsLedger`, `epoch` (e.g. `"positions-mkout-mkout-v1"` and `"integration-fixture-v1"` in [freighter-position-routes.json](../evidence/freighter-position-routes.json)), and build provenance in [upstream-build.json](../evidence/upstream-build.json) and [toolchain.json](../evidence/toolchain.json).
3. **Distinguish archived evidence from fresh validation**:
   - **Archived / pre-reset evidence**: Older `checkedAt` timestamps, pre-reset `ledger` numbers, or `rpcStatus: "NOT_FOUND"` with `outsideRpcRetention: true` (as in [archive-observation.json](../evidence/archive-observation.json)). After a full testnet reset, both RPC and Horizon for the new network will return `404` for pre-reset hashes.
   - **Fresh deployment validation**: Requires a new `checkedAt` after the reset, newly deployed contract IDs, post-reset `ledger` and `settingsLedger` values, fresh [testnet-network-settings.json](../evidence/testnet-network-settings.json), and a new signed end-to-end transaction receipt.

## Offline record validators

These commands read committed files only. They never rewrite a record or run a live test, so a pass means the record is complete and self-consistent, not that a fresh run succeeded. Each accepts `--file` to check another copy and exits non-zero with the failing field.

| Command | What must hold |
| --- | --- |
| `python3 -B scripts/check_host_provenance.py` | [host-fixture.json](../evidence/host-fixture.json) is the unchanged historical record, or a new observation carries provenance naming the generator, the pinned Rust and `soroban-sdk` versions and the fixture scope. |
| `python3 -B scripts/summarize_archive.py` | Prints the archival summary below. Fails on a mismatched observed hash, an unreadable or duplicate ledger key, or a missing timestamp. |
| `python3 -B scripts/check_recovery_matrix.py` | Case names, transaction hashes and signed-envelope digests are unique; every case has a matching observed hash; `rawStatus`, `state`, receipt and ledger agree. |
| `python3 -B scripts/check_crash_recovery.py` | The reported hash equals the observed hash, the status is a confirmed success and the recovery assertions hold. |

The host fixture test writes provenance into every new observation at `.tooling/host-fixture.json`; check it with `--file .tooling/host-fixture.json`. The checked-in record predates provenance and is recognised by its content, so editing it fails the check.

The archival summary takes the historical transaction from [archive-observation.json](../evidence/archive-observation.json), the ledger keys and TTLs from [restoration-readiness.json](../evidence/restoration-readiness.json) and public role names from [testnet-fixture.json](../evidence/testnet-fixture.json). Timestamps are the ones stored in those records. `successfulTransitions` stays empty unless an entry was seen missing, a later restore succeeded and the same key was then live: absence alone is never a success.
