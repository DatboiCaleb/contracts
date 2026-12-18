import contextlib
import io
import json
import unittest

import check_restoration_outcome as mod


def entry(name, status="live", until=200):
    return {"key": name, "status": status, "liveUntilLedger": until}


class RestorationOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.live = {
            "before": {"ledger": 100, "entries": [entry("one"), entry("two", until=150)]},
            "earliestExpiryLedger": 151,
            "missingCount": 0,
            "status": mod.WAITING_STATUS,
            "archivedToLiveTransitionVerified": False,
        }
        self.restored = {
            "before": {"ledger": 300, "entries": [entry("one", "missing", 200), entry("two", until=900)]},
            "missingCount": 1,
            "status": "restored",
            "restoration": {"hash": "restore-tx", "rawStatus": "SUCCESS", "ledger": 310},
            "after": {"ledger": 311, "entries": [entry("one", until=900), entry("two", until=900)]},
            "followUpReceipt": {"hash": "exit-tx", "rawStatus": "SUCCESS", "ledger": 312},
            "archivedToLiveTransitionVerified": True,
        }

    def assert_outcome(self, data, outcome, ok=True):
        report = mod.evaluate(data)
        self.assertEqual(report["outcome"], outcome, report)
        self.assertEqual(report["errors"] == [], ok, report["errors"])
        return report

    def test_live(self):
        self.assert_outcome(self.live, "live")

    def test_restore_of_live_entries_is_still_only_live(self):
        self.live["restoration"] = {"hash": "restore-tx", "rawStatus": "SUCCESS", "ledger": 110}
        self.assert_outcome(self.live, "live")

    def test_observed_missing(self):
        data = {"before": self.restored["before"], "archivedToLiveTransitionVerified": False}
        report = self.assert_outcome(data, "observed_missing")
        self.assertTrue(report["restorationGaps"])

    def test_verified_restored(self):
        self.assert_outcome(self.restored, "verified_restored")

    def test_each_missing_proof_blocks_verified_restored(self):
        for field in ("restoration", "after", "followUpReceipt"):
            with self.subTest(field=field):
                saved = self.restored.pop(field)
                self.assert_outcome(self.restored, "inconclusive", ok=False)
                self.restored["archivedToLiveTransitionVerified"] = False
                self.assert_outcome(self.restored, "observed_missing")
                self.restored[field] = saved
                self.restored["archivedToLiveTransitionVerified"] = True

    def test_key_still_missing_after_restore_is_not_restored(self):
        self.restored["after"]["entries"][0] = entry("one", "missing", 200)
        self.restored["archivedToLiveTransitionVerified"] = False
        self.assert_outcome(self.restored, "observed_missing")

    def test_readiness_claimed_as_restoration_is_inconclusive(self):
        self.live["archivedToLiveTransitionVerified"] = True
        self.assert_outcome(self.live, "inconclusive", ok=False)

    def test_inconsistent_records_are_inconclusive(self):
        cases = {
            "live past expiry": {"before": {"ledger": 500, "entries": [entry("one")]}},
            "missing count": {"missingCount": 1},
            "earliest expiry": {"earliestExpiryLedger": 999},
            "unknown status": {"before": {"ledger": 100, "entries": [entry("one", "maybe")]}},
            "repeated key": {"before": {"ledger": 100, "entries": [entry("one"), entry("one")]}},
            "no entries": {"before": {"ledger": 100, "entries": []}},
            "flag absent": {"archivedToLiveTransitionVerified": None},
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.assert_outcome({**self.live, **change}, "inconclusive", ok=False)

    def test_public_artifact_is_live_and_not_restored(self):
        data = json.loads(mod.DEFAULT_PATH.read_text(encoding="utf-8"))
        report = self.assert_outcome(data, "live")
        self.assertEqual(report["entries"]["live"], 14)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main([]), 0)
            self.assertEqual(mod.main(["--require-restored"]), 1)


if __name__ == "__main__":
    unittest.main()
