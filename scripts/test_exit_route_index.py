import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest

import check_exit_route_index as mod


def load(name):
    return json.loads((mod.ROOT / name).read_text(encoding="utf-8"))


def bundle(epoch, vault, output):
    return {
        "epoch": epoch,
        "profileHash": f"profile-{epoch}",
        "guard": f"guard-{epoch}",
        "vaultName": "Same display name",
        "profile": {"vault": {"address": vault}, "settlement": output},
    }


def exit_row(epoch, tx):
    return {
        "epoch": epoch,
        "hash": tx,
        "profileHash": f"profile-{epoch}",
        "observation": {
            "hash": tx,
            "state": "succeeded",
            "ledger": 10,
            "receipt": {"profileHash": f"profile-{epoch}"},
        },
    }


class SyntheticRouteTests(unittest.TestCase):
    def setUp(self):
        self.routes = {"bundles": [bundle("a", "vault-1", "asset-x"), bundle("b", "vault-1", "asset-y")]}
        self.fixture = {"bundle": bundle("c", "vault-2", "asset-x")}
        self.routes["bundles"].append(bundle("d", "vault-2", "asset-y"))
        self.exits = {"operations": {e: exit_row(e, f"tx-{e}") for e in "abcd"}}

    def errors(self):
        return mod.build_index(self.routes, self.fixture, self.exits)[1]

    def assert_error(self, text):
        errors = self.errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(text, errors[0])

    def test_complete_record_is_keyed_by_vault_and_output_not_name(self):
        rows, errors = mod.build_index(self.routes, self.fixture, self.exits)
        self.assertEqual(errors, [])
        self.assertEqual(
            [(r["vault"], r["outputAsset"]) for r in rows],
            [("vault-1", "asset-x"), ("vault-1", "asset-y"), ("vault-2", "asset-x"), ("vault-2", "asset-y")],
        )

    def test_one_missing_exit_row_is_detected(self):
        del self.exits["operations"]["b"]
        self.assert_error("Missing exit evidence for vault vault-1 output asset-y")

    def test_one_missing_route_row_is_detected(self):
        del self.routes["bundles"][1]
        del self.exits["operations"]["b"]
        self.assert_error("Missing route row for vault vault-1 output asset-y")

    def test_one_duplicate_route_row_is_detected(self):
        self.routes["bundles"].append(bundle("e", "vault-1", "asset-x"))
        self.assert_error("Duplicate route row for vault vault-1 output asset-x")

    def test_one_duplicate_exit_row_is_detected(self):
        self.exits["operations"]["a-again"] = exit_row("a", "tx-a")
        self.assert_error("duplicate evidence row for transaction tx-a")

    def test_repeat_run_with_a_new_transaction_is_not_a_duplicate(self):
        self.exits["operations"]["a-regression"] = exit_row("a", "tx-a2")
        rows, errors = mod.build_index(self.routes, self.fixture, self.exits)
        self.assertEqual(errors, [])
        self.assertEqual(len(rows[0]["exitReceipts"]), 2)

    def test_exit_row_without_a_receipt_is_incomplete(self):
        del self.exits["operations"]["a"]["observation"]["receipt"]
        self.assertTrue(any("no decoded receipt" in e for e in self.errors()))

    def test_failed_verification_flag_is_inconsistent(self):
        self.exits["operations"]["a"]["verified"] = {"exactSharesSpent": False}
        self.assertTrue(any("failed verification flag" in e for e in self.errors()))

    def test_receipt_for_another_profile_is_inconsistent(self):
        self.exits["operations"]["a"]["observation"]["receipt"]["profileHash"] = "other"
        self.assertTrue(any("profileHash differs" in e for e in self.errors()))


class PublicArtifactTests(unittest.TestCase):
    def setUp(self):
        self.inputs = [load(mod.ROUTES_FILE), load(mod.FIXTURE_FILE), load(mod.EXITS_FILE)]
        self.committed = json.loads(mod.INDEX_PATH.read_text(encoding="utf-8"))

    def test_committed_index_matches_the_evidence(self):
        rows, errors = mod.build_index(*self.inputs)
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 6)
        self.assertEqual(mod.compare_index(self.committed, rows), [])

    def test_missing_and_duplicate_committed_rows_are_detected(self):
        rows, _ = mod.build_index(*self.inputs)
        missing = copy.deepcopy(self.committed)
        missing["routes"].pop()
        self.assertTrue(any("is missing vault" in e for e in mod.compare_index(missing, rows)))
        duplicate = copy.deepcopy(self.committed)
        duplicate["routes"].append(duplicate["routes"][0])
        self.assertTrue(any("duplicate row" in e for e in mod.compare_index(duplicate, rows)))

    def test_cli_reports_invalid_input_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as directory:
            broken = Path(directory) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(mod.main(["--routes", str(broken)]), 1)
                self.assertEqual(mod.main([]), 0)


if __name__ == "__main__":
    unittest.main()
