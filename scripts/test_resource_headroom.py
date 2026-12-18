import copy
import json
import unittest

import check_resource_headroom as mod

WITHDRAWAL, MIGRATION = (json.loads(p.read_text(encoding="utf-8")) for p in mod.DEFAULT_PATHS)


class ResourceHeadroomTests(unittest.TestCase):
    def setUp(self):
        self.sample = copy.deepcopy(WITHDRAWAL)

    def row(self, name):
        return next(r for r in self.sample["comparisons"] if r["resource"] == name)

    def set_used(self, name, used):
        """Rewrite a row consistently, so only its basis can be wrong."""
        row = self.row(name)
        row["used"] = used
        row["headroomPercent"] = (row["limit"] - used) / row["limit"] * 100

    def assert_rejected(self, fragment):
        report = mod.check_evidence(self.sample)
        self.assertFalse(report["ok"])
        self.assertTrue(any(fragment in e for e in report["errors"]), report["errors"])

    def test_public_records_pass_unchanged(self):
        for data in (WITHDRAWAL, MIGRATION):
            self.assertEqual(mod.check_evidence(data)["errors"], [])

    def test_measured_value_in_a_declared_row_is_rejected(self):
        self.set_used("instructions", self.sample["metrics"]["cpu_insn"])
        self.assert_rejected("is not the declared instructions")

    def test_declared_value_in_a_measured_row_is_rejected(self):
        self.set_used("memoryBytes", self.sample["declaredResources"]["instructions"])
        self.assert_rejected("is not the measured mem_byte")

    def test_limit_of_another_resource_is_rejected(self):
        self.row("writeBytes")["limit"] = self.row("diskReadBytes")["limit"]
        self.assert_rejected("is not tx_max_write_bytes")

    def test_summary_must_follow_from_its_own_row(self):
        self.row("instructions")["headroomPercent"] = 95.0
        self.assert_rejected("headroomPercent does not follow")
        self.setUp()
        self.sample[mod.FLAG] = False
        self.assert_rejected("disagrees with the rows")

    def test_missing_consumed_or_limit_field_is_incomplete(self):
        for field in ("used", "limit"):
            self.setUp()
            del self.row("instructions")[field]
            self.assert_rejected("incomplete or malformed")

    def test_missing_and_unknown_resources_are_rejected(self):
        self.row("instructions")["resource"] = "cpuSeconds"
        self.assert_rejected("unknown resource")
        self.assert_rejected("exactly once")

    def test_measured_usage_cannot_exceed_the_declared_budget(self):
        self.sample["metrics"]["cpu_insn"] = 10**9
        self.assert_rejected("measured cpu_insn exceeds declared instructions")

    def test_each_sample_of_a_list_is_checked_separately(self):
        data = copy.deepcopy(MIGRATION)
        data[1]["comparisons"][0]["used"] = data[0]["comparisons"][0]["used"]
        report = mod.check_evidence(data)
        self.assertTrue(report["errors"])
        self.assertTrue(all(e.startswith("sample 1:") for e in report["errors"]))


if __name__ == "__main__":
    unittest.main()
