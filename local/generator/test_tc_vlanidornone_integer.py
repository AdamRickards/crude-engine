"""Named TC rule: VlanIdOrNone -> integer (exact match).

Driven by the #431 floor: CRUDE_MATRIX has rows (VlanIdOrNone, integer) and
(VlanIdOrNone, float) only, so the generator's string output (caught by the
"VlanId" substring rule) had no matrix row.

Offline. Does not write crude_engine/wire.
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "batch_generate_MIB", os.path.join(HERE, "batch_generate_MIB.py")
)
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


class TestVlanIdOrNoneInteger(unittest.TestCase):
    def test_vlanidornone_is_integer(self):
        """Claim: syntax_to_type("VlanIdOrNone") returns "integer" (with or without tc_info)."""
        self.assertEqual(gen.syntax_to_type("VlanIdOrNone", tc_info={"syntax": "Integer32"}), "integer")

    def test_vlanid_family_keeps_string(self):
        """Guard: the VlanIdOrNone rule does not fire on VlanId, VlanIdOrAny or VlanIdOrAnyOrNone; each stays "string"."""
        for syn in ("VlanId", "VlanIdOrAny", "VlanIdOrAnyOrNone"):
            self.assertEqual(gen.syntax_to_type(syn, tc_info={"syntax": "Integer32"}), "string", syn)

    def test_other_named_string_tcs_unchanged(self):
        """Guard: the VlanIdOrNone rule does not change other named string TCs (RouterID, AreaID, LacpKey, Timeout)."""
        for syn in ("RouterID", "AreaID", "LacpKey", "Timeout"):
            self.assertEqual(gen.syntax_to_type(syn), "string", syn)

    def test_integer_base_types_unchanged(self):
        """Guard: integer base types and TCs (Integer32, VlanIndex, SnmpSecurityModel) stay "integer"."""
        for syn in ("Integer32", "VlanIndex", "SnmpSecurityModel"):
            self.assertEqual(gen.syntax_to_type(syn), "integer", syn)

    def test_ifnt_vlanidornone_with_non_integer_base_is_flagged(self):
        """Ifn't: VlanIdOrNone declared with a base syntax other than Integer32 is refused with a signalled ValueError."""
        for base in ("OCTET STRING", "BITS"):
            with self.assertRaises(ValueError) as ctx:
                gen.syntax_to_type("VlanIdOrNone", tc_info={"syntax": base})
            self.assertIn("VlanIdOrNone rule refused", str(ctx.exception))

    def test_vlanidornone_integer32_base_is_accepted(self):
        """Claim: VlanIdOrNone declared with its MIB base syntax Integer32 is typed integer, not refused."""
        self.assertEqual(gen.syntax_to_type("VlanIdOrNone", tc_info={"syntax": "Integer32"}), "integer")


if __name__ == "__main__":
    unittest.main()
