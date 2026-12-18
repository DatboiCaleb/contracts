import contextlib
import io
import unittest

import check_host_provenance as mod
from evidence_fields import load_json


class HostProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.toolchain = load_json(mod.DEFAULT_TOOLCHAIN)
        self.record = {
            **load_json(mod.DEFAULT_PATH),
            "provenance": {
                "schema": 1,
                "generator": mod.GENERATOR,
                "toolchain": {
                    "rustc": self.toolchain["guard_rust"],
                    "soroban_sdk": self.toolchain["soroban_sdk"],
                },
                "fixture_scope": {
                    "execution": mod.EXECUTION,
                    "signed_ledger_transaction": False,
                    "route_assets": 2,
                    "guard_wasm_sha256": "a" * 64,
                },
            },
        }

    def test_public_artifact_is_historical_and_not_modified(self):
        before = mod.DEFAULT_PATH.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(mod.main([]), 0)
        self.assertIn("historical record", output.getvalue())
        self.assertEqual(mod.DEFAULT_PATH.read_bytes(), before)

    def test_complete_new_observation_passes(self):
        self.assertEqual(mod.validate(self.record, self.toolchain), ("attested", []))

    def test_generator_emits_the_validated_values(self):
        source = (mod.ROOT / "fixtures/src/tests.rs").read_text(encoding="utf-8")
        path, function = mod.GENERATOR.split("::")
        self.assertEqual(path, "fixtures/src/tests.rs")
        self.assertIn(f"fn {function}()", source)
        self.assertIn(mod.GENERATOR, source)
        self.assertIn(mod.EXECUTION, source)
        self.assertIn(mod.KIND, source)

    def test_changed_historical_record_needs_provenance(self):
        record = load_json(mod.DEFAULT_PATH)
        record["resources_debug"] = "edited"
        status, errors = mod.validate(record, self.toolchain)
        self.assertEqual(status, "invalid")
        self.assertIn("provenance: required for every new host observation", errors)

    def test_incomplete_or_inconsistent_provenance_names_the_field(self):
        provenance = self.record["provenance"]
        cases = {
            "provenance.schema": (provenance, "schema", None),
            "provenance.generator": (provenance, "generator", "hand written"),
            "provenance.toolchain.rustc": (provenance["toolchain"], "rustc", "1.0.0"),
            "provenance.toolchain.soroban_sdk": (provenance["toolchain"], "soroban_sdk", None),
            "provenance.fixture_scope.execution": (provenance["fixture_scope"], "execution", "testnet"),
            "provenance.fixture_scope.signed_ledger_transaction": (
                provenance["fixture_scope"], "signed_ledger_transaction", True
            ),
            "provenance.fixture_scope.route_assets": (provenance["fixture_scope"], "route_assets", 0),
            "provenance.fixture_scope.guard_wasm_sha256": (
                provenance["fixture_scope"], "guard_wasm_sha256", "1234"
            ),
            "kind": (self.record, "kind", "signed transaction"),
            "receipt_xdr_hex": (self.record, "receipt_xdr_hex", ""),
        }
        for field, (target, key, value) in cases.items():
            with self.subTest(field):
                saved, target[key] = target[key], value
                status, errors = mod.validate(self.record, self.toolchain)
                target[key] = saved
                self.assertEqual(status, "invalid")
                self.assertTrue(any(e.startswith(f"{field}:") for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
