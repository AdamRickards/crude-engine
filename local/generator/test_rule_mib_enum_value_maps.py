"""Unit tests for generator rules: mib_enum_label_value_map and two_value_enum_to_bool_positive_true.

Runs offline using synthetic MIB XML into a TEMP dir. Never writes crude_engine/wire.
"""
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(HERE, "batch_generate_MIB.py")


def _build_xml():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    d = ET.SubElement(mib, "Definition", name="HM2-TEST-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.99", Parent="", name="hm2TestRoot")

    # 1. Multi-value inline enum -> mib_enum_label_value_map (verbatim MIB labels)
    o1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestRoot", access="read write", name="hm2TestProtocol", status="current")
    s1 = ET.SubElement(o1, "Syntax", name="INTEGER")
    for v, n in [("1", "none"), ("2", "bootp"), ("3", "dhcp")]:
        ET.SubElement(s1, "Enumeration", value=v, name=n)

    # 2. Invertible two-value enum (enable/disable) -> two_value_enum_to_bool_positive_true
    o2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2TestRoot", access="read write", name="hm2TestKeepalive", status="current")
    s2 = ET.SubElement(o2, "Syntax", name="INTEGER")
    ET.SubElement(s2, "Enumeration", value="1", name="enable")
    ET.SubElement(s2, "Enumeration", value="2", name="disable")

    # 3. TC enum -> mib_enum_label_value_map via TextualConvention
    tc = ET.SubElement(d, "TextualConvention", name="Hm2TestLevel")
    ts = ET.SubElement(tc, "Syntax", name="INTEGER")
    for v, n in [("1", "noAuthNoPriv"), ("2", "authNoPriv"), ("3", "authPriv")]:
        ET.SubElement(ts, "Enumeration", value=v, name=n)
    o3 = ET.SubElement(d, "ObjectType", OID="3", Parent="hm2TestRoot", access="read only", name="hm2TestSecLevel", status="current")
    ET.SubElement(o3, "Syntax", name="Hm2TestLevel")

    # 4. TruthValue / RowStatus -> must NOT get value_map
    o4 = ET.SubElement(d, "ObjectType", OID="4", Parent="hm2TestRoot", access="read write", name="hm2TestBool", status="current")
    ET.SubElement(o4, "Syntax", name="TruthValue")
    o5 = ET.SubElement(d, "ObjectType", OID="5", Parent="hm2TestRoot", access="read create", name="hm2TestRowStatus", status="current")
    s5 = ET.SubElement(o5, "Syntax", name="RowStatus")
    ET.SubElement(s5, "Enumeration", value="1", name="active")
    return root


class TestMibEnumValueMaps(unittest.TestCase):
    def test_emits_mib_enum_labels_and_two_value_bool_maps(self):
        """Claim: inline and TC enums emit a <attr>_mib value map with the verbatim MIB labels, enable/disable emits code -> bool with enable true, and TruthValue and RowStatus get no value_map."""
        with tempfile.TemporaryDirectory(prefix="enum-vm-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path,
                 "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "test.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        vms = doc["value_maps"]
        self.assertEqual(vms["hm2testprotocol_mib"], {"1": "none", "2": "bootp", "3": "dhcp"})
        self.assertEqual(vms["hm2testkeepalive_mib"], {"1": True, "2": False})
        self.assertEqual(vms["hm2testseclevel_mib"], {"1": "noAuthNoPriv", "2": "authNoPriv", "3": "authPriv"})
        for attr in ("hm2testprotocol", "hm2testkeepalive", "hm2testseclevel"):
            self.assertEqual(doc["attributes"][attr]["sources"]["snmp"]["value_map"], f"{attr}_mib")
            self.assertEqual(doc["attributes"][attr]["sources"]["mops"]["value_map"], f"{attr}_mib")
        for attr in ("hm2testbool", "hm2testrowstatus"):
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["snmp"])
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["mops"])


    def test_supported_and_redguaranteed_positive_true(self):
        """Claim: the two-value kinds supported/notSupported and redGuaranteed/redNotGuaranteed map the positive MIB label to true and the other to false."""
        import sys
        sys.path.insert(0, HERE)
        import batch_generate_MIB as gen
        m1 = gen.build_enum_value_map("INTEGER", "string", enumerations=[{"value": "1", "name": "supported"}, {"value": "2", "name": "notSupported"}])
        self.assertEqual(m1, {"1": True, "2": False})
        m2 = gen.build_enum_value_map("INTEGER", "string", enumerations=[{"value": "1", "name": "redGuaranteed"}, {"value": "2", "name": "redNotGuaranteed"}])
        self.assertEqual(m2, {"1": True, "2": False})
    def test_truthvalue_and_rowstatus_get_no_value_map(self):
        """Guard: TruthValue and RowStatus attributes get no value_map on snmp or mops."""
        with tempfile.TemporaryDirectory(prefix="enum-vm-test-") as tmp:
            xml_path = os.path.join(tmp, "mib.xml")
            ET.ElementTree(_build_xml()).write(xml_path, encoding="utf-8")
            out = os.path.join(tmp, "out")
            os.mkdir(out)
            subprocess.run(
                [sys.executable, GENERATOR, "--isolated", "--outdir", out,
                 "--xml", xml_path,
                 "--overrides", os.path.join(tmp, "none.yaml"),
                 "--master", os.path.join(tmp, "none.md")],
                check=True, capture_output=True, text=True,
            )
            with open(os.path.join(out, "test.yaml"), "r", encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        for attr in ("hm2testbool", "hm2testrowstatus"):
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["snmp"])
            self.assertNotIn("value_map", doc["attributes"][attr]["sources"]["mops"])

    def test_ifnt_duplicate_or_non_integer_enum_code_is_flagged(self):
        """Ifn't: an enum with a duplicate code, or a non-integer code, is refused with a signalled ValueError 'mib_enum_label_value_map refused'."""
        sys.path.insert(0, HERE)
        import batch_generate_MIB as gen
        with self.assertRaises(ValueError) as ctx:
            gen.build_enum_value_map("INTEGER", "string", enumerations=[
                {"value": "1", "name": "none"}, {"value": "1", "name": "bootp"}, {"value": "3", "name": "dhcp"}])
        self.assertIn("mib_enum_label_value_map refused", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            gen.build_enum_value_map("INTEGER", "string", enumerations=[
                {"value": "one", "name": "none"}, {"value": "2", "name": "bootp"}, {"value": "3", "name": "dhcp"}])
        self.assertIn("mib_enum_label_value_map refused", str(ctx.exception))




class TestSchemaAddrTypeDefaults(unittest.TestCase):
    def _g1(self):
        sys.path.insert(0, HERE)
        import g1_rules
        return g1_rules

    def test_inet_address_type_schema_defaults_are_mib_labels(self):
        """Claim: every schema default for an attribute bound to an InetAddressType wire object (dns/ntp/syslog/ip_restrict addr_type, radius/ldap/tacacs addr types) is the MIB label ipv4, not the wire key 1, and G1 reports no numeric enum defaults."""
        repo = os.path.abspath(os.path.join(HERE, "..", ".."))
        g1 = self._g1()
        findings, _, _ = g1.run()
        self.assertEqual([f for f in findings if f["rule"] == "schema_default_is_mib_label"], [])
        root = ET.parse(os.path.join(repo, "local", "reference", "MOPS", "mops_hios.xml")).getroot()
        tc = next(t for t in root.iter("TextualConvention") if t.get("name") == "InetAddressType")
        label = next(e.get("name") for e in tc.iter("Enumeration") if e.get("value") == "1")
        self.assertEqual(label, "ipv4")
        seen = 0
        schemas = os.path.join(repo, "crude_engine", "schemas")
        inet_objects = {
            o.get("name", "").lower() for o in root.iter("ObjectType")
            if o.find("Syntax") is not None and o.find("Syntax").get("name") == "InetAddressType"
        }

        def walk(node, bound):
            nonlocal seen
            if isinstance(node, dict):
                if isinstance(node.get("defaults"), dict):
                    for k, v in node["defaults"].items():
                        if k in bound:
                            seen += 1
                            self.assertEqual(v, label, f"default {k}")
                for v in node.values():
                    walk(v, bound)
            elif isinstance(node, list):
                for v in node:
                    walk(v, bound)

        for fn in sorted(os.listdir(schemas)):
            if not fn.endswith(".yaml"):
                continue
            with open(os.path.join(schemas, fn), encoding="utf-8") as fh:
                doc = yaml.safe_load(fh) or {}
            bound = {a for a, spec in (doc.get("attributes") or {}).items()
                     if isinstance(spec, dict) and str(spec.get("wire", "")).lower() in inet_objects}
            if bound:
                walk(doc.get("methods") or {}, bound)
        self.assertEqual(seen, 9)
        with open(os.path.join(schemas, "syslog.yaml"), encoding="utf-8") as fh:
            syslog = yaml.safe_load(fh)
        self.assertEqual(syslog["methods"]["create_syslog_server"]["defaults"]["log_type"], "systemlog")

    def test_ifnt_numeric_addr_type_default_is_flagged(self):
        """Ifn't: a schema default addr_type: 1 (the wire key) on an InetAddressType attribute is flagged by G1 rule schema_default_is_mib_label."""
        import copy
        repo = os.path.abspath(os.path.join(HERE, "..", ".."))
        g1 = self._g1()
        with open(os.path.join(repo, "crude_engine", "schemas", "dns.yaml"), encoding="utf-8") as fh:
            base = yaml.safe_load(fh)
        # Normalize to the label so the test exercises only the injected bad default.
        wire = {"dns": g1.load_yaml(os.path.join(repo, "crude_engine", "wire", "dns.yaml"))}
        for bad in (1, 99, "1"):
            with self.subTest(default=bad):
                doc = copy.deepcopy(base)
                doc["methods"]["create_dns_server"]["defaults"]["addr_type"] = bad
                findings = [f for f in g1.check_schema("dns.yaml", doc, wire, ({}, {}))
                            if f["rule"] == "schema_default_is_mib_label"]
                self.assertTrue(any(f["method"] == "create_dns_server" and f["field"] == "addr_type"
                                    and "numeric wire key" in f["detail"] and "ipv4" in f["detail"]
                                    for f in findings), findings)


if __name__ == "__main__":
    unittest.main()
