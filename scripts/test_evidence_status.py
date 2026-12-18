import copy
from datetime import datetime, timezone
import contextlib
import hashlib
import io
import importlib.util
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("evidence_status", HERE / "evidence_status.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

EVIDENCE = HERE.parent / "evidence"
REF = datetime(2026, 12, 17, tzinfo=timezone.utc)


def load(name):
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))


class JourneyStageTests(unittest.TestCase):
    def test_public_journey_has_one_guarded_receipt(self):
        rep = mod.journey_report(load("freighter-journey.json"))
        self.assertEqual(rep["guarded_receipts_counted"], ["exit"])
        stages = {r["name"]: r["stage"] for r in rep["operations"]}
        self.assertTrue(all(s == mod.STAGE_VERIFIED for s in stages.values()))
        guarded = [r["name"] for r in rep["operations"] if r["guarded"]]
        self.assertEqual(guarded, ["exit"])

    def test_hash_without_outcome_is_only_submitted(self):
        rec = copy.deepcopy(load("freighter-journey.json"))
        rec["operations"]["exit"] = {"hash": "ab" * 32}
        rep = mod.journey_report(rec)
        exit_row = next(r for r in rep["operations"] if r["name"] == "exit")
        self.assertEqual(exit_row["stage"], mod.STAGE_SUBMITTED)
        self.assertEqual(rep["guarded_receipts_counted"], [])

    def test_inconsistent_records_are_not_counted(self):
        base = load("freighter-journey.json")
        cases = {
            "failed": lambda e: e.update(state="failed", rawStatus="FAILED"),
            "no ledger": lambda e: e.pop("ledger"),
            "receipt ledger mismatch": lambda e: e["receipt"].update(ledger=1),
            "bad hash": lambda e: e.update(hash="XYZ"),
            "not confirmed": lambda e: e.update(stage="submitted"),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                rec = copy.deepcopy(base)
                mutate(rec["operations"]["exit"])
                rep = mod.journey_report(rec)
                row = next(r for r in rep["operations"] if r["name"] == "exit")
                self.assertEqual(row["stage"], mod.STAGE_INCONSISTENT)
                self.assertTrue(row["problems"])
                self.assertEqual(rep["guarded_receipts_counted"], [])

    def test_operation_without_hash_is_wallet_observation_only(self):
        row = mod.classify_operation("approval", {"observedAt": "2026-10-27T00:00:00Z"})
        self.assertEqual(row["stage"], mod.STAGE_WALLET)


class AdvisorySeparationTests(unittest.TestCase):
    def test_exit_tools_advisory_checks_are_not_receipts(self):
        rep = mod.journey_report(load("freighter-exit-tools.json"))
        self.assertEqual(
            rep["read_only_advisory"],
            ["readiness", "sharedMigrationReview", "smallestTokenUnitPlan", "watch", "watchReview"],
        )
        names = {r["name"] for r in rep["operations"]}
        self.assertTrue(set(rep["read_only_advisory"]).isdisjoint(names))
        self.assertEqual(len(rep["guarded_receipts_counted"]), 3)

    def test_advisory_section_with_hash_never_adds_a_receipt(self):
        rec = copy.deepcopy(load("freighter-exit-tools.json"))
        rec["assertions"]["watch"]["hash"] = "cd" * 32
        rec["assertions"]["watch"]["ledger"] = 5
        self.assertEqual(len(mod.journey_report(rec)["guarded_receipts_counted"]), 3)

    def test_unknown_assertion_section_is_unclassified(self):
        rec = copy.deepcopy(load("freighter-exit-tools.json"))
        rec["assertions"]["novel"] = {"ok": True}
        self.assertEqual(mod.journey_report(rec)["unclassified_assertions"], ["novel"])


class IdentityChangeTests(unittest.TestCase):
    def test_public_artifact_is_cancellation_observation_not_receipt(self):
        res = mod.classify_identity_change(load("freighter-migration-identity-change.json"))
        self.assertEqual(res["category"], "wallet_cancellation_observation")
        self.assertFalse(res["counts_as_migration_receipt"])
        self.assertEqual(res["problems"], [])

    def test_incomplete_or_inconsistent_synthetic_records(self):
        base = load("freighter-migration-identity-change.json")
        incomplete = {k: v for k, v in base.items() if k != "assertions"}
        with_hash = dict(copy.deepcopy(base), hash="ab" * 32)
        for rec in (incomplete, with_hash, {}):
            res = mod.classify_identity_change(rec)
            self.assertEqual(res["category"], "incomplete_or_inconsistent")
            self.assertFalse(res["counts_as_migration_receipt"])
            self.assertTrue(res["problems"])

    def test_report_routes_identity_record_away_from_journey_table(self):
        rep = mod.build_report(EVIDENCE / "freighter-migration-identity-change.json", REF, 30)
        self.assertIn("identity_change", rep)
        self.assertNotIn("journey", rep)


class FreshnessTests(unittest.TestCase):
    def test_historical_relative_to_reference_date_and_preserves_ledgers(self):
        rec = load("testnet-journey.json")
        fr = mod.freshness(rec, REF, 30)
        self.assertEqual(fr["label"], "historical")
        self.assertIn(5413948, fr["ledgers"])
        self.assertIn("c2c0daa727beb8ae74e8a14abea6ad124da2f2ee23905cb4e337cc6ce6ba608e", fr["hashes"])
        self.assertEqual(fr["latest_observation"], "2026-10-27T09:32:49.064000+00:00")

    def test_recent_when_reference_is_close(self):
        ref = datetime(2026, 10, 28, tzinfo=timezone.utc)
        self.assertEqual(mod.freshness(load("testnet-journey.json"), ref, 30)["label"], "recent")

    def test_undated_future_and_invalid_timestamps(self):
        self.assertEqual(mod.freshness({"hash": "a"}, REF, 30)["label"], "undated")
        self.assertEqual(mod.freshness({"observedAt": "2027-01-01T00:00:00Z"}, REF, 30)["label"], "inconsistent")
        fr = mod.freshness({"observedAt": "yesterday"}, REF, 30)
        self.assertEqual(fr["label"], "undated")
        self.assertEqual(fr["invalid_timestamps"], ["yesterday"])


class ReadOnlyTests(unittest.TestCase):
    def test_reports_do_not_mutate_evidence_files(self):
        paths = [EVIDENCE / n for n in mod.DEFAULT_FILES]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main(["--reference-date", "2026-12-17", "--format", "json"]), 0)
        after = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
