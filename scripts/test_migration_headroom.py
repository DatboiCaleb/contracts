import contextlib
import io
import json
import unittest

import report_migration_headroom as mod


class MigrationHeadroomTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(mod.DEFAULT_PATH.read_text(encoding="utf-8"))

    def row(self, name, index=0):
        return next(r for r in self.data[index]["comparisons"] if r["resource"] == name)

    def first(self):
        report = mod.evaluate(self.data)
        self.assertFalse(report["ok"])
        profile = report["profiles"][0]
        self.assertEqual(profile["status"], "inconclusive")
        self.assertEqual(profile["tightest"], [])
        return profile

    def test_public_artifact_names_route_ledger_and_unit(self):
        report = mod.evaluate(self.data)
        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["profiles"]), 2)
        for profile, ledger in zip(report["profiles"], (5433476, 5433486)):
            [tightest] = profile["tightest"]
            self.assertEqual(tightest["resource"], "largestDataKeyBytes")
            self.assertEqual((tightest["remaining"], tightest["unit"]), (98, "bytes"))
            self.assertEqual(profile["transactionLedger"], ledger)
            self.assertEqual(profile["settingsLedger"], 5433524)
        text = mod.render(report)
        for expected in ("sourceSwaps=2", "transaction ledger 5433476", "98 bytes remaining"):
            self.assertIn(expected, text)

    def test_tied_resources_are_all_reported(self):
        row = self.row("instructions")
        row.update(used=row["limit"] * 152 // 250, headroomPercent=39.2)
        names = [d["resource"] for d in mod.evaluate(self.data)["profiles"][0]["tightest"]]
        self.assertEqual(names, ["instructions", "largestDataKeyBytes"])

    def test_missing_comparison_row_is_inconclusive(self):
        self.data[0]["comparisons"].remove(self.row("largestDataKeyBytes"))
        self.assertIn("largestDataKeyBytes", " ".join(self.first()["errors"]))

    def test_stored_percentage_must_follow_from_used_and_limit(self):
        self.row("memoryBytes")["headroomPercent"] = 99
        self.assertIn("does not follow", " ".join(self.first()["errors"]))

    def test_limit_must_match_the_recorded_setting(self):
        row = self.row("largestDataKeyBytes")
        row.update(limit=1000, headroomPercent=84.8)
        self.assertIn("differs from the recorded setting", " ".join(self.first()["errors"]))

    def test_pass_flags_must_match(self):
        self.row("instructions")["passes"] = False
        self.data[0]["allMeasuredLimitsHaveAtLeast20PercentHeadroom"] = False
        errors = " ".join(self.first()["errors"])
        self.assertIn("'passes' disagrees", errors)
        self.assertIn("allMeasuredLimits", errors)

    def test_duplicate_row_missing_ledger_and_bad_values_are_rejected(self):
        self.data[0]["comparisons"].append(dict(self.row("instructions")))
        del self.data[0]["transactionLedger"]
        self.row("writeBytes")["limit"] = 0
        errors = " ".join(self.first()["errors"])
        self.assertIn("duplicate comparison row", errors)
        self.assertIn("transactionLedger", errors)
        self.assertIn("positive 'limit'", errors)

    def test_empty_or_wrong_shape_is_not_ok(self):
        for data in ([], {}, None):
            self.assertFalse(mod.evaluate(data)["ok"])
        self.assertFalse(mod.evaluate([None])["ok"])

    def test_cli_succeeds_on_the_public_artifact(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(mod.main([]), 0)
        self.assertIn("limiting resource: largestDataKeyBytes", output.getvalue())


if __name__ == "__main__":
    unittest.main()
