import contextlib
import copy
import io
import json
import unittest

from evidence_fields import load_json
import summarize_archive as mod


class ArchiveSummaryTests(unittest.TestCase):
    def setUp(self):
        self.archive = load_json(mod.DEFAULT_ARCHIVE)
        self.entries = load_json(mod.DEFAULT_ENTRIES)
        self.fixture = load_json(mod.DEFAULT_ROLES)

    def summarize(self):
        return mod.summarize(self.archive, self.entries, self.fixture)

    def make_first_entry_absent(self):
        self.entries["before"]["entries"][0].update(status="missing", liveUntilLedger=None)

    def test_public_artifacts_are_summarized_without_modification(self):
        paths = (mod.DEFAULT_ARCHIVE, mod.DEFAULT_ENTRIES, mod.DEFAULT_ROLES)
        before = [path.read_bytes() for path in paths]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(mod.main([]), 0)
        summary = json.loads(output.getvalue())
        self.assertEqual(summary["transaction"]["observedAt"], self.archive["checkedAt"])
        self.assertEqual(summary["transaction"]["ledgers"], {"transaction": 162})
        self.assertEqual(
            summary["transaction"]["outcome"], "historical_transaction_succeeded_outside_rpc_retention"
        )
        roles = [item["role"] for item in summary["ledgerEntries"]]
        self.assertEqual(len(roles), 14)
        self.assertIn("guard contract instance", roles)
        self.assertIn("mierkhat_guard contract code", roles)
        self.assertFalse(any("unrecognized" in role for role in roles))
        self.assertEqual(summary["successfulTransitions"], [])
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_absence_only_sample_has_no_successful_transition(self):
        del self.archive["observation"]
        self.archive["assertions"] = {}
        self.make_first_entry_absent()
        summary, errors = self.summarize()
        self.assertEqual(errors, [])
        self.assertEqual(summary["transaction"]["outcome"], "absent_from_rpc_only")
        self.assertEqual(summary["ledgerEntries"][0]["outcome"], "observed_absent")
        self.assertEqual(summary["successfulTransitions"], [])

    def test_transition_needs_restore_and_later_live_entry(self):
        live = copy.deepcopy(self.entries["before"]["entries"][0])
        self.make_first_entry_absent()
        ledger = self.entries["before"]["ledger"]
        restore = {"rawStatus": "SUCCESS", "hash": "a" * 64, "ledger": ledger + 1}
        after = {"ledger": ledger + 2, "entries": [live]}
        for name, extra in {"restore only": {"restoration": restore}, "live only": {"after": after}}.items():
            with self.subTest(name):
                summary, _ = mod.summarize(self.archive, {**self.entries, **extra}, self.fixture)
                self.assertEqual(summary["successfulTransitions"], [])
        self.entries.update(restoration=restore, after=after)
        summary, errors = self.summarize()
        self.assertEqual(errors, [])
        self.assertEqual(len(summary["successfulTransitions"]), 1)

    def test_inconsistent_records_fail(self):
        cases = {
            "archive.observation.hash": lambda: self.archive["observation"].update(hash="0" * 64),
            "archive.observation:": lambda: self.archive.pop("observation"),
            "archive.checkedAt": lambda: self.archive.pop("checkedAt"),
            "archive.rpcStatus": lambda: self.archive.update(rpcStatus="SUCCESS"),
            "entries.before.entries[1].key": lambda: self.entries["before"]["entries"].__setitem__(
                1, self.entries["before"]["entries"][0]
            ),
            "entries.before.entries[0].liveUntilLedger": lambda: self.entries["before"]["entries"][0].update(
                liveUntilLedger=1
            ),
            "entries.before: unreadable": lambda: self.entries["before"]["entries"][0].update(key="AAAA"),
        }
        for field, change in cases.items():
            with self.subTest(field):
                self.setUp()
                change()
                _, errors = self.summarize()
                self.assertTrue(any(error.startswith(field) for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
