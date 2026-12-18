import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("abi_shapes", Path(__file__).with_name("check_abi_shapes.py"))
abi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abi)
ROOT = abi.ROOT
GUARD = (ROOT / "guard/src/types.rs").read_text()
MIGRATION = (ROOT / "migration/src/types.rs").read_text()


def shapes(guard=GUARD, migration=MIGRATION):
    return abi.parse_types(guard), abi.parse_types(migration)


class SourceShapeTests(unittest.TestCase):
    def test_committed_sources_agree(self):
        abi.compare_shapes(*shapes())

    def test_parser_reads_expected_definitions(self):
        guard, migration = shapes()
        self.assertEqual(guard["Key"][1], ["Profile", "Digest", "Used(Address,BytesN<32>)"])
        self.assertIn(("min_withdraw", "Vec<i128>"), guard["ExitIntent"][1])
        self.assertEqual(migration["Error"][1]["DepositMismatch"], 1016)

    def assert_drift(self, guard=GUARD, migration=MIGRATION, text=""):
        with self.assertRaises(ValueError) as caught:
            abi.compare_shapes(*shapes(guard, migration))
        self.assertIn(text, str(caught.exception))

    def test_field_type_change_fails(self):
        self.assert_drift(migration=MIGRATION.replace("pub shares: i128", "pub shares: u64"), text="ExitIntent")

    def test_field_reorder_fails(self):
        a, b = "    pub min_withdraw: Vec<i128>,\n", "    pub min_swap: Vec<i128>,\n"
        self.assertIn(a + b, MIGRATION)
        self.assert_drift(migration=MIGRATION.replace(a + b, b + a), text="ExitIntent")

    def test_added_or_removed_field_fails(self):
        self.assert_drift(guard=GUARD.replace("    pub max_ledgers: u32,\n", ""), text="RouteProfile")
        self.assert_drift(migration=MIGRATION.replace("    pub max_ledgers: u32,\n", "    pub max_ledgers: u32,\n    pub extra: u32,\n"), text="RouteProfile")

    def test_error_code_change_or_extra_error_fails(self):
        self.assert_drift(migration=MIGRATION.replace("Expired = 1003", "Expired = 1103"), text="Shared error codes")
        self.assert_drift(migration=MIGRATION.replace("DepositMismatch = 1016,", "DepositMismatch = 1016,\n    Surprise = 1017,"), text="Unreviewed migration error codes")
        self.assert_drift(migration=MIGRATION.replace("    DepositMismatch = 1016,\n", ""), text="Unreviewed migration error codes")

    def test_new_or_renamed_type_fails(self):
        extra = "#[contracttype]\n#[derive(Clone)]\npub struct Fresh {\n    pub a: u32,\n}\n"
        self.assert_drift(migration=MIGRATION + extra, text="migration-only")
        self.assert_drift(guard=GUARD + extra, text="guard-only")

    def test_receipt_shared_field_type_must_agree(self):
        self.assert_drift(migration=MIGRATION.replace("pub shares_spent: i128", "pub shares_spent: u64"), text="shares_spent")

    def test_enum_payload_change_fails(self):
        self.assert_drift(migration=MIGRATION.replace("Used(Address, BytesN<32>)", "Used(Address, BytesN<16>)"), text="Key")


class VectorTests(unittest.TestCase):
    vectors = json.loads((ROOT / "evidence/host-fixture.json").read_text())

    def test_public_vectors_match_guard_types(self):
        abi.check_vectors(abi.parse_types(GUARD), self.vectors)

    def test_vector_with_changed_field_or_kind_fails(self):
        types = abi.parse_types(GUARD)
        renamed = dict(self.vectors, intent_xdr_hex=self.vectors["intent_xdr_hex"].replace(b"shares".hex(), b"sharez".hex()))
        self.assertNotEqual(renamed, self.vectors)
        with self.assertRaises(ValueError):
            abi.check_vectors(types, renamed)
        drifted = abi.parse_types(GUARD.replace("pub shares: i128", "pub shares: u32"))
        with self.assertRaises(ValueError):
            abi.check_vectors(drifted, self.vectors)

    def test_truncated_or_missing_vector_fails(self):
        types = abi.parse_types(GUARD)
        with self.assertRaises(ValueError):
            abi.check_vectors(types, dict(self.vectors, receipt_xdr_hex=self.vectors["receipt_xdr_hex"][:-16]))
        with self.assertRaises(ValueError):
            abi.check_vectors(types, {k: v for k, v in self.vectors.items() if k != "profile_xdr_hex"})

    def test_direct_settlement_transport_matches_compiled_profile(self):
        abi.check_direct_settlement_vector(abi.parse_types(GUARD))

    def test_direct_settlement_rejects_non_null_transport_pair(self):
        path = ROOT / "evidence/direct-settlement-profile.json"
        vector = json.loads(path.read_text())
        vector["sdk_transport"]["assets"][0]["pair"] = {}
        with self.assertRaises(ValueError):
            abi.check_direct_settlement_vector(abi.parse_types(GUARD), vector)


if __name__ == "__main__":
    unittest.main()
