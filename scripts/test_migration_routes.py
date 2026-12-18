import copy
import json
import unittest

import check_migration_routes as mod

RECORD = json.loads(mod.DEFAULT_ROUTES_PATH.read_text(encoding="utf-8"))


class MigrationRouteEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.data = copy.deepcopy(RECORD)

    def assert_rejected(self, fragment):
        report = mod.check_routes(self.data)
        self.assertFalse(report["ok"])
        self.assertTrue(any(fragment in e for e in report["errors"]), report["errors"])
        return report

    def test_public_record_passes(self):
        report = mod.check_routes(self.data)
        self.assertEqual(report["errors"], [])
        self.assertEqual([r["missingTransactionReferences"] for r in report["rows"]], [[], []])

    def test_row_with_missing_transaction_reference_is_identified(self):
        del self.data["operations"]["migration_mkout_to_dual"]["hash"]
        report = self.assert_rejected("missing transaction reference 'migration_mkout_to_dual'")
        self.assertEqual(report["rows"][0]["missingTransactionReferences"], [])
        self.assertEqual(report["rows"][1]["missingTransactionReferences"],
                         ["migration_mkout_to_dual"])

    def test_absent_upload_is_reported_on_every_row(self):
        del self.data["operations"]["upload_migration"]
        report = self.assert_rejected("missing transaction reference 'upload_migration'")
        self.assertTrue(all("upload_migration" in r["missingTransactionReferences"]
                            for r in report["rows"]))

    def test_executable_digest_must_match_the_upload(self):
        self.data["bundles"][0]["guardWasmHash"] = "0" * 64
        self.assert_rejected("differs from the uploaded executable digest")

    def test_guard_must_match_the_deployment_return_value(self):
        first, second = self.data["bundles"]
        first["guard"], second["guard"] = second["guard"], first["guard"]
        self.assert_rejected("guard differs from the contract returned by its deployment")

    def test_edited_profile_no_longer_matches_its_hash(self):
        self.data["bundles"][0]["profile"]["max_ledgers"] = 65
        self.assert_rejected("profileHash does not match")

    def test_out_of_range_profile_number_is_reported(self):
        self.data["bundles"][0]["profile"]["max_seconds"] = -1
        self.assert_rejected("not an unsigned integer in range")

    def test_routes_must_be_distinct(self):
        self.data["bundles"][1] = copy.deepcopy(self.data["bundles"][0])
        self.assert_rejected("duplicate route")
        self.assert_rejected("expected route is not recorded")

    def test_unexpected_route_is_rejected(self):
        self.data["bundles"][0]["epoch"] = "migration-dual-to-other-v1"
        self.assert_rejected("differ from the expected route")

    def test_malformed_entry_is_reported_without_crashing(self):
        del self.data["bundles"][0]["profile"]
        self.assert_rejected("malformed entry")


if __name__ == "__main__":
    unittest.main()
