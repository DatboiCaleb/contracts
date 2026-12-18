use super::*;
use mierkhat_migration::{MigrationClient, MigrationIntent, MigrationProfile};
use soroban_sdk::testutils::Events;
use soroban_sdk::{vec, Symbol, TryFromVal, Val};
const MIGRATION: &[u8] =
    include_bytes!("../../../target/wasm32v1-none/release/mierkhat_migration.wasm");

fn setup(multi_destination: bool) -> (Fixture, Address, Address, MigrationIntent) {
    setup_with_destination_reserve(multi_destination, 10_000_000_000)
}
fn setup_with_destination_reserve(
    multi_destination: bool,
    destination_reserve: i128,
) -> (Fixture, Address, Address, MigrationIntent) {
    let f = fixture(if multi_destination {
        FixtureCase::TwoAssetsWithSeparateSettlement
    } else {
        FixtureCase::OneAssetWithSeparateSettlement
    });
    let e = &f.env;
    e.mock_all_auths();
    let admin = Address::generate(e);
    let extra = e
        .register_stellar_asset_contract_v2(admin.clone())
        .address();
    token::StellarAssetClient::new(e, &extra).mint(&f.owner, &1_000_000_000_000);
    router::Client::new(e, &f.profile.router.address).add_liquidity(
        &f.settlement,
        &extra,
        &100_000_000_000,
        &100_000_000_000,
        &1,
        &1,
        &f.owner,
        &2000,
    );
    let assets = if multi_destination {
        vec![e, f.assets.get(0).unwrap(), extra]
    } else {
        vec![e, f.settlement.clone()]
    };
    let configs = assets
        .iter()
        .map(|a| vault::AssetStrategySet {
            address: a,
            strategies: vec![e],
        })
        .collect::<std::vec::Vec<_>>();
    let destination = e.register(
        vault::WASM,
        (
            Vec::from_slice(e, &configs),
            Map::from_array(
                e,
                [
                    (0u32, admin.clone()),
                    (1, admin.clone()),
                    (2, admin.clone()),
                    (3, admin.clone()),
                ],
            ),
            0u32,
            admin,
            0u32,
            f.profile.router.address.clone(),
            Map::from_array(
                e,
                [
                    (
                        String::from_str(e, "name"),
                        String::from_str(e, "Destination"),
                    ),
                    (String::from_str(e, "symbol"), String::from_str(e, "DST")),
                ],
            ),
            false,
        ),
    );
    let amounts = assets
        .iter()
        .map(|_| destination_reserve)
        .collect::<std::vec::Vec<_>>();
    let top_up = destination_reserve.saturating_sub(800_000_000_000);
    if top_up > 0 {
        for asset in assets.iter() {
            token::StellarAssetClient::new(e, &asset).mint(&f.owner, &top_up);
        }
    }
    vault::Client::new(e, &destination).deposit(
        &Vec::from_slice(e, &amounts),
        &Vec::from_slice(e, &amounts),
        &f.owner,
        &false,
    );
    let routes = assets
        .iter()
        .map(|a| mierkhat_migration::AssetRoute {
            asset: a.clone(),
            pair: if a == f.settlement {
                vec![e]
            } else {
                let pair_address = router::Client::new(e, &f.profile.router.address)
                    .router_pair_for(&a, &f.settlement);
                let p = pin(e, &pair_address, pair::WASM);
                vec![
                    e,
                    mierkhat_migration::CodePin {
                        address: p.address,
                        wasm_hash: p.wasm_hash,
                    },
                ]
            },
        })
        .collect::<std::vec::Vec<_>>();
    // Convert identical ABI structures through XDR values, without linking either executable.
    let value: Val = f.profile.clone().into_val(e);
    let source = mierkhat_migration::RouteProfile::try_from_val(e, &value).unwrap();
    let dest_pin = pin(e, &destination, vault::WASM);
    let profile = MigrationProfile {
        source,
        destination: mierkhat_migration::CodePin {
            address: dest_pin.address,
            wasm_hash: dest_pin.wasm_hash,
        },
        destination_assets: Vec::from_slice(e, &routes),
    };
    let guard = e.register(MIGRATION, (profile,));
    let value: Val = f.intent.clone().into_val(e);
    let mut exit = mierkhat_migration::ExitIntent::try_from_val(e, &value).unwrap();
    exit.guard = guard.clone();
    exit.profile_hash = MigrationClient::new(e, &guard).profile_hash();
    let draft = MigrationIntent {
        exit,
        convert_inputs: if multi_destination {
            vec![e, 400_000_000, 400_000_000]
        } else {
            vec![e, 0]
        },
        min_deposit: if multi_destination {
            vec![e, 1, 1]
        } else {
            vec![e, 1]
        },
        min_destination_shares: 1,
    };
    e.mock_auths(&[]);
    (f, destination, guard, draft)
}
fn auth(f: &Fixture, guard: &Address, draft: &MigrationIntent) {
    f.env.mock_auths(&[MockAuth {
        address: &f.owner,
        invoke: &MockAuthInvoke {
            contract: guard,
            fn_name: "execute_migration",
            args: (draft.clone(),).into_val(&f.env),
            sub_invokes: &[MockAuthInvoke {
                contract: &f.vault,
                fn_name: "transfer",
                args: (f.owner.clone(), guard.clone(), draft.exit.shares).into_val(&f.env),
                sub_invokes: &[],
            }],
        },
    }]);
}
#[test]
fn full_balance_migration_spends_all_source_shares_and_credits_receipt_delta() {
    let (f, destination, guard, mut draft) = setup(true);
    let e = &f.env;
    let source_balance_before = token::Client::new(e, &f.vault).balance(&f.owner);
    let destination_balance_before = token::Client::new(e, &destination).balance(&f.owner);
    draft.exit.shares = source_balance_before;
    auth(&f, &guard, &draft);

    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    let source_balance_after = token::Client::new(e, &f.vault).balance(&f.owner);
    let destination_balance_after = token::Client::new(e, &destination).balance(&f.owner);

    assert_eq!(receipt.destination, destination);
    assert_eq!(receipt.owner, f.owner);
    assert_eq!(receipt.shares_spent, source_balance_before);
    assert_eq!(source_balance_after, 0);
    assert_eq!(
        destination_balance_after - destination_balance_before,
        receipt.destination_shares
    );
    assert!(receipt.destination_shares > 0);
}

#[test]
fn partial_migrations_preserve_remainders_and_refund_every_asset() {
    for multi in [false, true] {
        let (f, destination, guard, draft) = setup(multi);
        let e = &f.env;
        let before = token::Client::new(e, &f.vault).balance(&f.owner);
        let dest_before = token::Client::new(e, &destination).balance(&f.owner);
        // Donations include source and destination shares as well as tracked SAC assets.
        let tokens = vec![
            e,
            f.assets.get(0).unwrap(),
            f.settlement.clone(),
            f.vault.clone(),
            destination.clone(),
        ];
        for token_address in tokens.iter() {
            token::Client::new(e, &token_address)
                .mock_auths(&[MockAuth {
                    address: &f.owner,
                    invoke: &MockAuthInvoke {
                        contract: &token_address,
                        fn_name: "transfer",
                        args: (f.owner.clone(), guard.clone(), 12345i128).into_val(e),
                        sub_invokes: &[],
                    },
                }])
                .transfer(&f.owner, &guard, &12345);
        }
        auth(&f, &guard, &draft);
        let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
        assert_eq!(
            token::Client::new(e, &f.vault).balance(&f.owner),
            before - 12345 - draft.exit.shares
        );
        assert_eq!(
            token::Client::new(e, &destination).balance(&f.owner),
            dest_before - 12345 + receipt.destination_shares
        );
        assert!(receipt.destination_shares > 0 && before - draft.exit.shares > 0);
        for token_address in tokens.iter() {
            assert_eq!(token::Client::new(e, &token_address).balance(&guard), 12345);
        }
        assert!(MigrationClient::new(e, &guard)
            .try_execute_migration(&draft)
            .is_err());
    }
}
#[derive(Clone, Debug, Eq, PartialEq)]
struct MigrationFixtureState {
    source_shares: i128,
    destination_shares: i128,
    owner_assets: std::vec::Vec<i128>,
    guard_assets: std::vec::Vec<i128>,
}

fn tracked_tokens(f: &Fixture, destination: &Address) -> std::vec::Vec<Address> {
    let mut candidates = std::vec![f.vault.clone(), destination.clone(), f.settlement.clone(),];
    for asset in f.assets.iter() {
        candidates.push(asset);
    }
    for set in vault::Client::new(&f.env, destination).get_assets().iter() {
        candidates.push(set.address);
    }
    let mut tokens = std::vec::Vec::new();
    for token_address in candidates {
        if !tokens.contains(&token_address) {
            tokens.push(token_address);
        }
    }
    tokens
}

fn fixture_state(f: &Fixture, destination: &Address, guard: &Address) -> MigrationFixtureState {
    let e = &f.env;
    let tokens = tracked_tokens(f, destination);
    MigrationFixtureState {
        source_shares: token::Client::new(e, &f.vault).balance(&f.owner),
        destination_shares: token::Client::new(e, destination).balance(&f.owner),
        owner_assets: tokens
            .iter()
            .map(|asset| token::Client::new(e, asset).balance(&f.owner))
            .collect(),
        guard_assets: tokens
            .iter()
            .map(|asset| token::Client::new(e, asset).balance(guard))
            .collect(),
    }
}

fn intent_reserved(f: &Fixture, guard: &Address, draft: &MigrationIntent) -> bool {
    f.env.as_contract(guard, || {
        f.env
            .storage()
            .temporary()
            .has(&mierkhat_migration::Key::Used(
                draft.exit.owner.clone(),
                draft.exit.intent_id.clone(),
            ))
    })
}

fn migration_event_count(f: &Fixture, guard: &Address) -> usize {
    let guard_address: soroban_sdk::xdr::ScAddress = guard.into();
    let guard_id = match guard_address {
        soroban_sdk::xdr::ScAddress::Contract(id) => id,
        _ => panic!("guard is a contract address"),
    };
    f.env
        .to_snapshot()
        .events
        .0
        .iter()
        .filter(|snapshot| !snapshot.failed_call)
        .filter(|snapshot| snapshot.event.contract_id == Some(guard_id.clone()))
        .filter(|snapshot| {
            let soroban_sdk::xdr::ContractEventBody::V0(body) = &snapshot.event.body;
            matches!(
                body.topics.first(),
                Some(soroban_sdk::xdr::ScVal::Symbol(topic))
                    if topic.0.as_slice() == b"migrate_v1"
            )
        })
        .count()
}

#[test]
fn failed_migration_leaves_original_intent_balances_and_receipt_unconsumed() {
    let (f, destination, guard, original) = setup(true);
    let baseline = fixture_state(&f, &destination, &guard);
    let mut failing = original.clone();
    // Bound the failure to the fixture's destination state: unreachable signed minimum.
    failing.min_destination_shares = baseline.destination_shares + 1;
    auth(&f, &guard, &failing);
    let ledger_before = f.env.to_snapshot().ledger;
    let events_before = migration_event_count(&f, &guard);

    let failure = MigrationClient::new(&f.env, &guard).try_execute_migration(&failing);
    assert_eq!(
        failure,
        Err(Ok(soroban_sdk::Error::from_contract_error(1012)))
    );
    let rollback_evidence = f.env.to_snapshot().ledger;
    assert_eq!(ledger_before, rollback_evidence);
    assert_eq!(baseline, fixture_state(&f, &destination, &guard));
    assert!(!intent_reserved(&f, &guard, &failing));
    assert_eq!(events_before, migration_event_count(&f, &guard));

    // The original intent is untouched and still executable on this fixture.
    auth(&f, &guard, &original);
    let receipt = MigrationClient::new(&f.env, &guard).execute_migration(&original);
    let events_after_success = migration_event_count(&f, &guard);
    let committed_state = fixture_state(&f, &destination, &guard);
    assert_eq!(receipt.intent_id, original.exit.intent_id);
    assert_eq!(receipt.shares_spent, original.exit.shares);
    assert_eq!(
        committed_state.source_shares,
        baseline.source_shares - original.exit.shares
    );
    assert_eq!(
        committed_state.destination_shares,
        baseline.destination_shares + receipt.destination_shares
    );
    assert_eq!(committed_state.guard_assets, baseline.guard_assets);
    assert!(intent_reserved(&f, &guard, &original));
    assert_eq!(events_before + 1, events_after_success);
}

#[test]
fn receipt_matches_destination_for_one_and_two_asset_destinations() {
    for multi in [false, true] {
        let (f, destination, guard, draft) = setup(multi);
        let e = &f.env;
        let profile = MigrationClient::new(e, &guard).profile();
        assert_eq!(profile.destination.address, destination);
        let mut tracked = Vec::new(e);
        for asset in f.assets.iter() {
            tracked.push_back(asset);
        }
        if !tracked.contains(&f.settlement) {
            tracked.push_back(f.settlement.clone());
        }
        for route in profile.destination_assets.iter() {
            if !tracked.contains(&route.asset) {
                tracked.push_back(route.asset);
            }
        }
        let owner_before: std::vec::Vec<i128> = tracked
            .iter()
            .map(|asset| token::Client::new(e, &asset).balance(&f.owner))
            .collect();
        let guard_before: std::vec::Vec<i128> = tracked
            .iter()
            .map(|asset| token::Client::new(e, &asset).balance(&guard))
            .collect();
        let shares_before = token::Client::new(e, &destination).balance(&f.owner);
        auth(&f, &guard, &draft);
        let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
        assert_eq!(receipt.destination, destination);
        assert_eq!(receipt.owner, f.owner);
        assert_eq!(receipt.shares_spent, draft.exit.shares);
        assert_eq!(receipt.deposited.len(), draft.min_deposit.len());
        assert_eq!(receipt.converted.len(), draft.convert_inputs.len());
        assert_eq!(receipt.withdrawn.len(), draft.exit.min_withdraw.len());
        assert_eq!(receipt.swapped_out.len(), draft.exit.min_swap.len());
        assert_eq!(receipt.refund_assets, tracked);
        assert_eq!(receipt.refunds.len(), tracked.len());
        for i in 0..receipt.deposited.len() {
            assert!(receipt.deposited.get(i).unwrap() >= draft.min_deposit.get(i).unwrap());
        }
        for (i, asset) in tracked.iter().enumerate() {
            let refund = receipt.refunds.get(i as u32).unwrap();
            assert!(refund >= 0);
            assert_eq!(
                token::Client::new(e, &asset).balance(&f.owner),
                owner_before[i] + refund
            );
            assert_eq!(
                token::Client::new(e, &asset).balance(&guard),
                guard_before[i]
            );
        }
        assert!(receipt.destination_shares > 0);
        assert_eq!(
            token::Client::new(e, &destination).balance(&f.owner),
            shares_before + receipt.destination_shares
        );
    }
}

#[test]
fn destination_minimum_failure_reverts_every_ledger_entry() {
    let (f, _, guard, mut draft) = setup(true);
    draft.min_destination_shares = 100_000_000_000_000;
    auth(&f, &guard, &draft);
    let before = f.env.to_snapshot().ledger;
    assert_eq!(
        MigrationClient::new(&f.env, &guard).try_execute_migration(&draft),
        Err(Ok(soroban_sdk::Error::from_contract_error(1012)))
    );
    assert_eq!(before, f.env.to_snapshot().ledger);
    draft.min_destination_shares = 1;
    auth(&f, &guard, &draft);
    MigrationClient::new(&f.env, &guard).execute_migration(&draft);
}

#[test]
fn settlement_deposit_is_counted_once_in_receipt_totals() {
    let (f, destination, guard, draft) = setup(false);
    let e = &f.env;
    assert_eq!(draft.convert_inputs, vec![e, 0]);
    let owner_before = token::Client::new(e, &f.settlement).balance(&f.owner);
    let guard_before = token::Client::new(e, &f.settlement).balance(&guard);
    let destination_before = token::Client::new(e, &f.settlement).balance(&destination);
    let shares_before = token::Client::new(e, &destination).balance(&f.owner);
    auth(&f, &guard, &draft);
    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    assert_eq!(receipt.destination, destination);
    assert_eq!(receipt.deposited.len(), 1);
    assert_eq!(receipt.converted, vec![e, 0]);
    assert_eq!(
        receipt
            .refund_assets
            .iter()
            .filter(|asset| *asset == f.settlement)
            .count(),
        1
    );
    let index = receipt.refund_assets.first_index_of(&f.settlement).unwrap();
    let refund = receipt.refunds.get(index).unwrap();
    let deposited = receipt.deposited.get(0).unwrap();
    assert_eq!(deposited + refund, receipt.received);
    assert_eq!(deposited, receipt.received);
    assert_eq!(refund, 0);
    assert_eq!(
        token::Client::new(e, &f.settlement).balance(&f.owner),
        owner_before + refund
    );
    assert_eq!(
        token::Client::new(e, &f.settlement).balance(&guard),
        guard_before
    );
    assert_eq!(
        token::Client::new(e, &f.settlement).balance(&destination),
        destination_before + deposited
    );
    assert_eq!(
        token::Client::new(e, &destination).balance(&f.owner),
        shares_before + receipt.destination_shares
    );
}

#[test]
fn migration_deadlines_are_exclusive_and_rejection_preserves_full_state() {
    for multi in [false, true] {
        for expire_time in [false, true] {
            let (f, _, guard, draft) = setup(multi);
            auth(&f, &guard, &draft);
            f.env.ledger().with_mut(|ledger| {
                if expire_time {
                    ledger.timestamp = draft.exit.valid_before_time;
                } else {
                    ledger.sequence_number = draft.exit.valid_before_ledger;
                }
            });
            let before = f.env.to_snapshot().ledger;
            assert_eq!(
                MigrationClient::new(&f.env, &guard).try_execute_migration(&draft),
                Err(Ok(soroban_sdk::Error::from_contract_error(1003)))
            );
            assert_eq!(before, f.env.to_snapshot().ledger);
        }
    }
}

#[test]
fn migration_succeeds_at_the_last_valid_time_and_ledger() {
    for multi in [false, true] {
        let (f, destination, guard, draft) = setup(multi);
        auth(&f, &guard, &draft);
        f.env.ledger().with_mut(|ledger| {
            ledger.timestamp = draft.exit.valid_before_time - 1;
            ledger.sequence_number = draft.exit.valid_before_ledger - 1;
        });
        let source_before = token::Client::new(&f.env, &f.vault).balance(&f.owner);
        let destination_before = token::Client::new(&f.env, &destination).balance(&f.owner);
        let receipt = MigrationClient::new(&f.env, &guard).execute_migration(&draft);
        assert_eq!(receipt.timestamp, draft.exit.valid_before_time - 1);
        assert_eq!(receipt.ledger, draft.exit.valid_before_ledger - 1);
        assert_eq!(
            token::Client::new(&f.env, &f.vault).balance(&f.owner),
            source_before - draft.exit.shares
        );
        assert_eq!(
            token::Client::new(&f.env, &destination).balance(&f.owner),
            destination_before + receipt.destination_shares
        );
    }
}
#[test]
fn large_destination_reserves_keep_exact_integer_amounts() {
    // One past the largest integer a host Number represents exactly.
    let reserve: i128 = 9_007_199_254_740_993;
    assert!(reserve > (1i128 << 53));
    let (f, destination, guard, draft) = setup_with_destination_reserve(true, reserve);
    let e = &f.env;
    let profile = MigrationClient::new(e, &guard).profile();
    let assets: std::vec::Vec<Address> = profile
        .destination_assets
        .iter()
        .map(|route| route.asset)
        .collect();
    assert_eq!(assets.len(), 2);
    let reserve_before: std::vec::Vec<i128> = assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&destination))
        .collect();
    assert_eq!(reserve_before, std::vec![reserve, reserve]);
    let owner_before: std::vec::Vec<i128> = assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&f.owner))
        .collect();
    let guard_before: std::vec::Vec<i128> = assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&guard))
        .collect();
    let shares_before = token::Client::new(e, &destination).balance(&f.owner);
    auth(&f, &guard, &draft);
    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    let limiting = core::cmp::min(
        receipt.converted.get(0).unwrap(),
        receipt.converted.get(1).unwrap(),
    );
    assert!(limiting > 0);
    assert_eq!(receipt.deposited, vec![e, limiting, limiting]);
    for (i, asset) in assets.iter().enumerate() {
        let deposited = receipt.deposited.get(i as u32).unwrap();
        assert_eq!(
            token::Client::new(e, asset).balance(&destination),
            reserve_before[i] + deposited
        );
        let index = receipt.refund_assets.first_index_of(asset).unwrap();
        let refund = receipt.refunds.get(index).unwrap();
        assert_eq!(
            token::Client::new(e, asset).balance(&f.owner),
            owner_before[i] + refund
        );
        assert_eq!(
            token::Client::new(e, asset).balance(&guard),
            guard_before[i]
        );
    }
    assert!(receipt.destination_shares > 0);
    assert_eq!(
        token::Client::new(e, &destination).balance(&f.owner),
        shares_before + receipt.destination_shares
    );
}

#[test]
fn missing_auth_expiry_and_overspending_are_rejected() {
    let (f, _, guard, draft) = setup(true);
    let before = f.env.to_snapshot().ledger;
    assert!(MigrationClient::new(&f.env, &guard)
        .try_execute_migration(&draft)
        .is_err());
    assert_eq!(before, f.env.to_snapshot().ledger);
    let mut invalid = draft.clone();
    invalid.exit.valid_before_time = 1000;
    auth(&f, &guard, &invalid);
    let before = f.env.to_snapshot().ledger;
    assert!(MigrationClient::new(&f.env, &guard)
        .try_execute_migration(&invalid)
        .is_err());
    assert_eq!(before, f.env.to_snapshot().ledger);
    invalid = draft.clone();
    invalid.convert_inputs = vec![&f.env, i128::MAX, 0];
    auth(&f, &guard, &invalid);
    let before = f.env.to_snapshot().ledger;
    assert!(MigrationClient::new(&f.env, &guard)
        .try_execute_migration(&invalid)
        .is_err());
    assert_eq!(before, f.env.to_snapshot().ledger);
}

#[test]
fn replaying_a_finished_migration_keeps_the_first_receipt_and_balances() {
    // One fresh fixture, and the same valid intent used twice.
    let (f, destination, guard, draft) = setup(true);
    let e = &f.env;
    let balances_now = || {
        [
            token::Client::new(e, &f.vault).balance(&f.owner),
            token::Client::new(e, &destination).balance(&f.owner),
            token::Client::new(e, &f.settlement).balance(&f.owner),
            token::Client::new(e, &f.vault).balance(&guard),
            token::Client::new(e, &destination).balance(&guard),
            token::Client::new(e, &f.settlement).balance(&guard),
            token::Client::new(e, &f.settlement).balance(&destination),
        ]
    };

    // Baseline first, so the first call has something clear to move from.
    let baseline_balances = balances_now();
    use soroban_sdk::testutils::Events as _;
    assert!(e
        .events()
        .all()
        .filter_by_contract(&guard)
        .events()
        .is_empty());
    auth(&f, &guard, &draft);
    let first_receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    assert_eq!(first_receipt.destination, destination);
    assert_eq!(first_receipt.owner, f.owner);
    assert_eq!(first_receipt.intent_id, draft.exit.intent_id);
    assert_eq!(first_receipt.shares_spent, draft.exit.shares);
    assert!(first_receipt.destination_shares > 0);
    assert_eq!(first_receipt.ledger, e.ledger().sequence());
    assert_eq!(first_receipt.timestamp, e.ledger().timestamp());
    assert_eq!(
        e.events().all().filter_by_contract(&guard),
        vec![
            e,
            (
                guard.clone(),
                vec![e, soroban_sdk::Symbol::new(e, "migrate_v1").into_val(e)],
                first_receipt.clone().into_val(e),
            ),
        ]
    );

    // Keep the committed result separate from the replay attempt below.
    let committed_balances = balances_now();
    assert_eq!(
        committed_balances[0],
        baseline_balances[0] - draft.exit.shares
    );
    assert_eq!(
        committed_balances[1],
        baseline_balances[1] + first_receipt.destination_shares
    );

    // The replay gets fresh auth for the same intent. It should still be
    // refused as already executed, with no second receipt and no movement.
    auth(&f, &guard, &draft);
    let ledger_before_replay = e.to_snapshot().ledger;
    assert_eq!(
        MigrationClient::new(e, &guard).try_execute_migration(&draft),
        Err(Ok(soroban_sdk::Error::from_contract_error(1008)))
    );
    assert!(e
        .events()
        .all()
        .filter_by_contract(&guard)
        .events()
        .is_empty());
    assert_eq!(balances_now(), committed_balances);
    assert_eq!(e.to_snapshot().ledger, ledger_before_replay);
}

#[test]
fn changed_destination_code_or_strategy_rejects_before_spending() {
    for strategy in [false, true] {
        let (f, destination, guard, draft) = setup(true);
        if strategy {
            let mut first = vault::Client::new(&f.env, &destination)
                .get_assets()
                .get(0)
                .unwrap();
            first.strategies = vec![
                &f.env,
                vault::Strategy {
                    address: Address::generate(&f.env),
                    name: String::from_str(&f.env, "Unsupported strategy"),
                    paused: false,
                },
            ];
            f.env.as_contract(&destination, || {
                f.env
                    .storage()
                    .instance()
                    .set(&VaultFixtureKey::AssetStrategySet(0), &first)
            });
        } else {
            let hash = f.env.deployer().upload_contract_wasm(router::WASM);
            f.env.as_contract(&destination, || {
                f.env.deployer().update_current_contract_wasm(hash)
            });
        }
        auth(&f, &guard, &draft);
        let before = f.env.to_snapshot().ledger;
        assert_eq!(
            MigrationClient::new(&f.env, &guard).try_execute_migration(&draft),
            Err(Ok(soroban_sdk::Error::from_contract_error(1007)))
        );
        assert_eq!(before, f.env.to_snapshot().ledger);
    }
}

#[test]
fn malformed_deposit_vectors_and_wrong_recipient_roll_back() {
    let (f, _, guard, draft) = setup(true);
    for case in 0..3 {
        let mut bad = draft.clone();
        match case {
            0 => bad.min_deposit = vec![&f.env, 1],
            1 => bad.min_deposit = vec![&f.env, 0, 1],
            _ => bad.exit.recipient = Address::generate(&f.env),
        }
        auth(&f, &guard, &bad);
        let before = f.env.to_snapshot().ledger;
        assert!(MigrationClient::new(&f.env, &guard)
            .try_execute_migration(&bad)
            .is_err());
        assert_eq!(before, f.env.to_snapshot().ledger);
    }
}

fn hex32(value: &BytesN<32>) -> std::string::String {
    value
        .to_array()
        .iter()
        .map(|b| std::format!("{b:02x}"))
        .collect()
}
fn json_escape(value: &str) -> std::string::String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

#[test]
fn host_two_fresh_partial_migration_resource_benchmark() {
    let (f, destination, guard, draft) = setup(true);
    let e = &f.env;
    let tracked = tracked_tokens(&f, &destination);
    let profile = MigrationClient::new(e, &guard).profile();
    let deposit_assets: std::vec::Vec<Address> = profile
        .destination_assets
        .iter()
        .map(|route| route.asset)
        .collect();
    let baseline = fixture_state(&f, &destination, &guard);
    let mut moves = std::vec::Vec::new();

    for move_index in 0..2u8 {
        let before_move = fixture_state(&f, &destination, &guard);
        let destination_before: std::vec::Vec<i128> = deposit_assets
            .iter()
            .map(|asset| token::Client::new(e, asset).balance(&destination))
            .collect();
        let mut intent = draft.clone();
        intent.exit.intent_id = BytesN::from_array(e, &[7 + move_index; 32]);
        auth(&f, &guard, &intent);

        // Exclude fixture setup, auth setup, balance reads and assertions from this sample.
        e.cost_estimate().budget().reset_unlimited();
        let receipt = MigrationClient::new(e, &guard).execute_migration(&intent);
        let invocation_resources = std::format!("{:?}", e.cost_estimate().resources());
        assert!(invocation_resources.starts_with("InvocationResources"));

        assert_eq!(receipt.intent_id, intent.exit.intent_id);
        assert_eq!(receipt.owner, f.owner);
        assert_eq!(receipt.destination, destination);
        assert_eq!(receipt.shares_spent, intent.exit.shares);
        assert!(receipt.destination_shares > 0);
        assert_eq!(receipt.withdrawn.len(), intent.exit.min_withdraw.len());
        assert_eq!(receipt.swapped_out.len(), intent.exit.min_swap.len());
        assert_eq!(receipt.converted.len(), intent.convert_inputs.len());
        assert_eq!(receipt.deposited.len(), deposit_assets.len() as u32);
        let mut expected_refund_assets = std::vec![f.settlement.clone()];
        for asset in f.assets.iter() {
            if !expected_refund_assets.contains(&asset) {
                expected_refund_assets.push(asset);
            }
        }
        for asset in deposit_assets.iter() {
            if !expected_refund_assets.contains(asset) {
                expected_refund_assets.push(asset.clone());
            }
        }
        assert_eq!(
            receipt.refund_assets.len(),
            expected_refund_assets.len() as u32
        );

        let after_move = fixture_state(&f, &destination, &guard);
        assert_eq!(
            after_move.source_shares,
            before_move.source_shares - intent.exit.shares
        );
        assert_eq!(
            after_move.destination_shares,
            before_move.destination_shares + receipt.destination_shares
        );
        assert_eq!(after_move.guard_assets, before_move.guard_assets);
        for (i, asset) in receipt.refund_assets.iter().enumerate() {
            let tracked_index = tracked.iter().position(|token| *token == asset).unwrap();
            let refund = receipt.refunds.get(i as u32).unwrap();
            assert!(refund >= 0);
            assert_eq!(
                after_move.owner_assets[tracked_index],
                before_move.owner_assets[tracked_index] + refund
            );
            assert_eq!(
                after_move.guard_assets[tracked_index],
                before_move.guard_assets[tracked_index]
            );
        }
        for (i, asset) in deposit_assets.iter().enumerate() {
            let deposited = receipt.deposited.get(i as u32).unwrap();
            assert!(deposited > 0);
            assert_eq!(
                token::Client::new(e, asset).balance(&destination),
                destination_before[i] + deposited
            );
        }

        moves.push(std::format!(
            "    {{\n      \"move\": {},\n      \"intent_id\": \"{}\",\n      \"committed_receipt\": {{\n        \"shares_spent\": {},\n        \"received\": {},\n        \"destination_shares\": {},\n        \"withdrawn_debug\": \"{}\",\n        \"swapped_out_debug\": \"{}\",\n        \"deposited_debug\": \"{}\",\n        \"converted_debug\": \"{}\",\n        \"refunds_debug\": \"{}\"\n      }},\n      \"invocation_resources_debug\": \"{}\"\n    }}",
            move_index as u32 + 1,
            hex32(&intent.exit.intent_id),
            receipt.shares_spent,
            receipt.received,
            receipt.destination_shares,
            json_escape(&std::format!("{:?}", receipt.withdrawn)),
            json_escape(&std::format!("{:?}", receipt.swapped_out)),
            json_escape(&std::format!("{:?}", receipt.deposited)),
            json_escape(&std::format!("{:?}", receipt.converted)),
            json_escape(&std::format!("{:?}", receipt.refunds)),
            json_escape(&invocation_resources),
        ));
    }

    let after_two_successes = fixture_state(&f, &destination, &guard);
    assert!(after_two_successes.source_shares > 0);

    // Keep the rejected move and its rollback evidence separate from both samples.
    let mut rejected = draft.clone();
    rejected.exit.intent_id = BytesN::from_array(e, &[9; 32]);
    rejected.min_destination_shares = 100_000_000_000_000;
    auth(&f, &guard, &rejected);
    let before_rejection = fixture_state(&f, &destination, &guard);
    let ledger_before_rejection = e.to_snapshot().ledger;
    let events_before_rejection = migration_event_count(&f, &guard);
    assert_eq!(before_rejection, after_two_successes);
    assert_eq!(
        MigrationClient::new(e, &guard).try_execute_migration(&rejected),
        Err(Ok(soroban_sdk::Error::from_contract_error(1012)))
    );
    assert_eq!(ledger_before_rejection, e.to_snapshot().ledger);
    assert_eq!(before_rejection, fixture_state(&f, &destination, &guard));
    assert!(!intent_reserved(&f, &guard, &rejected));
    assert_eq!(events_before_rejection, migration_event_count(&f, &guard));

    let output = std::format!(
        "{{\n  \"kind\": \"host-only migration benchmark; not a signed ledger transaction or evidence about the currently deployed executable\",\n  \"measurement_method\": \"one fresh deterministic fixture; reset the host budget immediately before each execute_migration call and capture invocation resources immediately after, so setup, baseline reads and assertions are outside both samples\",\n  \"baseline\": {{\n    \"source_shares\": {},\n    \"destination_shares\": {},\n    \"owner_assets_debug\": \"{}\",\n    \"guard_assets_debug\": \"{}\"\n  }},\n  \"moves\": [\n{}\n  ],\n  \"rejected\": {{\n    \"error_code\": 1012,\n    \"intent_id\": \"{}\",\n    \"rollback_preserved\": true,\n    \"baseline_source_shares\": {}\n  }}\n}}\n",
        baseline.source_shares,
        baseline.destination_shares,
        json_escape(&std::format!("{:?}", baseline.owner_assets)),
        json_escape(&std::format!("{:?}", baseline.guard_assets)),
        moves.join(",\n"),
        hex32(&rejected.exit.intent_id),
        before_rejection.source_shares,
    );
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    std::fs::create_dir_all(root.join(".tooling")).unwrap();
    std::fs::write(root.join(".tooling/host-migration-benchmark.json"), output).unwrap();
}

#[test]
fn second_destination_asset_limits_deposit_and_refunds_the_rest() {
    let (f, destination, guard, mut draft) = setup(true);
    let e = &f.env;
    draft.convert_inputs = vec![e, 400_000_000, 100_000_000];
    let profile = MigrationClient::new(e, &guard).profile();
    let assets: std::vec::Vec<Address> = profile
        .destination_assets
        .iter()
        .map(|route| route.asset)
        .collect();
    assert_eq!(assets.len(), 2);
    let tracked = std::vec![assets[0].clone(), assets[1].clone(), f.settlement.clone()];
    let owner_before: std::vec::Vec<i128> = tracked
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&f.owner))
        .collect();
    let guard_before: std::vec::Vec<i128> = tracked
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&guard))
        .collect();
    let destination_before: std::vec::Vec<i128> = assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&destination))
        .collect();
    let shares_before = token::Client::new(e, &destination).balance(&f.owner);
    auth(&f, &guard, &draft);
    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    let first_converted = receipt.converted.get(0).unwrap();
    let second_converted = receipt.converted.get(1).unwrap();
    assert!(second_converted > 0 && second_converted < first_converted);
    assert_eq!(
        receipt.deposited,
        vec![e, second_converted, second_converted]
    );
    let refund_of = |asset: &Address| {
        let index = receipt.refund_assets.first_index_of(asset).unwrap();
        receipt.refunds.get(index).unwrap()
    };
    assert_eq!(refund_of(&assets[0]), first_converted - second_converted);
    assert_eq!(refund_of(&assets[1]), 0);
    assert_eq!(refund_of(&f.settlement), receipt.received - 500_000_000);
    for (i, asset) in tracked.iter().enumerate() {
        assert_eq!(
            token::Client::new(e, asset).balance(&f.owner),
            owner_before[i] + refund_of(asset)
        );
        assert_eq!(
            token::Client::new(e, asset).balance(&guard),
            guard_before[i]
        );
    }
    for (i, asset) in assets.iter().enumerate() {
        assert_eq!(
            token::Client::new(e, asset).balance(&destination),
            destination_before[i] + receipt.deposited.get(i as u32).unwrap()
        );
    }
    assert!(receipt.destination_shares > 0);
    assert_eq!(
        token::Client::new(e, &destination).balance(&f.owner),
        shares_before + receipt.destination_shares
    );
}

#[test]
fn partial_migration_reports_only_newly_minted_destination_shares() {
    let (f, destination, guard, mut draft) = setup(true);
    let e = &f.env;
    let profile = MigrationClient::new(e, &guard).profile();
    let deposit_assets: std::vec::Vec<Address> = profile
        .destination_assets
        .iter()
        .map(|route| route.asset)
        .collect();
    assert_eq!(deposit_assets.len(), 2);

    // Give the owner a large pre-existing destination share position before the migration.
    let extra_deposit: i128 = 500_000_000_000;
    let amounts = vec![e, extra_deposit, extra_deposit];
    e.mock_all_auths();
    vault::Client::new(e, &destination).deposit(&amounts, &amounts, &f.owner, &false);
    e.mock_auths(&[]);
    let existing_destination_shares = token::Client::new(e, &destination).balance(&f.owner);
    assert!(existing_destination_shares > extra_deposit);

    let tracked = tracked_tokens(&f, &destination);
    let baseline = fixture_state(&f, &destination, &guard);
    assert_eq!(baseline.destination_shares, existing_destination_shares);
    assert!(baseline.source_shares > draft.exit.shares);
    let destination_assets_before: std::vec::Vec<i128> = deposit_assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&destination))
        .collect();
    draft.exit.intent_id = BytesN::from_array(e, &[0x54; 32]);
    auth(&f, &guard, &draft);

    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);
    assert_eq!(migration_event_count(&f, &guard), 1);
    let committed = fixture_state(&f, &destination, &guard);

    // The receipt records only the newly minted delta, not the existing destination position.
    assert!(receipt.destination_shares > 0);
    assert!(receipt.destination_shares < existing_destination_shares);
    assert_eq!(
        committed.destination_shares,
        existing_destination_shares + receipt.destination_shares
    );
    assert_eq!(
        committed.destination_shares - existing_destination_shares,
        receipt.destination_shares
    );
    assert_eq!(receipt.shares_spent, draft.exit.shares);
    assert_eq!(
        committed.source_shares,
        baseline.source_shares - draft.exit.shares
    );
    assert_eq!(committed.guard_assets, baseline.guard_assets);
    for (i, asset) in receipt.refund_assets.iter().enumerate() {
        let tracked_index = tracked.iter().position(|token| *token == asset).unwrap();
        let refund = receipt.refunds.get(i as u32).unwrap();
        assert!(refund >= 0);
        assert_eq!(
            committed.owner_assets[tracked_index],
            baseline.owner_assets[tracked_index] + refund
        );
        assert_eq!(
            committed.guard_assets[tracked_index],
            baseline.guard_assets[tracked_index]
        );
    }
    for (i, asset) in deposit_assets.iter().enumerate() {
        let deposited = receipt.deposited.get(i as u32).unwrap();
        assert_eq!(
            token::Client::new(e, asset).balance(&destination),
            destination_assets_before[i] + deposited
        );
    }

    // Keep rejected-move rollback evidence separate from the committed receipt and balances.
    let mut rejected = draft.clone();
    rejected.exit.intent_id = BytesN::from_array(e, &[0x55; 32]);
    // Existing destination shares do not satisfy a minimum for newly minted shares.
    rejected.min_destination_shares = existing_destination_shares + 1;
    auth(&f, &guard, &rejected);
    let before_rejection = fixture_state(&f, &destination, &guard);
    let ledger_before_rejection = e.to_snapshot().ledger;
    assert_eq!(before_rejection, committed);
    assert_eq!(
        MigrationClient::new(e, &guard).try_execute_migration(&rejected),
        Err(Ok(soroban_sdk::Error::from_contract_error(1012)))
    );
    assert_eq!(migration_event_count(&f, &guard), 0);
    assert_eq!(fixture_state(&f, &destination, &guard), committed);
    assert_eq!(e.to_snapshot().ledger, ledger_before_rejection);
    assert!(!intent_reserved(&f, &guard, &rejected));
}

#[test]
fn fresh_intent_after_idle_ledgers_executes_within_new_bounds() {
    let (f, destination, guard, original) = setup(true);
    let e = &f.env;
    let profile_before = MigrationClient::new(e, &guard).profile();
    let profile_hash_before = MigrationClient::new(e, &guard).profile_hash();

    // Advance the controlled host well past the old 64-ledger/300-second deadline window.
    e.ledger().with_mut(|ledger| {
        ledger.sequence_number = ledger.sequence_number.checked_add(1_000).unwrap();
        ledger.timestamp = ledger.timestamp.checked_add(5_000).unwrap();
    });
    let now = e.ledger().timestamp();
    let ledger_now = e.ledger().sequence();
    assert_eq!(MigrationClient::new(e, &guard).profile(), profile_before);
    assert_eq!(
        MigrationClient::new(e, &guard).profile_hash(),
        profile_hash_before
    );

    let profile = MigrationClient::new(e, &guard).profile();
    let deposit_assets: std::vec::Vec<Address> = profile
        .destination_assets
        .iter()
        .map(|route| route.asset)
        .collect();
    let tracked = tracked_tokens(&f, &destination);
    let baseline = fixture_state(&f, &destination, &guard);
    let destination_assets_before: std::vec::Vec<i128> = deposit_assets
        .iter()
        .map(|asset| token::Client::new(e, asset).balance(&destination))
        .collect();

    let mut fresh = original.clone();
    fresh.exit.intent_id = BytesN::from_array(e, &[0x63; 32]);
    fresh.exit.valid_before_time = now + 300;
    fresh.exit.valid_before_ledger = ledger_now + 64;
    assert!(now < fresh.exit.valid_before_time);
    assert!(ledger_now < fresh.exit.valid_before_ledger);
    auth(&f, &guard, &fresh);

    let receipt = MigrationClient::new(e, &guard).execute_migration(&fresh);
    assert_eq!(migration_event_count(&f, &guard), 1);
    let committed = fixture_state(&f, &destination, &guard);

    // The committed receipt and balances are measured separately from the post-idle baseline.
    assert_eq!(receipt.intent_id, fresh.exit.intent_id);
    assert_eq!(receipt.timestamp, now);
    assert_eq!(receipt.ledger, ledger_now);
    assert!(receipt.timestamp < fresh.exit.valid_before_time);
    assert!(receipt.ledger < fresh.exit.valid_before_ledger);
    assert_eq!(receipt.shares_spent, fresh.exit.shares);
    assert!(receipt.destination_shares > 0);
    assert_eq!(
        committed.source_shares,
        baseline.source_shares - fresh.exit.shares
    );
    assert_eq!(
        committed.destination_shares,
        baseline.destination_shares + receipt.destination_shares
    );
    assert_eq!(committed.guard_assets, baseline.guard_assets);
    for (i, asset) in receipt.refund_assets.iter().enumerate() {
        let tracked_index = tracked.iter().position(|token| *token == asset).unwrap();
        let refund = receipt.refunds.get(i as u32).unwrap();
        assert!(refund >= 0);
        assert_eq!(
            committed.owner_assets[tracked_index],
            baseline.owner_assets[tracked_index] + refund
        );
        assert_eq!(
            committed.guard_assets[tracked_index],
            baseline.guard_assets[tracked_index]
        );
    }
    for (i, asset) in deposit_assets.iter().enumerate() {
        let deposited = receipt.deposited.get(i as u32).unwrap();
        assert_eq!(
            token::Client::new(e, asset).balance(&destination),
            destination_assets_before[i] + deposited
        );
    }

    // Keep failure and rollback evidence for the old expired intent separate from the committed move.
    auth(&f, &guard, &original);
    let before_rejection = fixture_state(&f, &destination, &guard);
    let ledger_before_rejection = e.to_snapshot().ledger;
    assert_eq!(before_rejection, committed);
    assert_eq!(
        MigrationClient::new(e, &guard).try_execute_migration(&original),
        Err(Ok(soroban_sdk::Error::from_contract_error(1003)))
    );
    assert_eq!(migration_event_count(&f, &guard), 0);
    assert_eq!(fixture_state(&f, &destination, &guard), committed);
    assert_eq!(e.to_snapshot().ledger, ledger_before_rejection);
    assert!(!intent_reserved(&f, &guard, &original));
}

#[test]
fn successful_migration_emits_one_guard_event_with_the_committed_receipt() {
    let (f, destination, guard, draft) = setup(true);
    let e = &f.env;

    assert_eq!(migration_event_count(&f, &guard), 0);
    assert_eq!(migration_event_count(&f, &f.vault), 0);
    assert_eq!(migration_event_count(&f, &destination), 0);

    auth(&f, &guard, &draft);
    let receipt = MigrationClient::new(e, &guard).execute_migration(&draft);

    // The migration event belongs to the trusted migration emitter, not either vault.
    assert_eq!(migration_event_count(&f, &guard), 1);
    assert_eq!(migration_event_count(&f, &f.vault), 0);
    assert_eq!(migration_event_count(&f, &destination), 0);
    assert_eq!(
        e.events().all().filter_by_contract(&guard),
        vec![
            e,
            (
                guard.clone(),
                vec![e, Symbol::new(e, "migrate_v1").into_val(e)],
                receipt.clone().into_val(e),
            ),
        ]
    );

    // Event identifiers and accounting fields are the committed receipt values.
    assert_eq!(receipt.intent_id, draft.exit.intent_id);
    assert_eq!(receipt.owner, draft.exit.owner);
    assert_eq!(receipt.destination, destination);
    assert_eq!(receipt.shares_spent, draft.exit.shares);
    assert!(receipt.destination_shares > 0);
}
