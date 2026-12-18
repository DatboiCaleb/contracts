import contextlib
import copy
import io
from pathlib import Path
import tempfile
import unittest

import check_crash_recovery as mod
from evidence_fields import load_json


class CrashRecoveryEvidenceTests(unittest.TestCase):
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

    def test_mismatched_observed_hash_names_the_field(self):
        errors = self.errors_after(lambda r: r["observation"].update(hash="0" * 64))
        self.assertEqual(errors, ["observation.hash: does not match hash"])

    def test_incomplete_and_inconsistent_records_name_the_field(self):
        cases = {
            "observation.hash": lambda r: r["observation"].pop("hash"),
            "observation": lambda r: r.pop("observation"),
            "observation.state": lambda r: r["observation"].update(state="failed"),
            "observation.ledger": lambda r: r["observation"].pop("ledger"),
            "observation.rawStatus": lambda r: r["observation"].update(rawStatus="FAILED", state="failed"),
            "signedEnvelopeDigest": lambda r: r.pop("signedEnvelopeDigest"),
            "assertions.restartRecoveredSameHash": lambda r: r["assertions"].update(restartRecoveredSameHash=False),
            "network": lambda r: r.update(network="other"),
        }
        for field, change in cases.items():
            with self.subTest(field):
                errors = self.errors_after(change)
                self.assertTrue(any(e.startswith(f"{field}:") for e in errors), errors)

    def test_unreadable_record_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            path.write_text("{", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(mod.main(["--file", str(path)]), 1)


if __name__ == "__main__":
    unittest.main()
