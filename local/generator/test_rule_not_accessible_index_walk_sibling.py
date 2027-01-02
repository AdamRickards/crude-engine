"""Unit tests for generator rule: not_accessible_index_walk_sibling_oid (#39/#176).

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
    ET.SubElement(d, "ObjectIdentifier", OID="1.3.6.1.4.1.248.11.88.1", Parent="", name="hm2TestTable")
    entry = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestTable", access="not accessible", name="hm2TestEntry", status="current")
    ET.SubElement(entry, "Syntax", name="Hm2TestEntry")
    idx = ET.SubElement(entry, "Index")
    ET.SubElement(idx, "Value", name="hm2TestIndex")

    # not-accessible INDEX column (OID .1) -> must walk sibling .2 and extract from index
    c1 = ET.SubElement(d, "ObjectType", OID="1", Parent="hm2TestEntry", access="not accessible", name="hm2TestIndex", status="current")
    ET.SubElement(c1, "Syntax", name="Integer32")

    # accessible sibling column (OID .2) -> keeps its own OID
    c2 = ET.SubElement(d, "ObjectType", OID="2", Parent="hm2TestEntry", access="read only", name="hm2TestStatus", status="current")
    ET.SubElement(c2, "Syntax", name="Integer32")
    return root


class TestNotAccessibleIndexWalkSibling(unittest.TestCase):
    def test_not_accessible_index_walks_first_accessible_sibling(self):
        """Claim: a not-accessible INDEX column emits the first accessible sibling column OID with index_fields, value_from_index and key_field, and the accessible sibling keeps its own OID."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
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
        idx_snmp = doc["attributes"]["hm2testindex"]["sources"]["snmp"]["read"]
        sib_snmp = doc["attributes"]["hm2teststatus"]["sources"]["snmp"]["read"]
        self.assertEqual(idx_snmp["oid"], sib_snmp["oid"])
        self.assertEqual(idx_snmp["oid"], "1.3.6.1.4.1.248.11.88.1.1.2")
        self.assertEqual(idx_snmp["index_fields"], [{"name": "hm2TestIndex", "type": "integer"}])
        self.assertEqual(idx_snmp["value_from_index"], "hm2TestIndex")
        self.assertEqual(idx_snmp["key_field"], "hm2TestIndex")
        self.assertNotIn("value_from_index", sib_snmp)


def _entry(d, table, entry, cols, index, table_oid="1"):
    """cols: list of (oid, name, access, syntax)."""
    ET.SubElement(d, "ObjectIdentifier", OID=table_oid, Parent="", name=table)
    e = ET.SubElement(d, "ObjectType", OID="1", Parent=table, access="not accessible", name=entry, status="current")
    idx = ET.SubElement(e, "Index")
    for n in index:
        ET.SubElement(idx, "Value", name=n)
    for oid, name, acc, syn in cols:
        o = ET.SubElement(d, "ObjectType", OID=oid, Parent=entry, access=acc, name=name, status="current")
        ET.SubElement(o, "Syntax", name=syn)


def _root():
    root = ET.Element("MIB-CONTAINER")
    mib = ET.SubElement(root, "MIB")
    return root, ET.SubElement(mib, "Definition", name="HM2-TEST-MIB")


def _emit(tmp, root, overrides=None):
    xml_path = os.path.join(tmp, "mib.xml")
    ET.ElementTree(root).write(xml_path, encoding="utf-8")
    ov = os.path.join(tmp, "none.yaml")
    if overrides is not None:
        ov = os.path.join(tmp, "ov.yaml")
        with open(ov, "w", encoding="utf-8") as fh:
            fh.write(overrides)
    out = os.path.join(tmp, "out")
    os.mkdir(out)
    res = subprocess.run(
        [sys.executable, GENERATOR, "--isolated", "--outdir", out,
         "--xml", xml_path, "--overrides", ov,
         "--master", os.path.join(tmp, "none.md")],
        capture_output=True, text=True,
    )
    docs = {}
    for fn in os.listdir(out):
        if fn.endswith(".yaml"):
            with open(os.path.join(out, fn), "r", encoding="utf-8") as fh:
                docs[fn] = yaml.safe_load(fh)
    return res, docs


def _lldp_root(arc_leaf=None):
    root, d = _root()
    d.set("name", "LLDP-MIB")
    ET.SubElement(d, "ObjectIdentifier", OID="0", Parent="iso", name="std")
    ET.SubElement(d, "ObjectIdentifier", OID="8802", Parent="std", name="iso8802")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="iso8802", name="ieee802dot1")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="ieee802dot1", name="ieee802dot1mibs")
    ET.SubElement(d, "ObjectIdentifier", OID="2", Parent="ieee802dot1mibs", name="lldpMIB")
    ET.SubElement(d, "ObjectIdentifier", OID="1", Parent="lldpMIB", name="lldpObjects")
    ET.SubElement(d, "ObjectIdentifier", OID="4", Parent="lldpObjects", name="lldpRemoteSystemsData")
    _entry(d, "lldpRemTable", "lldpRemEntry", [
        ("1", "lldpRemTimeMark", "not accessible", "TimeTicks"),
        ("2", "lldpRemLocalPortNum", "not accessible", "LldpPortNumber"),
        ("3", "lldpRemIndex", "not accessible", "Integer32"),
        ("4", "lldpRemChassisIdSubtype", "read only", "Integer32"),
        ("9", "lldpRemSysName", "read only", "OCTET STRING"),
    ], ["lldpRemTimeMark", "lldpRemLocalPortNum", "lldpRemIndex"])
    # _entry declares the table with Parent=""; re-parent it under lldpRemoteSystemsData
    for n in d.findall("ObjectIdentifier"):
        if n.get("name") == "lldpRemTable":
            n.set("Parent", "lldpRemoteSystemsData")
            n.set("OID", "1")
    tc = ET.SubElement(d, "TextualConvention", name="LldpPortNumber")
    ET.SubElement(tc, "Syntax", name="Integer32")
    return root


def _sflow_root(ds_base="OBJECT IDENTIFIER", unknown=False):
    root, d = _root()
    tc = ET.SubElement(d, "TextualConvention", name="SFlowDataSource")
    ET.SubElement(tc, "Syntax", name=ds_base)
    _entry(d, "sFlowCpTable", "sFlowCpEntry", [
        ("1", "sFlowCpDataSource", "not accessible", "NoSuchTC" if unknown else "SFlowDataSource"),
        ("2", "sFlowCpInstance", "not accessible", "Integer32"),
        ("3", "sFlowCpReceiver", "read write", "Integer32"),
    ], ["sFlowCpDataSource", "sFlowCpInstance"])
    _entry(d, "vrrpAssoIpAddrTable", "vrrpAssoIpAddrEntry", [
        ("1", "vrrpAssoIpAddr", "not accessible", "IpAddress"),
        ("2", "vrrpAssoIpAddrRowStatus", "read create", "Integer32"),
    ], ["vrrpAssoIpAddr"], table_oid="2")
    return root


def _vlan_root():
    root, d = _root()
    _entry(d, "dot1qVlanCurrentTable", "dot1qVlanCurrentEntry", [
        ("1", "dot1qVlanTimeMark", "not accessible", "TimeTicks"),
        ("2", "dot1qVlanIndex", "not accessible", "Unsigned32"),
        ("3", "dot1qVlanFdbId", "read only", "Unsigned32"),
    ], ["dot1qVlanTimeMark", "dot1qVlanIndex"])
    _entry(d, "dot1qVlanStaticTable", "dot1qVlanStaticEntry", [
        ("1", "dot1qVlanStaticName", "read create", "OCTET STRING"),
        ("5", "dot1qVlanStaticRowStatus", "read create", "Integer32"),
    ], ["dot1qVlanIndex"], table_oid="2")
    return root


def _snmp(docs, attr):
    for doc in docs.values():
        if doc and attr in (doc.get("attributes") or {}):
            return doc["attributes"][attr]["sources"]["snmp"]["read"]
    raise AssertionError(attr + " not emitted")


class TestSiblingRegressions471(unittest.TestCase):
    def test_lldp_sibling_walk_uses_canonical_1_0_8802_prefix(self):
        """Claim: a sibling walk emitted for a not-accessible LLDP INDEX column under iso.std.8802 uses the canonical 1.0.8802 prefix, not the bogus 1.3.6.1.2.1.0.8802 prefix."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, docs = _emit(tmp, _lldp_root())
        self.assertEqual(res.returncode, 0, res.stderr)
        oid = _snmp(docs, "lldpremindex")["oid"]
        self.assertEqual(oid, "1.0.8802.1.1.2.1.4.1.1.4")

    def test_declared_sibling_lldp_sysname_is_walked(self):
        """Claim: lldpRemLocalPortNum declared with snmp_sibling lldpRemSysName walks 1.0.8802.1.1.2.1.4.1.1.9, the accessible sibling live wire walks (#85)."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, docs = _emit(tmp, _lldp_root(), "sources:\n  lldpremlocalportnum:\n    snmp_sibling: lldpRemSysName\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(_snmp(docs, "lldpremlocalportnum")["oid"], "1.0.8802.1.1.2.1.4.1.1.9")

    def test_sflow_datasource_and_ipaddress_index_types_follow_mib(self):
        """Claim: an INDEX column with TC SFlowDataSource (base OBJECT IDENTIFIER) emits index type octet_string, and an IpAddress INDEX column emits fixed_string size 4, not integer."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, docs = _emit(tmp, _sflow_root())
        self.assertEqual(res.returncode, 0, res.stderr)
        cp = {f["name"]: f for f in _snmp(docs, "sflowcpdatasource")["index_fields"]}
        self.assertEqual(cp["sFlowCpDataSource"]["type"], "octet_string")
        self.assertEqual(cp["sFlowCpInstance"]["type"], "integer")
        va = {f["name"]: f for f in _snmp(docs, "vrrpassoipaddr")["index_fields"]}
        self.assertEqual(va["vrrpAssoIpAddr"], {"name": "vrrpAssoIpAddr", "type": "fixed_string", "size": 4})

    def test_declared_static_table_moves_vlan_index_off_current_table(self):
        """Claim: dot1qVlanIndex declared with table dot1qVlanStaticEntry walks the static table sibling 1.3.6.1.2.1.17.7.1.4.3.1.1 with index_fields [dot1qVlanIndex], not the current table OID .4.2.1.3."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, docs = _emit(tmp, _vlan_root(), "sources:\n  dot1qvlanindex:\n    table: dot1qVlanStaticEntry\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        snmp = _snmp(docs, "dot1qvlanindex")
        self.assertTrue(snmp["oid"].endswith(".2.1.1"), snmp["oid"])
        self.assertEqual([f["name"] for f in snmp["index_fields"]], ["dot1qVlanIndex"])
        self.assertEqual(snmp["key_field"], "dot1qVlanIndex")

    def test_ifnt_index_syntax_not_resolving_to_base_is_flagged(self):
        """Ifn't: a not-accessible INDEX column whose syntax is neither a base syntax nor a known textual convention is refused; the generator exits non-zero with 'not_accessible_index_walk_sibling_oid refused'."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, _ = _emit(tmp, _sflow_root(unknown=True))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not_accessible_index_walk_sibling_oid refused", res.stderr)

    def test_ifnt_declared_sibling_not_accessible_is_flagged(self):
        """Ifn't: a declared snmp_sibling that is not an accessible column of the walked entry (lldpRemIndex) is refused; the generator exits non-zero with 'not_accessible_index_walk_sibling_oid refused'."""
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, _ = _emit(tmp, _lldp_root(), "sources:\n  lldpremlocalportnum:\n    snmp_sibling: lldpRemIndex\n")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not_accessible_index_walk_sibling_oid refused", res.stderr)

    def test_ifnt_declared_table_with_unrelated_index_is_flagged(self):
        """Ifn't: a declared table whose INDEX columns are not a subset of this entry's INDEX (sFlowCpEntry for dot1qVlanIndex) is refused; the generator exits non-zero with 'not_accessible_index_walk_sibling_oid refused'."""
        root = _vlan_root()
        d = root.find("MIB/Definition")
        _entry(d, "sFlowCpTable", "sFlowCpEntry", [
            ("1", "sFlowCpDataSource", "not accessible", "Integer32"),
            ("3", "sFlowCpReceiver", "read write", "Integer32"),
        ], ["sFlowCpDataSource"], table_oid="3")
        with tempfile.TemporaryDirectory(prefix="na-idx-test-") as tmp:
            res, _ = _emit(tmp, root, "sources:\n  dot1qvlanindex:\n    table: sFlowCpEntry\n")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not_accessible_index_walk_sibling_oid refused", res.stderr)


if __name__ == "__main__":
    unittest.main()
