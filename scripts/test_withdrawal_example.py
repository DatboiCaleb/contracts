import copy
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("withdrawal_example", Path(__file__).with_name("check_withdrawal_example.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
BASE = json.loads(mod.EXAMPLE.read_text())
TYPES = mod.TYPES.read_text()
DOC = mod.DOC.read_text()


def mutated(path, value):
    data = copy.deepcopy(BASE)
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return data


class WithdrawalExampleTests(unittest.TestCase):
    def fails(self, data, text, doc=DOC, types=TYPES):
        with self.assertRaises(ValueError) as caught:
            mod.verify(data, types, doc)
        self.assertIn(text, str(caught.exception))

    def test_committed_example_reconciles(self):
        mod.verify(BASE, TYPES, DOC)

    def test_received_must_equal_withdrawal_plus_swap_output(self):
        self.fails(mutated(["receipt", "received"], 1350001), "received differs")

    def test_unknown_receipt_field_fails(self):
        data = copy.deepcopy(BASE)
        data["receipt"]["payout"] = 1
        self.fails(data, "does not exist")

    def test_missing_receipt_field_fails(self):
        data = copy.deepcopy(BASE)
        del data["receipt"]["swapped_out"]
        self.fails(data, "not demonstrated")

    def test_field_removed_from_type_fails(self):
        self.fails(BASE, "does not exist", types=TYPES.replace("pub swapped_out: Vec<i128>,", ""))

    def test_amount_missing_from_documentation_fails(self):
        self.fails(BASE, "missing from", doc=DOC.replace("1,350,000", "1_350_000"))

    def test_vector_length_must_follow_profile(self):
        self.fails(mutated(["receipt", "withdrawn"], [1000000]), "length")


if __name__ == "__main__":
    unittest.main()
