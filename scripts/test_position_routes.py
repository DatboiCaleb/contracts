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


if __name__ == "__main__":
    unittest.main()
