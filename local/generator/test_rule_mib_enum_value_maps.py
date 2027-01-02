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



import os
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
SCHEMAS = os.path.join(REPO, "crude_engine", "schemas")
MIB_XML = os.path.join(REPO, "local", "reference", "MOPS", "mops_hios.xml")


def schema_default_label_findings(schemas_dir, mib_xml):
    """Return signalled findings for schema method defaults that are not MIB labels.

    For every schema attribute whose wire object has syntax InetAddressType, each
    default given for that attribute in a method (including nested sub_table
    defaults) must be one of the MIB InetAddressType enum labels.
    """
    root = ET.parse(mib_xml).getroot()
    labels = None
    for tc in root.iter("TextualConvention"):
        if tc.get("name") == "InetAddressType":
            labels = {e.get("name") for e in tc.iter("Enumeration")}
    if not labels:
        raise ValueError("schema default check refused: MIB has no InetAddressType enum")
    inet_objects = set()
    for o in root.iter("ObjectType"):
        syn = o.find("Syntax")
        if syn is not None and syn.get("name") == "InetAddressType":
            inet_objects.add(o.get("name", "").lower())

    def walk_defaults(node, bound, where, out):
        if isinstance(node, dict):
            d = node.get("defaults")
            if isinstance(d, dict):
                for k, v in d.items():
                    if k in bound and v not in labels:
                        out.append(f"schema default refused: {where} default {k}={v!r} is not a MIB InetAddressType label {sorted(labels)}")
            for k, v in node.items():
                walk_defaults(v, bound, where + "." + str(k), out)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk_defaults(v, bound, where + f"[{i}]", out)

    findings = []
    for fn in sorted(os.listdir(schemas_dir)):
        if not fn.endswith(".yaml"):
            continue
        with open(os.path.join(schemas_dir, fn), "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
        bound = {a for a, spec in (doc.get("attributes") or {}).items()
                 if isinstance(spec, dict) and str(spec.get("wire", "")).lower() in inet_objects}
        if bound:
            walk_defaults(doc.get("methods") or doc, bound, fn, findings)
    return findings



class TestSchemaAddrTypeDefaults(unittest.TestCase):
    def test_inet_address_type_schema_defaults_are_mib_labels(self):
        """Claim: every schema default for an attribute bound to an InetAddressType wire object (dns/ntp/syslog/ip_restrict addr_type, radius/ldap/tacacs addr types) is the MIB label ipv4, not the wire key 1."""
        findings = schema_default_label_findings(SCHEMAS, MIB_XML)
        self.assertEqual(findings, [])
        dns = yaml.safe_load(open(os.path.join(SCHEMAS, "dns.yaml"), encoding="utf-8"))
        self.assertEqual(dns["methods"]["create_dns_server"]["defaults"]["addr_type"], "ipv4")

    def test_ifnt_numeric_addr_type_default_is_flagged(self):
        """Ifn't: a schema default addr_type: 1 (the wire key) on an InetAddressType attribute is flagged with the signalled finding 'schema default refused'."""
        import shutil
        with tempfile.TemporaryDirectory(prefix="schema-default-test-") as tmp:
            shutil.copy(os.path.join(SCHEMAS, "dns.yaml"), os.path.join(tmp, "dns.yaml"))
            p = os.path.join(tmp, "dns.yaml")
            s = open(p, encoding="utf-8").read().replace("addr_type: ipv4", "addr_type: 1")
            open(p, "w", encoding="utf-8").write(s)
            findings = schema_default_label_findings(tmp, MIB_XML)
        self.assertTrue(findings)
        self.assertTrue(all("schema default refused" in f for f in findings))
        self.assertTrue(any("addr_type=1" in f for f in findings))

if __name__ == "__main__":
    unittest.main()
