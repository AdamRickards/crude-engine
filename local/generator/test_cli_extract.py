import hashlib
from pathlib import Path

import pytest
from cli_extract import extract, diff

BASE = Path(__file__).resolve().parents[1] / "reference" / "CLI"
CASES = [
    ("9.0", "RM_CLI_HiOS-09000_Overview_en.pdf", "59.1.8", 1638),
    ("10.3", "RM_CLI_HiOS-10300_Overview_en_2025-06-12.pdf", "63.1.8", 1898),
]

@pytest.fixture(scope="module", params=CASES, ids=lambda c: c[0])
def result(request):
    version, filename, section, count = request.param
    pdf = BASE / version / filename
    if not pdf.is_file():
        pytest.fail(f"Download https://www.doc.hirschmann.com/pdf/{filename} to {pdf}", pytrace=False)
    return version, section, count, extract(pdf, "https://www.doc.hirschmann.com/pdf/" + filename), pdf

def test_metadata(result):
    v, _, _, d, pdf = result
    m = d["meta"]
    assert m["firmware"] == v
    assert m["source_sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert m["manual_title"] and m["manual_edition"] and m["source_url"] and m["extractor_version"]
    assert m["entry_count"] == len(d["data"])
    assert all(e["firmware"] == v for e in d["data"])

def test_known_commands(result):
    v, section, _, d, _ = result
    by = {e["section"]: e for e in d["data"]}
    syslog = by[section]
    assert syslog["command"] == "logging syslog operation"
    assert syslog["mode"] == "Global Config Mode"
    assert syslog["format"] == "logging syslog operation"
    assert syslog["no_form"]["format"] == "no logging syslog operation"
    assert syslog["description"] == "Enable or disable the syslog client."
    delete = by[section.rsplit(".", 1)[0] + ".4"]
    assert delete["command"] == "logging host delete"
    assert delete["parameters"] == {"P-1": [{"value": "1..8", "meaning": "Syslog server entry index"}]}
    commands = {e["command"]: e for e in d["data"]}
    assert commands["show system info"]["mode"] == "Command is in all modes available."
    assert "help" in commands  # commands can also be second-level sections

def test_invariants(result):
    v, _, count, d, _ = result
    es = d["data"]
    assert abs(len(es) - count) <= count * 0.02
    assert len({e["section"] for e in es}) == len(es)
    for e in es:
        assert e["command"] and e["command"].lower() not in ("error", "warning", "none")
        assert e["format"] and e["mode"] and e["privilege"] and e["chapter"]
        assert "RM CLI Overview" not in e["format"]
        for no in ([e["no_form"]] if e["no_form"] else []) + e.get("additional_no_forms", []):
            assert no["format"].startswith("no ")
    assert sum(1 + bool(e["no_form"]) + len(e.get("additional_no_forms", [])) for e in es) == {"9.0": 2021, "10.3": 2332}[v]

def test_diff(result):
    _, _, _, d, _ = result
    same = diff(d, d)
    assert not same["added"] and not same["removed"] and not same["changed"]
