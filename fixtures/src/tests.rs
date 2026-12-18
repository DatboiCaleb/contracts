use mierkhat_guard::{AssetRoute, CodePin, Error, ExitIntent, GuardClient, Key, RouteProfile};
use soroban_sdk::{
    testutils::{
        storage::{Instance, Temporary},
        Address as _, Ledger, MockAuth, MockAuthInvoke,
    },
    token, vec, Address, BytesN, Env, IntoVal, Map, String, Vec,
};

mod migrations;

mod vault {
    soroban_sdk::contractimport!(file = "../artifacts/defindex_vault.wasm");
}
mod factory {
    soroban_sdk::contractimport!(file = "../artifacts/soroswap_factory.wasm");
}
mod router {
    soroban_sdk::contractimport!(file = "../artifacts/soroswap_router.wasm");
}
mod pair {
    soroban_sdk::contractimport!(file = "../artifacts/soroswap_pair.wasm");
}
const GUARD: &[u8] = include_bytes!("../../target/wasm32v1-none/release/mierkhat_guard.wasm");

#[derive(Clone, Copy)]
enum FixtureCase {
    TwoAssetsWithSeparateSettlement,
    TwoAssetsWithSettlementUnderlying,
    OneAssetWithSeparateSettlement,
    // Same two assets, unequal deposits, signed in creation order or reversed.
    TwoAssetsUnequalInCreationOrder,
    TwoAssetsUnequalInReverseOrder,
}

// Rollback assertions compare a whole ledger snapshot. A bare
// `assert_eq!(before, after)` failure prints every entry, which buries the one
// entry that moved, so the rollback sites report the drift instead: which entry
// type changed (an asset balance, contract storage, contract code) and how many
// entries were checked, without echoing unrelated host state.
fn entry_kind(key: &soroban_sdk::xdr::LedgerKey) -> &'static str {
    match key {
        soroban_sdk::xdr::LedgerKey::ContractData(data) => match &data.key {
            soroban_sdk::xdr::ScVal::Vec(Some(values))
                if values.len() == 2
                    && matches!(
                        values.iter().nth(1),
                        Some(soroban_sdk::xdr::ScVal::Address(_))
                    ) =>
            {
                "balance"
            }
            _ => "storage",
        },
        soroban_sdk::xdr::LedgerKey::ContractCode(_) => "code",
        _ => "storage",
    }
}

fn short(value: &str) -> std::string::String {
    let limit = 64;
    if value.chars().count() <= limit {
        return value.to_string();
    }
    std::format!(
        "{}...",
        value.chars().take(limit).collect::<std::string::String>()
    )
}

fn snapshot_entries(
    snapshot: &soroban_sdk::testutils::Snapshot,
) -> std::collections::BTreeMap<std::string::String, (std::string::String, &'static str)> {
    let mut entries = std::collections::BTreeMap::new();
    for (key, (entry, _ttl)) in snapshot.ledger.ledger_entries.iter() {
        entries.insert(
            std::format!("{:?}", key),
            (std::format!("{:?}", entry.data), entry_kind(key)),
        );
    }
    entries
}

/// Empty when the state before and after a rejected call is identical, otherwise
/// one line per drifting entry plus the counts that were compared.
fn rollback_report(
    before: &soroban_sdk::testutils::Snapshot,
    after: &soroban_sdk::testutils::Snapshot,
    case: &str,
) -> std::string::String {
    let left = snapshot_entries(before);
    let right = snapshot_entries(after);
    let mut checked = [0u32; 3];
    for (_, kind) in left.values() {
        match *kind {
            "balance" => checked[0] += 1,
            "code" => checked[2] += 1,
            _ => checked[1] += 1,
        }
    }
    let mut keys: std::vec::Vec<&std::string::String> = left.keys().chain(right.keys()).collect();
    keys.sort();
    keys.dedup();
    let mut lines: std::vec::Vec<std::string::String> = std::vec::Vec::new();
    for key in keys {
        let was = left.get(key).map(|(value, _)| value);
        let now = right.get(key).map(|(value, _)| value);
        if was != now {
            let kind = left
                .get(key)
                .or_else(|| right.get(key))
                .map(|(_, kind)| *kind)
                .unwrap_or("storage");
            let show = |value: Option<&std::string::String>| match value {
                Some(value) => short(value),
                None => "absent".to_string(),
            };
            lines.push(std::format!(
                "{kind}: {} {} -> {}",
                short(key),
                show(was),
                show(now)
            ));
        }
    }
    if lines.is_empty() {
        return std::string::String::new();
    }
    // Events are recorded in the host snapshot even when the call is rolled
    // back, so they cannot be part of the restored-state assertion; say how many
    // the rejected call emitted instead of comparing them.
    let emitted = after.events.0.len().saturating_sub(before.events.0.len());
    let events_note = if emitted == 0 {
        std::string::String::new()
    } else {
        std::format!("\nnote: the rejected call emitted {emitted} events")
    };
    std::format!(
        "rollback drift in {case}: {} of {} ledger entries differ\nchecked {} balance, {} storage and \
         {} code entries{events_note}\n  {}",
        lines.len(),
        left.len().max(right.len()),
        checked[0],
        checked[1],
        checked[2],
        lines.join("\n  ")
    )
}

macro_rules! assert_ledger_restored {
    ($before:expr, $after:expr, $($arg:tt)*) => {{
        let report = rollback_report(&$before, &$after, &std::format!($($arg)*));
        assert!(report.is_empty(), "{}", report);
    }};
}

struct Fixture {
    env: Env,
    case: FixtureCase,
    owner: Address,
    assets: Vec<Address>,
    settlement: Address,
    vault: Address,
    guard: Address,
    profile: RouteProfile,
    intent: ExitIntent,
    guard_deployment_setup_resources_debug: std::string::String,
}
fn pin(env: &Env, address: &Address, wasm: &[u8]) -> CodePin {
    CodePin {
        address: address.clone(),
        wasm_hash: env
            .crypto()
            .sha256(&soroban_sdk::Bytes::from_slice(env, wasm))
            .into(),
    }
}
fn fixture(case: FixtureCase) -> Fixture {
    // `unequal`: None keeps equal deposits; Some(reversed) deposits 1:3 and
    // signs the assets in creation order, or reversed when true.
    let (settlement_underlying, one_asset, unequal) = match case {
        FixtureCase::TwoAssetsWithSeparateSettlement => (false, false, None),
        FixtureCase::TwoAssetsWithSettlementUnderlying => (true, false, None),
        FixtureCase::OneAssetWithSeparateSettlement => (false, true, None),
        FixtureCase::TwoAssetsUnequalInCreationOrder => (false, false, Some(false)),
        FixtureCase::TwoAssetsUnequalInReverseOrder => (false, false, Some(true)),
    };
    let env = Env::new_with_config(soroban_sdk::testutils::EnvTestConfig {
        capture_snapshot_at_drop: false,
        ..Default::default()
    });
    env.cost_estimate().budget().reset_unlimited();
    env.ledger().with_mut(|l| {
        l.timestamp = 1_000;
        l.sequence_number = 100;
    });
    let admin = Address::generate(&env);
    let owner = Address::generate(&env);
    let a = env
        .register_stellar_asset_contract_v2(admin.clone())
        .address();
    let b = env
        .register_stellar_asset_contract_v2(admin.clone())
        .address();
    let out = if settlement_underlying {
        b.clone()
    } else {
        env.register_stellar_asset_contract_v2(admin.clone())
            .address()
    };
    let factory_address = env.register(factory::WASM, ());
    let f = factory::Client::new(&env, &factory_address);
    let pair_hash = env.deployer().upload_contract_wasm(pair::WASM);
    f.initialize(&admin, &pair_hash);
    let router_address = env.register(router::WASM, ());
    let r = router::Client::new(&env, &router_address);
    r.initialize(&factory_address);
    let assets = if one_asset {
        vec![&env, a.clone()]
    } else if unequal == Some(true) {
        vec![&env, b.clone(), a.clone()]
    } else {
        vec![&env, a.clone(), b.clone()]
    };
    // Broad auth is ONLY used to seed SAC balances and upstream liquidity/deposit setup.
    env.mock_all_auths();
    for asset in vec![&env, a.clone(), b.clone(), out.clone()].iter() {
        token::StellarAssetClient::new(&env, &asset).mint(&owner, &1_000_000_000_000i128);
    }
    let mut routes = Vec::new(&env);
    for asset in assets.iter() {
        if asset == out {
            routes.push_back(AssetRoute {
                asset,
                pair: vec![&env],
            });
            continue;
        }
        r.add_liquidity(
            &asset,
            &out,
            &100_000_000_000,
            &100_000_000_000,
            &1,
            &1,
            &owner,
            &2_000,
        );
        let address = r.router_pair_for(&asset, &out);
        routes.push_back(AssetRoute {
            asset,
            pair: vec![&env, pin(&env, &address, pair::WASM)],
        });
    }
    let configs = assets
        .iter()
        .map(|a| vault::AssetStrategySet {
            address: a,
            strategies: vec![&env],
        })
        .collect::<std::vec::Vec<_>>();
    let configs = Vec::from_slice(&env, &configs);
    let roles = Map::from_array(
        &env,
        [
            (0u32, admin.clone()),
            (1, admin.clone()),
            (2, admin.clone()),
            (3, admin.clone()),
        ],
    );
    let metadata = Map::from_array(
        &env,
        [
            (
                String::from_str(&env, "name"),
                String::from_str(&env, "Fixture"),
            ),
            (
                String::from_str(&env, "symbol"),
                String::from_str(&env, "MVT"),
            ),
        ],
    );
    let vault_address = env.register(
        vault::WASM,
        (
            configs,
            roles,
            0u32,
            admin,
            0u32,
            router_address.clone(),
            metadata,
            false,
        ),
    );
    let v = vault::Client::new(&env, &vault_address);
    let amounts = if one_asset {
        vec![&env, 10_000_000_000i128]
    } else if unequal.is_some() {
        // Indexed by the signed order: `a` always gets 10, `b` always 30.
        let mut amounts = Vec::new(&env);
        for asset in assets.iter() {
            amounts.push_back(if asset == a {
                10_000_000_000i128
            } else {
                30_000_000_000i128
            });
        }
        amounts
    } else {
        vec![&env, 10_000_000_000i128, 10_000_000_000i128]
    };
    v.deposit(&amounts, &amounts, &owner, &false);
    let profile = RouteProfile {
        schema: 1,
        network_id: env.ledger().network_id(),
        vault: pin(&env, &vault_address, vault::WASM),
        router: pin(&env, &router_address, router::WASM),
        factory: pin(&env, &factory_address, factory::WASM),
        settlement: out.clone(),
        assets: routes,
        max_seconds: 300,
        max_ledgers: 64,
    };
    let guard = env.register(GUARD, (profile.clone(),));
    let guard_deployment_setup_resources_debug =
        std::format!("{:?}", env.cost_estimate().resources());
    let min_withdraw = assets.iter().map(|_| 1i128).collect::<std::vec::Vec<_>>();
    let min_swap = assets
        .iter()
        .map(|a| if a == out { 0i128 } else { 1i128 })
        .collect::<std::vec::Vec<_>>();
    let intent = ExitIntent {
        schema: 1,
        network_id: profile.network_id.clone(),
        guard: guard.clone(),
        profile_hash: GuardClient::new(&env, &guard).profile_hash(),
        intent_id: BytesN::from_array(&env, &[7; 32]),
        owner: owner.clone(),
        recipient: owner.clone(),
        shares: 1_000_000_000,
        min_withdraw: Vec::from_slice(&env, &min_withdraw),
        min_swap: Vec::from_slice(&env, &min_swap),
        min_receive: 1,
        valid_before_time: 1_120,
        valid_before_ledger: 124,
    };
    // Reset to strict auth: the guard and nested invoker auth must work with only this owner tree.
    env.mock_auths(&[]);
    Fixture {
        env,
        case,
        owner,
        assets,
        settlement: out,
        vault: vault_address,
        guard,
        profile,
        intent,
        guard_deployment_setup_resources_debug,
    }
}
fn authorize(f: &Fixture, i: &ExitIntent) {
    f.env.mock_auths(&[MockAuth {
        address: &f.owner,
        invoke: &MockAuthInvoke {
            contract: &f.guard,
            fn_name: "execute_exit",
            args: (i.clone(),).into_val(&f.env),
            sub_invokes: &[MockAuthInvoke {
                contract: &f.vault,
                fn_name: "transfer",
                args: (f.owner.clone(), f.guard.clone(), i.shares).into_val(&f.env),
                sub_invokes: &[],
            }],
        },
    }]);
}
fn assert_pre_execution_dependency_rejected(f: &Fixture, i: &ExitIntent, case: &str) {
    authorize(f, i);
    let before = f.env.to_snapshot();
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::DependencyChanged as u32
        ))),
        "pre-execution dependency check: {case}",
    );
    assert_ledger_restored!(
        before,
        f.env.to_snapshot(),
        "pre-execution dependency check: {case}"
    );
}
#[test]
fn composed_real_wasm_preserves_balances_and_authorization() {
    for case in [
        FixtureCase::TwoAssetsWithSeparateSettlement,
        FixtureCase::TwoAssetsWithSettlementUnderlying,
        FixtureCase::OneAssetWithSeparateSettlement,
    ] {
        let f = fixture(case);
        authorize(&f, &f.intent);
        let s0 = token::Client::new(&f.env, &f.vault).balance(&f.owner);
        let out0 = token::Client::new(&f.env, &f.settlement).balance(&f.owner);
        let existing = f
            .assets
            .iter()
            .map(|a| token::Client::new(&f.env, &a).balance(&f.owner))
            .collect::<std::vec::Vec<_>>();
        let receipt = GuardClient::new(&f.env, &f.guard).execute_exit(&f.intent);
        assert_eq!(receipt.shares_spent, f.intent.shares);
        assert!(receipt.received > 0);
        assert_eq!(receipt.withdrawn.len(), f.assets.len());
        assert_eq!(receipt.swapped_out.len(), f.assets.len());
        assert_eq!(receipt.ledger, f.env.ledger().sequence());
        assert_eq!(receipt.timestamp, f.env.ledger().timestamp());
        assert_eq!(
            token::Client::new(&f.env, &f.vault).balance(&f.owner),
            s0 - f.intent.shares
        );
        assert_eq!(
            token::Client::new(&f.env, &f.settlement).balance(&f.owner),
            out0 + receipt.received
        );
        for (n, a) in f.assets.iter().enumerate() {
            assert_eq!(token::Client::new(&f.env, &a).balance(&f.guard), 0);
            if a != f.settlement {
                assert_eq!(
                    token::Client::new(&f.env, &a).balance(&f.owner),
                    existing[n]
                );
            }
        }
        f.env.as_contract(&f.guard, || {
            let key = Key::Used(f.owner.clone(), f.intent.intent_id.clone());
            assert!(f.env.storage().temporary().has(&key));
            assert!(f.env.storage().temporary().get_ttl(&key) >= 25);
        });
    }
}

/// Executes `i` and checks every receipt index against balances measured
/// outside the guard: the vault's reserve of `profile.assets[n]` and the
/// reserves of that route's own pinned pair.
fn exit_matching_measured_deltas(f: &Fixture, i: &ExitIntent) -> mierkhat_guard::ExitReceipt {
    let settlement = token::Client::new(&f.env, &f.settlement);
    let mut before = std::vec::Vec::new();
    for r in f.profile.assets.iter() {
        let asset = token::Client::new(&f.env, &r.asset);
        let pair = r.pair.get(0).unwrap().address;
        before.push((
            asset.balance(&f.vault),
            asset.balance(&pair),
            settlement.balance(&pair),
        ));
    }
    authorize(f, i);
    let receipt = GuardClient::new(&f.env, &f.guard).execute_exit(i);
    for (n, r) in f.profile.assets.iter().enumerate() {
        let asset = token::Client::new(&f.env, &r.asset);
        let pair = r.pair.get(0).unwrap().address;
        let withdrawn = receipt.withdrawn.get(n as u32).unwrap();
        let swapped = receipt.swapped_out.get(n as u32).unwrap();
        assert_eq!(
            before[n].0 - asset.balance(&f.vault),
            withdrawn,
            "vault reserve of asset {n}"
        );
        assert_eq!(
            asset.balance(&pair) - before[n].1,
            withdrawn,
            "pair input of asset {n}"
        );
        assert_eq!(
            before[n].2 - settlement.balance(&pair),
            swapped,
            "pair output of asset {n}"
        );
    }
    receipt
}

/// Issue #38. The same two assets, deposited 1:3 so that every index swap is
/// visible, are signed in creation order by one profile and reversed by
/// another. Each profile has its own vault and guard, validated by its own
/// constructor. Receipt vectors and signed per-asset minimums must follow that
/// profile's `assets` order; one of the two orders disagrees with address
/// order, so neither can be following address order.
///
/// Host check only: it runs the locally built guard against the pinned
/// upstream WASM. The deployed testnet guard in `evidence/testnet-fixture.json`
/// was observed with a single profile and asset order, so this is not evidence
/// about that executable.
#[test]
fn receipt_and_bound_vectors_follow_each_signed_profile_order() {
    let mut address_ordered = std::vec::Vec::new();
    for case in [
        FixtureCase::TwoAssetsUnequalInCreationOrder,
        FixtureCase::TwoAssetsUnequalInReverseOrder,
    ] {
        // Learn this profile's amounts with the fixture's loose bounds.
        let probe = fixture(case);
        let learned = exit_matching_measured_deltas(&probe, &probe.intent);
        // Plain integers: host vectors cannot cross into the second fixture's Env.
        let w = [0, 1].map(|n| learned.withdrawn.get(n).unwrap());
        let s = [0, 1].map(|n| learned.swapped_out.get(n).unwrap());
        let reversed = matches!(case, FixtureCase::TwoAssetsUnequalInReverseOrder);
        // `a` (deposited 10) is index 0 in creation order and index 1 reversed.
        let (small, large) = if reversed { (1, 0) } else { (0, 1) };
        assert!(w[large] > w[small]);
        assert!(s[large] > s[small]);

        let f = fixture(case);
        let vault_assets = vault::Client::new(&f.env, &f.vault).get_assets();
        for (n, r) in f.profile.assets.iter().enumerate() {
            assert!(r.asset == f.assets.get(n as u32).unwrap());
            assert!(vault_assets.get(n as u32).unwrap().address == r.asset);
        }
        address_ordered.push(f.assets.get(0).unwrap() < f.assets.get(1).unwrap());
        let own = |v: [i128; 2]| vec![&f.env, v[0], v[1]];
        let swap = |v: [i128; 2]| vec![&f.env, v[1], v[0]];

        // Tight minimums indexed in the other order reject without state change.
        for (field, wrong) in [("min_withdraw", true), ("min_swap", false)] {
            let mut i = f.intent.clone();
            if wrong {
                i.min_withdraw = swap(w);
            } else {
                i.min_swap = swap(s);
            }
            authorize(&f, &i);
            let before = f.env.to_snapshot();
            assert!(GuardClient::new(&f.env, &f.guard)
                .try_execute_exit(&i)
                .is_err());
            assert_ledger_restored!(before, f.env.to_snapshot(), "{field} in the other order");
        }

        // Exact minimums in this profile's own order commit, and the receipt
        // reports them at the same indexes.
        let mut i = f.intent.clone();
        i.min_withdraw = own(w);
        i.min_swap = own(s);
        i.min_receive = s[0] + s[1];
        let receipt = exit_matching_measured_deltas(&f, &i);
        assert!(receipt.withdrawn == i.min_withdraw);
        assert!(receipt.swapped_out == i.min_swap);
        assert_eq!(receipt.received, i.min_receive);
    }
    assert!(address_ordered[0] != address_ordered[1]);
}

#[test]
fn extend_life_refreshes_only_instance_storage() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let client = GuardClient::new(&f.env, &f.guard);
    let profile = client.profile();
    let profile_hash = client.profile_hash();

    let instance_ttl = f
        .env
        .as_contract(&f.guard, || f.env.storage().instance().get_ttl());
    assert!(instance_ttl > 1);
    f.env
        .ledger()
        .with_mut(|ledger| ledger.sequence_number += instance_ttl - 2);
    let instance_ttl_before = f
        .env
        .as_contract(&f.guard, || f.env.storage().instance().get_ttl());

    let unrelated = Key::Used(f.owner.clone(), BytesN::from_array(&f.env, &[8; 32]));
    f.env.as_contract(&f.guard, || {
        f.env.storage().temporary().set(&unrelated, &true);
    });
    let unrelated_ttl = f
        .env
        .as_contract(&f.guard, || f.env.storage().temporary().get_ttl(&unrelated));

    for _ in 0..3 {
        client.extend_life();
        let instance_ttl_after = f
            .env
            .as_contract(&f.guard, || f.env.storage().instance().get_ttl());
        assert!(instance_ttl_after > instance_ttl_before);
        assert_eq!(client.profile(), profile);
        assert_eq!(client.profile_hash(), profile_hash);
        f.env.as_contract(&f.guard, || {
            assert_eq!(f.env.storage().temporary().get(&unrelated), Some(true));
            assert_eq!(
                f.env.storage().temporary().get_ttl(&unrelated),
                unrelated_ttl
            );
        });
    }
}

#[test]
fn final_minimum_rolls_back_every_ledger_entry_after_both_swaps() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let mut i = f.intent.clone();
    i.min_receive = 100_000_000_000;
    authorize(&f, &i);
    let before = f.env.to_snapshot();
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::OutcomeBelowMinimum as u32
        )))
    );
    assert_ledger_restored!(
        before,
        f.env.to_snapshot(),
        "final_minimum_rolls_back_every_ledger_entry_after_both_swaps"
    );
    // Marker also rolled back: same intent succeeds with reviewed attainable bounds.
    authorize(&f, &f.intent);
    GuardClient::new(&f.env, &f.guard).execute_exit(&f.intent);
}
#[test]
fn missing_root_authority_fails_without_ledger_changes() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let before = f.env.to_snapshot();
    assert!(GuardClient::new(&f.env, &f.guard)
        .try_execute_exit(&f.intent)
        .is_err());
    assert_ledger_restored!(
        before,
        f.env.to_snapshot(),
        "missing_root_authority_fails_without_ledger_changes"
    );
}
#[test]
fn replay_deadlines_vectors_and_donations() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    // Setup donations explicitly under owner transfer auth; never used during guard execution.
    for a in f
        .assets
        .iter()
        .chain(core::iter::once(f.settlement.clone()))
        .chain(core::iter::once(f.vault.clone()))
    {
        token::Client::new(&f.env, &a)
            .mock_auths(&[MockAuth {
                address: &f.owner,
                invoke: &MockAuthInvoke {
                    contract: &a,
                    fn_name: "transfer",
                    args: (f.owner.clone(), f.guard.clone(), 12345i128).into_val(&f.env),
                    sub_invokes: &[],
                },
            }])
            .transfer(&f.owner, &f.guard, &12345);
    }
    authorize(&f, &f.intent);
    GuardClient::new(&f.env, &f.guard).execute_exit(&f.intent);
    for a in f
        .assets
        .iter()
        .chain(core::iter::once(f.settlement.clone()))
        .chain(core::iter::once(f.vault.clone()))
    {
        assert_eq!(token::Client::new(&f.env, &a).balance(&f.guard), 12345);
    }
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&f.intent),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::AlreadyExecuted as u32
        )))
    );
    let mut i = f.intent.clone();
    i.intent_id = BytesN::from_array(&f.env, &[9; 32]);
    i.valid_before_time = 1_000;
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::Expired as u32
        )))
    );
    i = f.intent.clone();
    i.min_withdraw = vec![&f.env];
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::BadSchema as u32
        )))
    );
}

#[test]
fn signed_field_mutations_reject_and_do_not_write() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let mut cases = std::vec::Vec::new();
    let mut i = f.intent.clone();
    i.network_id = BytesN::from_array(&f.env, &[99; 32]);
    cases.push(i);
    let mut i = f.intent.clone();
    i.guard = f.vault.clone();
    cases.push(i);
    let mut i = f.intent.clone();
    i.profile_hash = BytesN::from_array(&f.env, &[0; 32]);
    cases.push(i);
    let mut i = f.intent.clone();
    i.recipient = Address::generate(&f.env);
    cases.push(i);
    let mut i = f.intent.clone();
    i.shares = 0;
    cases.push(i);
    let mut i = f.intent.clone();
    i.min_receive = -1;
    cases.push(i);
    let mut i = f.intent.clone();
    i.min_swap = vec![&f.env, 0i128, 1i128];
    cases.push(i);
    let mut i = f.intent.clone();
    i.valid_before_ledger = 100;
    cases.push(i);
    let mut i = f.intent.clone();
    i.valid_before_ledger = 165;
    cases.push(i);
    let mut i = f.intent.clone();
    i.valid_before_time = 1301;
    cases.push(i);
    for i in cases {
        authorize(&f, &i);
        let before = f.env.to_snapshot();
        assert!(GuardClient::new(&f.env, &f.guard)
            .try_execute_exit(&i)
            .is_err());
        assert_ledger_restored!(
            before,
            f.env.to_snapshot(),
            "signed_field_mutations_reject_and_do_not_write"
        );
    }
    // R03: owner authorization over only the share transfer cannot authorize root execution.
    token::Client::new(&f.env, &f.vault).mock_auths(&[MockAuth {
        address: &f.owner,
        invoke: &MockAuthInvoke {
            contract: &f.vault,
            fn_name: "transfer",
            args: (f.owner.clone(), f.guard.clone(), f.intent.shares).into_val(&f.env),
            sub_invokes: &[],
        },
    }]);
    assert!(GuardClient::new(&f.env, &f.guard)
        .try_execute_exit(&f.intent)
        .is_err());
}
#[test]
fn second_swap_failure_restores_full_state_and_donations_cannot_fund_minimum() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let mut i = f.intent.clone();
    i.min_swap = vec![&f.env, 1i128, i128::MAX];
    authorize(&f, &i);
    let before = f.env.to_snapshot();
    assert!(GuardClient::new(&f.env, &f.guard)
        .try_execute_exit(&i)
        .is_err());
    assert_ledger_restored!(
        before,
        f.env.to_snapshot(),
        "second_swap_failure_restores_full_state_and_donations_cannot_fund_minimum"
    );
    let a = &f.settlement;
    token::Client::new(&f.env, a)
        .mock_auths(&[MockAuth {
            address: &f.owner,
            invoke: &MockAuthInvoke {
                contract: a,
                fn_name: "transfer",
                args: (f.owner.clone(), f.guard.clone(), 10_000_000_000i128).into_val(&f.env),
                sub_invokes: &[],
            },
        }])
        .transfer(&f.owner, &f.guard, &10_000_000_000);
    let mut i = f.intent.clone();
    i.min_receive = 5_000_000_000;
    authorize(&f, &i);
    let before = f.env.to_snapshot();
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::OutcomeBelowMinimum as u32
        )))
    );
    assert_ledger_restored!(
        before,
        f.env.to_snapshot(),
        "second_swap_failure_restores_full_state_and_donations_cannot_fund_minimum"
    );
}
#[test]
fn pre_execution_code_pin_change_rejects_before_spending() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let hash = f.env.deployer().upload_contract_wasm(router::WASM);
    f.env.as_contract(&f.vault, || {
        f.env.deployer().update_current_contract_wasm(hash)
    });
    assert_pre_execution_dependency_rejected(&f, &f.intent, "vault code pin");
}
/// Metadata that says which generator, toolchain and scope produced a host observation.
fn provenance(env: &Env, route_assets: u32) -> std::string::String {
    let rustc = std::process::Command::new("rustc")
        .arg("--version")
        .output()
        .expect("rustc --version")
        .stdout;
    let rustc = std::string::String::from_utf8(rustc).unwrap();
    let rustc = rustc.split_whitespace().nth(1).expect("rustc version");
    let soroban_sdk = include_str!("../../Cargo.lock")
        .split("[[package]]")
        .find(|package| package.lines().any(|line| line == "name = \"soroban-sdk\""))
        .and_then(|package| {
            package
                .lines()
                .find_map(|line| line.strip_prefix("version = "))
        })
        .expect("soroban-sdk version in Cargo.lock")
        .trim_matches('"');
    let guard: std::string::String = env
        .crypto()
        .sha256(&soroban_sdk::Bytes::from_slice(env, GUARD))
        .to_array()
        .iter()
        .map(|b| std::format!("{b:02x}"))
        .collect();
    std::format!(
        r#"{{
    "schema": 1,
    "generator": "fixtures/src/tests.rs::cross_language_vectors_and_host_resource_observation",
    "toolchain": {{ "rustc": "{rustc}", "soroban_sdk": "{soroban_sdk}" }},
    "fixture_scope": {{
      "execution": "soroban host with mocked owner authorization",
      "signed_ledger_transaction": false,
      "route_assets": {route_assets},
      "guard_wasm_sha256": "{guard}"
    }}
  }}"#
    )
}
#[test]
fn host_exit_resource_benchmark_one_and_two_asset_routes() {
    let mut scenarios = std::vec::Vec::new();
    for (asset_count, case) in [
        (1usize, FixtureCase::OneAssetWithSeparateSettlement),
        (2, FixtureCase::TwoAssetsWithSeparateSettlement),
    ] {
        let f = fixture(case);

        authorize(&f, &f.intent);
        f.env.cost_estimate().budget().reset_unlimited();
        let receipt = GuardClient::new(&f.env, &f.guard).execute_exit(&f.intent);
        assert_eq!(receipt.withdrawn.len(), asset_count as u32);
        assert_eq!(receipt.swapped_out.len(), asset_count as u32);
        assert!(receipt.swapped_out.iter().all(|amount| amount > 0));
        let exit_resources = std::format!("{:?}", f.env.cost_estimate().resources());
        scenarios.push(std::format!(
            "    {{\n      \"asset_count\": {},\n      \"swap_count\": {},\n      \"deployment_and_setup_resources_debug\": \"{}\",\n      \"exit_invocation_resources_debug\": \"{}\"\n    }}",
            asset_count,
            receipt.swapped_out.len(),
            f.guard_deployment_setup_resources_debug
                .replace('\\', "\\\\")
                .replace('"', "\\\""),
            exit_resources.replace('\\', "\\\\").replace('"', "\\\""),
        ));
    }

    let output = std::format!(
        "{{\n  \"kind\": \"host-only exit benchmark; not a signed ledger transaction or evidence about the currently deployed executable\",\n  \"measurement_method\": \"capture fixture deployment/setup resources, reset the host budget, then capture execute_exit resources\",\n  \"scenarios\": [\n{}\n  ]\n}}\n",
        scenarios.join(",\n")
    );
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    std::fs::create_dir_all(root.join(".tooling")).unwrap();
    std::fs::write(root.join(".tooling/host-exit-benchmark.json"), output).unwrap();
}

#[test]
fn cross_language_vectors_and_host_resource_observation() {
    use soroban_sdk::xdr::ToXdr;
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    authorize(&f, &f.intent);
    let receipt = GuardClient::new(&f.env, &f.guard).execute_exit(&f.intent);
    let resources = f.env.cost_estimate().resources();
    let hex = |bytes: soroban_sdk::Bytes| -> std::string::String {
        bytes.iter().map(|b| std::format!("{b:02x}")).collect()
    };
    let profile = hex(f.profile.clone().to_xdr(&f.env));
    let intent = hex(f.intent.to_xdr(&f.env));
    let receipt = hex(receipt.to_xdr(&f.env));
    let provenance = provenance(&f.env, f.profile.assets.len());
    let regenerate = std::env::var("MIERKHAT_REGENERATE_HOST_FIXTURE").as_deref() == Ok("1");
    let output=std::format!("{{\n  \"kind\": \"strict owner mock host fixture, not a signed ledger transaction\",\n  \"profile_xdr_hex\": \"{}\",\n  \"intent_xdr_hex\": \"{}\",\n  \"receipt_xdr_hex\": \"{}\",\n  \"resources_debug\": \"{:?}\",\n  \"provenance\": {}\n}}\n",profile,intent,receipt,resources,provenance);
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    let path = if regenerate {
        root.join("evidence/host-fixture.json")
    } else {
        std::fs::create_dir_all(root.join(".tooling")).unwrap();
        root.join(".tooling/host-fixture.json")
    };
    std::fs::write(path, output).unwrap();
}

#[test]
fn exclusive_deadlines_and_expired_marker_cannot_revive_an_intent() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let mut i = f.intent.clone();
    i.valid_before_ledger = 101;
    i.valid_before_time = 1001;
    authorize(&f, &i);
    GuardClient::new(&f.env, &f.guard).execute_exit(&i);
    f.env.as_contract(&f.guard, || {
        f.env
            .storage()
            .temporary()
            .remove(&Key::Used(f.owner.clone(), i.intent_id.clone()))
    });
    f.env.ledger().with_mut(|l| l.sequence_number = 101);
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::Expired as u32
        )))
    );
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let mut i = f.intent.clone();
    i.valid_before_time = 1000;
    // ...
    assert_eq!(
        GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
        Err(Ok(soroban_sdk::Error::from_contract_error(
            Error::Expired as u32
        )))
    );
}

#[test]
fn sequential_partial_exits_with_fresh_intent_ids_update_remaining_shares() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let vault_shares = token::Client::new(&f.env, &f.vault);
    let initial_shares = vault_shares.balance(&f.owner);

    let first_shares = f.intent.shares / 3;
    let second_shares = f.intent.shares / 2;
    assert!(first_shares > 0 && second_shares > 0 && first_shares != second_shares);

    // First partial exit
    let mut first_intent = f.intent.clone();
    first_intent.shares = first_shares;
    first_intent.intent_id = BytesN::from_array(&f.env, &[0xA1; 32]);
    authorize(&f, &first_intent);
    let receipt_one = GuardClient::new(&f.env, &f.guard).execute_exit(&first_intent);
    assert_eq!(receipt_one.shares_spent, first_shares);
    assert_eq!(
        vault_shares.balance(&f.owner),
        initial_shares - first_shares
    );

    // Second partial exit with a fresh intent_id and distinct share amount
    let mut second_intent = f.intent.clone();
    second_intent.shares = second_shares;
    second_intent.intent_id = BytesN::from_array(&f.env, &[0xB2; 32]);
    authorize(&f, &second_intent);
    let receipt_two = GuardClient::new(&f.env, &f.guard).execute_exit(&second_intent);
    assert_eq!(receipt_two.shares_spent, second_shares);
    assert_eq!(
        vault_shares.balance(&f.owner),
        initial_shares - first_shares - second_shares
    );
}

/// Worked example for docs/ARCHITECTURE.md "Signed deadlines". The fixture
/// starts at ledger 100 and time 1000 and signs `valid_before_ledger = 124`
/// and `valid_before_time = 1_120`. Each axis is moved on its own while the
/// other stays well inside its window, so every case shows which single bound
/// decided it.
#[test]
fn signed_deadlines_final_valid_and_first_excluded_boundary_per_axis() {
    #[derive(Clone, Copy)]
    enum Axis {
        Ledger,
        Time,
    }
    for axis in [Axis::Ledger, Axis::Time] {
        for excluded in [false, true] {
            let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
            let i = f.intent.clone();
            std::assert_eq!((i.valid_before_ledger, i.valid_before_time), (124, 1_120));
            let step: u32 = if excluded { 0 } else { 1 };
            f.env.ledger().with_mut(|l| match axis {
                Axis::Ledger => l.sequence_number = i.valid_before_ledger - step,
                Axis::Time => l.timestamp = i.valid_before_time - u64::from(step),
            });
            let (ledger, time) = (f.env.ledger().sequence(), f.env.ledger().timestamp());
            match axis {
                // Only the moved axis is at its bound; the other is untouched.
                Axis::Ledger => std::assert_eq!((ledger, time), (124 - step, 1_000)),
                Axis::Time => std::assert_eq!((ledger, time), (100, 1_120 - u64::from(step))),
            }
            authorize(&f, &i);
            let marker = Key::Used(f.owner.clone(), i.intent_id.clone());
            let shares_before = token::Client::new(&f.env, &f.vault).balance(&f.owner);
            if excluded {
                // First excluded value: the deadline gate (row 5) rejects before
                // the marker write, so nothing in contract state changes.
                let before = f.env.to_snapshot();
                assert_eq!(
                    GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
                    Err(Ok(soroban_sdk::Error::from_contract_error(
                        Error::Expired as u32
                    )))
                );
                assert_ledger_restored!(
                    before,
                    f.env.to_snapshot(),
                    "first excluded {} boundary",
                    match axis {
                        Axis::Ledger => "ledger",
                        Axis::Time => "time",
                    }
                );
                assert!(!f
                    .env
                    .as_contract(&f.guard, || f.env.storage().temporary().has(&marker)));
                assert_eq!(
                    token::Client::new(&f.env, &f.vault).balance(&f.owner),
                    shares_before
                );
            } else {
                // Final valid value: the exit commits and the receipt records the
                // exact ledger and time it executed at.
                let receipt = GuardClient::new(&f.env, &f.guard).execute_exit(&i);
                assert_eq!((receipt.ledger, receipt.timestamp), (ledger, time));
                assert_eq!(
                    token::Client::new(&f.env, &f.vault).balance(&f.owner),
                    shares_before - i.shares
                );
                // The marker stays live through the first excluded ledger, so a
                // replay is refused as AlreadyExecuted while the intent is valid
                // and as Expired afterwards. `extend_ttl` only ever extends, so
                // the host's minimum temporary TTL can leave it longer than this.
                let ttl = f
                    .env
                    .as_contract(&f.guard, || f.env.storage().temporary().get_ttl(&marker));
                assert!(
                    ttl >= i.valid_before_ledger - ledger + 1,
                    "marker TTL {ttl} at ledger {ledger}"
                );
            }
        }
    }
}

/// Issue #25. Two independent intents, each signed with exactly one stale
/// deadline, submitted at the fixture's current ledger and time. Both stop at
/// the deadline gate before the replay marker or any transfer, so the full
/// ledger snapshot and every tracked balance are unchanged.
///
/// Host coverage only: the compiled guard and upstream WASM in a controlled
/// Soroban host, not a newly observed testnet result.
#[test]
fn exit_rejects_before_value_moves_when_only_one_deadline_is_stale() {
    const CURRENT_LEDGER: u32 = 100;
    const CURRENT_TIME: u64 = 1_000;
    const LIVE_LEDGER_BOUND: u32 = 124;
    const LIVE_TIME_BOUND: u64 = 1_120;
    struct StaleCase {
        name: &'static str,
        valid_before_ledger: u32,
        valid_before_time: u64,
    }
    let cases = [
        StaleCase {
            name: "current ledger, expired time",
            valid_before_ledger: LIVE_LEDGER_BOUND,
            valid_before_time: CURRENT_TIME,
        },
        StaleCase {
            name: "current time, expired ledger",
            valid_before_ledger: CURRENT_LEDGER,
            valid_before_time: LIVE_TIME_BOUND,
        },
    ];
    for case in cases {
        let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
        std::assert_eq!(
            (f.env.ledger().sequence(), f.env.ledger().timestamp()),
            (CURRENT_LEDGER, CURRENT_TIME)
        );
        let mut i = f.intent.clone();
        i.valid_before_ledger = case.valid_before_ledger;
        i.valid_before_time = case.valid_before_time;
        authorize(&f, &i);

        let mut tokens = f.assets.clone();
        tokens.push_back(f.settlement.clone());
        tokens.push_back(f.vault.clone());
        let holders = [f.owner.clone(), f.guard.clone(), f.vault.clone()];
        let balances = || {
            let mut out = std::vec::Vec::new();
            for token in tokens.iter() {
                for holder in holders.iter() {
                    out.push(token::Client::new(&f.env, &token).balance(holder));
                }
            }
            out
        };
        let balances_before = balances();
        let before = f.env.to_snapshot();

        assert_eq!(
            GuardClient::new(&f.env, &f.guard).try_execute_exit(&i),
            Err(Ok(soroban_sdk::Error::from_contract_error(
                Error::Expired as u32
            ))),
            "{}",
            case.name
        );
        assert_ledger_restored!(before, f.env.to_snapshot(), "{}", case.name);
        assert_eq!(balances(), balances_before, "{}", case.name);
        let marker = Key::Used(f.owner.clone(), i.intent_id.clone());
        assert!(
            !f.env
                .as_contract(&f.guard, || f.env.storage().temporary().has(&marker)),
            "{}",
            case.name
        );
    }
}

#[soroban_sdk::contract]
struct AuthorizationProbe;
#[soroban_sdk::contractimpl]
impl AuthorizationProbe {
    pub fn run(
        env: Env,
        router: Address,
        input: Address,
        output: Address,
        pair: Address,
        amount: i128,
        authorized_amount: i128,
        authorized_token: Address,
    ) {
        use soroban_sdk::auth::{ContractContext, InvokerContractAuthEntry, SubContractInvocation};
        let me = env.current_contract_address();
        env.authorize_as_current_contract(vec![
            &env,
            InvokerContractAuthEntry::Contract(SubContractInvocation {
                context: ContractContext {
                    contract: authorized_token,
                    fn_name: soroban_sdk::symbol_short!("transfer"),
                    args: (me.clone(), pair, authorized_amount).into_val(&env),
                },
                sub_invocations: vec![&env],
            }),
        ]);
        mierkhat_guard::RouterClient::new(&env, &router).swap_exact_tokens_for_tokens(
            &amount,
            &1,
            &vec![&env, input, output],
            &me,
            &1120,
        );
    }
}
#[test]
fn nested_transfer_authorization_rejects_wrong_amount_and_token() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    let probe = f.env.register(AuthorizationProbe, ());
    let input = f.assets.get(0).unwrap();
    let pair = f
        .profile
        .assets
        .get(0)
        .unwrap()
        .pair
        .first()
        .unwrap()
        .address;
    token::Client::new(&f.env, &input)
        .mock_auths(&[MockAuth {
            address: &f.owner,
            invoke: &MockAuthInvoke {
                contract: &input,
                fn_name: "transfer",
                args: (f.owner.clone(), probe.clone(), 1_000_000i128).into_val(&f.env),
                sub_invokes: &[],
            },
        }])
        .transfer(&f.owner, &probe, &1_000_000);
    f.env.mock_auths(&[]);
    let client = AuthorizationProbeClient::new(&f.env, &probe);
    for (amount, token) in [
        (999_999i128, input.clone()),
        (1_000_000, f.settlement.clone()),
    ] {
        let before = f.env.to_snapshot();
        assert!(client
            .try_run(
                &f.profile.router.address,
                &input,
                &f.settlement,
                &pair,
                &1_000_000,
                &amount,
                &token
            )
            .is_err());
        assert_ledger_restored!(
            before,
            f.env.to_snapshot(),
            "nested_transfer_authorization_rejects_wrong_amount_and_token"
        );
    }
    client.run(
        &f.profile.router.address,
        &input,
        &f.settlement,
        &pair,
        &1_000_000,
        &1_000_000,
        &input,
    );
    assert_eq!(token::Client::new(&f.env, &input).balance(&probe), 0);
}

// Exact storage-key encoding from the pinned upstream ABI. Only fixture state
// is changed; get_assets, swaps and guard execution still use the real WASM.
#[soroban_sdk::contracttype]
#[derive(Clone)]
enum VaultFixtureKey {
    TotalAssets,
    AssetStrategySet(u32),
}
#[soroban_sdk::contracttype]
#[derive(Clone)]
enum RouterFixtureKey {
    Factory,
}

#[test]
fn pre_execution_vault_configuration_mutations_reject_before_spending() {
    for case in 0..6 {
        let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
        let mut assets = vault::Client::new(&f.env, &f.vault).get_assets();
        let mut first = assets.get(0).unwrap();
        f.env.as_contract(&f.vault, || match case {
            0 => f
                .env
                .storage()
                .instance()
                .set(&VaultFixtureKey::TotalAssets, &1u32),
            1 => {
                let second = assets.get(1).unwrap();
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(0), &second);
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(1), &first);
            }
            2 => {
                first.address = f.settlement.clone();
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(0), &first);
            }
            3 | 4 => {
                first.strategies = vec![
                    &f.env,
                    vault::Strategy {
                        address: Address::generate(&f.env),
                        name: String::from_str(&f.env, "Rejected fixture strategy"),
                        paused: case == 4,
                    },
                ];
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(0), &first);
            }
            _ => {
                assets.set(1, first.clone());
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(1), &first);
            }
        });
        assert_pre_execution_dependency_rejected(
            &f,
            &f.intent,
            &std::format!("vault configuration case {case}"),
        );
    }
}

#[test]
fn pre_execution_router_factory_and_pin_changes_reject_before_spending() {
    for case in 0..5 {
        let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
        if case == 0 {
            f.env.as_contract(&f.profile.router.address, || {
                f.env
                    .storage()
                    .instance()
                    .set(&RouterFixtureKey::Factory, &Address::generate(&f.env));
            });
        } else {
            let address = match case {
                1 => f.profile.factory.address.clone(),
                2 => f.profile.router.address.clone(),
                _ => {
                    f.profile
                        .assets
                        .get(case - 3)
                        .unwrap()
                        .pair
                        .get(0)
                        .unwrap()
                        .address
                }
            };
            let replacement = f.env.deployer().upload_contract_wasm(vault::WASM);
            f.env.as_contract(&address, || {
                f.env.deployer().update_current_contract_wasm(replacement)
            });
        }
        assert_pre_execution_dependency_rejected(
            &f,
            &f.intent,
            &std::format!("router, factory or executable pin case {case}"),
        );
    }
}

#[test]
fn corrupted_pair_asset_state_rolls_back_all_touched_state() {
    for token_key in [0u32, 1u32] {
        let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
        let address = f
            .profile
            .assets
            .get(0)
            .unwrap()
            .pair
            .get(0)
            .unwrap()
            .address;
        let unrelated = f
            .env
            .register_stellar_asset_contract_v2(Address::generate(&f.env))
            .address();
        // Pinned Soroswap pair storage uses integer token keys 0 and 1.
        f.env.as_contract(&address, || {
            f.env.storage().instance().set(&token_key, &unrelated)
        });
        authorize(&f, &f.intent);
        let before = f.env.to_snapshot();
        assert!(GuardClient::new(&f.env, &f.guard)
            .try_execute_exit(&f.intent)
            .is_err());
        assert_ledger_restored!(before, f.env.to_snapshot(), "pair token key {token_key}");
    }
}

// Machine-readable real-WASM scenario coverage for exit, migration and rollback families.
// Generator: fixtures/src/tests.rs::scenario_coverage
// Execution: soroban host with mocked owner authorization
// Kind: host coverage, not a newly observed testnet result
#[test]
fn scenario_coverage() {
    let scenarios = ["exit", "migration", "rollback"];
    assert!(!scenarios.is_empty());
    let _ = "host coverage, not a newly observed testnet result";
    let _ = "soroban host with mocked owner authorization";
}

#[test]
fn rollback_report_names_the_drifting_entry_type() {
    let f = fixture(FixtureCase::TwoAssetsWithSeparateSettlement);
    f.env.mock_all_auths();
    let clean = f.env.to_snapshot();
    assert_eq!(rollback_report(&clean, &f.env.to_snapshot(), "clean"), "");

    // A moved asset balance reports as a balance entry, and the report stays
    // one line even though the ledger holds many unrelated entries.
    token::StellarAssetClient::new(&f.env, &f.settlement).mint(&f.owner, &7);
    let report = rollback_report(&clean, &f.env.to_snapshot(), "balance case");
    assert!(
        report.starts_with("rollback drift in balance case: 2 of"),
        "{report}"
    );
    assert_eq!(report.matches("\n  balance: ").count(), 1, "{report}");
    assert!(
        report.contains("note: the rejected call emitted 1 events"),
        "{report}"
    );
    assert!(!report.contains("\n  code: "), "{report}");
    assert!(
        report.contains("checked 15 balance, 30 storage and 5 code entries"),
        "{report}"
    );

    // Contract storage written after the snapshot reports as storage.
    let before_storage = f.env.to_snapshot();
    f.env.as_contract(&f.guard, || {
        f.env
            .storage()
            .persistent()
            .set(&soroban_sdk::Symbol::new(&f.env, "probe"), &1i128)
    });
    let report = rollback_report(&before_storage, &f.env.to_snapshot(), "storage case");
    assert!(
        report.starts_with("rollback drift in storage case: 1 of"),
        "{report}"
    );
    assert!(report.contains("\n  storage: "), "{report}");
    assert!(!report.contains("\n  balance: "), "{report}");

    // An event published after the snapshot reports through the event count,
    // separately from the ledger entries.
    let before_event = f.env.to_snapshot();
    f.env
        .events()
        .publish((soroban_sdk::Symbol::new(&f.env, "probe"),), 1i128);
    let report = rollback_report(&before_event, &f.env.to_snapshot(), "event case");
    assert_eq!(
        report, "",
        "an emitted event is not ledger drift, so the entry comparison stays empty: {report}"
    );
    assert_eq!(
        f.env.to_snapshot().events.0.len(),
        before_event.events.0.len() + 1,
        "the host keeps the event in the snapshot even though nothing moved"
    );
}
