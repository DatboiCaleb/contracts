# Offline evidence checks

These checks read the files in [`evidence/`](../evidence/) and need only Python 3. They do not query testnet, sign anything or modify evidence. A passing check means the recorded files are consistent with each other; it is not a new live observation.

## Tested exit route index

[`exit-route-index.json`](exit-route-index.json) lists each tested exit route, keyed by **vault address and output asset address**. Vault names, token symbols and epoch labels are not keys.

It is derived from the route profiles in [testnet-position-routes.json](../evidence/testnet-position-routes.json), the integration fixture profile in [testnet-fixture.json](../evidence/testnet-fixture.json) and the exit receipts in [freighter-position-routes.json](../evidence/freighter-position-routes.json).

```sh
python3 scripts/check_exit_route_index.py          # compare the committed index with the evidence
python3 scripts/check_exit_route_index.py --write  # regenerate after new evidence is added
```

The check fails when a route row or its exit receipt is missing, when a route or transaction appears twice, when a receipt names a different profile, or when the committed index is stale. Several receipts with different transaction hashes may belong to one route.

## Migration headroom by profile

```sh
python3 scripts/report_migration_headroom.py         # add --json for machine-readable output
```

For each sample in [testnet-migration-resources.json](../evidence/testnet-migration-resources.json) the report names the route shape, transaction and settings ledgers, limiting resource, unit and remaining margin. "Tightest" means the lowest percentage headroom, `(limit - used) / limit`. Ties are all listed.

In the committed evidence both routes are limited by `largestDataKeyBytes`: 98 bytes remain of 250 (39.20%).

A sample is `inconclusive`, with no limiting resource, when a comparison row is missing or duplicated, or when a percentage, pass flag or limit disagrees with the sample's own values and settings.

## Which network settings apply to a measurement

Each measurement records its own `network`, `protocol`, `settingsLedger`, `transactionLedger` and a copy of the `settings` used. Read limits from that copy. [testnet-network-settings.json](../evidence/testnet-network-settings.json) holds only `updated_entry`: it records **no network and no ledger**, so it cannot be attributed to any particular measurement, even when every value agrees. Measurements at settings ledgers `5414123` and `5433524` both agree with it.

```sh
python3 scripts/check_settings_binding.py                  # classify every measurement
python3 scripts/check_settings_binding.py --require-bound  # fail unless every one is bound
```

| Status | Meaning |
| --- | --- |
| `bound` | Observation and sample record the same network and settings ledger, and the values agree |
| `inconclusive` | Network, ledger or a value is absent, or the observation is for another context |
| `mismatched` | Same network and settings ledger, but a value differs; the check fails |

The committed samples are all `inconclusive`. The historical observation is left as recorded. When capturing a **new** observation, save it as a new file with `network`, `settingsLedger` and `protocol` beside `updated_entry`, recorded at capture time from the same RPC that supplied the settings. Never add a ledger to an old observation after the fact.

## Restoration outcome legend

Readiness to restore is not a completed restoration.

| Outcome | Meaning | Does not show |
| --- | --- | --- |
| `live` | Every observed entry was live (`ledger <= liveUntilLedger`) | That any restore is possible |
| `observed_missing` | At least one entry was missing or expired, without complete restoration proof | That it was later restored |
| `verified_restored` | Missing entries, a later successful restore, those keys live again and a successful invocation | Behaviour of other entries |
| `inconclusive` | The record is incomplete or contradicts itself | Anything |

```sh
python3 scripts/check_restoration_outcome.py                     # classify the committed record
python3 scripts/check_restoration_outcome.py --require-restored  # fail unless verified_restored
```

[restoration-readiness.json](../evidence/restoration-readiness.json) classifies as **`live`**: all 14 entries were live at ledger `5418229`, and no archived-to-live transition has been verified. A restore submitted while entries are still live stays `live`.

A record of a completed restoration needs, in addition to the `before` snapshot with its missing entries:

- `restoration`: `hash`, `rawStatus` (`SUCCESS`) and `ledger` after the `before` ledger.
- `after`: `ledger` and `entries` in which every previously missing key is `live`.
- `followUpReceipt`: a different `hash`, `rawStatus` (`SUCCESS`) and a `ledger` not earlier than the restore.
- `archivedToLiveTransitionVerified`: `true`. It must be `false` for every other outcome.

The check reads what was recorded. It cannot confirm that the transactions exist on the network.
