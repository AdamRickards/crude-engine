#!/usr/bin/env python3
"""Per-release HiOS MIB version catalog builder.

Reads the vendor MIB bundle (MIBs.zip of per-release tarballs, or a directory
of extracted hios_release_* dirs) and writes a catalog of every MIB object:
since (first release present), until (last release present, only if dropped
before the newest release), the releases it is present in, and a change
history of syntax / access / enum labels by release.

Versions come from presence across releases, not from MIB text: the bundle
has no AGENT-CAPABILITIES and only 1-2 REVISION clauses per module.

Offline only. Never writes crude_engine/wire.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import zipfile

CATALOG_VERSION = "1.0.0"
PLATFORM = "hios"
VENDOR = "hirschmann"

# ---------------------------------------------------------------- releases

_REL_RE = re.compile(r"^hios_release_(?:(?P<line>[a-z0-9]+)_)?v(?P<v>\d{5})$")


def release_version(dirname):
    """hios_release_v07110 -> ('07.1.10', None); hios_release_p5_v08401 -> ('08.4.01', 'p5')."""
    m = _REL_RE.match(os.path.basename(dirname.rstrip("/")))
    if not m:
        raise ValueError(f"unrecognised release name: {dirname}")
    v = m.group("v")
    return f"{v[0:2]}.{v[2]}.{v[3:5]}", m.group("line")


def version_key(ver):
    if not isinstance(ver, str) or not re.fullmatch(r"\d{2}\.\d\.\d{2}", ver):
        raise ValueError(f"malformed release version: {ver!r} (expected MM.m.PP)")
    return tuple(int(p) for p in ver.split("."))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_releases(source):
    """Return (releases, source_info).

    releases: list of dicts {release, version, line, modules: {module_file: text}}
    sorted by version.
    """
    releases = []
    info = {"source": os.path.basename(source.rstrip("/"))}
    if os.path.isfile(source) and source.endswith(".zip"):
        info["sha256"] = sha256_file(source)
        with zipfile.ZipFile(source) as z:
            for name in sorted(z.namelist()):
                base = os.path.basename(name)
                if not base.endswith(".tar.gz"):
                    continue
                rel = base[: -len(".tar.gz")]
                ver, line = release_version(rel)
                mods = {}
                with tarfile.open(fileobj=io.BytesIO(z.read(name)), mode="r:gz") as t:
                    for m in t.getmembers():
                        if m.isfile() and m.name.endswith(".mib"):
                            mods[os.path.basename(m.name)] = t.extractfile(m).read().decode(
                                "utf-8", errors="replace"
                            )
                releases.append({"release": rel, "version": ver, "line": line,
                                 "archive": base, "archive_sha256": hashlib.sha256(z.read(name)).hexdigest(),
                                 "modules": mods})
    elif os.path.isdir(source):
        info["sha256"] = None
        for rel in sorted(os.listdir(source)):
            d = os.path.join(source, rel)
            if not os.path.isdir(d) or not _REL_RE.match(rel):
                continue
            ver, line = release_version(rel)
            mods = {}
            for root, _dirs, files in os.walk(d):
                for f in files:
                    if f.endswith(".mib"):
                        with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                            mods[f] = fh.read()
            releases.append({"release": rel, "version": ver, "line": line, "modules": mods})
    else:
        raise SystemExit(f"source must be MIBs.zip or a directory of releases: {source}")
    releases.sort(key=lambda r: version_key(r["version"]))
    vers = [r["version"] for r in releases]
    if len(set(vers)) != len(vers):
        raise SystemExit(f"duplicate release versions: {vers}")
    return releases, info

# ---------------------------------------------------------------- SMI lexer

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<hex>'[0-9A-Fa-f]*'[HhBb])
  | (?P<num>-?\d+)
  | (?P<name>[A-Za-z][A-Za-z0-9-]*)
  | (?P<assign>::=)
  | (?P<dotdot>\.\.)
  | (?P<punct>[{}()\[\];,.|])
  | (?P<other>.)
    """,
    re.VERBOSE | re.DOTALL,
)


def tokenize(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for line in text.split("\n"):
        # strip comments: '--' starts a comment unless inside a string
        in_str = False
        i = 0
        cut = len(line)
        while i < len(line):
            c = line[i]
            if c == '"':
                in_str = not in_str
            elif not in_str and line.startswith("--", i):
                cut = i
                break
            i += 1
        line = line[:cut]
        for m in _TOKEN_RE.finditer(line):
            kind = m.lastgroup
            if kind == "ws":
                continue
            out.append((kind, m.group(0)))
    return out


# Clause words that can be followed by OBJECT (e.g. "SYNTAX OBJECT IDENTIFIER").
CLAUSE_WORDS = {
    "OBJECT", "IDENTIFIER", "DEFINITIONS", "END", "SYNTAX", "INDEX", "AUGMENTS",
    "OBJECTS", "DEFVAL", "WRITE-SYNTAX", "SUPPORTS", "INCLUDES", "VARIATION",
}

KEYWORDS_DEF = {
    "OBJECT-TYPE", "MODULE-IDENTITY", "OBJECT-IDENTITY", "NOTIFICATION-TYPE",
    "TEXTUAL-CONVENTION", "OBJECT-GROUP", "NOTIFICATION-GROUP", "MODULE-COMPLIANCE",
    "AGENT-CAPABILITIES",
}

# Standard roots (RFC 1155 / 2578) so OIDs resolve without the IETF modules.
STANDARD_ROOTS = {
    "iso": "1",
    "org": "1.3",
    "dod": "1.3.6",
    "internet": "1.3.6.1",
    "directory": "1.3.6.1.1",
    "mgmt": "1.3.6.1.2",
    "mib-2": "1.3.6.1.2.1",
    "transmission": "1.3.6.1.2.1.10",
    "experimental": "1.3.6.1.3",
    "private": "1.3.6.1.4",
    "enterprises": "1.3.6.1.4.1",
    "security": "1.3.6.1.5",
    "snmpV2": "1.3.6.1.6",
    "snmpDomains": "1.3.6.1.6.1",
    "snmpProxys": "1.3.6.1.6.2",
    "snmpModules": "1.3.6.1.6.3",
    "zeroDotZero": "0.0",
    # IEEE 802.1AB LLDP-MIB anchors (module not in the vendor bundle)
    "lldpMIB": "1.0.8802.1.1.2",
    "lldpExtensions": "1.0.8802.1.1.2.1.5",
}


def _norm(tokens):
    return " ".join(t[1] for t in tokens).replace("( ", "(").replace(" )", ")").replace(" ,", ",")


class Module:
    def __init__(self, filename):
        self.filename = filename
        self.name = None
        self.symbols = {}   # name -> dict(kind, oid_ref, syntax, access, enums, status)
        self.imports = {}   # symbol -> module
        self.warnings = []


def parse_module(filename, text):
    toks = tokenize(text)
    mod = Module(filename)
    n = len(toks)
    i = 0
    # module name
    for j in range(n - 2):
        if toks[j + 1][1] == "DEFINITIONS" and toks[j + 2][1] == "::=":
            mod.name = toks[j][1]
            i = j + 3
            break
    # IMPORTS
    while (i < n and toks[i][1] != "IMPORTS" and toks[i][1] not in KEYWORDS_DEF
           and not (toks[i][1] == "OBJECT" and i + 1 < n and toks[i + 1][1] == "IDENTIFIER")
           and toks[i][1] != "::="):
        i += 1
    if i < n and toks[i][1] == "IMPORTS":
        i += 1
        pending = []
        while i < n and toks[i][1] != ";":
            if toks[i][1] == "FROM" and i + 1 < n:
                for s in pending:
                    mod.imports[s] = toks[i + 1][1]
                pending = []
                i += 2
                continue
            if toks[i][0] == "name" or toks[i][1] == ",":
                if toks[i][1] != ",":
                    pending.append(toks[i][1])
            i += 1
        i += 1
    else:
        # no IMPORTS clause: rewind to the name that owns the first definition
        while i > 0 and (toks[i][1] in KEYWORDS_DEF or toks[i][1] in ("IDENTIFIER", "::=")
                         or toks[i][1] == "OBJECT"):
            i -= 1
        if i > 0 and toks[i - 1][0] == "name" and toks[i][1] != "BEGIN":
            i -= 1

    # split into statements. A definition starts with: name KEYWORD ... or
    # name "::=" ...  Track brace depth so SEQUENCE { } bodies are skipped.
    starts = []
    depth = 0
    j = i
    while j < n:
        kind, val = toks[j]
        if val == "{":
            depth += 1
        elif val == "}":
            depth -= 1
        if depth == 0 and kind == "name" and j + 1 < n:
            nxt = toks[j + 1][1]
            if not (val in KEYWORDS_DEF or val in CLAUSE_WORDS) and (nxt in KEYWORDS_DEF or nxt == "::=" or nxt == "OBJECT"):
                # avoid matching inside e.g. "STATUS current" - names followed by keyword
                starts.append(j)
        j += 1
    for k, s in enumerate(starts):
        e = starts[k + 1] if k + 1 < len(starts) else n
        _parse_def(mod, toks[s:e])
    return mod


def _find_assign(toks):
    """Index of the last top-level '::=' (the OID assignment) or None."""
    idx = None
    for j, (_k, v) in enumerate(toks):
        if v == "::=":
            idx = j
    return idx


def _parse_oid_ref(toks):
    """Parse '{ parent n ... }' possibly with name(n) components."""
    parts = []
    j = 0
    while j < len(toks):
        k, v = toks[j]
        if v in "{}" or v == "END":
            j += 1
            continue
        if k == "num":
            parts.append(("num", int(v)))
        elif k == "name":
            if j + 2 < len(toks) and toks[j + 1][1] == "(" and toks[j + 2][0] == "num":
                parts.append(("num", int(toks[j + 2][1])))
                j += 3
                continue
            parts.append(("name", v))
        j += 1
    return parts


def _clause(toks, keyword, stop):
    """Tokens after keyword up to the next clause keyword in stop."""
    for j, (_k, v) in enumerate(toks):
        if v == keyword:
            out = []
            j += 1
            while j < len(toks) and toks[j][1] not in stop:
                out.append(toks[j])
                j += 1
            return out
    return None


CLAUSE_STOP = {"SYNTAX", "UNITS", "MAX-ACCESS", "ACCESS", "STATUS", "DESCRIPTION",
               "REFERENCE", "INDEX", "AUGMENTS", "DEFVAL", "OBJECTS", "DISPLAY-HINT",
               "::=", "REVISION", "LAST-UPDATED", "ORGANIZATION", "CONTACT-INFO",
               "PRODUCT-RELEASE", "MODULE", "MANDATORY-GROUPS", "GROUP", "WRITE-SYNTAX",
               "MIN-ACCESS", "VARIATION", "SUPPORTS", "INCLUDES"}


def _parse_enums(syntax_tokens):
    if not syntax_tokens:
        return None
    # enums only for INTEGER {...} / BITS {...} / bare {...}
    head = syntax_tokens[0][1]
    if "{" not in [t[1] for t in syntax_tokens]:
        return None
    if head not in ("INTEGER", "BITS", "{"):
        return None
    enums = {}
    j = 0
    st = [t[1] for t in syntax_tokens]
    while j < len(st):
        if syntax_tokens[j][0] == "name" and j + 3 < len(st) and st[j + 1] == "(" and syntax_tokens[j + 2][0] == "num" and st[j + 3] == ")":
            enums[st[j]] = int(syntax_tokens[j + 2][1])
            j += 4
            continue
        j += 1
    return enums or None


def _parse_def(mod, toks):
    if not toks:
        return
    name = toks[0][1]
    if len(toks) > 1 and toks[1][1] == "::=":
        # type assignment or OBJECT IDENTIFIER handled below; value assignment
        if len(toks) > 2 and toks[2][1] == "{":
            kind = "objectidentifier"
        elif len(toks) > 2 and toks[2][1] == "TEXTUAL-CONVENTION":
            kind = "textualconvention"
        else:
            kind = "typeassignment"
    elif len(toks) > 2 and toks[1][1] == "OBJECT" and toks[2][1] == "IDENTIFIER":
        kind = "objectidentifier"
    elif len(toks) > 1 and toks[1][1] in KEYWORDS_DEF:
        kind = toks[1][1].lower().replace("-", "")
    else:
        return
    sym = {"kind": kind}
    a = _find_assign(toks)
    if kind != "textualconvention" and a is not None and a > 0:
        sym["oid_ref"] = _parse_oid_ref(toks[a + 1:])
    if kind in ("objecttype", "textualconvention"):
        syn = _clause(toks, "SYNTAX", CLAUSE_STOP)
        if syn is not None:
            sym["syntax"] = _norm(syn)
            en = _parse_enums(syn)
            if en:
                sym["enums"] = en
    if kind == "objecttype":
        acc = _clause(toks, "MAX-ACCESS", CLAUSE_STOP) or _clause(toks, "ACCESS", CLAUSE_STOP)
        if acc:
            sym["access"] = _norm(acc)
    st = _clause(toks, "STATUS", CLAUSE_STOP)
    if st:
        sym["status"] = _norm(st)
    mod.symbols[name] = sym


def resolve_oids(modules):
    """Resolve every symbol's OID across the modules of one release."""
    table = {}
    for m in modules.values():
        for name, sym in m.symbols.items():
            prev = table.get(name)
            if prev is None or (not prev[1].get("oid_ref") and sym.get("oid_ref")):
                table[name] = (m, sym)
            elif prev[1].get("oid_ref") and sym.get("oid_ref") and prev[1]["oid_ref"] != sym["oid_ref"]:
                m.warnings.append(f"conflicting OID assignment for {name}")
    resolved = {}
    resolving = set()

    def res(name):
        if name in resolved:
            return resolved[name]
        if name in STANDARD_ROOTS:
            return STANDARD_ROOTS[name]
        if name not in table or name in resolving:
            return None
        resolving.add(name)
        m, sym = table[name]
        ref = sym.get("oid_ref")
        oid = None
        if ref:
            nums = []
            ok = True
            for idx, (k, v) in enumerate(ref):
                if k == "num":
                    nums.append(str(v))
                else:
                    if idx == 0:
                        base = res(v)
                        if base is None:
                            # imported from a standard module we do not ship
                            ok = False
                            break
                        nums.extend(base.split("."))
                    else:
                        ok = False
                        break
            if ok and nums:
                oid = ".".join(nums)
        resolving.discard(name)
        resolved[name] = oid
        return oid

    out = {}
    for m in modules.values():
        for name, sym in m.symbols.items():
            if sym["kind"] in ("textualconvention", "typeassignment"):
                continue
            out[name] = (m, sym, res(name))
    return out

# ---------------------------------------------------------------- catalog

TRACK_KINDS = ("objecttype", "objectidentifier", "moduleidentity", "objectidentity", "notificationtype")


def parse_release(rel):
    mods = {}
    for fn, text in rel["modules"].items():
        m = parse_module(fn, text)
        mods[m.name or fn] = m
    objs = {}
    for name, (m, sym, oid) in resolve_oids(mods).items():
        if sym["kind"] not in TRACK_KINDS:
            continue
        rec = {"module": m.name, "kind": sym["kind"], "oid": oid}
        for k in ("syntax", "access", "enums", "status"):
            if k in sym:
                rec[k] = sym[k]
        objs[name] = rec
    return objs


def _sig(rec):
    return {k: rec.get(k) for k in ("syntax", "access", "enums", "status", "oid")}


def check_release_order(versions):
    """Reject an empty, malformed, duplicated or out-of-order release sequence."""
    if not versions:
        raise ValueError("no MIB releases")
    keys = [version_key(v) for v in versions]
    if any(a >= b for a, b in zip(keys, keys[1:])):
        raise ValueError(f"releases are not in strictly increasing order: {versions}")


def build_catalog(releases, info):
    versions = [r["version"] for r in releases]
    check_release_order(versions)
    newest = versions[-1]
    per_rel = {r["version"]: parse_release(r) for r in releases}
    names = sorted({n for objs in per_rel.values() for n in objs})
    objects = {}
    for name in names:
        present = [v for v in versions if name in per_rel[v]]
        first = per_rel[present[0]][name]
        last = per_rel[present[-1]][name]  # latest definition wins for current fields
        entry = {
            "module": last["module"],
            "kind": last["kind"],
            "oid": last["oid"],
            "since": present[0],
        }
        for k in ("syntax", "access", "enums", "status"):
            if k in last:
                entry[k] = last[k]
        if present[-1] != newest:
            entry["until"] = present[-1]
        gaps = [v for v in versions if present[0] <= v <= present[-1] and v not in present]
        if gaps:
            entry["absent_between"] = gaps
        hist = []
        prev = None
        for v in present:
            rec = per_rel[v][name]
            sig = _sig(rec)
            if prev is None:
                prev = sig
                continue
            changed = {k: {"from": prev[k], "to": sig[k]} for k in sig if sig[k] != prev[k]}
            if changed:
                hist.append({"release": v, "changed": changed})
            prev = sig
        if hist:
            entry["changes"] = hist
        objects[name] = entry
    by_oid = {}
    for name, e in objects.items():
        if e["oid"]:
            by_oid.setdefault(e["oid"], []).append(name)
    unresolved = sorted(n for n, e in objects.items() if not e["oid"])
    cat = {
        "catalog_version": CATALOG_VERSION,
        "vendor": VENDOR,
        "platform": PLATFORM,
        "source": info,
        "releases": [
            {
                "release": r["release"],
                "version": r["version"],
                "line": r["line"],
                "modules": len(r["modules"]),
                "objects": len(per_rel[r["version"]]),
                **({"archive_sha256": r["archive_sha256"]} if "archive_sha256" in r else {}),
            }
            for r in releases
        ],
        "release_order": versions,
        "counts": {
            "objects": len(objects),
            "oids": len(by_oid),
            "unresolved_oids": len(unresolved),
            "with_later_since": sum(1 for e in objects.values() if e["since"] != versions[0]),
            "dropped": sum(1 for e in objects.values() if "until" in e),
            "with_changes": sum(1 for e in objects.values() if "changes" in e),
        },
        "unresolved_oids": unresolved,
        "objects": objects,
        "by_oid": {k: sorted(v) for k, v in sorted(by_oid.items(), key=lambda kv: [int(x) for x in kv[0].split(".")])},
    }
    return cat


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", required=True, help="MIBs.zip or directory holding hios_release_* dirs")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog", "hirschmann_hios.json"))
    ap.add_argument("--zip-sha256", help="sha256 of MIBs.zip when --source is an extracted directory")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--layout-dir", help=(
        "Optional: also write the raw releases as <layout-dir>/hirschmann_hios/<version>/ "
        "(generator MIB input layout). Not committed; rebuild from MIBs.zip."))
    args = ap.parse_args(argv)
    releases, info = load_releases(args.source)
    if args.zip_sha256:
        info["mibs_zip_sha256"] = args.zip_sha256
    elif info.get("sha256"):
        info["mibs_zip_sha256"] = info.pop("sha256")
    if args.layout_dir:
        for r in releases:
            d = os.path.join(args.layout_dir, f"{VENDOR}_{PLATFORM}", r["version"])
            os.makedirs(d, exist_ok=True)
            for fn, text in r["modules"].items():
                with open(os.path.join(d, fn), "w", encoding="utf-8") as fh:
                    fh.write(text)
    cat = build_catalog(releases, info)
    cat["notes"] = {
        "version_source": (
            "Presence across releases. The bundle has no AGENT-CAPABILITIES and only "
            "1-2 REVISION clauses per module, so since/until come from the release diff."
        ),
        "ordering": (
            "Releases ordered by normalised version: hios_release_v07110 -> 07.1.10, "
            "hios_release_p5_vNNNNN -> NN.N.NN. 'p5' names the HiOS MIB line, not a version."
        ),
        "v10400": (
            "hios_release_v10400 (10.4.00) has the same 65 modules as p5_v10304 (10.3.04); "
            "only HM2-PRODUCTS-MIB (DESCRIPTION text) and HM2-L2REDUNDANCY-LRE-MIB "
            "(LAST-UPDATED 2023-08-16 -> 2025-11-11; hm2LreInterfaceA/B syntax) differ. "
            "No object is added or removed between them, so it is treated as the next "
            "release on the same HiOS line, ordered after 10.3.04."
        ),
        "until": "Set only when the object is absent from the newest loaded release.",
        "absent_between": "Loaded releases inside [since, last present] where the object is missing.",
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(cat, f, indent=1, sort_keys=False)
        f.write("\n")
    if args.summary:
        print(json.dumps({"releases": cat["release_order"], **cat["counts"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
