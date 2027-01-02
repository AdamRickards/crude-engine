#!/usr/bin/env python3
"""Annotate a TEMP MIB wire emit with release scope (requires:) from the MIB catalog.

Exclusionary by default (Adam's precedent: assume it works, tag only the
exclusions). The pack declares its scope once in <emit>/_scope.yaml:

    vendor: hirschmann
    platform: hios
    sw_version: {min: "07.1.10", max: "10.4.00"}

A wire attribute gets a requires: block only when it deviates from that scope,
i.e. the catalog says the object is not present across the whole loaded range:

    requires:
      sw_version: {min: "09.2.00"}          # first present later than scope min
      sw_version: {max: "09.4.03"}          # dropped before scope max
      sw_version: {absent: ["09.4.03"]}     # missing inside its own range

sw_level / hw_type are not derivable from MIBs. They come only from the
declared hand-written input local/generator/inputs/requires.yaml.

Never writes crude_engine/wire. Input and output must be a TEMP emit dir.
"""
import argparse
import glob
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CATALOG = os.path.join(HERE, "catalog", "hirschmann_hios.json")
DEFAULT_REQUIRES = os.path.join(HERE, "inputs", "requires.yaml")
ANNOTATOR_VERSION = "1.0.0"

SW_LEVELS = ["L2S", "L2E", "L2A", "L3S", "L3A"]  # order as tests/test_setter_pairs.py
DECLARED_KEYS = {"sw_level", "hw_type", "reason", "evidence"}


def _refuse_live_wire(path):
    ap = os.path.abspath(path).replace("\\", "/")
    if "crude_engine/wire" in ap:
        raise SystemExit("wire_requires refuses to write live crude_engine/wire; use a TEMP emit dir")


def vkey(v):
    return tuple(int(p) for p in str(v).split("."))


def load_catalog(path=DEFAULT_CATALOG):
    with open(path) as f:
        return json.load(f)


def load_declared(path=DEFAULT_REQUIRES):
    if not path or not os.path.exists(path):
        return {}
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    entries = data.get("requires") or {}
    if not isinstance(entries, dict):
        raise SystemExit("inputs/requires.yaml: 'requires' must be a mapping")
    for key, ent in entries.items():
        if not isinstance(ent, dict):
            raise SystemExit(f"inputs/requires.yaml: {key}: entry must be a mapping")
        unknown = set(ent) - DECLARED_KEYS
        if unknown:
            raise SystemExit(f"inputs/requires.yaml: {key}: unknown keys {sorted(unknown)}")
        if not ent.get("reason") or not ent.get("evidence"):
            raise SystemExit(f"inputs/requires.yaml: {key}: each entry needs reason: and evidence:")
        if "sw_level" in ent and ent["sw_level"] not in SW_LEVELS:
            raise SystemExit(f"inputs/requires.yaml: {key}: sw_level must be one of {SW_LEVELS}")
        if "hw_type" in ent:
            hw = ent["hw_type"]
            if not isinstance(hw, dict) or set(hw) != {"exclude"} or not isinstance(hw["exclude"], list):
                raise SystemExit(f"inputs/requires.yaml: {key}: hw_type must be {{exclude: [regex, ...]}}")
        if not ({"sw_level", "hw_type"} & set(ent)):
            raise SystemExit(f"inputs/requires.yaml: {key}: entry declares neither sw_level nor hw_type")
    return entries


VERSION_RE = re.compile(r"\d{2}\.\d\.\d{2}")


def _versions(values):
    return all(isinstance(v, str) and VERSION_RE.fullmatch(v) for v in values)


def check_requires(req):
    """Structural errors in a wire requires: block (list of messages)."""
    if not isinstance(req, dict):
        return ["requires must be a mapping"]
    errors = []
    unknown = set(map(str, req)) - {"sw_version", "sw_level", "hw_type"}
    if unknown:
        errors.append(f"unknown requires keys {sorted(unknown)}")
    if "sw_version" in req:
        sw = req["sw_version"]
        if not isinstance(sw, dict):
            errors.append("requires.sw_version must be a mapping")
        else:
            unknown = set(map(str, sw)) - {"min", "max", "absent"}
            if unknown:
                errors.append(f"unknown requires.sw_version keys {sorted(unknown)}")
            for k in ("min", "max"):
                if k in sw and not _versions([sw[k]]):
                    errors.append(f"requires.sw_version.{k} is not a release version: {sw[k]!r}")
            absent = sw.get("absent", [])
            if not isinstance(absent, list) or not _versions(absent):
                errors.append("requires.sw_version.absent must be a list of release versions")
                absent = []
            valid = {k: tuple(int(x) for x in sw[k].split(".")) for k in ("min", "max")
                     if k in sw and _versions([sw[k]])}
            if "min" in valid and "max" in valid and valid["min"] > valid["max"]:
                errors.append("requires.sw_version.min is later than max")
            for v in absent:
                key = tuple(int(x) for x in v.split("."))
                if ("min" in valid and key < valid["min"]) or ("max" in valid and key > valid["max"]):
                    errors.append(f"requires.sw_version.absent {v} is outside the version range")
    if "sw_level" in req and req["sw_level"] not in SW_LEVELS:
        errors.append(f"requires.sw_level must be one of {SW_LEVELS}: {req['sw_level']!r}")
    if "hw_type" in req:
        hw = req["hw_type"]
        if (not isinstance(hw, dict) or set(hw) != {"exclude"} or not isinstance(hw["exclude"], list)
                or not all(isinstance(x, str) for x in hw["exclude"])):
            errors.append("requires.hw_type must be {exclude: [regex, ...]}")
        else:
            for pattern in hw["exclude"]:
                try:
                    re.compile(pattern)
                except re.error as e:
                    errors.append(f"requires.hw_type.exclude has invalid regex {pattern!r}: {e}")
    return errors


def check_scope(scope):
    if not isinstance(scope, dict):
        return ["_scope.yaml must be a mapping"]
    errors = []
    unknown = set(map(str, scope)) - {"vendor", "platform", "sw_version", "catalog"}
    if unknown:
        errors.append(f"unknown _scope.yaml keys {sorted(unknown)}")
    for k in ("vendor", "platform"):
        if not isinstance(scope.get(k), str) or not scope.get(k):
            errors.append(f"_scope.yaml needs {k}")
    sw = scope.get("sw_version")
    if not isinstance(sw, dict) or set(sw) != {"min", "max"}:
        errors.append("_scope.yaml sw_version must be {min, max}")
    else:
        errors.extend(check_requires({"sw_version": sw}))
    return errors


def check_wire_tree(wire_dir):
    """Return structural errors keyed by wire file, for requires: and _scope.yaml."""
    results = {}
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for path in sorted(glob.glob(os.path.join(wire_dir, "**", "*.yaml"), recursive=True)):
        rel = os.path.relpath(path, wire_dir)
        with open(path) as f:
            text = f.read()
        is_scope = os.path.basename(path) == "_scope.yaml"
        if not is_scope and "requires" not in text:
            continue
        try:
            doc = yaml.load(text, Loader=loader)
        except yaml.YAMLError as e:
            results["wire/" + rel] = {"errors": [f"Failed to load wire/{rel}: {e}"], "warnings": []}
            continue
        errors = []
        if is_scope:
            errors.extend(check_scope(doc))
        elif isinstance(doc, dict):
            errors.extend(_walk_requires(doc))
        if errors:
            results["wire/" + rel] = {"errors": errors, "warnings": []}
    return results


def _walk_requires(doc):
    errors = []

    def walk(node, prefix):
        if not isinstance(node, dict):
            return
        for section in ("attributes", "methods"):
            items = node.get(section)
            if not isinstance(items, dict):
                continue
            for name, item in items.items():
                if isinstance(item, dict):
                    label = f"{prefix}{section}.{name}"
                    if "requires" in item:
                        errors.extend(f"{label}: {e}" for e in check_requires(item["requires"]))
                    walk(item, label + ".")

    walk(doc, "")
    return errors


class Index:
    def __init__(self, cat):
        from mib_catalog import check_release_order
        check_release_order(cat["release_order"])
        self.cat = cat
        self.order = cat["release_order"]
        self.min = self.order[0]
        self.max = self.order[-1]
        self.objects = cat["objects"]
        self.by_oid = cat["by_oid"]
        self.by_lower = {}
        for n in self.objects:
            self.by_lower.setdefault(n.lower(), n)

    def lookup(self, attr, oid, mib_field=None):
        """Return (object_name, how) or (None, reason)."""
        if oid and oid in self.by_oid:
            names = self.by_oid[oid]
            if len(names) == 1:
                return names[0], "oid"
            for cand in (attr, mib_field or ""):
                for n in names:
                    if n.lower() == str(cand).lower():
                        return n, "oid+name"
            return names[0], "oid"
        for cand in (mib_field, attr):
            if cand and str(cand).lower() in self.by_lower:
                return self.by_lower[str(cand).lower()], "name"
        return None, "not_in_catalog"

    def version_requires(self, name):
        e = self.objects[name]
        sw = {}
        if vkey(e["since"]) > vkey(self.min):
            sw["min"] = e["since"]
        if "until" in e and vkey(e["until"]) < vkey(self.max):
            sw["max"] = e["until"]
        if e.get("absent_between"):
            sw["absent"] = list(e["absent_between"])
        return sw


def _snmp_oid(ad):
    src = (ad.get("sources") or {}).get("snmp") or {}
    if not isinstance(src, dict):
        return None
    for op in ("read", "write"):
        blk = src.get(op)
        if isinstance(blk, dict) and blk.get("oid") not in (None, "", "N/A"):
            return str(blk["oid"]).strip().lstrip(".")
    return None


def _mib_field(ad):
    src = (ad.get("sources") or {}).get("mops") or {}
    if isinstance(src, dict):
        for op in ("read", "write"):
            blk = src.get(op)
            if isinstance(blk, dict) and blk.get("field"):
                return str(blk["field"])
    return None


def _declared_for(declared, feature, attr):
    # keys: feature.attr or feature.method.attr (wire has no methods; method
    # keys apply to the named attribute of that feature)
    out = {}
    for key, ent in declared.items():
        parts = str(key).split(".")
        if len(parts) >= 2 and parts[0] == feature and parts[-1].lower() == attr.lower():
            for k in ("sw_level", "hw_type"):
                if k in ent:
                    out[k] = ent[k]
    return out


def classify_oid(oid):
    if not oid:
        return "no_oid"
    if oid.startswith("1.3.6.1.4.1.248."):
        return "hirschmann"
    if oid.startswith("1.3.6.1.4.1."):
        return "other_enterprise"
    if (oid.startswith("1.0.8802.") or oid.startswith("1.3.111.2.802.")
            or oid.startswith("1.3.6.1.2.1.0.8802.")):
        return "ieee802"
    return "ietf_standard"


def annotate_dir(emit_dir, catalog_path=DEFAULT_CATALOG, requires_path=DEFAULT_REQUIRES, report_path=None):
    _refuse_live_wire(emit_dir)
    idx = Index(load_catalog(catalog_path))
    declared = load_declared(requires_path)
    rep = {
        "annotator_version": ANNOTATOR_VERSION,
        "catalog_version": idx.cat.get("catalog_version"),
        "scope": {"min": idx.min, "max": idx.max},
        "attributes": 0,
        "matched": 0,
        "matched_by": {},
        "tagged": 0,
        "tagged_later_since": 0,
        "tagged_until": 0,
        "tagged_absent_between": 0,
        "declared_tagged": 0,
        "since_hist": {},
        "not_in_catalog": 0,
        "not_in_catalog_by_class": {},
        "not_in_catalog_hirschmann_by_file": {},
        "not_in_catalog_list": [],
        "declared_unused": [],
        "outside_catalog_source": 0,
        "missing_hirschmann_mib_findings": [],
    }
    used_declared = set()
    scope = {
        "vendor": idx.cat.get("vendor", "hirschmann"),
        "platform": idx.cat.get("platform", "hios"),
        "sw_version": {"min": idx.min, "max": idx.max},
        "catalog": {
            "file": "local/generator/catalog/hirschmann_hios.json",
            "catalog_version": idx.cat.get("catalog_version"),
            "mibs_zip_sha256": (idx.cat.get("source") or {}).get("mibs_zip_sha256"),
        },
    }
    for path in sorted(glob.glob(os.path.join(emit_dir, "*.yaml"))):
        if os.path.basename(path) == "_scope.yaml":
            continue
        with open(path) as f:
            doc = yaml.safe_load(f) or {}
        if not isinstance(doc, dict) or not isinstance(doc.get("attributes"), dict):
            continue
        feature = str(doc.get("feature") or os.path.basename(path)[:-5])
        changed = False
        for attr, ad in doc["attributes"].items():
            if not isinstance(ad, dict):
                continue
            rep["attributes"] += 1
            oid = _snmp_oid(ad)
            name, how = idx.lookup(attr, oid, _mib_field(ad))
            req = {}
            if name:
                rep["matched"] += 1
                rep["matched_by"][how] = rep["matched_by"].get(how, 0) + 1
                sw = idx.version_requires(name)
                if sw:
                    req["sw_version"] = sw
                    rep["tagged"] += 1
                    if "min" in sw:
                        rep["tagged_later_since"] += 1
                        s = idx.objects[name]["since"]
                        rep["since_hist"][s] = rep["since_hist"].get(s, 0) + 1
                    if "max" in sw:
                        rep["tagged_until"] += 1
                    if "absent" in sw:
                        rep["tagged_absent_between"] += 1
            else:
                rep["not_in_catalog"] += 1
                cls = classify_oid(oid)
                if cls == "hirschmann":
                    rep["missing_hirschmann_mib_findings"].append(
                        {"file": os.path.basename(path), "attr": attr, "oid": oid})
                elif cls in ("ietf_standard", "ieee802", "other_enterprise"):
                    # Outside the vendor bundle: inherits the pack default scope.
                    rep["outside_catalog_source"] += 1
                rep["not_in_catalog_by_class"][cls] = rep["not_in_catalog_by_class"].get(cls, 0) + 1
                if cls == "hirschmann":
                    fn = os.path.basename(path)
                    rep["not_in_catalog_hirschmann_by_file"][fn] = rep["not_in_catalog_hirschmann_by_file"].get(fn, 0) + 1
                rep["not_in_catalog_list"].append({"file": os.path.basename(path), "attr": attr, "oid": oid, "class": cls})
            dec = _declared_for(declared, feature, attr)
            if dec:
                req.update(dec)
                rep["declared_tagged"] += 1
                for key in declared:
                    parts = str(key).split(".")
                    if len(parts) >= 2 and parts[0] == feature and parts[-1].lower() == attr.lower():
                        used_declared.add(key)
            if req:
                errors = check_requires(req)
                if errors:
                    raise ValueError(f"{feature}.{attr}: {'; '.join(errors)}")
                ad["requires"] = req
                changed = True
            elif "requires" in ad:
                del ad["requires"]
                changed = True
        if changed:
            with open(path, "w") as f:
                yaml.dump(doc, f, sort_keys=False, default_flow_style=False)
    with open(os.path.join(emit_dir, "_scope.yaml"), "w") as f:
        f.write("# Pack scope: declared once for the whole wire tree. An attribute or method\n"
                "# without requires: applies to everything this pack was loaded for.\n")
        yaml.dump(scope, f, sort_keys=False, default_flow_style=False)
    rep["declared_unused"] = sorted(set(declared) - used_declared)
    if rep["declared_unused"]:
        raise SystemExit(f"inputs/requires.yaml: declared entries match no attribute: {rep['declared_unused']}")
    rep["since_hist"] = dict(sorted(rep["since_hist"].items(), key=lambda kv: vkey(kv[0])))
    if report_path:
        with open(report_path, "w") as f:
            json.dump(rep, f, indent=1)
            f.write("\n")
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--emit-dir", required=True, help="TEMP emit dir from batch_generate_MIB.py --isolated --outdir")
    ap.add_argument("--catalog", default=DEFAULT_CATALOG)
    ap.add_argument("--requires", default=DEFAULT_REQUIRES)
    ap.add_argument("--report", help="Write the JSON report here")
    args = ap.parse_args(argv)
    rep = annotate_dir(args.emit_dir, args.catalog, args.requires, args.report)
    short = {k: v for k, v in rep.items() if k != "not_in_catalog_list"}
    print(json.dumps(short, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
