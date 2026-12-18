import copy
import json
import unittest

import check_rollback_evidence as mod

RECORD = json.loads(mod.DEFAULT_ROLLBACK_PATH.read_text(encoding="utf-8"))
ROUTES = json.loads(mod.DEFAULT_ROUTES_PATH.read_text(encoding="utf-8"))


class RollbackEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.record = copy.deepcopy(RECORD)

    def assert_rejected(self, fragment):
        report = mod.validate_rollback(self.record, ROUTES)
        self.assertFalse(report["ok"])
        self.assertTrue(any(fragment in e for e in report["errors"]), report["errors"])

    def test_public_record_passes(self):
        self.assertEqual(mod.validate_rollback(self.record, ROUTES)["errors"], [])

    def test_incomplete_conservation_proof_fails_even_with_consistent_digests(self):
        key = next(iter(self.record["before"]))
        del self.record["before"][key]
        digest = mod.entries_digest(self.record["before"])
        self.record["beforeDigest"] = self.record["afterDigest"] = digest
        self.assert_rejected("conservation proof is incomplete")

    def test_dropping_a_key_too_no_longer_covers_the_footprint(self):
        key = next(iter(self.record["before"]))
        del self.record["before"][key]
        self.record["keys"].remove(key)
        self.assert_rejected("keys do not cover the declared footprint")

    def test_missing_after_digest_fails_the_schema(self):
        del self.record["afterDigest"]
        self.assert_rejected("missing 'afterDigest'")

    def test_changed_after_balances_fail(self):
        self.record["afterDigest"] = "0" * 64
        self.assert_rejected("balances after the failure are not shown to be equal")

    def test_edited_before_balance_breaks_the_digest(self):
        first, second = list(self.record["before"])[:2]
        self.record["before"][first] = self.record["before"][second]
        self.assert_rejected("beforeDigest does not match")

    def test_result_status_must_be_the_destination_minimum_failure(self):
        for errors in ([1008], [1012, 1013]):
            self.record["observedErrors"] = errors
            self.assert_rejected("result status")

    def test_identifiers_must_belong_to_the_recorded_route(self):
        self.record["epoch"] = "migration-dual-to-mkout-v1"
        self.assert_rejected("footprint has no ledger entry of the guard")
        self.record["epoch"] = "migration-unknown-to-dual-v1"
        self.assert_rejected("not a recorded migration route")

    def test_unknown_fields_and_wrong_types_fail_the_schema(self):
        self.record["ledger"] = True
        self.record["extra"] = 1
        self.assert_rejected("record.ledger must be integer")
        self.assert_rejected("unknown field 'extra'")

    def test_unenforced_schema_keywords_are_refused(self):
        with self.assertRaises(ValueError):
            mod.schema_errors("x", {"type": "string", "maxLength": 1})


if __name__ == "__main__":
    unittest.main()
