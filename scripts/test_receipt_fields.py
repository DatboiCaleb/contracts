import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("withdrawal_receipt", Path(__file__).with_name("check_withdrawal_receipt.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class WithdrawalReceiptReferenceTests(unittest.TestCase):
    def test_committed_reference_covers_all_fields(self):
        errors = []
        try:
            mod.verify(mod.DOC.read_text(), mod.TYPES.read_text())
        except ValueError as error:
            errors.append(str(error))
        self.assertEqual(errors, [])

    def test_missing_field_fails(self):
        doc = mod.DOC.read_text().replace("swapped_out", "removed")
        with self.assertRaises(ValueError):
            mod.verify(doc, mod.TYPES.read_text())

    def test_missing_units_fails(self):
        doc = mod.DOC.read_text().replace("Units", "").replace("units", "").replace("Unit", "").replace("unit", "")
        with self.assertRaises(ValueError):
            mod.verify(doc, mod.TYPES.read_text())


if __name__ == "__main__":
    unittest.main()
