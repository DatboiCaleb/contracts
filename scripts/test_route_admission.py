import copy
import json
import unittest

import check_route_admission as mod
import migration_identity as identity

RECORD = json.loads(mod.routes.DEFAULT_ROUTES_PATH.read_text(encoding="utf-8"))
SCOPE = mod.admitted_scope(RECORD)


class RouteAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.bundle = copy.deepcopy(RECORD["bundles"][0])
        self.operations = copy.deepcopy(RECORD["operations"])

    def assert_fails(self, item, fragment):
        result = mod.admit(self.bundle, self.operations, SCOPE)
        self.assertEqual(result["status"], mod.REJECTED)
        self.assertTrue(any(fragment in e for e in result["checks"].get(item, [])), result)

    def test_committed_profiles_are_eligible_for_review(self):
        for bundle in RECORD["bundles"]:
            result = mod.admit(bundle, RECORD["operations"], SCOPE)
            self.assertEqual(result["status"], mod.ELIGIBLE, result)

    def test_plan_without_deployment_is_pending_not_admitted(self):
        del self.bundle["guard"]
        del self.operations["migration_dual_to_mkout"]
        result = mod.admit(self.bundle, self.operations, SCOPE)
        self.assertEqual(result["status"], mod.EVIDENCE_PENDING, result)
        self.assertEqual(result["pendingEvidence"], ["migration_dual_to_mkout"])

    def test_reviewed_flag_does_not_replace_evidence(self):
        self.bundle["reviewed"] = True
        result = mod.admit(self.bundle, {}, SCOPE)
        self.assertEqual(result["status"], mod.EVIDENCE_PENDING, result)

    def test_unsupported_source_and_destination_assets(self):
        other = self.bundle["guard"]
        self.bundle["profile"]["assets"][0]["asset"] = other
        self.assert_fails("supportedAssets", f"source asset {other} is not supported")
        self.setUp()
        self.bundle["migration"]["destination_assets"][0]["asset"] = other
        self.assert_fails("supportedAssets", f"destination asset {other} is not supported")

    def test_source_and_destination_vaults_must_differ(self):
        self.bundle["migration"]["destination"] = dict(self.bundle["profile"]["vault"])
        self.assert_fails("separateVaults", "are the same")

    def test_executables_must_be_the_admitted_pins(self):
        self.bundle["guardWasmHash"] = "1" * 64
        self.assert_fails("pinnedExecutables", "migration executable digest")
        self.setUp()
        self.bundle["profile"]["router"]["wasm_hash"] = "2" * 64
        self.assert_fails("pinnedExecutables", "router identity or executable")

    def test_scope_cannot_expand_to_another_network(self):
        self.bundle["environment"] = "mainnet"
        self.assert_fails("deploymentScope", "only Stellar testnet")

    def test_contradicting_recorded_evidence_fails(self):
        self.operations["migration_dual_to_mkout"]["returnValue"] = (
            self.operations["migration_mkout_to_dual"]["returnValue"])
        self.assert_fails("testnetEvidence", "guard differs")

    def test_synthetic_new_route_between_admitted_assets_is_accepted_as_a_plan(self):
        del self.bundle["guard"]
        self.bundle["epoch"] = "migration-dual-to-synthetic-v1"
        self.bundle["migration"]["destination"]["address"] = RECORD["bundles"][0]["guard"]
        self.bundle["profileHash"] = identity.profile_hash(self.bundle)
        result = mod.admit(self.bundle, {}, SCOPE)
        self.assertEqual(result["status"], mod.EVIDENCE_PENDING, result)

    def test_malformed_candidate_is_rejected(self):
        del self.bundle["migration"]
        self.assert_fails("wellFormed", "malformed candidate")


if __name__ == "__main__":
    unittest.main()
