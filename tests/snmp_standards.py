"""Standard SNMP types and textual conventions for the conformance suite.

The catalogue (tests/snmp_standards_catalog.json) is generated from the IMPORTS
clauses of local/reference/MIBs/*.mib, closed over the IMPORTS of the standard
modules, with every TEXTUAL-CONVENTION loaded through pysnmp's MibBuilder.
Each TC is rebuilt here as a subclass of its pysnmp base type that carries the
TC name, so the class name and ASN.1 tag match what a device reply produces.
"""

import glob
import json
import os
import re

from pyasn1.type import univ
from pysnmp.proto import rfc1902
from pysnmp.smi import builder

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
CATALOG_PATH = os.path.join(HERE, "snmp_standards_catalog.json")
HIOS_MIB_DIR = os.path.join(REPO_ROOT, "local", "reference", "MIBs")
WIRE_DIR = os.path.join(REPO_ROOT, "crude_engine", "wire")

with open(CATALOG_PATH) as fh:
    CATALOG = json.load(fh)

TCS = CATALOG["tcs"]

BASE_TYPES = {
    "INTEGER": (rfc1902.Integer32, "integer"),
    "Integer32": (rfc1902.Integer32, "integer"),
    "Unsigned32": (rfc1902.Unsigned32, "integer"),
    "Gauge32": (rfc1902.Gauge32, "integer"),
    "Counter32": (rfc1902.Counter32, "integer"),
    "Counter64": (rfc1902.Counter64, "integer"),
    "TimeTicks": (rfc1902.TimeTicks, "integer"),
    "OCTET STRING": (rfc1902.OctetString, "octet"),
    "OBJECT IDENTIFIER": (rfc1902.ObjectIdentifier, "oid"),
    "IpAddress": (rfc1902.IpAddress, "ipaddress"),
    "Opaque": (rfc1902.Opaque, "octet"),
    "BITS": (rfc1902.Bits, "bits"),
}

BASE_RANGES = {
    "INTEGER": [(-2147483648, 2147483647)],
    "Integer32": [(-2147483648, 2147483647)],
    "Unsigned32": [(0, 4294967295)],
    "Gauge32": [(0, 4294967295)],
    "Counter32": [(0, 4294967295)],
    "Counter64": [(0, 2 ** 64 - 1)],
    "TimeTicks": [(0, 4294967295)],
}

_BASE_CLASS = {
    "Integer32": rfc1902.Integer32,
    "Unsigned32": rfc1902.Unsigned32,
    "Gauge32": rfc1902.Gauge32,
    "Counter32": rfc1902.Counter32,
    "Counter64": rfc1902.Counter64,
    "TimeTicks": rfc1902.TimeTicks,
    "OctetString": rfc1902.OctetString,
    "ObjectIdentifier": univ.ObjectIdentifier,
    "IpAddress": rfc1902.IpAddress,
    "Bits": rfc1902.Bits,
    "TimeStamp": rfc1902.TimeTicks,
}

_TC_CLASS = {}


def tc_class(name):
    if name not in _TC_CLASS:
        _TC_CLASS[name] = type(name, (_BASE_CLASS[TCS[name]["base"]],), {})
    return _TC_CLASS[name]


def tc_kind(name):
    return TCS[name]["kind"]


def bundled_tc_classes():
    """Real TC classes from the MIB modules pysnmp ships, for parity checks."""
    mb = builder.MibBuilder()
    out = {}
    for mod in ("SNMPv2-TC", "SNMP-FRAMEWORK-MIB", "INET-ADDRESS-MIB"):
        try:
            mb.load_modules(mod)
        except Exception:
            continue
        for name, meta in TCS.items():
            if meta["module"] != mod:
                continue
            try:
                sym, = mb.import_symbols(mod, name)
                out[name] = sym
            except Exception:
                pass
    return out


def _intervals(meta, name):
    if meta["named"]:
        return None
    cons = [tuple(c) for c in meta["constraints"]]
    if cons:
        return cons
    base = meta["base"]
    if meta["kind"] == "integer":
        unsigned = ("Unsigned32", "Gauge32", "TimeTicks", "Counter32", "TimeStamp")
        return [(0, 4294967295)] if base in unsigned else [(-2147483648, 2147483647)]
    return None


def _bva_interval(lo, hi):
    vals = [lo, lo + 1, hi - 1, hi]
    return sorted({v for v in vals if lo <= v <= hi})


def integer_samples(name):
    meta = TCS[name]
    if meta["named"]:
        return list(meta["named"])
    out = set()
    for lo, hi in _intervals(meta, name):
        out.update(_bva_interval(lo, hi))
    return sorted(out)


def integer_out_of_constraint(name):
    meta = TCS[name]
    if meta["named"]:
        named = set(meta["named"])
        cands = [min(named) - 1, max(named) + 1]
        return [c for c in cands if c not in named and -2147483648 <= c <= 4294967295]
    ivs = _intervals(meta, name)
    lo = min(a for a, _ in ivs)
    hi = max(b for _, b in ivs)
    out = []
    if lo > -2147483648:
        out.append(lo - 1)
    if hi < 4294967295:
        out.append(hi + 1)
    return out


def size_samples(name):
    meta = TCS[name]
    cons = [tuple(c) for c in meta["constraints"]]
    if not cons:
        return [0, 1, 2, 6, 255]
    out = set()
    for lo, hi in cons:
        out.update(_bva_interval(lo, hi))
    return sorted(out)


def octet_bytes(n, seed=0):
    pat = bytes([0x00, 0x31, 0x7F, 0x80, 0xFF, 0x61])
    return bytes(pat[(i + seed) % len(pat)] for i in range(n))


def hex_spaced(raw):
    return " ".join(f"{b:02x}" for b in raw)


def oid_samples():
    return ["0.0", "1.3.6.1.2.1.1.1.0", "1.3.6.1.4.1.8072.3.2.10", "2.100.3"]


def strip_comments(text):
    return "\n".join(re.sub(r"--.*$", "", line) for line in text.splitlines())


def imports_of(text):
    out = {}
    for m in re.finditer(r"\bIMPORTS\b(.*?);", strip_comments(text), re.S):
        for fm in re.finditer(r"(.*?)\bFROM\s+([A-Za-z][\w-]*)", m.group(1), re.S):
            names = [n.strip() for n in fm.group(1).split(",") if n.strip()]
            out.setdefault(fm.group(2), set()).update(names)
    return out


def hios_direct_imports():
    """Standard modules imported by the HiOS MIB files, or None if absent."""
    files = glob.glob(os.path.join(HIOS_MIB_DIR, "*.mib"))
    if not files:
        return None
    local = {}
    for f in files:
        m = re.search(r"^\s*([A-Za-z][\w-]*)\s+DEFINITIONS\s*::=", open(f, errors="replace").read(), re.M)
        if m:
            local[m.group(1)] = f
    mods = set()
    for f in files:
        mods |= set(imports_of(open(f, errors="replace").read()))
    vendor = re.compile(r"^(HM2-|HIRSCHMANN|LLDP-EXT-HM)")
    return sorted(m for m in mods if not (m in local and vendor.match(m)))


_USAGE_CACHE = {}


def wire_syntax_usage():
    """syntax -> set of schema types, from crude_engine/wire/**/*.yaml attributes."""
    import yaml
    if 'usage' in _USAGE_CACHE:
        return _USAGE_CACHE['usage']
    usage = {}
    for path in glob.glob(os.path.join(WIRE_DIR, "**", "*.yaml"), recursive=True):
        doc = yaml.safe_load(open(path)) or {}
        if not isinstance(doc, dict):
            continue
        for attr in (doc.get("attributes") or {}).values():
            if isinstance(attr, dict) and isinstance(attr.get("syntax"), str):
                usage.setdefault(attr["syntax"], set()).add(attr.get("type"))
    _USAGE_CACHE['usage'] = usage
    return usage


def load_generator():
    import importlib.util
    path = os.path.join(REPO_ROOT, "local", "generator", "batch_generate_MIB.py")
    spec = importlib.util.spec_from_file_location("batch_generate_MIB", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def generator_schema_type(gen, name):
    """Schema type the generator assigns to a syntax, with tc_info as the generator builds it."""
    if name in BASE_TYPES:
        kind = BASE_TYPES[name][1]
        base = name
    else:
        kind = TCS[name]["kind"]
        base = TCS[name]["base"]
    if kind == "bits" and name != "BITS":
        # The generator builds bit_map from the TC's named bits and drops it when
        # there are none, so the fixture carries the catalog's named bit positions.
        tc_info = {"syntax": "BITS"}
        bits = TCS[name].get("bits") or []
        if bits:
            tc_info["bit_map"] = {int(b): f"bit{b}" for b in bits}
    else:
        tc_info = {"syntax": base}
    return gen.syntax_to_type(name, tc_info=tc_info)
