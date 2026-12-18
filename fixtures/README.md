# `mierkhat-fixtures` — Real-WASM Integration Test Crate

`mierkhat-fixtures` exercises `mierkhat-guard` and `mierkhat-migration` against compiled Soroban WASM executables for DeFindex and Soroswap using `soroban-sdk` `testutils`.

The exit fixtures run entirely in the Soroban host. They verify controlled ledger changes and receipt fields; they are host coverage, not a new testnet observation. If an assertion fails, its message includes 16-hex-character prefixes of the SHA-256 hashes for the guard and each loaded upstream executable.

## Prerequisite artifact arrangement (fresh checkout)

`artifacts/` and `target/` are gitignored, so a fresh checkout does **not** contain the compiled WASM binaries embedded at compile time by [src/tests.rs](src/tests.rs) and [src/tests/migrations.rs](src/tests/migrations.rs):

| Required artifact | Embedded by | Produced by |
| --- | --- | --- |
| `artifacts/defindex_vault.wasm` | `src/tests.rs` (`contractimport!`) | `./scripts/build-upstream.py` |
| `artifacts/soroswap_factory.wasm` | `src/tests.rs` (`contractimport!`) | `./scripts/build-upstream.py` |
| `artifacts/soroswap_router.wasm` | `src/tests.rs` (`contractimport!`) | `./scripts/build-upstream.py` |
| `artifacts/soroswap_pair.wasm` | `src/tests.rs` (`contractimport!`) | `./scripts/build-upstream.py` |
| `target/wasm32v1-none/release/mierkhat_guard.wasm` | `src/tests.rs` (`include_bytes!`) | `./scripts/build-guard.sh` |
| `target/wasm32v1-none/release/mierkhat_migration.wasm` | `src/tests/migrations.rs` (`include_bytes!`) | `./scripts/build-guard.sh` |

## Toolchain and resource requirements

- **Guard & migration build**: Rust `1.93.0` with target `wasm32v1-none` (`rust-toolchain.toml`) and Stellar CLI `28.1.0`.
- **Upstream build**: Rust `1.91.0` under `/tmp/mierkhat-upstream-v1` (see `docs/REPRODUCIBLE_BUILDS.md`).
- **Host execution**: Tests run in the Soroban host with `env.cost_estimate().budget().reset_unlimited()` so multi-contract WASM cross-calls complete without host budget exhaustion.

## Fixture-only invocation and expected reports

Run only the fixture crate after building both upstream and guard/migration artifacts:

```bash
cargo test -p mierkhat-fixtures --locked
```

- **Normal path (artifacts present)**: Runs 19 integration tests (14 withdrawal cases in `src/tests.rs` + 5 migration cases in `src/tests/migrations.rs`) and prints `test result: ok. 19 passed; 0 failed`.
- **Missing-artifact error path (fresh checkout without `artifacts/*.wasm`)**: Running `cargo test -p mierkhat-fixtures --locked` before `./scripts/build-upstream.py` and `./scripts/build-guard.sh` fails at compile time inside `soroban_sdk::contractimport!` / `include_bytes!` because `artifacts/defindex_vault.wasm` does not exist.

The `extend_life_refreshes_only_instance_storage` case checks repeated lifecycle calls against the embedded guard WASM in the Soroban host: it verifies instance TTL renewal, unchanged profile/hash, and an unchanged unrelated temporary entry. This is host-fixture evidence, not evidence about the currently deployed executable.

The `constructor_and_execution_network_identity` case checks that the guard constructor accepts a profile network id matching the host ledger and rejects a wrong-network profile, and that execution returns `WrongDomain` when the host network id differs from the pinned profile. The rejected host cases keep every tracked balance and ledger entry unchanged. This is host-fixture evidence, not evidence about the currently deployed executable.

The `host_two_fresh_partial_migration_resource_benchmark` case uses one fresh deterministic fixture and runs two partial `execute_migration` calls with different intent ids. It resets the host budget immediately before each call and captures that invocation's resources before any balance read or assertion, then writes the baseline state, committed receipts, both invocation-level samples and a separately checked rejected rollback to ignored `.tooling/host-migration-benchmark.json`. The report is host-only and is not evidence about the currently deployed executable.
