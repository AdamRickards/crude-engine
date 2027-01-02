#!/usr/bin/env python3
import argparse, hashlib, json, re, subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

VERSION = "0.1.0"

def run(*args):
    return subprocess.check_output(args)

def clean(s):
    return " ".join(s.split())

def join(a, b):
    if not a:
        return b
    if a.endswith(("-", "<", "|")) or (a.rfind("<") > a.rfind(">") and re.search(r"<P-?[\d]*$", a)):
        return a + b
    return a + " " + b

def read_lines(pdf):
    root = ET.fromstring(run("pdftohtml", "-xml", "-i", "-stdout", "-q", str(pdf)))
    fonts = {}
    lines = []
    for page in root.findall("page"):
        n = int(page.get("number"))
        height = int(page.get("height"))
        for f in page.findall("fontspec"):
            fonts[f.get("id")] = (f.get("family").split("+")[-1], int(f.get("size")))
        groups = []
        for t in page.findall("text"):
            s = "".join(t.itertext()).strip()
            if not s:
                continue
            top, left = int(t.get("top")), int(t.get("left"))
            font = fonts[t.get("font")]
            # Running footers are outside the body.
            if top >= height - 75 and font[0] == "Arial" and font[1] in (10, 14, 16):
                continue
            item = {"x": left, "s": s, "f": font[0], "size": font[1]}
            if groups and abs(groups[-1][0] - top) <= 6:
                groups[-1][1].append(item)
            else:
                groups.append([top, [item]])
        for top, items in sorted(groups, key=lambda g: g[0]):
            lines.append((n, sorted(items, key=lambda x: x["x"])))
    return lines

def extract(pdf, url):
    info = dict(l.split(":", 1) for l in run("pdfinfo", str(pdf)).decode().splitlines() if ":" in l)
    subject = info.get("Subject", "").strip()
    m = re.search(r"Rel\.\s*(\d+\.\d+(?:\.\d+)?)\s*-\s*(\d+/\d+)", subject)
    if not m:
        raise ValueError(f"Cannot identify HiOS release from PDF metadata: {subject!r}")
    firmware, edition = m.groups()
    copyright_page = run("pdftotext", "-layout", "-f", "2", "-l", "2", str(pdf), "-").decode()
    dates = re.findall(r"Rel\.\s*" + re.escape(firmware) + r"\s*-\s*\d+/\d+\s*[–-]\s*(\d{2}\.\d{2}\.\d{4})", copyright_page)
    sections, warnings = [], []
    pending_meaning = None
    current = None
    chapter = ""
    started = False
    state = None
    target = None
    cols = None
    param = None
    row = None

    lines = read_lines(pdf)
    body_start = None
    for page, items in lines:
        text = " ".join(i["s"] for i in items)
        if page > 2 and re.match(r"^1\s+Address Conflict Detection", text) and all(i["f"] == "ArialBlack" for i in items):
            body_start = page
    if body_start is None:
        raise ValueError("Cannot find the start of the CLI command sections")
    for page, items in lines:
        text = " ".join(i["s"] for i in items)
        black = all(i["f"] == "ArialBlack" for i in items)
        heading = re.match(r"^(\d+(?:\.\d+)*)\s*(.*)$", text) if black else None
        if not started:
            if not (heading and heading[1] == "1" and "Address Conflict Detection" in text and page == body_start):
                continue
            started = True
        if black and re.match(r"^[A-Z]\s+Further support", text):
            break
        if heading:
            section, title = heading.groups()
            if "." not in section:
                chapter = title
            current = dict(firmware=firmware, section=section, command=title, mode="",
                           format="", no_form=None, parameters={}, description="", page=page,
                           chapter=chapter, privilege="")
            sections.append(current)
            target = current
            state = "heading"
            cols = param = row = None
            continue
        negative = any(i["f"] == "Wingdings2" for i in items)
        if not current:
            continue
        if negative:
            nt = clean(" ".join(i["s"] for i in items if i["f"] != "Wingdings2"))
            new = dict(format="", mode="", privilege="")
            if current["no_form"] is None:
                current["no_form"] = new
            else:
                current.setdefault("additional_no_forms", []).append(new)
            target = new
            state = "negative heading"
            continue
        if black:
            if state == "heading":
                current["command"] = join(current["command"], text)
                if "." not in current["section"]:
                    chapter = current["chapter"] = current["command"]
            elif state != "negative heading":
                warnings.append(dict(section=current["section"], page=page, reason="unrecognized heading", text=text))
            continue

        field = next((j for j, i in enumerate(items) if re.match(r"^(Mode|Privilege Level|Format):", i["s"])), None)
        if field is not None:
            label, inline = items[field]["s"].split(":", 1)
            label += ":"
            key = {"Mode:": "mode", "Privilege Level:": "privilege", "Format:": "format"}[label]
            value = clean(" ".join([inline] + [i["s"] for i in items[field+1:]]))
            if key == "format" and target["format"]:
                if target is current:
                    current.setdefault("additional_formats", []).append(value)
                    target = current
                    extra = True
                else:
                    warnings.append(dict(section=current["section"], page=page, reason="multiple negative formats", text=text))
                    extra = False
                state = "extra format" if extra else "other"
            else:
                target[key] = value
                state = key
            cols = None
            continue

        if any(i["f"] == "Arial,Bold" for i in items) and re.match(r"^Parameter\s+Value", text):
            value_x = meaning_x = None
            for i in items:
                if i["s"].startswith("Parameter") and "Value" in i["s"]:
                    value_x = None
                elif i["s"] == "Value":
                    value_x = i["x"]
                elif i["s"] == "Meaning":
                    meaning_x = i["x"]
            cols = dict(x=items[0]["x"], value=value_x, meaning=meaning_x)
            state = "parameters"
            continue

        if state == "heading" or state == "description":
            current["description"] = clean(current["description"] + " " + text)
            state = "description"
        elif state == "format" or state == "extra format":
            if all(i["f"] == "CourierNew" and i["size"] == 15 for i in items):
                if state == "format":
                    target["format"] = join(target["format"], text)
                else:
                    current["additional_formats"][-1] = join(current["additional_formats"][-1], text)
            else:
                state = "other"
        elif state == "mode":
            if target is not None and all(i["f"] == "CourierNew" for i in items):
                target["mode"] = clean(target["mode"] + " " + text)
        elif state == "parameters" and cols:
            meaning_x = cols["meaning"]
            if meaning_x is None:
                warnings.append(dict(section=current["section"], page=page, reason="parameter table without meaning column", text=text))
                continue
            values, meanings = [], []
            for i in items:
                x, s = i["x"], i["s"]
                if meaning_x is not None and x >= meaning_x - 5:
                    meanings.append(s)
                elif x <= cols["x"] + 8 and re.match(r"^P-?\d+(?:\s|$)", s):
                    pid = re.match(r"P-?\d+", s)[0]
                    param = pid
                    row = None
                    rest = s[len(pid):].strip()
                    if rest:
                        values.append(rest)
                else:
                    values.append(s)
            value, meaning = " ".join(values), " ".join(meanings)
            if value:
                if param is None:
                    warnings.append(dict(section=current["section"], page=page, reason="parameter value without id", text=text))
                    continue
                if pending_meaning and pending_meaning[0] == current["section"]:
                    meaning = clean(pending_meaning[1] + " " + meaning)
                pending_meaning = None
                row = dict(value=value, meaning=meaning)
                current["parameters"].setdefault(param, []).append(row)
            elif meaning:
                if row is not None:
                    row["meaning"] = clean(row["meaning"] + " " + meaning)
                else:
                    pending_meaning = (current["section"], clean((pending_meaning[1] if pending_meaning and pending_meaning[0] == current["section"] else "") + " " + meaning))

    data = []
    for s in sections:
        if s["format"] or s["mode"] or s["no_form"]:
            data.append(s)
        elif s["section"].count(".") == 2:
            warnings.append(dict(section=s["section"], page=s["page"], reason="leaf section without command fields", text=s["command"]))
    return {
        "meta": dict(
            firmware=firmware,
            manual_title="Reference Manual Command Line Interface (CLI) - " + info.get("Title", "").strip(),
            manual_edition=edition,
            manual_date=dates[0] if dates else None,
            source_url=url,
            source_file=Path(pdf).name,
            source_sha256=hashlib.sha256(Path(pdf).read_bytes()).hexdigest(),
            source_pages=int(info["Pages"]),
            extractor_version=VERSION,
            entry_count=len(data),
            warnings=warnings,
        ),
        "data": data,
    }

def diff(a, b):
    def index(d):
        out = defaultdict(list)
        for e in d["data"]:
            out[(e["command"], e["mode"])].append(e)
        return out
    x, y = index(a), index(b)
    result = dict(before=a["meta"]["firmware"], after=b["meta"]["firmware"], added=[], removed=[], changed=[])
    def pick(e):
        return {k:e.get(k) for k in ("format", "no_form", "additional_formats", "additional_no_forms", "parameters", "privilege")}
    for k in sorted(x.keys() | y.keys()):
        if k not in x:
            result["added"].extend(dict(command=e["command"], mode=e["mode"], section=e["section"]) for e in y[k])
        elif k not in y:
            result["removed"].extend(dict(command=e["command"], mode=e["mode"], section=e["section"]) for e in x[k])
        else:
            before, after = [pick(e) for e in x[k]], [pick(e) for e in y[k]]
            if before != after:
                result["changed"].append(dict(command=k[0], mode=k[1], before=before, after=after))
    return result

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    e = sub.add_parser("extract")
    e.add_argument("pdf", type=Path)
    e.add_argument("--url", required=True)
    e.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "reference" / "CLI")
    d = sub.add_parser("diff")
    d.add_argument("before", type=Path)
    d.add_argument("after", type=Path)
    args = p.parse_args()
    if args.action == "extract":
        result = extract(args.pdf, args.url)
        v = result["meta"]["firmware"]
        dest = args.out / v / f"cli_ref_{v}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        print(dest, result["meta"]["entry_count"], "warnings:", len(result["meta"]["warnings"]))
    else:
        print(json.dumps(diff(json.loads(args.before.read_text()), json.loads(args.after.read_text())), indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
