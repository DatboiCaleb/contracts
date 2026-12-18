import contextlib
import copy
import io
import unittest

import check_recovery_matrix as mod
from evidence_fields import load_json


class RecoveryMatrixEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.record = load_json(mod.DEFAULT_PATH)

    def errors_after(self, change):
        record = copy.deepcopy(self.record)
        change(record)
        return mod.validate(record)

    def test_public_artifact_passes_and_is_not_modified(self):
        before = mod.DEFAULT_PATH.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main([]), 0)
        self.assertEqual(mod.DEFAULT_PATH.read_bytes(), before)

    def test_duplicate_case_id_and_hash_are_reported(self):
        errors = self.errors_after(lambda r: r["cases"].append(copy.deepcopy(r["cases"][0])))
        for field in mod.UNIQUE_FIELDS:
            self.assertIn(f"cases[4].{field}: duplicates cases[0].{field}", errors)

    def test_missing_observed_hash_is_reported(self):
        errors = self.errors_after(lambda r: r["cases"][1]["observation"].pop("hash"))
        self.assertEqual(errors, ["cases[1].observation.hash: missing observed hash reference"])

    def test_mismatched_status_category_is_reported(self):
        errors = self.errors_after(lambda r: r["cases"][2]["observation"].update(state="failed"))
        self.assertIn("cases[2].observation.state: 'failed' does not match rawStatus 'SUCCESS'", errors)
        self.assertTrue(any(e.startswith("assertions.allFourFaultBoundariesConfirmed:") for e in errors))

    def test_receipt_must_agree_with_status(self):
        cases = {
            "missing": lambda r: r["cases"][0]["observation"].pop("receipt"),
            "other ledger": lambda r: r["cases"][0]["observation"]["receipt"].update(ledger=1),
            "on failure": lambda r: r["cases"][0]["observation"].update(rawStatus="FAILED", state="failed"),
        }
        for name, change in cases.items():
            with self.subTest(name):
                errors = self.errors_after(change)
                self.assertTrue(any(e.startswith("cases[0].observation.receipt") for e in errors), errors)

    def test_malformed_shapes_fail_without_raising(self):
        for record in (None, {}, {"cases": []}, {"cases": [None]}, {"cases": [{"name": []}]}):
            with self.subTest(record=record):
                self.assertTrue(mod.validate(record))


if __name__ == "__main__":
    unittest.main()
