#!/usr/bin/env python3
"""MIB generator emit-vs-live diff ratchet.

Runs local/generator/batch_generate_MIB.py --isolated --outdir <TEMP> into a
temporary directory and compares the emitted top-level wire YAMLs against live
crude_engine/wire/*.yaml (ignoring crude_engine/wire/ssh/).

Never writes to crude_engine/wire/. Exits non-zero if any diff count rises,
missing/extra file counts rise, or the identical-file count drops compared to
local/generator/ratchet/baseline.json.
"""
import argparse
import difflib
import glob
import json
import os
import subprocess
import sys
import tempfile
import yaml

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
GENERATOR_SCRIPT = os.path.join(REPO_ROOT, "local", "generator", "batch_generate_MIB.py")
LIVE_WIRE_DIR = os.path.join(REPO_ROOT, "crude_engine", "wire")
DEFAULT_BASELINE = os.path.join(os.path.dirname(__file__), "baseline.json")


def _strip_emit_meta(obj):
    """Strip emitter-only top-level 'meta' stamp when comparing content vs live."""
    if isinstance(obj, dict) and "meta" in obj:
        return {k: v for k, v in obj.items() if k != "meta"}
    return obj


def _strip_meta_text(text, parsed):
    """If parsed YAML has top-level 'meta', re-dump without 'meta' for line diff."""
    if isinstance(parsed, dict) and "meta" in parsed:
        stripped = _strip_emit_meta(parsed)
        return yaml.dump(stripped, sort_keys=False, default_flow_style=False)
    return text


def _flatten(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            out.update(_flatten(v, p))
    elif isinstance(obj, list):
        out[prefix] = obj
    else:
        out[prefix] = obj
    return out


def run_isolated_emit(outdir, python_exe=None):
    """Run batch_generate_MIB.py --isolated --outdir <outdir>."""
    ap = os.path.abspath(outdir).replace("\\", "/")
    if "crude_engine/wire" in ap:
        raise ValueError("Refusing to emit into crude_engine/wire")
    py = python_exe or sys.executable
    res = subprocess.run(
        [py, GENERATOR_SCRIPT, "--isolated", "--outdir", outdir],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"batch_generate_MIB.py failed (rc={res.returncode}):\n{res.stdout}\n{res.stderr}"
        )


def compute_diff_table(emit_dir, live_dir=LIVE_WIRE_DIR):
    """Compare emitted *.yaml vs live top-level *.yaml (ignoring subdirectories like ssh/)."""
    emit_files = {os.path.basename(p) for p in glob.glob(os.path.join(emit_dir, "*.yaml"))}
    live_files = {os.path.basename(p) for p in glob.glob(os.path.join(live_dir, "*.yaml"))}

    common = sorted(emit_files & live_files)
    missing_in_emit = sorted(live_files - emit_files)
    extra_in_emit = sorted(emit_files - live_files)

    files_report = {}
    identical_count = 0
    differing_count = 0
    total_diff_lines = 0
    total_semantic_diffs = 0

    for fname in common:
        ep = os.path.join(emit_dir, fname)
        lp = os.path.join(live_dir, fname)
        with open(ep, "r", encoding="utf-8") as fe:
            et_raw = fe.read()
        with open(lp, "r", encoding="utf-8") as fl:
            lt_raw = fl.read()

        ey_raw = yaml.safe_load(et_raw) or {}
        ly = yaml.safe_load(lt_raw) or {}

        # Ignore emitter-only top-level 'meta' when live wire does not carry 'meta'
        if "meta" in ey_raw and "meta" not in ly:
            ey = _strip_emit_meta(ey_raw)
            et = _strip_meta_text(et_raw, ey_raw)
        else:
            ey = ey_raw
            et = et_raw

        if ey == ly:
            identical_count += 1
            files_report[fname] = {
                "status": "identical",
                "diff_lines": 0,
                "semantic_diffs": 0,
            }
            continue

        differing_count += 1
        udiff = list(difflib.unified_diff(et.splitlines(), lt_raw.splitlines(), lineterm=""))
        diff_lines = sum(
            1
            for line in udiff
            if (line.startswith("+") or line.startswith("-"))
            and not line.startswith("+++")
            and not line.startswith("---")
        )
        ef = _flatten(ey)
        lf = _flatten(ly)
        all_keys = set(ef) | set(lf)
        sem_diffs = sum(1 for k in all_keys if ef.get(k, "__MISSING__") != lf.get(k, "__MISSING__"))

        total_diff_lines += diff_lines
        total_semantic_diffs += sem_diffs
        files_report[fname] = {
            "status": "diff",
            "diff_lines": diff_lines,
            "semantic_diffs": sem_diffs,
        }

    top_10 = sorted(
        (
            {"file": k, "diff_lines": v["diff_lines"], "semantic_diffs": v["semantic_diffs"]}
            for k, v in files_report.items()
            if v["status"] == "diff"
        ),
        key=lambda r: (-r["diff_lines"], r["file"]),
    )[:10]

    return {
        "schema_version": 1,
        "scope": "top-level crude_engine/wire/*.yaml (excluding wire/ssh)",
        "summary": {
            "emit_files": len(emit_files),
            "live_files": len(live_files),
            "common_files": len(common),
            "identical_files": identical_count,
            "differing_files": differing_count,
            "missing_in_emit_count": len(missing_in_emit),
            "extra_in_emit_count": len(extra_in_emit),
            "total_diff_lines": total_diff_lines,
            "total_semantic_diffs": total_semantic_diffs,
        },
        "missing_in_emit": missing_in_emit,
        "extra_in_emit": extra_in_emit,
        "top_10_by_diff_lines": top_10,
        "files": files_report,
    }


def check_against_baseline(current, baseline):
    """Return list of ratchet violation strings (empty means PASS)."""
    violations = []
    cs = current["summary"]
    bs = baseline["summary"]

    if cs["total_diff_lines"] > bs["total_diff_lines"]:
        violations.append(
            f"total_diff_lines rose: {bs['total_diff_lines']} -> {cs['total_diff_lines']}"
        )
    if cs["total_semantic_diffs"] > bs["total_semantic_diffs"]:
        violations.append(
            f"total_semantic_diffs rose: {bs['total_semantic_diffs']} -> {cs['total_semantic_diffs']}"
        )
    if cs["identical_files"] < bs["identical_files"]:
        violations.append(
            f"identical_files dropped: {bs['identical_files']} -> {cs['identical_files']}"
        )
    if cs["missing_in_emit_count"] > bs["missing_in_emit_count"]:
        violations.append(
            f"missing_in_emit_count rose: {bs['missing_in_emit_count']} -> {cs['missing_in_emit_count']} ({current['missing_in_emit']})"
        )
    if cs["extra_in_emit_count"] > bs["extra_in_emit_count"]:
        violations.append(
            f"extra_in_emit_count rose: {bs['extra_in_emit_count']} -> {cs['extra_in_emit_count']} ({current['extra_in_emit']})"
        )

    bfiles = baseline.get("files", {})
    cfiles = current.get("files", {})
    for fname, cur in sorted(cfiles.items()):
        base = bfiles.get(fname)
        if base is None:
            if cur["diff_lines"] > 0:
                violations.append(
                    f"new differing file not in baseline: {fname} (diff_lines={cur['diff_lines']})"
                )
            continue
        if cur["diff_lines"] > base["diff_lines"]:
            violations.append(
                f"{fname}: diff_lines rose {base['diff_lines']} -> {cur['diff_lines']}"
            )
        if cur["semantic_diffs"] > base["semantic_diffs"]:
            violations.append(
                f"{fname}: semantic_diffs rose {base['semantic_diffs']} -> {cur['semantic_diffs']}"
            )

    return violations


class RatchetViolation(ValueError):
    """Signalled when an emit violates the recorded ratchet baseline."""


def enforce_baseline(current, baseline):
    """Raise RatchetViolation naming every violation; return None on PASS."""
    violations = check_against_baseline(current, baseline)
    if violations:
        raise RatchetViolation("RATCHET FAIL: " + "; ".join(violations))


KNOWN_BAD_CLASSES = ("generator_rule", "wire_leftover", "exception")


def validate_known_bad(kb):
    """Raise ValueError naming the first unclassified or incomplete inventory entry."""
    entries = kb.get("entries") or []
    if not entries:
        raise ValueError("known_bad inventory is empty")
    counts = {}
    for i, entry in enumerate(entries):
        where = f"{entry.get('file')}:{entry.get('attribute')}:{entry.get('field')} (entry {i})"
        cls = entry.get("class")
        if cls not in KNOWN_BAD_CLASSES:
            raise ValueError(f"known_bad entry {where} is unclassified: class {cls!r}")
        for key in ("file", "attribute", "why", "evidence"):
            if not entry.get(key):
                raise ValueError(f"known_bad entry {where} has no {key}")
        if cls == "generator_rule" and not entry.get("proposed_rule"):
            raise ValueError(f"known_bad entry {where} is a generator_rule with no proposed_rule")
        counts[cls] = counts.get(cls, 0) + 1
    summary = kb.get("summary") or {}
    if summary.get("total_entries") != len(entries) or summary.get("by_class") != counts:
        raise ValueError(
            f"known_bad summary {summary.get('total_entries')}/{summary.get('by_class')} "
            f"does not match entries {len(entries)}/{counts}"
        )


def format_report(current, baseline=None):
    cs = current["summary"]
    lines = [
        "MIB Generator Emit-vs-Live Ratchet Report",
        "=========================================",
        f"emit_files={cs['emit_files']}  live_files={cs['live_files']}  common={cs['common_files']}",
        f"identical={cs['identical_files']}  differing={cs['differing_files']}  missing={cs['missing_in_emit_count']}  extra={cs['extra_in_emit_count']}",
        f"total_diff_lines={cs['total_diff_lines']}  total_semantic_diffs={cs['total_semantic_diffs']}",
    ]
    if baseline:
        bs = baseline["summary"]
        lines.append(
            f"delta vs baseline: identical {bs['identical_files']}->{cs['identical_files']}, "
            f"diff_lines {bs['total_diff_lines']}->{cs['total_diff_lines']} ({cs['total_diff_lines'] - bs['total_diff_lines']:+d}), "
            f"semantic {bs['total_semantic_diffs']}->{cs['total_semantic_diffs']} ({cs['total_semantic_diffs'] - bs['total_semantic_diffs']:+d}), "
            f"missing {bs['missing_in_emit_count']}->{cs['missing_in_emit_count']}, "
            f"extra {bs['extra_in_emit_count']}->{cs['extra_in_emit_count']}"
        )
    lines.append("Top 10 files by diff_lines:")
    for row in current["top_10_by_diff_lines"]:
        lines.append(f"  {row['file']:35s} diff_lines={row['diff_lines']:4d}  semantic={row['semantic_diffs']:4d}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check MIB generator emit-vs-live diff ratchet.")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE, help="Path to baseline.json")
    parser.add_argument("--emit-dir", default=None, help="Existing TEMP emit dir (default: fresh isolated emit)")
    parser.add_argument("--update", action="store_true", help="Write current diff table to --baseline")
    parser.add_argument("--report", action="store_true", help="Print full summary report")
    args = parser.parse_args(argv)

    if args.emit_dir:
        current = compute_diff_table(args.emit_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="mib-ratchet-") as tmpdir:
            run_isolated_emit(tmpdir)
            current = compute_diff_table(tmpdir)

    if args.update:
        os.makedirs(os.path.dirname(os.path.abspath(args.baseline)), exist_ok=True)
        with open(args.baseline, "w", encoding="utf-8") as fh:
            json.dump(current, fh, indent=2, sort_keys=False)
            fh.write("\n")
        print(f"Updated ratchet baseline: {args.baseline}")
        print(format_report(current))
        return 0

    with open(args.baseline, "r", encoding="utf-8") as fh:
        baseline = json.load(fh)

    if args.report:
        print(format_report(current, baseline))

    try:
        enforce_baseline(current, baseline)
    except RatchetViolation as exc:
        violations = str(exc)[len("RATCHET FAIL: "):].split("; ")
    else:
        violations = []
    if violations:
        print("RATCHET FAIL:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1

    print(
        f"RATCHET PASS: identical={current['summary']['identical_files']}, "
        f"diff_lines={current['summary']['total_diff_lines']}, "
        f"semantic={current['summary']['total_semantic_diffs']}, "
        f"missing={current['summary']['missing_in_emit_count']}, "
        f"extra={current['summary']['extra_in_emit_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
