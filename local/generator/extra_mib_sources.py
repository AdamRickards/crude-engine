"""Named rule: extra_mib_source_input.

Load declared, provenance-checked IETF ASN.1 MIBs from inputs/ietf/<MODULE>/.
The primary MOPS XML remains authoritative and is never overwritten.
"""
import copy
import glob
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET


class ExtraMibError(ValueError):
    pass


NAME = r"[A-Za-z][A-Za-z0-9-]*"
OID_KINDS = {
    "MODULE-IDENTITY": "ModuleIdentity",
    "OBJECT-IDENTITY": "ObjectIdentity",
    "OBJECT-TYPE": "ObjectType",
    "OBJECT IDENTIFIER": "ObjectIdentifier",
    "NOTIFICATION-TYPE": None,
    "OBJECT-GROUP": None,
    "NOTIFICATION-GROUP": None,
    "MODULE-COMPLIANCE": None,
    "AGENT-CAPABILITIES": None,
}
KIND = "|".join(k if " " not in k else r"OBJECT\s+IDENTIFIER" for k in sorted(OID_KINDS, key=len, reverse=True))


def _clean(text):
    """Remove quoted strings and comments without treating either as the other."""
    pattern = re.compile(r'"(?:[^"]|"")*"|--[^\n]*')
    def repl(m):
        s = m.group(0)
        if s.startswith('"'):
            return '""'
        end = s.find("--", 2)
        if end >= 0:
            # ASN.1 comment terminates at a second delimiter.
            tail = s[end + 2:]
            return " " + _clean(tail)
        return " "
    cleaned = pattern.sub(repl, text)
    if cleaned.count('""') * 2 != cleaned.count('"'):
        raise ExtraMibError("unterminated quoted string in MIB")
    return cleaned


def _imports(body):
    m = re.search(r"\bIMPORTS\b(.*?);", body, re.S)
    imports = {}
    if not m:
        return imports, body
    content = re.sub(r'""', "", m.group(1))
    pos = 0
    for g in re.finditer(r"([^;]*?)\bFROM\s+(" + NAME + r")", content):
        symbols = re.findall(NAME, g.group(1))
        for s in symbols:
            imports[s] = g.group(2)
        pos = g.end()
    if content[pos:].strip(" \t\r\n,"):
        raise ExtraMibError("malformed IMPORTS clause")
    return imports, body[:m.start()] + " " + body[m.end():]


def _balanced(s, start):
    pairs = {"{": "}", "(": ")"}
    stack = []
    i = start
    while i < len(s):
        c = s[i]
        if c in pairs:
            stack.append(pairs[c])
        elif c in ("}", ")"):
            if not stack or stack.pop() != c:
                raise ExtraMibError("unbalanced MIB syntax")
            if not stack:
                return s[start:i + 1], i + 1
        i += 1
    raise ExtraMibError("unterminated MIB syntax")


def _syntax(text):
    text = text.strip()
    m = re.match(r"SEQUENCE\s+OF\s+(" + NAME + r")", text)
    if m:
        return ET.Element("Syntax", name=m.group(1))
    m = re.match(r"(OBJECT\s+IDENTIFIER|OCTET\s+STRING|BITS|" + NAME + r")", text)
    if not m:
        raise ExtraMibError(f"cannot parse SYNTAX: {text}")
    name = re.sub(r"\s+", " ", m.group(1))
    syn = ET.Element("Syntax", name=name)
    pos = m.end()
    while pos < len(text):
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] not in "{(":
            break
        group, pos2 = _balanced(text, pos)
        inner = group[1:-1].strip()
        if group.startswith("{"):
            for label, value in re.findall(r"(" + NAME + r")\s*\(\s*(-?\d+)\s*\)", inner):
                ET.SubElement(syn, "Enumeration", name=label, value=value)
        else:
            constraint = re.sub(r"^SIZE\s*", "", inner)
            if constraint.startswith("(") and constraint.endswith(")"):
                constraint = constraint[1:-1].strip()
            rng = re.fullmatch(r"(-?\d+)\s*(?:\.\.\s*(-?\d+))?", constraint)
            if rng and "-" not in (rng.group(1)[:1] + (rng.group(2) or "")[:1]):
                attrs = {"value": rng.group(1)}
                if rng.group(2) is not None:
                    attrs["upperValue"] = rng.group(2)
                ET.SubElement(syn, "Range", **attrs)
        pos = pos2
    return syn


def _top_level_definitions(body):
    # Locate definitions outside brace/parenthesis groups.
    pattern = re.compile(
        r"(?P<name>" + NAME + r")\s+"
        r"(?:(?P<kind>" + KIND + r")\b|(?P<assign>::=))"
    )
    depths = []
    depth = 0
    for ch in body:
        depths.append(depth)
        if ch in "{(":
            depth += 1
        elif ch in "})":
            depth -= 1
    found = []
    for m in pattern.finditer(body):
        if depths[m.start()] != 0:
            continue
        if m.start() and (body[m.start() - 1].isalnum() or body[m.start() - 1] == "-"):
            continue
        # Clause keywords are not definition names (for example,
        # "SYNTAX OBJECT IDENTIFIER").
        if m.group("name") in {"SYNTAX", "ACCESS", "MAX-ACCESS", "STATUS", "DESCRIPTION", "REFERENCE", "UNITS", "DEFVAL", "INDEX", "AUGMENTS"}:
            continue
        found.append(m)
    return found


def parse_mib(text):
    clean = _clean(text)
    header = re.search(r"(" + NAME + r")\s+DEFINITIONS\s*::=\s*BEGIN", clean)
    if not header or not re.search(r"\bEND\s*$", clean):
        raise ExtraMibError("MIB must contain DEFINITIONS ::= BEGIN and a final END")
    module = header.group(1)
    body = clean[header.end():]
    body = re.sub(r"\bEND\s*$", "", body)
    imports, body = _imports(body)
    result = {"module": module, "imports": imports, "nodes": {}, "types": {}, "support": False}

    # Modules defining SMI/conformance macros are dependency modules, not wire objects.
    if re.search(r"\bMACRO\s*::=", body):
        result["support"] = True
        result["symbols"] = set(re.findall(r"(" + NAME + r")\s+(?:MACRO\s*::=|::=|OBJECT\s+IDENTIFIER\s*::=)", body))
        return result

    starts = _top_level_definitions(body)
    for i, m in enumerate(starts):
        name = m.group("name")
        end = starts[i + 1].start() if i + 1 < len(starts) else len(body)
        if m.group("assign"):
            rhs = body[m.end():end].strip()
            if rhs.startswith("SEQUENCE"):
                continue
            if re.search(r"\bTEXTUAL-CONVENTION\b", rhs):
                sm = re.search(r"\bSYNTAX\s+(.*)", rhs, re.S)
                if not sm:
                    raise ExtraMibError(f"{module}::{name} textual convention has no SYNTAX")
                rhs = sm.group(1)
            result["types"][name] = _syntax(rhs)
            continue
        kind = re.sub(r"\s+", " ", m.group("kind"))
        chunk = body[m.end():end]
        oid = re.search(r"::=\s*\{([^{}]*)\}", chunk)
        if not oid:
            raise ExtraMibError(f"{module}::{name} has no OID assignment")
        arcs = oid.group(1).split()
        if len(arcs) < 2:
            raise ExtraMibError(f"{module}::{name} has an unsupported OID")
        nums = []
        for arc in arcs[1:]:
            am = re.fullmatch(r"(?:" + NAME + r"\()?(\d+)\)?", arc)
            if not am:
                raise ExtraMibError(f"{module}::{name} has an unsupported OID arc {arc}")
            nums.append(am.group(1))
        if name in result["nodes"]:
            raise ExtraMibError(f"duplicate definition {module}::{name}")
        node = {"kind": kind, "parent": arcs[0], "oid": ".".join(nums)}
        if kind == "OBJECT-TYPE":
            before = chunk[:oid.start()]
            sm = re.search(r"\bSYNTAX\s+(.*?)\b(?:UNITS|MAX-ACCESS|ACCESS)\b", before, re.S)
            am = re.search(r"\b(?:MAX-ACCESS|ACCESS)\s+([a-z-]+)", before)
            if not sm or not am:
                raise ExtraMibError(f"{module}::{name} lacks SYNTAX or access")
            node["syntax"] = _syntax(sm.group(1))
            node["access"] = am.group(1).replace("-", " ")
            st = re.search(r"\bSTATUS\s+([a-z-]+)", before)
            node["status"] = (st.group(1) if st else "current").upper()
            ix = re.search(r"\bINDEX\s*\{([^}]*)\}", before)
            if ix:
                indexes = []
                for item in ix.group(1).split(","):
                    parts = item.split()
                    implied = bool(parts and parts[0] == "IMPLIED")
                    if implied:
                        parts = parts[1:]
                    if len(parts) != 1:
                        raise ExtraMibError(f"{module}::{name} has an invalid INDEX")
                    indexes.append((parts[0], implied))
                node["index"] = indexes
            aug = re.search(r"\bAUGMENTS\s*\{\s*(" + NAME + r")\s*\}", before)
            if aug:
                node["augments"] = aug.group(1)
        result["nodes"][name] = node
    result["symbols"] = set(result["nodes"]) | set(result["types"])
    return result


def _read_sources(directory):
    if not directory or not os.path.exists(directory):
        return {}
    if not os.path.isdir(directory):
        raise ExtraMibError(f"MIB input directory is not a directory: {directory}")
    sources = {}
    for folder in sorted(glob.glob(os.path.join(directory, "*"))):
        if not os.path.isdir(folder):
            continue
        module = os.path.basename(folder)
        prov_path = os.path.join(folder, "provenance.json")
        if not os.path.isfile(prov_path):
            raise ExtraMibError(f"{module}: missing provenance.json")
        with open(prov_path, encoding="utf-8") as f:
            try:
                prov = json.load(f)
            except json.JSONDecodeError as e:
                raise ExtraMibError(f"{module}: invalid provenance.json: {e}") from e
        for field in ("module", "file", "url", "rfc", "sha256", "fetch_date"):
            if not prov.get(field):
                raise ExtraMibError(f"{module}: provenance missing {field}")
        if prov["module"] != module or prov["file"] != module + ".mib":
            raise ExtraMibError(f"{module}: provenance does not match its directory")
        path = os.path.join(folder, prov["file"])
        if not os.path.isfile(path):
            raise ExtraMibError(f"{module}: missing MIB file")
        with open(path, "rb") as f:
            data = f.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != prov["sha256"]:
            raise ExtraMibError(f"{module}: sha256 mismatch (expected {prov['sha256']}, got {digest})")
        parsed = parse_mib(data.decode("utf-8"))
        if parsed["module"] != module:
            raise ExtraMibError(f"{module}: MIB declares a different module {parsed['module']}")
        parsed.update(path=path, sha256=digest, provenance=prov)
        sources[module] = parsed
    return sources


def extra_mib_source_input(root, directory, repo_root):
    """Merge declared IETF MIBs into an in-memory XML tree.

    Returns {module: metadata}. Primary XML definitions always take precedence.
    """
    sources = _read_sources(directory)
    if not sources:
        return {}

    primary = {}
    primary_nodes = {}
    all_names = {}
    for d in root.findall(".//Definition"):
        module = d.get("name", "")
        primary[module] = d
        for c in d:
            if c.tag != "Import" and c.get("name"):
                primary_nodes[(module, c.get("name"))] = c
                all_names.setdefault(c.get("name"), []).append((module, c))

    def symbols(module):
        if module in primary:
            return {n for (m, n) in primary_nodes if m == module}
        if module in sources:
            return sources[module]["symbols"]
        return None

    # Every imported module must exist. SMI primitive/macro names are language
    # constructs and are not represented as separate nodes in the MOPS XML.
    smi_language = {
        "SNMPv2-SMI": {
            "MODULE-IDENTITY", "OBJECT-IDENTITY", "OBJECT-TYPE", "NOTIFICATION-TYPE",
            "Integer32", "IpAddress", "Counter32", "Gauge32", "Counter64", "TimeTicks",
            "Opaque", "Unsigned32", "BITS", "ObjectName", "NotificationName", "ObjectSyntax",
        },
        "SNMPv2-TC": {"TEXTUAL-CONVENTION"},
    }
    for module, src in sources.items():
        if module in primary:
            raise ExtraMibError(f"{module}: already defined in primary MOPS XML; primary input takes precedence")
        for sym, imported in src["imports"].items():
            if imported not in sources and imported not in primary:
                raise ExtraMibError(f"{module}: missing imported module {imported}")
            if sym in smi_language.get(imported, set()):
                continue
            if sym not in (symbols(imported) or set()):
                raise ExtraMibError(f"{module}: imported symbol {imported}::{sym} is not defined")

    def locate(module, name):
        src = sources.get(module)
        if src and name in src["nodes"]:
            return "extra", module, src["nodes"][name]
        if src and name in src["imports"]:
            imported = src["imports"][name]
            target = sources.get(imported)
            if target and name in target["nodes"]:
                return "extra", imported, target["nodes"][name]
            node = primary_nodes.get((imported, name))
            if node is not None:
                return "primary", imported, node
            raise ExtraMibError(f"{module}: cannot resolve OID parent {name}")
        raise ExtraMibError(f"{module}: undeclared OID parent {name}")

    def primary_oid(module, node, seen):
        oid = node.get("OID", "")
        key = ("primary", id(node))
        if key in seen:
            raise ExtraMibError("cyclic OID in primary MIB")
        seen = seen | {key}
        if oid.startswith("1.") and oid.count(".") >= 2:
            return oid
        if oid.startswith("3.6.1"):
            return "1." + oid
        if oid.startswith("0.8802"):
            return "1." + oid
        parent = node.get("Parent", "")
        if not parent:
            raise ExtraMibError(f"cannot resolve primary OID for {node.get('name')}")
        p = primary_nodes.get((module, parent))
        if p is not None:
            return primary_oid(module, p, seen) + "." + oid
        d = primary.get(module)
        imported = None
        if d is not None:
            for imp in d.findall("Import"):
                if imp.get("name") == parent:
                    imported = imp.get("from")
                    break
        if imported and (imported, parent) in primary_nodes:
            return primary_oid(imported, primary_nodes[(imported, parent)], seen) + "." + oid
        if imported and imported in sources and parent in sources[imported]["nodes"]:
            return extra_oid(imported, parent, ()) + "." + oid
        candidates = [(m, n) for m, n in all_names.get(parent, [])
                      if n.tag in ("ObjectIdentifier", "ObjectType", "ModuleIdentity", "ObjectIdentity")]
        if len(candidates) == 1:
            return primary_oid(candidates[0][0], candidates[0][1], seen) + "." + oid
        if parent == "iso":
            return "1." + oid
        raise ExtraMibError(f"cannot resolve primary OID parent {parent}")

    def extra_oid(module, name, seen=()):
        key = ("extra", module, name)
        if key in seen:
            raise ExtraMibError(f"cyclic OID at {module}::{name}")
        node = sources[module]["nodes"][name]
        parent = node["parent"]
        if parent.isdigit():
            base = parent
        else:
            typ, m, p = locate(module, parent)
            if typ == "extra":
                base = extra_oid(m, parent, seen + (key,))
            else:
                base = primary_oid(m, p, set())
        return base + "." + node["oid"]

    added_names = {}
    added_objects = set()
    for module, src in sources.items():
        if src["support"]:
            continue
        mib = ET.SubElement(root, "MIB")
        d = ET.SubElement(mib, "Definition", name=module)
        # Do not add Import elements: the generator assigns every named XML
        # child to its enclosing module. Imports remain in source metadata.
        for name, node in src["nodes"].items():
            full = extra_oid(module, name)
            tag = OID_KINDS[node["kind"]]
            if tag is None:
                continue
            collisions = list(all_names.get(name, [])) + list(added_names.get(name, []))
            if collisions:
                # A differently-owned non-object identifier must not replace the
                # primary node. Child objects already carry fully resolved OIDs.
                if tag != "ObjectType" and all(c.tag != "ObjectType" for _, c in collisions):
                    continue
                raise ExtraMibError(f"{module}::{name} conflicts with an existing MIB definition")
            el = ET.SubElement(d, tag, name=name, OID=full, Parent=node["parent"])
            added_names[name] = [(module, el)]
            if tag == "ObjectType":
                added_objects.add(name)
                el.set("access", node["access"])
                el.set("status", node["status"])
                el.append(copy.deepcopy(node["syntax"]))
                if "index" in node:
                    ix = ET.SubElement(el, "Index")
                    for idx, implied in node["index"]:
                        if idx not in src["nodes"] and idx not in src["imports"]:
                            raise ExtraMibError(f"{module}::{name} references undeclared index {idx}")
                        attrs = {"name": idx}
                        if implied:
                            attrs["implied"] = "true"
                        ET.SubElement(ix, "Value", **attrs)
                if "augments" in node:
                    el.set("augments", node["augments"])
        for name, syn in src["types"].items():
            if name in all_names or name in added_names:
                raise ExtraMibError(f"{module}::{name} conflicts with an existing MIB definition")
            tc = ET.SubElement(d, "TextualConvention", name=name)
            tc.append(copy.deepcopy(syn))
            added_names[name] = [(module, tc)]

    metadata = {}
    for module, src in sources.items():
        path = os.path.abspath(src["path"])
        rel = os.path.relpath(path, repo_root).replace("\\", "/")
        if rel.startswith("../"):
            rel = os.path.basename(path)
        metadata[module] = {
            "mib": module,
            "source_file": rel,
            "source_sha256": src["sha256"],
            "rfc": src["provenance"]["rfc"],
            "url": src["provenance"]["url"],
        }
    # Keep dependency information internal to the generator.
    for module, src in sources.items():
        metadata[module]["_imports"] = sorted(set(src["imports"].values()))
        metadata[module]["_symbols"] = sorted(src["symbols"])
        metadata[module]["_support"] = src["support"]
    return metadata


def stamp_for_feature(module, definition, sources):
    """Return provenance stamps for the sourced MIBs used by one emitted feature."""
    if not sources:
        return []
    seeds = []
    if module in sources:
        seeds.append(module)
    if definition is not None:
        for imp in definition.findall("Import"):
            if imp.get("from") in sources:
                seeds.append(imp.get("from"))
        # Legacy partial module: RFC1213-MIB imports NetworkAddress from
        # RFC1155-SMI (RFC 1213); the MOPS XML retains the syntax only.
        if module == "RFC1213-MIB" and "RFC1155-SMI" in sources:
            if any(syn.get("name") == "NetworkAddress"
                   for syn in definition.findall("./ObjectType/Syntax")):
                seeds.append("RFC1155-SMI")
    ordered = []
    pending = list(sorted(set(seeds)))
    while pending:
        current = pending.pop(0)
        if current in ordered:
            continue
        ordered.append(current)
        pending.extend(m for m in sources[current]["_imports"] if m in sources and m not in ordered)
    return [
        {k: v for k, v in sources[m].items() if not k.startswith("_")}
        for m in sorted(ordered)
    ]
