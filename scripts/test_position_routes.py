import copy
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "check_position_routes",
    Path(__file__).with_name("check_position_routes.py"),
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class PositionRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.routes = json.loads(mod.ROUTES.read_text(encoding="utf-8"))
        cls.freighter = json.loads(mod.FREIGHTER.read_text(encoding="utf-8"))
        cls.guard_lib = mod.GUARD_LIB.read_text(encoding="utf-8")
        cls.guard_types = mod.GUARD_TYPES.read_text(encoding="utf-8")

    def report(self):
        return mod.validate(self.routes, self.freighter, self.guard_lib, self.guard_types)

    def test_two_profiles_refer_to_same_vault_share_token(self):
        report = self.report()
        self.assertEqual(
            report["shareToken"],
            "CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX",
        )
        self.assertEqual(len(report["profiles"]), 2)
        self.assertEqual(
            {p["settlementSymbol"] for p in report["profiles"]},
            {"MKA", "MKB"},
        )
        self.assertTrue(all(item["shareToken"] == report["shareToken"] for item in report["operations"]))
        self.assertEqual(
            {item["epoch"] for item in report["operations"]},
            {"positions-dual-mka-v1", "positions-dual-mkb-v1"},
        )

    def test_profile_vault_mismatch_is_rejected(self):
        routes = copy.deepcopy(self.routes)
        for bundle in routes["bundles"]:
            if bundle["epoch"] == "positions-dual-mkb-v1":
                bundle["profile"]["vault"]["address"] = (
                    "CCBNJ4BD3TT6A3ZTUXT2IRGZ2ONUQ3KVQLGOTLF4W5DLCKDU7LUPEJIG"
                )
        with self.assertRaisesRegex(ValueError, "same vault"):
            mod.validate(routes, self.freighter, self.guard_lib, self.guard_types)

    def test_receipt_profile_hash_mismatch_is_rejected(self):
        freighter = copy.deepcopy(self.freighter)
        freighter["operations"]["positions-dual-mka-v1"]["observation"]["receipt"][
            "profileHash"
        ] = "0" * 64
        with self.assertRaisesRegex(ValueError, "receipt profileHash"):
            mod.validate(self.routes, freighter, self.guard_lib, self.guard_types)

    def test_guard_must_use_vault_address_as_share_token(self):
        guard_lib = self.guard_lib.replace(
            "let shares = token::Client::new(&env, &p.vault.address);",
            "let shares = token::Client::new(&env, &p.settlement);",
        )
        with self.assertRaisesRegex(ValueError, "guard source is missing"):
            mod.validate(self.routes, self.freighter, guard_lib, self.guard_types)


class PositionRouteDocumentationTests(unittest.TestCase):
    def test_document_names_both_profiles_and_marks_unreproduced_claims(self):
        doc = (ROOT / "docs" / "POSITION_ROUTES.md").read_text(encoding="utf-8")
        for text in (
            "positions-dual-mka-v1",
            "positions-dual-mkb-v1",
            "CA7BC5WFIE4TEE7UATJQDWMLMO242B5S3GCVZOGXHYEDABXLZNKXBBWX",
            "scripts/check_position_routes.py",
            "Not reproduced",
        ):
            self.assertIn(text, doc)
spec = importlib.util.spec_from_file_location("position_routes", Path(__file__).with_name("check_position_routes.py"))
routes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routes)
ROOT = routes.ROOT
EVIDENCE = json.loads(routes.EVIDENCE.read_text())
DOC = routes.DOC.read_text()


def rows(evidence=EVIDENCE):
    return routes.matrix(evidence)


class MatrixTests(unittest.TestCase):
    def test_committed_evidence_covers_exactly_one_vault_order_output_row(self):
        rendered = rows()
        self.assertEqual(len(rendered), 6)
        self.assertEqual(len({(row["order"], row["output"]) for row in rendered}), 6)
        self.assertEqual(sum(1 for row in rendered if row["bundle"] != "not reproduced"), 5)

    def test_pair_count_follows_the_asset_order(self):
        by_key = {(row["order"], row["output"]): row["pairs"] for row in rows()}
        self.assertEqual(by_key[(("MKOUT",), "MKOUT")], 0)
        self.assertEqual(by_key[(("MKOUT",), "MKA")], 1)
        self.assertEqual(by_key[(("MKA", "MKB"), "MKA")], 1)
        self.assertEqual(by_key[(("MKA", "MKB"), "MKOUT")], 2)

    def test_uncovered_combination_is_named_not_invented(self):
        uncovered = [row for row in rows() if row["bundle"] == "not reproduced"]
        self.assertEqual(len(uncovered), 1)
        self.assertEqual((uncovered[0]["order"], uncovered[0]["output"]), (("MKA", "MKB"), "MKOUT"))
        self.assertNotIn("via", uncovered[0]["route"])
        self.assertIn("not deployed", uncovered[0]["route"])

    def test_committed_rows_carry_the_observed_pair_addresses(self):
        text = routes.render(rows())
        for bundle in EVIDENCE["bundles"]:
            for route in bundle["profile"]["assets"]:
                if route["pair"]:
                    self.assertIn(route["pair"]["address"], text)

    def assert_fails(self, evidence, text):
        with self.assertRaises(ValueError) as caught:
            rows(evidence)
        self.assertIn(text, str(caught.exception))

    def mutate(self, index, change):
        evidence = copy.deepcopy(EVIDENCE)
        change(evidence["bundles"][index]["profile"])
        return evidence

    def test_settlement_route_with_a_pair_fails(self):
        def change(profile):
            settlement_route = next(r for r in profile["assets"] if r["asset"] == profile["settlement"])
            settlement_route["pair"] = {"address": "C" + "A" * 55, "wasm_hash": "ab" * 32}
        self.assert_fails(self.mutate(0, change), "settlement route")

    def test_non_settlement_route_without_a_pair_fails(self):
        def change(profile):
            next(r for r in profile["assets"] if r["asset"] != profile["settlement"])["pair"] = None
        self.assert_fails(self.mutate(1, change), "needs a conversion pair")

    def test_pair_without_a_wasm_hash_fails(self):
        def change(profile):
            next(r for r in profile["assets"] if r["pair"])["pair"]["wasm_hash"] = ""
        self.assert_fails(self.mutate(2, change), "no wasm hash")

    def test_duplicate_pair_address_fails(self):
        pair = {"address": "CBZZUUXYF5IXJ3E46E66IUJP3M6C6HT3I5E3LUSQKRY2W65FSKRJ5OF2", "wasm_hash": "aa" * 32}
        bundle = {
            "epoch": "synthetic-two-swap-v1",
            "profile": {"settlement": "MKOUT", "assets": [{"asset": "MKA", "pair": dict(pair)}, {"asset": "MKB", "pair": dict(pair)}]},
            "tokens": [{"address": symbol, "symbol": symbol} for symbol in ("MKOUT", "MKA", "MKB")],
        }
        evidence = {"bundles": [bundle]}
        self.assertIn("duplicate conversion pair", str(self.assert_value_error(evidence)))

    def assert_value_error(self, evidence):
        with self.assertRaises(ValueError) as caught:
            rows(evidence)
        return caught.exception

    def test_uncommitted_asset_address_fails(self):
        def change(profile):
            profile["assets"][0]["asset"] = "CUNKNOWN"
        self.assert_fails(self.mutate(0, change), "is not a committed token")

    def test_one_two_swap_combination_is_rendered(self):
        pair = {"address": "CBZZUUXYF5IXJ3E46E66IUJP3M6C6HT3I5E3LUSQKRY2W65FSKRJ5OF2", "wasm_hash": "aa" * 32}
        bundle = {
            "epoch": "synthetic-two-swap-v1",
            "profile": {"settlement": "MKOUT", "assets": [{"asset": "MKA", "pair": dict(pair)},
                                                          {"asset": "MKB", "pair": dict(pair, address="CDFKGGP5SRNNNCEAZ4ECGWAQT4O3BU3IUY65VF6QU5MYN4Z5Q7KYELZH")}]},
            "tokens": [{"address": symbol, "symbol": symbol} for symbol in ("MKOUT", "MKA", "MKB")],
        }
        rendered = rows({"bundles": [bundle]})
        self.assertEqual(len(rendered), 3)
        two_swap = next(row for row in rendered if row["pairs"] == 2)
        self.assertEqual(two_swap["bundle"], "synthetic-two-swap-v1")
        self.assertIn("MKA\u2192MKOUT", two_swap["route"])

    def test_three_assets_fail(self):
        def change(profile):
            profile["assets"].append({"asset": profile["settlement"], "pair": None})
        self.assert_fails(self.mutate(0, change), "at most two assets")


class DocTests(unittest.TestCase):
    def test_committed_table_matches_the_evidence(self):
        routes.compare(DOC, rows())

    def test_one_changed_character_in_the_table_fails(self):
        drifted = DOC.replace("| MKOUT | MKOUT | 0 |", "| MKOUT | MKOUT | 1 |")
        self.assertNotEqual(drifted, DOC)
        with self.assertRaises(ValueError):
            routes.compare(drifted, rows())

    def test_missing_markers_fail(self):
        with self.assertRaises(ValueError):
            routes.compare(DOC.replace(routes.START, ""), rows())

    def test_write_round_trips(self):
        rendered = rows()
        self.assertEqual(routes.write(DOC, rendered), DOC)


if __name__ == "__main__":
    unittest.main()
