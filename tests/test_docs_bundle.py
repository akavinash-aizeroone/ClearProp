import json
import re
import subprocess
import tempfile
from pathlib import Path


def test_docs_index_html_valid_js_and_editorial_tokens():
    root = Path(__file__).resolve().parent.parent
    html_path = root / "docs" / "index.html"
    readme_path = root / "README.md"
    assert html_path.exists()
    assert readme_path.exists()

    html = html_path.read_text(encoding="utf-8")
    assert "#F7F6F2" in html
    assert "#FFFFFF" in html
    assert "#002B43" in html
    assert "#E3E1DA" in html
    assert "not certified FAA airworthiness advice" in html

    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) >= 1
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write("\n".join(scripts))
        tmp = f.name
    try:
        res = subprocess.run(["node", "--check", tmp], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
    finally:
        Path(tmp).unlink(missing_ok=True)

    readme = readme_path.read_text(encoding="utf-8")
    assert "still_in_force.rl" in readme
    assert "relate serve --database data/still_in_force.rl --mcp stdio" in readme
    assert 'relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"' in readme
    assert "not certified FAA airworthiness advice" in readme


def test_docs_index_html_editorial_constraints_and_verdict_aggregation():
    root = Path(__file__).resolve().parent.parent
    html_path = root / "docs" / "index.html"
    assert html_path.exists()
    html = html_path.read_text(encoding="utf-8")

    # Editorial light theme: zero dark gradients, zero neon glow, zero decorative emojis
    assert "linear-gradient" not in html.lower()
    assert "radial-gradient" not in html.lower()
    assert not re.search(r"[\U0001F300-\U0001FAFF]", html)

    # Verdict aggregation preserves hasActive / hasIncomplete matching engine.py
    assert "hasActive" in html
    assert "hasIncomplete" in html
    assert "coalesce(ad.in_corpus, true) = true" in html
    assert "$model" in html and "$part" in html and "ad.number AS ad_number" in html

    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) >= 1

    # Verify evaluateGraphSeed logic in Node against synthetic seed fixture
    sample_seed = {
        "ads": [
            {
                "number": "2024-21-02",
                "effective": "2024-11-01",
                "title": "Connecting Rod Assemblies",
                "summary": "Superseded rule",
                "source_url": "https://example.test/2024-21-02",
                "missing_field_hint": None,
                "in_corpus": True,
                "models": ["Lycoming O-360"],
                "service_bulletins": ["SB-640"],
                "parts": ["LW-13923"],
            },
            {
                "number": "2026-04-11",
                "effective": "2026-04-08",
                "title": "Connecting Rod Assemblies Revised",
                "summary": "Active rule",
                "source_url": "https://example.test/2026-04-11",
                "missing_field_hint": None,
                "in_corpus": True,
                "models": ["Lycoming O-360"],
                "service_bulletins": ["SB-640B"],
                "parts": ["LW-13923"],
            },
        ],
        "supersedes": [
            {"from_ad": "2026-04-11", "rel": "SUPERSEDES", "to_ad": "2024-21-02"},
        ],
        "part_rules": [
            {
                "ad_number": "2026-04-11",
                "sb_id": "SB-640B",
                "pn": "LW-13923",
                "condition_field": "shipped_at",
                "cutoff_date": None,
                "comparator": None,
                "ship_date_start": "2009-01-01",
                "ship_date_end": "2023-12-31",
            },
            {
                "ad_number": "2026-04-11",
                "sb_id": "SB-640B",
                "pn": "LW-SERIAL",
                "condition_field": "serial_number",
                "cutoff_date": None,
                "comparator": None,
                "ship_date_start": None,
                "ship_date_end": None,
            },
        ],
    }
    sample_seed["ads"][1]["parts"].append("LW-SERIAL")

    driver = f"""
const vm = require('vm');
const sandbox = {{
  document: {{
    getElementById: () => ({{ value: '', checked: false, textContent: '', innerHTML: '' }}),
    querySelectorAll: () => []
  }},
  fetch: () => Promise.resolve({{ json: () => Promise.resolve({json.dumps(sample_seed)}) }})
}};
vm.createContext(sandbox);
vm.runInContext({json.dumps(scripts[0])}, sandbox);
const out = vm.runInContext(`
  SEED = {json.dumps(sample_seed)};
  const rActive = evaluateGraphSeed('', 'LW-13923', '2018-06-01', '2026-11-28');
  const rIncomplete = evaluateGraphSeed('', 'LW-13923', '', '2026-11-28');
  const rSerialWithDate = evaluateGraphSeed('', 'LW-SERIAL', '2020-01-01', '2026-11-28');
  const rExempt = evaluateGraphSeed('', 'LW-13923', '2005-01-01', '2026-11-28');
  const rUnknown = evaluateGraphSeed('Pratt & Whitney PT6A-114A', '', '', '2026-11-28');
  const rUnknownPart = evaluateGraphSeed('', 'NONEXISTENT-99999', '', '2026-11-28');
  const rEmpty = evaluateGraphSeed('', '', '', '2026-11-28');
  JSON.stringify({{
    active: [rActive.verdict, rActive.findings.map(f => f.ad && f.ad.number)],
    incomplete: rIncomplete.verdict,
    serialWithDate: rSerialWithDate.verdict,
    exempt: rExempt.verdict,
    unknown: rUnknown.verdict,
    unknownPart: rUnknownPart.verdict,
    empty: [rEmpty.verdict, rEmpty.findings[0].reason],
  }});
`, sandbox);
console.log(out);
"""
    res = subprocess.run(["node", "-e", driver], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["active"] == ["ACTIVE", ["2026-04-11"]]
    assert out["incomplete"] == "INCOMPLETE"
    assert out["serialWithDate"] == "INCOMPLETE"
    assert out["exempt"] == "EXEMPT"
    assert out["unknown"] == "UNKNOWN"
    assert out["unknownPart"] == "UNKNOWN"
    assert out["empty"] == ["UNKNOWN", "Provide an Engine Model or Part Number to evaluate."]
