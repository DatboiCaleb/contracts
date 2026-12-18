import contextlib
import copy
import io
import json
import unittest

import check_settings_binding as mod


class SettingsBindingTests(unittest.TestCase):
    def setUp(self):
        self.sample = {
            "network": "synthetic network",
            "protocol": 29,
            "settingsLedger": 100,
            "transactionLedger": 90,
            "settings": {"contract_compute_v0": {"tx_memory_limit": 10}, "contract_data_key_size_bytes": 250},
        }
        self.observation = {
            "network": "synthetic network",
            "settingsLedger": 100,
            "updated_entry": [
                {"contract_compute_v0": {"tx_memory_limit": 10, "extra": 1}},
                {"contract_data_key_size_bytes": 250},
            ],
        }

    def result(self):
        report = mod.evaluate(self.observation, [("synthetic", self.sample)])
        return report, report["samples"][0]

    def test_same_network_ledger_and_values_is_bound(self):
        report, sample = self.result()
        self.assertEqual(sample["status"], "bound")
        self.assertTrue(report["allBound"])

    def test_observation_without_ledger_is_inconclusive_even_when_values_agree(self):
        del self.observation["settingsLedger"]
        report, sample = self.result()
        self.assertEqual(sample["status"], "inconclusive")
        self.assertTrue(sample["valuesAgree"])
        self.assertTrue(report["ok"])
        self.assertFalse(report["allBound"])

    def test_observation_for_another_ledger_or_network_is_inconclusive(self):
        for field, value in (("settingsLedger", 101), ("network", "other"), ("protocol", 30)):
            with self.subTest(field=field):
                original = copy.deepcopy(self.observation)
                self.observation[field] = value
                self.assertEqual(self.result()[1]["status"], "inconclusive")
                self.observation = original

    def test_different_value_at_the_same_ledger_is_mismatched(self):
        self.sample["settings"]["contract_data_key_size_bytes"] = 300
        report, sample = self.result()
        self.assertEqual(sample["status"], "mismatched")
        self.assertFalse(report["ok"])

    def test_incomplete_records_are_inconclusive(self):
        del self.observation["updated_entry"][1]
        sample = self.result()[1]
        self.assertEqual(sample["status"], "inconclusive")
        self.assertFalse(sample["valuesAgree"])
        for field in ("network", "protocol", "settingsLedger", "transactionLedger", "settings"):
            with self.subTest(field=field):
                saved = self.sample.pop(field)
                self.assertIn(f"sample records no {field}", " ".join(self.result()[1]["reasons"]))
                self.sample[field] = saved

    def test_malformed_observation_is_not_ok(self):
        for observation in ({}, {"updated_entry": []}, {"updated_entry": [{"a": 1, "b": 2}]},
                            {"updated_entry": [{"a": 1}, {"a": 1}]}):
            self.assertFalse(mod.evaluate(observation, [("synthetic", self.sample)])["ok"])

    def test_public_artifacts_are_all_inconclusive(self):
        observation = json.loads(mod.DEFAULT_SETTINGS_PATH.read_text(encoding="utf-8"))
        documents = [(p.name, json.loads(p.read_text(encoding="utf-8"))) for p in mod.DEFAULT_SAMPLE_PATHS]
        report = mod.evaluate(observation, documents)
        self.assertEqual(report["errors"], [])
        self.assertEqual([s["status"] for s in report["samples"]], ["inconclusive"] * 3)
        self.assertTrue(all(s["valuesAgree"] for s in report["samples"]))
        # Two different settings ledgers match the same values, so values cannot identify one.
        self.assertEqual({s["settingsLedger"] for s in report["samples"]}, {5414123, 5433524})

    def test_cli_exit_codes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main([]), 0)
            self.assertEqual(mod.main(["--require-bound"]), 1)


if __name__ == "__main__":
    unittest.main()
