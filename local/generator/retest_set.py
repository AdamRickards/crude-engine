#!/usr/bin/env python3
"""Compute a machine-readable ATLAS retest set from two isolated generator emits.

Usage:
  python3 local/generator/retest_set.py BEFORE_DIR AFTER_DIR --rule RULE -o local/generator/retest/RULE.json

Each entry names the schema feature/method/attribute that consumes a changed wire
attribute. source and wire retain the wire identity. Wire attributes with no
schema consumer use the generated read_<feature> method. Read-only except for the
requested JSON output; never writes wire files.
"""
import argparse
import collections
import glob
import json
import os
import sys

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_SCHEMAS = os.path.join(ROOT, "crude_engine", "schemas")
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
MISSING = object()

FORMAT_FIELDS = {
    "key_format", "value_format", "key_tag", "tag", "value_map", "math",
    "bit_map", "index_map", "index_filter", "index_decode",
}
CORRECTION_FIELDS = {"oid", "table", "field", "mib"}


def load_yaml(path):
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.load(fh, Loader=LOADER) or {}


def check_emit_shape(doc, path):
    """Signal ValueError when an emitted file has a malformed attributes, sources or value_maps block."""
    for key in ("attributes", "value_maps"):
        block = doc.get(key)
        if block is not None and not isinstance(block, dict):
            raise ValueError(f"Malformed emit {path}: {key} must be a mapping")
    for wire, attr in (doc.get("attributes") or {}).items():
        if not isinstance(attr, dict):
            raise ValueError(f"Malformed emit {path}: attribute {wire} must be a mapping")
        sources = attr.get("sources")
        if sources is None:
            continue
        if not isinstance(sources, dict):
            raise ValueError(f"Malformed emit {path}: sources of {wire} must be a mapping")
        for proto, source in sources.items():
            if source is not None and not isinstance(source, dict):
                raise ValueError(f"Malformed emit {path}: sources.{proto} of {wire} must be a mapping")


def load_emit(directory):
    if not os.path.isdir(directory):
        raise ValueError(f"Emit directory does not exist: {directory}")
    docs = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.yaml"))):
        try:
            d = load_yaml(path)
        except yaml.YAMLError as exc:
            raise ValueError(f"Malformed YAML in {path}: {exc}") from exc
        if not isinstance(d, dict):
            raise ValueError(f"Expected a mapping in {path}")
        check_emit_shape(d, path)
        docs[os.path.basename(path)[:-5]] = d
    if not docs:
        raise ValueError(f"No emitted YAML files in {directory}")
    return docs


def same(a, b):
    if a is MISSING or b is MISSING:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if type(a) is not type(b):
        # Preserve distinctions such as integer vs string map values.
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def category(field):
    if field in FORMAT_FIELDS:
        return "format"
    if field in CORRECTION_FIELDS:
        return "correction"
    return "shape"


def source_changes(before, after):
    if before is MISSING or after is MISSING:
        return {"shape"}
    if not isinstance(before, dict) or not isinstance(after, dict):
        return set() if same(before, after) else {"shape"}
    out = set()
    for op in before.keys() | after.keys():
        b, a = before.get(op, MISSING), after.get(op, MISSING)
        if same(b, a):
            continue
        if isinstance(b, dict) and isinstance(a, dict):
            for field in b.keys() | a.keys():
                if not same(b.get(field, MISSING), a.get(field, MISSING)):
                    out.add(category(field))
        elif op == "value_map":
            out.add("format")
        else:
            out.add("shape")
    return out


def binding_map(doc, source):
    if not isinstance(source, dict):
        return MISSING
    name = source.get("value_map")
    if not isinstance(name, str):
        return MISSING
    return (doc.get("value_maps") or {}).get(name, MISSING)


def protocols(attr):
    if not isinstance(attr, dict):
        return set()
    return set((attr.get("sources") or {}).keys())


def changed_attributes(before_dir, after_dir):
    before, after = load_emit(before_dir), load_emit(after_dir)
    changes = set()
    for source in sorted(before.keys() | after.keys()):
        bd, ad = before.get(source, {}), after.get(source, {})
        ba, aa = bd.get("attributes") or {}, ad.get("attributes") or {}
        for wire in sorted(ba.keys() | aa.keys()):
            b, a = ba.get(wire, MISSING), aa.get(wire, MISSING)
            bs = (b.get("sources") or {}) if isinstance(b, dict) else {}
            ats = (a.get("sources") or {}) if isinstance(a, dict) else {}
            protos = sorted(protocols(b) | protocols(a))
            if b is MISSING or a is MISSING:
                for p in protos or [None]:
                    changes.add((source, wire, p, "shape"))
                continue
            for field in b.keys() | a.keys():
                if field == "sources":
                    continue
                if not same(b.get(field, MISSING), a.get(field, MISSING)):
                    for p in protos or [None]:
                        changes.add((source, wire, p, category(field)))
            for p in protos:
                x, y = bs.get(p, MISSING), ats.get(p, MISSING)
                kinds = source_changes(x, y)
                if isinstance(x, dict) and isinstance(y, dict):
                    if x.get("value_map") == y.get("value_map") and x.get("value_map"):
                        if not same(binding_map(bd, x), binding_map(ad, y)):
                            kinds.add("format")
                for kind in kinds:
                    changes.add((source, wire, p, kind))
    return sorted(changes, key=lambda x: tuple("" if v is None else str(v) for v in x))


def resolve(methods, name, seen=None):
    d = methods.get(name)
    seen = set() if seen is None else seen
    if not isinstance(d, dict):
        return {}
    parent = d.get("schema")
    if isinstance(parent, str) and parent in methods and name not in seen:
        seen.add(name)
        out = dict(resolve(methods, parent, seen))
        out.update(d)
        if isinstance(d.get("attributes"), dict) or isinstance(resolve(methods, parent).get("attributes"), dict):
            attrs = dict(resolve(methods, parent).get("attributes") or {})
            for k, v in (d.get("attributes") or {}).items():
                base = attrs.get(k)
                attrs[k] = {**base, **v} if isinstance(base, dict) and isinstance(v, dict) else v
            out["attributes"] = attrs
        return out
    return d


def method_uses(d, name):
    if name in (d.get("attributes") or {}):
        return True
    if d.get("type") == "upsert" and not d.get("fields"):
        return True
    for key in ("defaults",):
        if isinstance(d.get(key), dict) and name in d[key]:
            return True
    for key in ("fields", "index_fields", "required"):
        if isinstance(d.get(key), list) and name in d[key]:
            return True
    for key in ("primary_key", "index_key", "row_status"):
        if d.get(key) == name:
            return True
    for st in (d.get("sub_tables") or {}).values():
        if isinstance(st, dict) and name in (st.get("field_map") or {}).values():
            return True
    for lt in d.get("linked_tables") or []:
        if isinstance(lt, dict):
            if name in (lt.get("fields") or []) or lt.get("row_status") == name:
                return True
    return False


def load_consumers(schemas_dir):
    consumers = collections.defaultdict(set)
    if not os.path.isdir(schemas_dir):
        raise ValueError(f"Schema directory does not exist: {schemas_dir}")
    for path in sorted(glob.glob(os.path.join(schemas_dir, "*.yaml"))):
        doc = load_yaml(path)
        feature = doc.get("feature") or os.path.basename(path)[:-5]
        base = doc.get("attributes") or {}
        methods = doc.get("methods") or {}

        def add(attr, decl, method):
            if not isinstance(decl, dict):
                return
            wire, source = decl.get("wire"), decl.get("source")
            if isinstance(wire, str) and isinstance(source, str):
                consumers[(source, wire)].add((feature, method, attr))

        used = set()
        for method in methods:
            d = resolve(methods, method)
            override = d.get("attributes") or {}
            for name in base.keys() | override.keys():
                b, o = base.get(name), override.get(name)
                decl = {**b, **o} if isinstance(b, dict) and isinstance(o, dict) else (o if o is not None else b)
                if method_uses(d, name):
                    add(name, decl, method)
                    if isinstance(decl, dict):
                        used.add(name)
        for name, decl in base.items():
            if name not in used:
                add(name, decl, None)
    return consumers


def compute(before_dir, after_dir, schemas_dir=DEFAULT_SCHEMAS):
    consumers = load_consumers(schemas_dir)
    entries = {}
    for source, wire, protocol, change in changed_attributes(before_dir, after_dir):
        targets = consumers.get((source, wire)) or {(source, f"read_{source}", wire)}
        for feature, method, attr in targets:
            entries[(feature, method or "", attr, protocol or "", change, source, wire)] = {
                "feature": feature,
                "method": method,
                "attr": attr,
                "protocol": protocol,
                "change": change,
                "source": source,
                "wire": wire,
            }
    return [entries[k] for k in sorted(entries)]


def attribute_count(entries):
    return len({(e["source"], e["wire"]) for e in entries})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before", help="TEMP emit directory before the change")
    parser.add_argument("after", help="TEMP emit directory after the change")
    parser.add_argument("--rule", required=True, help="Named generator rule")
    parser.add_argument("--schemas", default=DEFAULT_SCHEMAS)
    parser.add_argument("-o", "--output", help="Output JSON path (default: local/generator/retest/<rule>.json)")
    args = parser.parse_args(argv)
    if not args.rule or os.path.basename(args.rule) != args.rule or args.rule in (".", ".."):
        parser.error("--rule must be a simple file name")
    output = args.output or os.path.join(ROOT, "local", "generator", "retest", args.rule + ".json")
    wire_root = os.path.realpath(os.path.join(ROOT, "crude_engine", "wire"))
    if os.path.commonpath([wire_root, os.path.realpath(output)]) == wire_root:
        parser.error("refusing to write into crude_engine/wire")
    entries = compute(args.before, args.after, args.schemas)
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with open(output, "w", encoding="utf-8") as fh:
        json.dump(entries, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"{output}: {attribute_count(entries)} changed wire attributes, {len(entries)} retest entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
