import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("abi_intent", Path(__file__).with_name("check_exit_intent_example.py"))
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)


class CommittedVectorTests(unittest.TestCase):
    def setUp(self):
        _, self.intent, self.keys, self.profile, _ = example.load_evidence()

    def test_committed_vector_has_two_converted_underlyings(self):
        self.assertEqual(len(self.profile["assets"]), 2)
        self.assertNotIn(self.profile["settlement"], [route["asset"] for route in self.profile["assets"]])
        example.check_alignment(self.intent, self.profile)

    def test_committed_vector_fields_are_declared_and_sorted(self):
        example.check_declared_fields(self.keys, self.intent)
        self.assertEqual(self.keys, sorted(self.keys))

    def test_nested_routes_are_records_not_pair_lists(self):
        self.assertEqual(set(self.profile["assets"][0]), {"asset", "pair"})
        self.assertEqual(set(self.profile["assets"][0]["pair"][0]), {"address", "wasm_hash"})


class AlignmentFailureTests(unittest.TestCase):
    def setUp(self):
        _, self.intent, _, self.profile, _ = example.load_evidence()

    def test_short_withdrawal_vector_fails(self):
        intent = copy.deepcopy(self.intent)
        intent["min_withdraw"] = intent["min_withdraw"][:1]
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(intent, self.profile)
        self.assertIn("length disagrees", str(caught.exception))

    def test_zero_swap_minimum_on_converted_route_fails(self):
        intent = copy.deepcopy(self.intent)
        intent["min_swap"] = [0, 1]
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(intent, self.profile)
        self.assertIn("positive min_swap", str(caught.exception))

    def test_settlement_route_cannot_be_the_underlying(self):
        profile = copy.deepcopy(self.profile)
        profile["assets"][0]["asset"] = profile["settlement"]
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(self.intent, profile)
        self.assertIn("settlement token itself", str(caught.exception))

    def test_route_without_exactly_one_pair_fails(self):
        profile = copy.deepcopy(self.profile)
        profile["assets"][1]["pair"] = []
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(self.intent, profile)
        self.assertIn("exactly one direct pair", str(caught.exception))

    def test_duplicate_asset_fails(self):
        profile = copy.deepcopy(self.profile)
        profile["assets"][1]["asset"] = profile["assets"][0]["asset"]
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(self.intent, profile)
        self.assertIn("duplicate asset", str(caught.exception))

    def test_single_underlying_vector_fails(self):
        profile = copy.deepcopy(self.profile)
        profile["assets"] = profile["assets"][:1]
        intent = copy.deepcopy(self.intent)
        intent["min_withdraw"] = [1]
        intent["min_swap"] = [1]
        with self.assertRaises(ValueError) as caught:
            example.check_alignment(intent, profile)
        self.assertIn("two underlyings", str(caught.exception))


class DocumentTests(unittest.TestCase):
    def setUp(self):
        _, self.intent, _, self.profile, _ = example.load_evidence()
        self.block = example.render(self.intent, self.profile)

    def test_committed_document_matches_the_vector(self):
        example.check_document(example.DOC.read_text(), self.block)

    def test_one_changed_digit_fails(self):
        document = example.DOC.read_text().replace('"min_receive": 1', '"min_receive": 2', 1)
        with self.assertRaises(ValueError) as caught:
            example.check_document(document, self.block)
        self.assertIn("differs from the committed vector", str(caught.exception))

    def test_missing_markers_fail(self):
        document = example.DOC.read_text().replace(example.END, "")
        with self.assertRaises(ValueError) as caught:
            example.check_document(document, self.block)
        self.assertIn("missing the example markers", str(caught.exception))

    def test_rendered_block_names_both_routes(self):
        for route in self.profile["assets"]:
            self.assertIn(route["asset"], self.block)
        self.assertIn("| 1 |", self.block)


if __name__ == "__main__":
    unittest.main()
