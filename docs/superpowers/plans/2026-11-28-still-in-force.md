# STILL-IN-FORCE Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `still-in-force`, a standalone open-source Relate by Neo4j graph engine, CLI, MCP-compatible `.rl` store, 30-question RAG-vs-Graph benchmark, and static GitHub Pages explorer for FAA Lycoming and Continental piston-engine Airworthiness Directives.

**Architecture:** Federal Register JSON/XML documents are fetched deterministically into a pinned raw snapshot (`data/raw/`), parsed with provenance-backed rules into `ADRecord` dataclasses (`src/still_in_force/ingest/`), compiled into a single offline `.rl` bundle (`data/still_in_force.rl`) via `RelateClient` (`relate --mode envelope`), queried via openCypher with a 5-state epistemic safety gate (`ACTIVE`, `SUPERSEDED`, `EXEMPT`, `INCOMPLETE`, `UNKNOWN`), evaluated against a fair `top_k=5` BM25/Fulltext baseline (`eval/`), and exposed through both a Python CLI and a zero-install editorial light-mode browser demo (`docs/index.html` + `docs/graph_seed.json`).

**Tech Stack:** Python 3.11+ (stdlib `xml.etree.ElementTree`, `re`, `json`, `subprocess`, `math`, `argparse`), `Relate v1.4.0` CLI (`relate query`, `relate serve --mcp stdio`, `relate serve --http`), `pytest 9.x`, vanilla HTML5/CSS/JS (`docs/index.html`).

**Spec:** `docs/superpowers/specs/2026-11-28-still-in-force-design.md`

## Global Constraints

- **Scope Boundary:** FAA Airworthiness Directives (`Final rule`) for `Lycoming` and `Continental` piston engines only (~400-500 ADs); committed `.rl` store must stay well under 50 MB (target `< 15 MB`).
- **Relate Storage Mode:** Single-file `.rl` bundle (`data/still_in_force.rl`); README must explicitly state `.rl` mode and justify why (offline hangar/flight-line portability + direct CLI/MCP mount).
- **Zero-Placeholder Provenance:** Every `SUPERSEDES`, `AMENDS`, `RESCINDS`, `APPLIES_TO`, `MANDATES`, `CALLS_OUT`, and `ALLOWS` edge must store non-empty `source_url` and `evidence_clause`.
- **Epistemic Refusal Guarantee:** Never return `"COMPLIANT"` or `"EXEMPT"` when conditional applicability (`cutoff_date` / `condition_field`) is unmet due to missing caller data — emit explicit `INCOMPLETE` naming the missing field; emit explicit `UNKNOWN` when queried entity is absent from corpus.
- **Compliance Disclaimer:** Surface `"Demonstration prototype only — not certified FAA airworthiness advice; verify official FAA DRS/Federal Register records before aircraft sign-off."` in CLI output, browser UI, and `README.md`.
- **Zero External Runtime Dependencies:** Keep `src/still_in_force` pure Python stdlib + `relate` binary so any judge reproduces `make test` and `make eval` cleanly with zero compilation errors (`pytest` only needed for test suite).
- **Verified Relate v1.4.0 CLI Syntax:** Run queries via `relate query -d <path> --mode envelope` with parameterized `--param k=v` values; `NOT EXISTS { (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) }` and `CREATE INDEX ... IF NOT EXISTS` / `CREATE FULLTEXT INDEX ... IF NOT EXISTS` are verified supported.

---

## File Map

- `pyproject.toml`: Package configuration for editable/module install (`python -m still_in_force`) and `pytest` pythonpath.
- `Makefile`: Deterministic developer & judge targets (`fetch`, `graph`, `test`, `eval`, `serve`, `audit`).
- `src/still_in_force/__init__.py`: Package exports and safety disclaimer constant.
- `src/still_in_force/models.py`: Typed dataclasses (`ADRecord`, `SupersessionRef`, `ServiceBulletinRef`, `PartCondition`, `ComplianceFinding`, `ComplianceReport`, `Verdict`).
- `src/still_in_force/relate_client.py`: Subprocess wrapper around `relate query -d <db> --mode envelope` + Cypher string literal escaper + schema/index initializer.
- `src/still_in_force/ingest/__init__.py`: Package marker for ingestion pipeline.
- `src/still_in_force/ingest/fetch.py`: Rate-limited Federal Register API + XML downloader writing pinned `data/raw/manifest.json` and `data/raw/xml/*.xml`.
- `src/still_in_force/ingest/parser.py`: Deterministic Federal Register XML parser extracting AD numbers, effective dates, `SUPERSEDES`/`AMENDS`/`RESCINDS`, `EngineModel`s, `ServiceBulletin`s, `Part` numbers, `cutoff_date`, and `AMOC` refs.
- `src/still_in_force/ingest/audit_g1.py`: Generates stratified 50-AD audit CSV/JSON checklist for Gate G1 (`>= 90%` accuracy).
- `src/still_in_force/ingest/build_graph.py`: Populates `data/still_in_force.rl`, creates indexes, and exports `docs/graph_seed.json` + `data/eval_corpus.jsonl` directly from `still_in_force.rl`.
- `src/still_in_force/engine.py`: Compliance query engine & 5-state verdict resolver (`check_compliance`, `trace_ad`).
- `src/still_in_force/eval/__init__.py`: Package marker for evaluation modules.
- `src/still_in_force/eval/rag_baseline.py`: Fair `top_k=5` BM25 (`k1=1.5, b=0.75`) + Relate Fulltext baseline scorer over `data/eval_corpus.jsonl`.
- `src/still_in_force/eval/run_eval.py`: Runs 30 gold questions (`eval/gold_questions.json`) on both Relate Engine and RAG Baseline; outputs `eval/results.json` and Markdown breakdown.
- `src/still_in_force/cli.py` & `src/still_in_force/__main__.py`: CLI entrypoint (`check`, `trace`, `compare`, `info`).
- `docs/index.html`: Editorial warm-paper/FAA-navy static GitHub Pages explorer reading `docs/graph_seed.json` (plus optional `127.0.0.1:7474` `relate serve` HTTP live mode).
- `README.md`: Judge-ready documentation with disclaimer, `.rl` justification, reproducible setup, benchmark table, and MCP instructions.
- `tests/`: Automated unit, Cypher integration, epistemic-refusal, eval, CLI, and UI bundle checks.

---

### Task 1: Project Scaffold, Data Models & Relate Subprocess Client

**Files:**
- Create: `pyproject.toml`
- Create: `Makefile`
- Create: `.gitignore`
- Create: `src/still_in_force/__init__.py`
- Create: `src/still_in_force/models.py`
- Create: `src/still_in_force/relate_client.py`
- Test: `tests/test_relate_client.py`

**Interfaces:**
- Produces: `SAFETY_DISCLAIMER: str`, `Verdict` enum (`ACTIVE`, `SUPERSEDED`, `EXEMPT`, `INCOMPLETE`, `UNKNOWN`), `ADRecord`, `SupersessionRef`, `ServiceBulletinRef`, `PartCondition`, `ComplianceFinding`, `ComplianceReport`, `RelateClient(db_path: Path)`, `RelateClient.execute(query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]`, `RelateClient.execute_script(statements: list[str]) -> list[dict[str, Any]]`, `RelateClient.init_schema() -> None`.

- [ ] **Step 1: Create project metadata (`pyproject.toml`, `.gitignore`, `Makefile`) and package `__init__.py`**

Write `pyproject.toml`:
```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "still-in-force"
version = "0.1.0"
description = "FAA Airworthiness Directive supersession & conditional compliance graph built on Relate by Neo4j"
readme = "README.md"
requires-python = ">=3.11"
dependencies = []

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

Write `.gitignore`:
```gitignore
__pycache__/
*.pyc
.pytest_cache/
data/raw/
!data/raw/.gitkeep
!data/still_in_force.rl
```

Write `Makefile`:
```makefile
.PHONY: fetch audit graph test eval serve clean

PYTHON ?= python3
DB ?= data/still_in_force.rl

fetch:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.fetch --out-dir data/raw

audit:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.audit_g1 --raw-dir data/raw --out data/gate_g1_sample50.json

graph:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.build_graph --raw-dir data/raw --db $(DB) --seed-out docs/graph_seed.json --corpus-out data/eval_corpus.jsonl

test:
	PYTHONPATH=src $(PYTHON) -m pytest -v

eval:
	PYTHONPATH=src $(PYTHON) -m still_in_force.eval.run_eval --db $(DB) --questions eval/gold_questions.json --corpus data/eval_corpus.jsonl --out eval/results.json

serve:
	relate serve --database $(DB) --http 7474 --auth none --origin "*"
```

Write `src/still_in_force/__init__.py`:
```python
"""STILL-IN-FORCE: FAA Airworthiness Directive compliance graph on Relate by Neo4j."""

SAFETY_DISCLAIMER = (
    "Demonstration prototype only — not certified FAA airworthiness advice; "
    "verify official FAA DRS and Federal Register records before aircraft sign-off."
)

__all__ = ["SAFETY_DISCLAIMER"]
```

- [ ] **Step 2: Write the failing test for `models.py` and `RelateClient`**

Write `tests/test_relate_client.py`:
```python
from pathlib import Path
from still_in_force.models import Verdict
from still_in_force.relate_client import RelateClient, cypher_str


def test_cypher_str_escapes_quotes_and_backslashes():
    assert cypher_str("Lycoming O-360's \\ pin") == "'Lycoming O-360\\'s \\\\ pin'"


def test_relate_client_memory_schema_and_parameterized_query():
    client = RelateClient(":memory:")
    # Verify schema + roundtrip using explicit transaction script
    rows = client.execute(
        "CREATE (a:AD {number: $num, effective: date($eff)}) "
        "WITH a MATCH (x:AD {number: $num}) RETURN x.number AS num",
        {"num": "2026-22-13", "eff": "2026-11-09"},
    )
    assert rows[0]["rows"] == [{"num": "2026-22-13"}]


def test_relate_client_persists_rl_file_and_creates_indexes(tmp_path: Path):
    db_file = tmp_path / "test_hangar.rl"
    client = RelateClient(db_file)
    client.init_schema()
    client.execute(
        "CREATE (a:AD {number: '2026-04-11', effective: date('2026-04-08'), title: 'Test', summary: 'Sum', body_snippet: 'Body', source_url: 'https://example.com'})"
    )
    res = client.execute("MATCH (a:AD {number: $n}) RETURN a.number AS number", {"n": "2026-04-11"})
    assert db_file.exists()
    assert res[0]["rows"] == [{"number": "2026-04-11"}]
    assert Verdict.INCOMPLETE.value == "INCOMPLETE"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_relate_client.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.models'`.

- [ ] **Step 4: Implement `src/still_in_force/models.py` and `src/still_in_force/relate_client.py`**

Write `src/still_in_force/models.py`:
```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Verdict(str, Enum):
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    EXEMPT = "EXEMPT"
    INCOMPLETE = "INCOMPLETE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SupersessionRef:
    relation_type: str  # SUPERSEDES | AMENDS | RESCINDS
    target_ad: str
    evidence_clause: str
    source_url: str


@dataclass(frozen=True)
class ServiceBulletinRef:
    sb_id: str
    issuer: str
    number: str
    revision: str
    title: str
    action_kind: str
    interval_spec: str
    evidence_clause: str
    source_url: str


@dataclass(frozen=True)
class PartCondition:
    pn: str
    description: str
    sb_id: str
    pn_role: str
    condition_field: Optional[str] = None
    cutoff_date: Optional[str] = None
    comparator: Optional[str] = None
    ship_date_start: Optional[str] = None
    ship_date_end: Optional[str] = None
    source_url: str = ""


@dataclass(frozen=True)
class AmocRef:
    ref: str
    approving_office: str
    evidence_clause: str
    source_url: str


@dataclass
class ADRecord:
    number: str
    fr_doc_num: str
    effective_date: str
    publication_date: str
    title: str
    summary: str
    body_snippet: str
    source_url: str
    manufacturer: str
    models: list[str] = field(default_factory=list)
    supersession_refs: list[SupersessionRef] = field(default_factory=list)
    service_bulletins: list[ServiceBulletinRef] = field(default_factory=list)
    part_conditions: list[PartCondition] = field(default_factory=list)
    amoc_refs: list[AmocRef] = field(default_factory=list)
    missing_field_hint: Optional[str] = None


@dataclass
class ComplianceFinding:
    verdict: Verdict
    ad_number: Optional[str]
    effective_date: Optional[str] = None
    superseded_by: list[str] = field(default_factory=list)
    amended_by: list[str] = field(default_factory=list)
    service_bulletins: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    missing_field: Optional[str] = None
    reason: str = ""
    source_url: Optional[str] = None


@dataclass
class ComplianceReport:
    query_model: Optional[str]
    query_part: Optional[str]
    as_of: str
    overall_verdict: Verdict
    findings: list[ComplianceFinding] = field(default_factory=list)
    disclaimer: str = ""
```

Write `src/still_in_force/relate_client.py`:
```python
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def cypher_str(value: str | None) -> str:
    """Escape a Python string into a single-quoted Cypher string literal."""
    if value is None:
        return "null"
    escaped = value.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "")
    return f"'{escaped}'"


SCHEMA_STATEMENTS = [
    "CREATE INDEX ad_number_idx IF NOT EXISTS FOR (a:AD) ON (a.number);",
    "CREATE INDEX model_name_idx IF NOT EXISTS FOR (m:EngineModel) ON (m.name);",
    "CREATE INDEX sb_id_idx IF NOT EXISTS FOR (s:ServiceBulletin) ON (s.id);",
    "CREATE INDEX part_pn_idx IF NOT EXISTS FOR (p:Part) ON (p.pn);",
    "CREATE FULLTEXT INDEX ad_text_ft IF NOT EXISTS FOR (a:AD) ON EACH [a.title, a.summary, a.body_snippet];",
]


class RelateClient:
    """Thin subprocess driver executing Cypher via `relate query --mode envelope`."""

    def __init__(self, db_path: str | Path, relate_bin: str = "relate") -> None:
        self.db_path = str(db_path)
        self.relate_bin = relate_bin

    def _encode_param(self, value: Any) -> str:
        if value is None:
            return "null"
        if isinstance(value, (bool, int, float)):
            return json.dumps(value)
        return str(value)

    def execute(self, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run one or more Cypher statements via stdin and return parsed JSON envelopes."""
        cmd = [self.relate_bin, "query", "-d", self.db_path, "--mode", "envelope", "--max-rows", "0"]
        if params:
            for k, v in params.items():
                # Relate --param parses JSON scalars; explicit JSON quotes keep string dates typed as strings when needed
                if isinstance(v, str):
                    cmd.extend(["--param", f"{k}={json.dumps(v)}"])
                else:
                    cmd.extend(["--param", f"{k}={self._encode_param(v)}"])

        proc = subprocess.run(cmd, input=query, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"Relate query failed (exit {proc.returncode}): {proc.stderr.strip()}")

        envelopes: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            env = json.loads(line)
            if env.get("error"):
                raise RuntimeError(f"Relate Cypher error: {env['error']}")
            envelopes.append(env)
        return envelopes

    def execute_script(self, statements: list[str], batch_size: int = 40) -> None:
        """Execute a sequence of write statements cleanly in bounded batches."""
        for i in range(0, len(statements), batch_size):
            batch = "\n".join(s if s.rstrip().endswith(";") else f"{s};" for s in statements[i : i + batch_size])
            self.execute(batch)

    def init_schema(self) -> None:
        """Create idempotent property and fulltext indexes on the Relate store."""
        self.execute_script(SCHEMA_STATEMENTS)
```

- [ ] **Step 5: Run tests to verify pass and commit Task 1**

Run: `PYTHONPATH=src python3 -m pytest tests/test_relate_client.py -v`  
Expected: PASS (3 passed).

Commit:
```bash
git add pyproject.toml .gitignore Makefile src/still_in_force/__init__.py src/still_in_force/models.py src/still_in_force/relate_client.py tests/test_relate_client.py
git commit -m "feat: add package scaffold, data models, and Relate CLI client"
```

---

### Task 2: Polite Federal Register API & XML Fetcher

**Files:**
- Create: `src/still_in_force/ingest/__init__.py`
- Create: `src/still_in_force/ingest/fetch.py`
- Test: `tests/test_fetch.py`

**Interfaces:**
- Consumes: standard HTTP (`curl` / `urllib`)
- Produces: `fetch_ad_index(search_terms: list[str], http_get: Callable[[str], bytes]) -> list[dict[str, Any]]`, `sync_raw_corpus(out_dir: Path, max_docs: int | None = None, delay_range: tuple[float, float] = (0.35, 0.75)) -> Path` (returns `manifest.json` path).

- [ ] **Step 1: Write the failing test for `fetch.py` (pagination, deduplication across Lycoming/Continental queries, XML URL fallback, and deterministic manifest SHA-256)**

Write `tests/test_fetch.py`:
```python
import json
from pathlib import Path
from still_in_force.ingest.fetch import build_xml_url, fetch_ad_index, sync_raw_corpus


def test_build_xml_url_derives_from_pub_date_and_doc_num():
    item = {"document_number": "2026-04281", "publication_date": "2026-03-04"}
    assert build_xml_url(item) == "https://www.federalregister.gov/documents/full_text/xml/2026/03/04/2026-04281.xml"


def test_fetch_ad_index_deduplicates_across_terms_and_filters_ad_titles():
    pages = {
        "term=Lycoming": {
            "count": 2,
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2026-04281",
                    "publication_date": "2026-03-04",
                    "title": "Airworthiness Directives; Lycoming Engines",
                    "html_url": "https://federalregister.gov/d/2026-04281",
                },
                {
                    "document_number": "2026-99999",
                    "publication_date": "2026-03-05",
                    "title": "Class E Airspace; Lycoming Airport",
                    "html_url": "https://federalregister.gov/d/2026-99999",
                },
            ],
        },
        "term=Continental": {
            "count": 2,
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2026-04281",
                    "publication_date": "2026-03-04",
                    "title": "Airworthiness Directives; Lycoming and Continental Engines",
                    "html_url": "https://federalregister.gov/d/2026-04281",
                },
                {
                    "document_number": "2023-20445",
                    "publication_date": "2023-09-21",
                    "title": "Airworthiness Directives; Continental Aerospace Technologies, Inc. Engines",
                    "html_url": "https://federalregister.gov/d/2023-20445",
                },
            ],
        },
    }

    def fake_get(url: str) -> bytes:
        key = "term=Lycoming" if "Lycoming" in url else "term=Continental"
        return json.dumps(pages[key]).encode("utf-8")

    records = fetch_ad_index(["Lycoming", "Continental"], http_get=fake_get, sleep_fn=lambda _: None)
    doc_nums = [r["document_number"] for r in records]
    assert doc_nums == ["2026-04281", "2023-20445"]


def test_sync_raw_corpus_writes_xml_files_and_manifest(tmp_path: Path):
    index_json = json.dumps({
        "total_pages": 1,
        "results": [{
            "document_number": "2026-04281",
            "publication_date": "2026-03-04",
            "title": "Airworthiness Directives; Lycoming Engines",
            "html_url": "https://www.federalregister.gov/documents/2026/03/04/2026-04281/airworthiness-directives-lycoming-engines",
        }],
    }).encode("utf-8")
    xml_bytes = b"<RULE><PREAMB><SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT></PREAMB></RULE>"

    def fake_get(url: str) -> bytes:
        return xml_bytes if url.endswith(".xml") else index_json

    manifest_path = sync_raw_corpus(
        tmp_path,
        search_terms=["Lycoming"],
        http_get=fake_get,
        sleep_fn=lambda _: None,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["count"] == 1
    assert (tmp_path / "xml" / "2026-04281.xml").read_bytes() == xml_bytes
    assert manifest["documents"][0]["sha256"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_fetch.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.ingest'`.

- [ ] **Step 3: Implement `src/still_in_force/ingest/__init__.py` and `src/still_in_force/ingest/fetch.py`**

Write `src/still_in_force/ingest/__init__.py`:
```python
"""Ingestion modules for Federal Register FAA Airworthiness Directives."""
```

Write `src/still_in_force/ingest/fetch.py`:
```python
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FR_API_BASE = "https://www.federalregister.gov/api/v1/documents.json"
DEFAULT_TERMS = ["Lycoming", "Continental"]
USER_AGENT = "STILL-IN-FORCE/0.1 (Relate hackathon research; polite-cached)"


def default_http_get(url: str, max_retries: int = 4) -> bytes:
    """Fetch bytes over HTTPS with backoff on 429/503."""
    delay = 1.5
    for attempt in range(max_retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                time.sleep(delay + random.uniform(0.2, 0.8))
                delay *= 2
                continue
            raise
    raise RuntimeError(f"Exhausted retries fetching {url}")


def build_xml_url(doc: dict[str, Any]) -> str:
    if doc.get("full_text_xml_url"):
        return str(doc["full_text_xml_url"])
    pub = str(doc["publication_date"]).replace("-", "/")
    return f"https://www.federalregister.gov/documents/full_text/xml/{pub}/{doc['document_number']}.xml"


def _is_airworthiness_directive(doc: dict[str, Any]) -> bool:
    title = str(doc.get("title", ""))
    return "airworthiness directive" in title.lower()


def fetch_ad_index(
    search_terms: list[str] | None = None,
    *,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    per_page: int = 100,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> list[dict[str, Any]]:
    """Query Federal Register RULE documents for each manufacturer and deduplicate by document_number."""
    terms = search_terms or DEFAULT_TERMS
    seen: dict[str, dict[str, Any]] = {}

    for term in terms:
        page = 1
        while True:
            params = [
                ("conditions[agencies][]", "federal-aviation-administration"),
                ("conditions[type][]", "RULE"),
                ("conditions[term]", f'"Airworthiness Directives" {term}'),
                ("per_page", str(per_page)),
                ("page", str(page)),
                ("order", "newest"),
            ]
            for field in ("document_number", "publication_date", "title", "html_url", "full_text_xml_url"):
                params.append(("fields[]", field))
            url = f"{FR_API_BASE}?{urllib.parse.urlencode(params)}"
            payload = json.loads(http_get(url).decode("utf-8"))

            for item in payload.get("results", []):
                doc_num = item.get("document_number")
                if not doc_num or not _is_airworthiness_directive(item):
                    continue
                if doc_num not in seen:
                    item_copy = dict(item)
                    item_copy["query_term"] = term
                    item_copy["xml_url"] = build_xml_url(item_copy)
                    seen[doc_num] = item_copy

            total_pages = int(payload.get("total_pages") or 1)
            if page >= total_pages:
                break
            page += 1
            sleep_fn(random.uniform(*delay_range))

    return list(seen.values())


def sync_raw_corpus(
    out_dir: Path,
    *,
    search_terms: list[str] | None = None,
    max_docs: int | None = None,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> Path:
    """Download uncached Federal Register AD XML documents and save deterministic manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    xml_dir = out_dir / "xml"
    xml_dir.mkdir(parents=True, exist_ok=True)

    docs = fetch_ad_index(search_terms, http_get=http_get, sleep_fn=sleep_fn, delay_range=delay_range)
    if max_docs is not None:
        docs = docs[:max_docs]

    manifest_docs: list[dict[str, Any]] = []
    for doc in docs:
        doc_num = doc["document_number"]
        xml_path = xml_dir / f"{doc_num}.xml"
        if not xml_path.exists():
            xml_bytes = http_get(doc["xml_url"])
            xml_path.write_bytes(xml_bytes)
            sleep_fn(random.uniform(*delay_range))
        else:
            xml_bytes = xml_path.read_bytes()

        manifest_docs.append({
            "document_number": doc_num,
            "publication_date": doc["publication_date"],
            "title": doc["title"],
            "html_url": doc["html_url"],
            "xml_url": doc["xml_url"],
            "query_term": doc.get("query_term", ""),
            "xml_relpath": f"xml/{doc_num}.xml",
            "sha256": hashlib.sha256(xml_bytes).hexdigest(),
        })

    manifest_path = out_dir / "manifest.json"
    manifest = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": FR_API_BASE,
        "terms": search_terms or DEFAULT_TERMS,
        "count": len(manifest_docs),
        "documents": sorted(manifest_docs, key=lambda d: (d["publication_date"], d["document_number"]), reverse=True),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch pinned FAA Lycoming/Continental AD XML corpus")
    ap.add_argument("--out-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--max-docs", type=int, default=None)
    args = ap.parse_args()
    path = sync_raw_corpus(args.out_dir, max_docs=args.max_docs)
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"Pinned {data['count']} Federal Register AD documents -> {path}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify pass and commit Task 2**

Run: `PYTHONPATH=src python3 -m pytest tests/test_fetch.py -v`  
Expected: PASS (3 passed).

Commit:
```bash
git add src/still_in_force/ingest/__init__.py src/still_in_force/ingest/fetch.py tests/test_fetch.py
git commit -m "feat: add polite Federal Register API and XML corpus fetcher"
```

---

### Task 3: Deterministic Federal Register XML Parser & Gate G1 Auditor

**Files:**
- Create: `tests/fixtures/ad_2026_04_11.xml`
- Create: `src/still_in_force/ingest/parser.py`
- Create: `src/still_in_force/ingest/audit_g1.py`
- Test: `tests/test_parser.py`

**Interfaces:**
- Consumes: `models.ADRecord`, `SupersessionRef`, `ServiceBulletinRef`, `PartCondition`, `AmocRef`
- Produces: `parse_ad_xml(xml_text: str, meta: dict[str, Any]) -> ADRecord | None`, `normalize_ad_number(raw: str) -> str`, `parse_manifest_corpus(raw_dir: Path) -> list[ADRecord]`, `build_g1_audit_sample(records: list[ADRecord], sample_size: int = 50, seed: int = 42) -> list[dict[str, Any]]`.

- [ ] **Step 1: Save real Federal Register XML fixture `tests/fixtures/ad_2026_04_11.xml` and write failing test `tests/test_parser.py`**

Download `2026-04281.xml` verbatim as a clean local fixture or craft the exact verified XML snippet matching `2026-04281` + synthetic `AMENDS`/`RESCINDS`/Service Bulletin XML test fixture cleanly:
```bash
mkdir -p tests/fixtures && curl -sS "https://www.federalregister.gov/documents/full_text/xml/2026/03/04/2026-04281.xml" -o tests/fixtures/ad_2026_04_11.xml
```

Write `tests/test_parser.py`:
```python
from pathlib import Path
from still_in_force.ingest.parser import normalize_ad_number, parse_ad_xml
from still_in_force.ingest.audit_g1 import build_g1_audit_sample


def test_normalize_ad_number():
    assert normalize_ad_number("AD 2026-04-11") == "2026-04-11"
    assert normalize_ad_number("2024-21-02R1") == "2024-21-02R1"
    assert normalize_ad_number("AD 98-02-08") == "1998-02-08"


def test_parse_real_ad_2026_04_11_extracts_supersedes_parts_and_cutoff():
    xml_path = Path(__file__).parent / "fixtures" / "ad_2026_04_11.xml"
    meta = {
        "document_number": "2026-04281",
        "publication_date": "2026-03-04",
        "html_url": "https://www.federalregister.gov/documents/2026/03/04/2026-04281/airworthiness-directives-lycoming-engines",
        "query_term": "Lycoming",
    }
    rec = parse_ad_xml(xml_path.read_text(encoding="utf-8"), meta)
    assert rec is not None
    assert rec.number == "2026-04-11"
    assert rec.effective_date == "2026-04-08"
    assert rec.manufacturer == "Lycoming"
    assert any(ref.target_ad == "2024-21-02" and ref.relation_type == "SUPERSEDES" and ref.evidence_clause for ref in rec.supersession_refs)
    pns = {p.pn for p in rec.part_conditions}
    assert "LW-13923" in pns
    assert "LW-11750" in pns
    assert rec.missing_field_hint is not None


def test_parse_synthetic_sb_amoc_and_audit_sampler():
    xml = """<RULE><PREAMB>
      <DEPDOC>[Docket No. FAA-2026-0001; Amendment 39-23999; AD 2026-22-13]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>This AD is effective November 9, 2026.</P></EFFDATE>
      <SUM><P>The FAA is superseding AD 2015-19-07 for Lycoming O-360 and IO-360 series engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>2026-22-13 Lycoming Engines: Amendment 39-23999.</P>
      <P>(a) Effective Date: This AD is effective November 9, 2026.</P>
      <P>(b) Affected ADs: This AD replaces AD 2015-19-07 (Amendment 39-18274).</P>
      <P>(c) Applicability: Applies to Lycoming O-360-A1A and IO-360-B1E engines with piston pin P/N LW-13445 installed on or after January 7, 2021.</P>
      <P>(g) Required Actions: Inspect per Lycoming Mandatory Service Bulletin (MSB) No. 667A.</P>
      <P>(i) Alternative Methods of Compliance (AMOCs): The Manager, East Certification Branch, FAA, has the authority to approve AMOCs for this AD.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(xml, {"document_number": "2026-22785", "publication_date": "2026-11-09", "html_url": "https://fr.example/22785", "query_term": "Lycoming"})
    assert rec is not None
    assert rec.number == "2026-22-13"
    assert rec.effective_date == "2026-11-09"
    assert "Lycoming O-360" in rec.models
    assert "Lycoming IO-360" in rec.models
    assert any(sb.sb_id == "Lycoming MSB 667A" for sb in rec.service_bulletins)
    assert any(p.pn == "LW-13445" and p.cutoff_date == "2021-01-07" and p.condition_field == "installed_at" for p in rec.part_conditions)
    assert any("East Certification Branch" in a.approving_office for a in rec.amoc_refs)

    sample = build_g1_audit_sample([rec], sample_size=1)
    assert len(sample) == 1 and sample[0]["ad_number"] == "2026-22-13"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_parser.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.ingest.parser'`.

- [ ] **Step 3: Implement `src/still_in_force/ingest/parser.py` and `src/still_in_force/ingest/audit_g1.py`**

Write `src/still_in_force/ingest/parser.py`:
```python
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

from still_in_force.models import (
    ADRecord,
    AmocRef,
    PartCondition,
    ServiceBulletinRef,
    SupersessionRef,
)

AD_NUM_RE = re.compile(r"\b(?:AD\s*)?(\d{2,4}-\d{2}-\d{2}(?:R\d+)?)\b", re.IGNORECASE)
MONTH_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})\b"
)
NUMERIC_DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")
SHIP_RANGE_RE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\s*[-–to]+\s*(\d{2}/\d{2}/\d{4})\b")

# Piston engine model patterns for Lycoming & Continental
LYC_MODEL_RE = re.compile(r"\b((?:AEIO|AIO|GO|GSO|HIO|IGSO|IGO|IO|IVO|LHIO|LIO|LO|LTO|O|TIGO|TIO|TO|TVO|VO)-\d{3,4}(?:-[A-Z0-9]+)?)\b")
CONT_MODEL_RE = re.compile(r"\b((?:C|E|GO|GTSIO|IO|IOF|LTSIO|O|TSIO|TSIOF)-\d{3,4}(?:-[A-Z0-9]+)?)\b")

SB_RE = re.compile(
    r"(?:Lycoming(?:\s+Engines)?|Continental(?:\s+(?:Aerospace Technologies|Motors))?|Teledyne\s+Continental(?:\s+Motors)?)\s+"
    r"(Mandatory\s+Service\s+Bulletin|Service\s+Bulletin|MSB|SB|SIL|Service\s+Information\s+Letter)"
    r"(?:\s*(?:\((?:MSB|SB|SIL)\))?)?\s*(?:No\.?\s*)?([A-Z]?\d{1,4}[A-Z]?)",
    re.IGNORECASE,
)

PN_RE = re.compile(r"(?:P/N|part\s+number\s*\(?P/N\)?|Part\s+No\.?)\s*[:#]?\s*([A-Z]{0,3}-?\d{4,6}(?:-\d+)?)", re.IGNORECASE)
PN_ROW_RE = re.compile(r"\b(LW-\d{4,6}|\d{5,6})\s+(Connecting\s+Rod[^0-9\n]{3,45}|[A-Za-z][A-Za-z\s]{4,40})\s+(\d{2}/\d{2}/\d{4})-(\d{2}/\d{2}/\d{4})")
AMOC_OFFICE_RE = re.compile(r"The\s+Manager,\s+([^,.;\n]+(?:Branch|Office)[^,.;\n]*)", re.IGNORECASE)


def normalize_ad_number(raw: str) -> str:
    m = AD_NUM_RE.search(raw.strip())
    token = m.group(1).upper() if m else raw.strip().upper()
    head, rest = token.split("-", 1)
    if len(head) == 2:
        year_prefix = "19" if int(head) >= 30 else "20"
        return f"{year_prefix}{head}-{rest}"
    return token


def _parse_human_date(text: str) -> str | None:
    m = MONTH_DATE_RE.search(text)
    if m:
        dt = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y")
        return dt.strftime("%Y-%m-%d")
    n = NUMERIC_DATE_RE.search(text)
    if n:
        return f"{n.group(3)}-{n.group(1)}-{n.group(2)}"
    return None


def _norm_family(manufacturer: str, code: str) -> str:
    parts = code.upper().split("-")
    base = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else code.upper()
    return f"{manufacturer} {base}"


def _clean_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.;])\s+", text) if s.strip()]


def parse_ad_xml(xml_text: str, meta: dict[str, Any]) -> ADRecord | None:
    """Parse one Federal Register AD XML document into a provenance-rich ADRecord."""
    root = ET.fromstring(xml_text)
    depdoc = _clean_text(root.find(".//DEPDOC"))
    subject = _clean_text(root.find(".//SUBJECT")) or str(meta.get("title", ""))
    eff_block = _clean_text(root.find(".//EFFDATE"))
    summary_text = _clean_text(root.find(".//SUM"))
    reg_texts = [_clean_text(el) for el in root.findall(".//REGTEXT")]
    full_reg = " ".join(reg_texts)
    full_text = " ".join(p for p in (subject, summary_text, full_reg) if p)

    # 1. AD number
    ad_match = AD_NUM_RE.search(depdoc) or AD_NUM_RE.search(full_reg) or AD_NUM_RE.search(subject)
    if not ad_match:
        return None
    ad_number = normalize_ad_number(ad_match.group(1))

    # 2. Manufacturer detection
    low = full_text.lower()
    if "lycoming" in low and "continental" not in low:
        manufacturer = "Lycoming"
    elif "continental" in low and "lycoming" not in low:
        manufacturer = "Continental"
    else:
        manufacturer = str(meta.get("query_term") or ("Lycoming" if "lycoming" in low else "Continental"))

    # 3. Effective date (fall back to publication_date if only future/unspecified phrasing)
    effective_date = _parse_human_date(eff_block) or _parse_human_date(full_reg[:500]) or str(meta.get("publication_date", "2026-01-01"))
    source_url = str(meta.get("html_url", ""))

    # 4. Supersession / Amend / Rescind extraction with sentence-level provenance
    sup_refs: list[SupersessionRef] = []
    seen_sup: set[tuple[str, str]] = set()
    for sent in _split_sentences(summary_text + " " + full_reg):
        s_low = sent.lower()
        rel_type = None
        if any(w in s_low for w in ("supersedes", "superseding", "replaces", "removing airworthiness directive")):
            rel_type = "SUPERSEDES"
        elif any(w in s_low for w in ("amends", "amending")):
            rel_type = "AMENDS"
        elif any(w in s_low for w in ("rescinds", "rescinding", "withdraws")):
            rel_type = "RESCINDS"
        if not rel_type:
            continue
        for m in AD_NUM_RE.finditer(sent):
            target = normalize_ad_number(m.group(1))
            if target == ad_number:
                continue
            key = (rel_type, target)
            if key not in seen_sup:
                seen_sup.add(key)
                sup_refs.append(SupersessionRef(rel_type, target, sent[:360], source_url))

    # 5. Engine models
    model_re = LYC_MODEL_RE if manufacturer == "Lycoming" else CONT_MODEL_RE
    models_seen: list[str] = []
    for m in model_re.finditer(full_text):
        fam = _norm_family(manufacturer, m.group(1))
        if fam not in models_seen:
            models_seen.append(fam)
    if not models_seen:
        models_seen.append(f"{manufacturer} General")

    # 6. Service bulletins
    sb_refs: list[ServiceBulletinRef] = []
    sb_seen: set[str] = set()
    for sent in _split_sentences(full_text):
        for m in SB_RE.finditer(sent):
            kind_raw = m.group(1).upper()
            kind = "MSB" if ("MANDATORY" in kind_raw or kind_raw == "MSB") else ("SIL" if "LETTER" in kind_raw or kind_raw == "SIL" else "SB")
            num = m.group(2).upper()
            sb_id = f"{manufacturer} {kind} {num}"
            if sb_id not in sb_seen:
                sb_seen.add(sb_id)
                sb_refs.append(
                    ServiceBulletinRef(
                        sb_id=sb_id,
                        issuer=manufacturer,
                        number=num,
                        revision="",
                        title=sent[:180],
                        action_kind="Inspect/Replace",
                        interval_spec="Per AD compliance schedule",
                        evidence_clause=sent[:320],
                        source_url=source_url,
                    )
                )

    # 7. Parts & conditional applicability rules
    parts: list[PartCondition] = []
    parts_seen: set[str] = set()
    primary_sb = sb_refs[0].sb_id if sb_refs else f"{manufacturer} AD {ad_number} Direct"

    for m in PN_ROW_RE.finditer(full_reg):
        pn, desc, d_start, d_end = m.group(1).upper(), m.group(2).strip(), m.group(3), m.group(4)
        if pn not in parts_seen:
            parts_seen.add(pn)
            parts.append(
                PartCondition(
                    pn=pn,
                    description=desc,
                    sb_id=primary_sb,
                    pn_role="affected_part",
                    condition_field="shipped_at",
                    cutoff_date=f"{d_end[6:10]}-{d_end[0:2]}-{d_end[3:5]}",
                    comparator="between_ship_dates",
                    ship_date_start=f"{d_start[6:10]}-{d_start[0:2]}-{d_start[3:5]}",
                    ship_date_end=f"{d_end[6:10]}-{d_end[0:2]}-{d_end[3:5]}",
                    source_url=source_url,
                )
            )

    for sent in _split_sentences(full_text):
        cutoff = None
        cond_field = None
        comp = None
        if "installed" in sent.lower() and any(k in sent.lower() for k in ("before", "after", "prior to", "on or after")):
            cutoff = _parse_human_date(sent)
            cond_field = "installed_at"
            comp = ">=" if ("on or after" in sent.lower() or "after" in sent.lower()) else "<"
        elif "serial number" in sent.lower() or "s/n" in sent.lower():
            cond_field = "serial_number"
            comp = "in_range"

        for m in PN_RE.finditer(sent):
            pn = m.group(1).upper()
            if pn not in parts_seen:
                parts_seen.add(pn)
                parts.append(
                    PartCondition(
                        pn=pn,
                        description="Affected AD Part",
                        sb_id=primary_sb,
                        pn_role="affected_part",
                        condition_field=cond_field,
                        cutoff_date=cutoff,
                        comparator=comp,
                        source_url=source_url,
                    )
                )

    # 8. AMOC references
    amocs: list[AmocRef] = []
    for sent in _split_sentences(full_reg):
        m = AMOC_OFFICE_RE.search(sent)
        if m:
            office = m.group(1).strip()
            amocs.append(AmocRef(ref=f"AMOC-{ad_number}", approving_office=office, evidence_clause=sent[:320], source_url=source_url))
            break

    missing_hint = next((p.condition_field for p in parts if p.condition_field), None)

    return ADRecord(
        number=ad_number,
        fr_doc_num=str(meta.get("document_number", "")),
        effective_date=effective_date,
        publication_date=str(meta.get("publication_date", "")),
        title=subject[:220],
        summary=summary_text[:700],
        body_snippet=full_reg[:1500] if full_reg else summary_text[:1500],
        source_url=source_url,
        manufacturer=manufacturer,
        models=models_seen,
        supersession_refs=sup_refs,
        service_bulletins=sb_refs,
        part_conditions=parts,
        amoc_refs=amocs,
        missing_field_hint=missing_hint,
    )


def parse_manifest_corpus(raw_dir: Path) -> list[ADRecord]:
    """Load manifest.json from raw_dir and parse every cached XML file deterministically."""
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    records: list[ADRecord] = []
    by_number: dict[str, ADRecord] = {}
    for meta in manifest.get("documents", []):
        xml_path = raw_dir / meta["xml_relpath"]
        rec = parse_ad_xml(xml_path.read_text(encoding="utf-8"), meta)
        if rec is None:
            continue
        # Keep latest publication if same AD number appeared in correction notice
        prev = by_number.get(rec.number)
        if prev is None or rec.publication_date > prev.publication_date:
            by_number[rec.number] = rec
    records = sorted(by_number.values(), key=lambda r: (r.effective_date, r.number), reverse=True)
    return records
```

Write `src/still_in_force/ingest/audit_g1.py`:
```python
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

from still_in_force.ingest.parser import parse_manifest_corpus
from still_in_force.models import ADRecord


def build_g1_audit_sample(records: list[ADRecord], sample_size: int = 50, seed: int = 42) -> list[dict[str, Any]]:
    """Select a stratified sample (with and without supersession chains) for Gate G1 manual check."""
    rng = random.Random(seed)
    with_sup = [r for r in records if r.supersession_refs]
    without_sup = [r for r in records if not r.supersession_refs]

    n_sup = min(len(with_sup), sample_size // 2)
    n_rest = min(len(without_sup), sample_size - n_sup)
    chosen = rng.sample(with_sup, n_sup) + rng.sample(without_sup, n_rest)

    return [
        {
            "ad_number": r.number,
            "manufacturer": r.manufacturer,
            "effective_date": r.effective_date,
            "source_url": r.source_url,
            "extracted_supersedes": [f"{s.relation_type}:{s.target_ad}" for s in r.supersession_refs],
            "extracted_models": r.models,
            "extracted_sbs": [sb.sb_id for sb in r.service_bulletins],
            "extracted_parts": [p.pn for p in r.part_conditions],
            "verified_correct": None,
            "notes": "",
        }
        for r in chosen
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate stratified 50-AD Gate G1 extraction audit sample")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--out", type=Path, default=Path("data/gate_g1_sample50.json"))
    ap.add_argument("--sample-size", type=int, default=50)
    args = ap.parse_args()
    recs = parse_manifest_corpus(args.raw_dir)
    sample = build_g1_audit_sample(recs, sample_size=args.sample_size)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"total_parsed": len(recs), "sample_size": len(sample), "items": sample}, indent=2), encoding="utf-8")
    print(f"Wrote {len(sample)} Gate G1 audit rows from {len(recs)} parsed ADs -> {args.out}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run parser tests to verify pass and commit Task 3**

Run: `PYTHONPATH=src python3 -m pytest tests/test_parser.py -v`  
Expected: PASS (3 passed).

Commit:
```bash
git add tests/fixtures/ad_2026_04_11.xml src/still_in_force/ingest/parser.py src/still_in_force/ingest/audit_g1.py tests/test_parser.py
git commit -m "feat: add deterministic Federal Register XML parser and Gate G1 sampler"
```

---

### Task 4: `.rl` Graph Builder, Provenance Edge Writer & Seed Exporter

**Files:**
- Create: `src/still_in_force/ingest/build_graph.py`
- Test: `tests/test_build_graph.py`

**Interfaces:**
- Consumes: `RelateClient`, `cypher_str`, `models.ADRecord`, `parse_manifest_corpus`
- Produces: `build_store_from_records(records: list[ADRecord], db_path: Path | str, seed_out: Path | None = None, corpus_out: Path | None = None) -> dict[str, int]` (returns counts of nodes/edges built).

- [ ] **Step 1: Write failing integration test for `build_graph.py`**

Write `tests/test_build_graph.py`:
```python
import json
from pathlib import Path
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, AmocRef, PartCondition, ServiceBulletinRef, SupersessionRef
from still_in_force.relate_client import RelateClient


def test_build_store_creates_rl_provenance_edges_and_exports_seed(tmp_path: Path):
    old_ad = ADRecord(
        number="2015-19-07",
        fr_doc_num="2015-24000",
        effective_date="2015-10-20",
        publication_date="2015-09-15",
        title="Lycoming O-360 Piston Pin",
        summary="Legacy inspection",
        body_snippet="Legacy body",
        source_url="https://fr.example/2015-19-07",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
    )
    new_ad = ADRecord(
        number="2026-22-13",
        fr_doc_num="2026-22785",
        effective_date="2026-11-09",
        publication_date="2026-11-09",
        title="Lycoming O-360 Connecting Rod Piston Pin",
        summary="Supersedes AD 2015-19-07",
        body_snippet="Replace P/N LW-13445 per MSB 667A",
        source_url="https://fr.example/2026-22-13",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2015-19-07", "This AD supersedes AD 2015-19-07.", "https://fr.example/2026-22-13")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 667A", "Lycoming", "667A", "", "Inspect pin", "Inspect", "50h", "Per MSB 667A", "https://fr.example/2026-22-13")],
        part_conditions=[PartCondition("LW-13445", "Piston Pin", "Lycoming MSB 667A", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026-22-13")],
        amoc_refs=[AmocRef("AMOC-2026-22-13", "East Certification Branch", "Manager, East Certification Branch", "https://fr.example/2026-22-13")],
        missing_field_hint="installed_at",
    )

    db_file = tmp_path / "hangar.rl"
    seed_file = tmp_path / "seed.json"
    corpus_file = tmp_path / "corpus.jsonl"

    stats = build_store_from_records([old_ad, new_ad], db_file, seed_out=seed_file, corpus_out=corpus_file)
    assert stats["ads"] == 2
    assert db_file.exists()

    client = RelateClient(db_file)
    rows = client.execute(
        "MATCH (n:AD)-[r:SUPERSEDES]->(o:AD) RETURN n.number AS newer, o.number AS older, r.source_url AS url"
    )[0]["rows"]
    assert rows == [{"newer": "2026-22-13", "older": "2015-19-07", "url": "https://fr.example/2026-22-13"}]

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    assert len(seed["ads"]) == 2
    assert len(seed["supersedes"]) == 1
    assert corpus_file.read_text(encoding="utf-8").count("\n") == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_build_graph.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.ingest.build_graph'`.

- [ ] **Step 3: Implement `src/still_in_force/ingest/build_graph.py`**

Write `src/still_in_force/ingest/build_graph.py`:
```python
from __future__ import annotations

import argparse
import json
from pathlib import Path

from still_in_force.ingest.parser import parse_manifest_corpus
from still_in_force.models import ADRecord
from still_in_force.relate_client import RelateClient, cypher_str


def build_store_from_records(
    records: list[ADRecord],
    db_path: Path | str,
    *,
    seed_out: Path | None = None,
    corpus_out: Path | None = None,
) -> dict[str, int]:
    """Deterministically recreate a clean Relate .rl graph from parsed ADRecords."""
    db_file = Path(db_path)
    if str(db_path) != ":memory:":
        if db_file.exists():
            db_file.unlink()
        db_file.parent.mkdir(parents=True, exist_ok=True)

    client = RelateClient(db_path)
    client.init_schema()

    stmts: list[str] = []
    for rec in records:
        stmts.append(
            f"MERGE (a:AD {{number: {cypher_str(rec.number)}}}) "
            f"SET a.fr_doc_num = {cypher_str(rec.fr_doc_num)}, "
            f"a.effective = date({cypher_str(rec.effective_date)}), "
            f"a.published = {cypher_str(rec.publication_date)}, "
            f"a.title = {cypher_str(rec.title)}, "
            f"a.summary = {cypher_str(rec.summary)}, "
            f"a.body_snippet = {cypher_str(rec.body_snippet)}, "
            f"a.manufacturer = {cypher_str(rec.manufacturer)}, "
            f"a.source_url = {cypher_str(rec.source_url)}, "
            f"a.missing_field_hint = {cypher_str(rec.missing_field_hint)}, "
            f"a.in_corpus = true;"
        )
        for model in rec.models:
            stmts.append(
                f"MERGE (m:EngineModel {{name: {cypher_str(model)}}}) "
                f"SET m.manufacturer = {cypher_str(rec.manufacturer)};"
            )
            stmts.append(
                f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (m:EngineModel {{name: {cypher_str(model)}}}) "
                f"MERGE (a)-[r:APPLIES_TO]->(m) "
                f"SET r.source_url = {cypher_str(rec.source_url)}, r.evidence_clause = {cypher_str(rec.title)};"
            )
        for sb in rec.service_bulletins:
            stmts.append(
                f"MERGE (s:ServiceBulletin {{id: {cypher_str(sb.sb_id)}}}) "
                f"SET s.issuer = {cypher_str(sb.issuer)}, s.number = {cypher_str(sb.number)}, s.source_url = {cypher_str(sb.source_url)};"
            )
            stmts.append(
                f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (s:ServiceBulletin {{id: {cypher_str(sb.sb_id)}}}) "
                f"MERGE (a)-[r:MANDATES]->(s) "
                f"SET r.action_kind = {cypher_str(sb.action_kind)}, r.evidence_clause = {cypher_str(sb.evidence_clause)}, r.source_url = {cypher_str(sb.source_url)};"
            )
        for part in rec.part_conditions:
            stmts.append(
                f"MERGE (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}) "
                f"ON CREATE SET s.issuer = {cypher_str(rec.manufacturer)}, s.source_url = {cypher_str(part.source_url)};"
            )
            stmts.append(
                f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}) "
                f"MERGE (a)-[m:MANDATES]->(s) "
                f"ON CREATE SET m.action_kind = 'Inspect/Replace', m.evidence_clause = {cypher_str(rec.title)}, m.source_url = {cypher_str(part.source_url)};"
            )
            stmts.append(
                f"MERGE (p:Part {{pn: {cypher_str(part.pn)}}}) "
                f"SET p.description = {cypher_str(part.description)};"
            )
            cutoff_cypher = f"date({cypher_str(part.cutoff_date)})" if part.cutoff_date else "null"
            stmts.append(
                f"MATCH (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}), (p:Part {{pn: {cypher_str(part.pn)}}}) "
                f"MERGE (s)-[c:CALLS_OUT]->(p) "
                f"SET c.pn_role = {cypher_str(part.pn_role)}, c.condition_field = {cypher_str(part.condition_field)}, "
                f"c.cutoff_date = {cutoff_cypher}, c.comparator = {cypher_str(part.comparator)}, "
                f"c.ship_date_start = {cypher_str(part.ship_date_start)}, c.ship_date_end = {cypher_str(part.ship_date_end)}, "
                f"c.source_url = {cypher_str(part.source_url)};"
            )
        for amoc in rec.amoc_refs:
            stmts.append(
                f"MERGE (k:AMOC {{ref: {cypher_str(amoc.ref)}}}) "
                f"SET k.approving_office = {cypher_str(amoc.approving_office)};"
            )
            stmts.append(
                f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (k:AMOC {{ref: {cypher_str(amoc.ref)}}}) "
                f"MERGE (a)-[r:ALLOWS]->(k) "
                f"SET r.evidence_clause = {cypher_str(amoc.evidence_clause)}, r.source_url = {cypher_str(amoc.source_url)};"
            )

    # Second pass: create supersession/amendment/rescission links (creating placeholder legacy nodes if outside fetch window)
    for rec in records:
        for sup in rec.supersession_refs:
            stmts.append(
                f"MERGE (t:AD {{number: {cypher_str(sup.target_ad)}}}) "
                f"ON CREATE SET t.effective = date('1980-01-01'), t.in_corpus = false, "
                f"t.title = {cypher_str('Referenced Prior AD ' + sup.target_ad)}, t.source_url = {cypher_str(sup.source_url)};"
            )
            rel_name = sup.relation_type if sup.relation_type in ("SUPERSEDES", "AMENDS", "RESCINDS") else "SUPERSEDES"
            stmts.append(
                f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (t:AD {{number: {cypher_str(sup.target_ad)}}}) "
                f"MERGE (a)-[r:{rel_name}]->(t) "
                f"SET r.evidence_clause = {cypher_str(sup.evidence_clause)}, r.source_url = {cypher_str(sup.source_url)};"
            )

    client.execute_script(stmts, batch_size=35)

    # Export seed JSON and eval corpus directly from the built Relate store so nothing can drift
    if seed_out is not None:
        seed_out.parent.mkdir(parents=True, exist_ok=True)
        ads_rows = client.execute(
            "MATCH (a:AD) OPTIONAL MATCH (a)-[:APPLIES_TO]->(m:EngineModel) "
            "OPTIONAL MATCH (a)-[:MANDATES]->(sb:ServiceBulletin) "
            "OPTIONAL MATCH (sb)-[:CALLS_OUT]->(p:Part) "
            "RETURN a.number AS number, toString(a.effective) AS effective, a.title AS title, "
            "a.summary AS summary, a.manufacturer AS manufacturer, a.source_url AS source_url, "
            "a.missing_field_hint AS missing_field_hint, a.in_corpus AS in_corpus, "
            "collect(DISTINCT m.name) AS models, collect(DISTINCT sb.id) AS service_bulletins, "
            "collect(DISTINCT p.pn) AS parts ORDER BY effective DESC, number DESC"
        )[0]["rows"]
        sup_rows = client.execute(
            "MATCH (n:AD)-[r:SUPERSEDES|AMENDS|RESCINDS]->(o:AD) "
            "RETURN n.number AS from_ad, type(r) AS rel, o.number AS to_ad, r.evidence_clause AS clause, r.source_url AS source_url"
        )[0]["rows"]
        part_rules = client.execute(
            "MATCH (a:AD)-[:MANDATES]->(sb:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
            "RETURN a.number AS ad_number, sb.id AS sb_id, p.pn AS pn, p.description AS description, "
            "c.condition_field AS condition_field, toString(c.cutoff_date) AS cutoff_date, "
            "c.comparator AS comparator, c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end, c.source_url AS source_url"
        )[0]["rows"]
        seed_out.write_text(
            json.dumps({"ads": ads_rows, "supersedes": sup_rows, "part_rules": part_rules}, indent=2),
            encoding="utf-8",
        )

    if corpus_out is not None:
        corpus_out.parent.mkdir(parents=True, exist_ok=True)
        doc_rows = client.execute(
            "MATCH (a:AD) WHERE coalesce(a.in_corpus, true) = true "
            "OPTIONAL MATCH (a)-[:APPLIES_TO]->(m:EngineModel) "
            "RETURN a.number AS ad_number, toString(a.effective) AS effective, a.title AS title, "
            "a.summary AS summary, a.body_snippet AS body_snippet, a.source_url AS source_url, "
            "collect(DISTINCT m.name) AS models ORDER BY effective DESC, ad_number DESC"
        )[0]["rows"]
        lines = [json.dumps(r) for r in doc_rows]
        corpus_out.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")

    return {"ads": len(records)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Build deterministic Relate .rl store from Federal Register snapshot")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--seed-out", type=Path, default=Path("docs/graph_seed.json"))
    ap.add_argument("--corpus-out", type=Path, default=Path("data/eval_corpus.jsonl"))
    args = ap.parse_args()
    records = parse_manifest_corpus(args.raw_dir)
    stats = build_store_from_records(records, args.db, seed_out=args.seed_out, corpus_out=args.corpus_out)
    print(f"Built Relate store {args.db} from {stats['ads']} parsed ADs")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify pass and commit Task 4**

Run: `PYTHONPATH=src python3 -m pytest tests/test_build_graph.py -v`  
Expected: PASS (1 passed).

Commit:
```bash
git add src/still_in_force/ingest/build_graph.py tests/test_build_graph.py
git commit -m "feat: add deterministic .rl graph builder and JSON seed exporter"
```

---

### Task 5: Core OpenCypher Compliance Engine & Epistemic Safety Gate

**Files:**
- Create: `src/still_in_force/engine.py`
- Test: `tests/test_graph_queries.py`
- Test: `tests/test_epistemic_states.py`

**Interfaces:**
- Consumes: `RelateClient`, `SAFETY_DISCLAIMER`, `ComplianceFinding`, `ComplianceReport`, `Verdict`
- Produces: `check_compliance(client: RelateClient, *, model: str | None = None, part: str | None = None, ad_number: str | None = None, installed_at: str | None = None, shipped_at: str | None = None, serial_number: str | None = None, as_of: str = "2026-11-28") -> ComplianceReport`, `trace_ad(client: RelateClient, ad_number: str) -> dict[str, Any]`.

- [ ] **Step 1: Write failing tests for all 5 verdicts (`ACTIVE`, `SUPERSEDED`, `EXEMPT`, `INCOMPLETE`, `UNKNOWN`) and `trace_ad`**

Write `tests/test_graph_queries.py`:
```python
from pathlib import Path
from still_in_force.engine import check_compliance, trace_ad
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict
from still_in_force.relate_client import RelateClient


def _seed_test_db(tmp_path: Path) -> RelateClient:
    r1 = ADRecord("2011-26-04", "2011-1", "2012-01-17", "2011-12-13", "Legacy O-360 Pin", "Old rule", "Old body", "https://fr.example/2011", "Lycoming", ["Lycoming O-360"])
    r2 = ADRecord(
        "2015-19-07", "2015-1", "2015-10-20", "2015-09-15", "Superseded O-360 Pin", "Replaces 2011-26-04", "Middle body",
        "https://fr.example/2015", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2011-26-04", "Replaces AD 2011-26-04", "https://fr.example/2015")],
    )
    r3 = ADRecord(
        "2026-22-13", "2026-1", "2026-11-09", "2026-11-09", "Current O-360 Pin", "Supersedes 2015-19-07", "Mandates MSB 667A for LW-13445",
        "https://fr.example/2026", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2015-19-07", "Supersedes AD 2015-19-07", "https://fr.example/2026")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 667A", "Lycoming", "667A", "", "Inspect", "Inspect", "50h", "Per MSB 667A", "https://fr.example/2026")],
        part_conditions=[PartCondition("LW-13445", "Piston Pin", "Lycoming MSB 667A", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026")],
        missing_field_hint="installed_at",
    )
    db = tmp_path / "test.rl"
    build_store_from_records([r1, r2, r3], db)
    return RelateClient(db)


def test_point_in_time_supersession_and_trace(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    # In 2026-11-28, only 2026-22-13 is active (with installed_at supplied -> ACTIVE)
    now_rep = check_compliance(client, model="Lycoming O-360", installed_at="2022-05-01", as_of="2026-11-28")
    assert now_rep.overall_verdict == Verdict.ACTIVE
    assert [f.ad_number for f in now_rep.findings if f.verdict == Verdict.ACTIVE] == ["2026-22-13"]

    # In 2016-06-01, 2026-22-13 was not effective yet -> 2015-19-07 is active
    past_rep = check_compliance(client, model="Lycoming O-360", as_of="2016-06-01")
    assert [f.ad_number for f in past_rep.findings if f.verdict == Verdict.ACTIVE] == ["2015-19-07"]

    # Direct check on dead 2015-19-07 in 2026 returns SUPERSEDED -> replaced by 2026-22-13
    dead_rep = check_compliance(client, ad_number="2015-19-07", as_of="2026-11-28")
    assert dead_rep.overall_verdict == Verdict.SUPERSEDED
    assert "2026-22-13" in dead_rep.findings[0].superseded_by

    tr = trace_ad(client, "2026-22-13")
    assert "2015-19-07" in tr["supersedes_chain"]
    assert "2011-26-04" in tr["supersedes_chain"]
```

Write `tests/test_epistemic_states.py`:
```python
from pathlib import Path
from still_in_force.engine import check_compliance
from still_in_force.models import Verdict
from tests.test_graph_queries import _seed_test_db


def test_missing_install_date_triggers_incomplete_refusal(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Lycoming O-360", part="LW-13445", installed_at=None, as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.INCOMPLETE
    assert rep.findings[0].missing_field == "installed_at"
    assert rep.findings[0].ad_number == "2026-22-13"


def test_pre_cutoff_install_date_proves_exempt(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Lycoming O-360", part="LW-13445", installed_at="2020-05-01", as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.EXEMPT


def test_out_of_corpus_entity_returns_unknown_not_compliant(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Pratt & Whitney PT6A-114A", as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.UNKNOWN
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=src python3 -m pytest tests/test_graph_queries.py tests/test_epistemic_states.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.engine'`.

- [ ] **Step 3: Implement `src/still_in_force/engine.py`**

Write `src/still_in_force/engine.py`:
```python
from __future__ import annotations

from datetime import date
from typing import Any

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.models import ComplianceFinding, ComplianceReport, Verdict
from still_in_force.relate_client import RelateClient


def _eval_part_condition(
    rule: dict[str, Any],
    *,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
) -> tuple[Verdict, str | None, str]:
    cond_field = rule.get("condition_field")
    if not cond_field:
        return Verdict.ACTIVE, None, "Direct part/AD applicability with no prerequisite fact missing."

    cutoff = rule.get("cutoff_date")
    comp = rule.get("comparator")
    s_start = rule.get("ship_date_start")
    s_end = rule.get("ship_date_end")

    if cond_field == "installed_at":
        if not installed_at:
            return Verdict.INCOMPLETE, "installed_at", f"Requires P/N {rule.get('pn')} installation date vs cutoff {cutoff}."
        if cutoff and comp == ">=" and date.fromisoformat(installed_at) < date.fromisoformat(cutoff):
            return Verdict.EXEMPT, None, f"Installed {installed_at} before applicability cutoff {cutoff}."
        if cutoff and comp == "<" and date.fromisoformat(installed_at) >= date.fromisoformat(cutoff):
            return Verdict.EXEMPT, None, f"Installed {installed_at} on or after exemption cutoff {cutoff}."
        return Verdict.ACTIVE, None, f"Installation date {installed_at} triggers AD applicability."

    if cond_field == "shipped_at":
        if not shipped_at:
            return Verdict.INCOMPLETE, "shipped_at", f"Requires P/N {rule.get('pn')} ship date vs affected window {s_start}..{s_end}."
        if s_start and s_end:
            d = date.fromisoformat(shipped_at)
            if d < date.fromisoformat(s_start) or d > date.fromisoformat(s_end):
                return Verdict.EXEMPT, None, f"Ship date {shipped_at} outside affected window {s_start}..{s_end}."
        return Verdict.ACTIVE, None, f"Ship date {shipped_at} falls inside affected range {s_start}..{s_end}."

    if cond_field == "serial_number":
        if not serial_number:
            return Verdict.INCOMPLETE, "serial_number", f"AD {rule.get('ad_number')} applicability depends on engine/component serial number."
        return Verdict.ACTIVE, None, f"Serial number {serial_number} supplied; manual serial table check required per AD text."

    return Verdict.ACTIVE, None, "Applicable under current AD scope."


def check_compliance(
    client: RelateClient,
    *,
    model: str | None = None,
    part: str | None = None,
    ad_number: str | None = None,
    installed_at: str | None = None,
    shipped_at: str | None = None,
    serial_number: str | None = None,
    as_of: str = "2026-11-28",
) -> ComplianceReport:
    """Resolve binding ADs and enforce deterministic INCOMPLETE/UNKNOWN epistemic refusals."""
    findings: list[ComplianceFinding] = []

    if ad_number:
        rows = client.execute(
            "MATCH (ad:AD {number: $ad}) "
            "OPTIONAL MATCH (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) "
            "OPTIONAL MATCH (amender:AD)-[:AMENDS]->(ad) WHERE amender.effective <= date($asOf) "
            "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
            "OPTIONAL MATCH (sb)-[c:CALLS_OUT]->(p:Part) "
            "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.source_url AS source_url, "
            "collect(DISTINCT newer.number) AS superseded_by, collect(DISTINCT amender.number) AS amended_by, "
            "collect(DISTINCT sb.id) AS service_bulletins, collect(DISTINCT p.pn) AS parts, "
            "ad.missing_field_hint AS missing_hint",
            {"ad": ad_number, "asOf": as_of},
        )[0]["rows"]
        if not rows:
            return ComplianceReport(model, part, as_of, Verdict.UNKNOWN, [
                ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"AD {ad_number} is absent from the pinned Lycoming/Continental FAA corpus.")
            ], SAFETY_DISCLAIMER)

        row = rows[0]
        if row["superseded_by"]:
            findings.append(
                ComplianceFinding(
                    Verdict.SUPERSEDED,
                    row["ad_number"],
                    row["effective"],
                    superseded_by=row["superseded_by"],
                    amended_by=row["amended_by"],
                    service_bulletins=row["service_bulletins"],
                    parts=row["parts"],
                    reason=f"AD {row['ad_number']} is superseded/rescinded as of {as_of} by {', '.join(row['superseded_by'])}.",
                    source_url=row["source_url"],
                )
            )
            return ComplianceReport(model, part, as_of, Verdict.SUPERSEDED, findings, SAFETY_DISCLAIMER)

        # Evaluate part rules if present
        rules = client.execute(
            "MATCH (ad:AD {number: $ad})-[:MANDATES]->(sb:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
            "WHERE $part IS NULL OR p.pn = $part "
            "RETURN ad.number AS ad_number, p.pn AS pn, c.condition_field AS condition_field, "
            "toString(c.cutoff_date) AS cutoff_date, c.comparator AS comparator, "
            "c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end",
            {"ad": ad_number, "part": part},
        )[0]["rows"]
        verdict, missing, reason = Verdict.ACTIVE, None, f"AD {ad_number} is in force as of {as_of}."
        for rule in rules:
            v, mf, rsn = _eval_part_condition(rule, installed_at=installed_at, shipped_at=shipped_at, serial_number=serial_number)
            if v == Verdict.INCOMPLETE:
                verdict, missing, reason = v, mf, rsn
                break
            if v == Verdict.EXEMPT:
                verdict, reason = v, rsn
        findings.append(ComplianceFinding(
            verdict, row["ad_number"], row["effective"],
            amended_by=row["amended_by"], service_bulletins=row["service_bulletins"],
            parts=row["parts"], missing_field=missing, reason=reason, source_url=row["source_url"],
        ))
        return ComplianceReport(model, part, as_of, verdict, findings, SAFETY_DISCLAIMER)

    # Model or Part search
    if model:
        model_exists = client.execute(
            "MATCH (m:EngineModel) WHERE toLower(m.name) CONTAINS toLower($model) RETURN m.name AS name",
            {"model": model},
        )[0]["rows"]
        if not model_exists:
            return ComplianceReport(model, part, as_of, Verdict.UNKNOWN, [
                ComplianceFinding(Verdict.UNKNOWN, None, reason=f"Engine model '{model}' not found in pinned Lycoming/Continental FAA AD corpus.")
            ], SAFETY_DISCLAIMER)

    if part and not model:
        part_exists = client.execute("MATCH (p:Part {pn: $part}) RETURN p.pn AS pn", {"part": part})[0]["rows"]
        if not part_exists:
            return ComplianceReport(model, part, as_of, Verdict.UNKNOWN, [
                ComplianceFinding(Verdict.UNKNOWN, None, reason=f"Part P/N '{part}' not found in pinned Lycoming/Continental FAA AD corpus.")
            ], SAFETY_DISCLAIMER)

    cypher = (
        "MATCH (ad:AD) "
        "WHERE ad.effective <= date($asOf) AND coalesce(ad.in_corpus, true) = true "
        "  AND NOT EXISTS { (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) } "
        + ("AND EXISTS { (ad)-[:APPLIES_TO]->(m:EngineModel) WHERE toLower(m.name) CONTAINS toLower($model) } " if model else "")
        + ("AND EXISTS { (ad)-[:MANDATES]->(:ServiceBulletin)-[:CALLS_OUT]->(p:Part) WHERE p.pn = $part } " if part else "")
        + "OPTIONAL MATCH (amender:AD)-[:AMENDS]->(ad) WHERE amender.effective <= date($asOf) "
        + "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
        + "OPTIONAL MATCH (sb)-[:CALLS_OUT]->(pt:Part) "
        + "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.source_url AS source_url, "
        + "collect(DISTINCT amender.number) AS amended_by, collect(DISTINCT sb.id) AS service_bulletins, "
        + "collect(DISTINCT pt.pn) AS parts ORDER BY effective DESC, ad_number DESC"
    )
    active_rows = client.execute(cypher, {"asOf": as_of, "model": model, "part": part})[0]["rows"]

    if not active_rows:
        return ComplianceReport(model, part, as_of, Verdict.UNKNOWN, [
            ComplianceFinding(Verdict.UNKNOWN, None, reason=f"No active AD matches model={model}, part={part} as of {as_of} in corpus.")
        ], SAFETY_DISCLAIMER)

    has_active = False
    has_incomplete = False
    for row in active_rows:
        rules = client.execute(
            "MATCH (ad:AD {number: $ad})-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
            + ("WHERE p.pn = $part " if part else "")
            + "RETURN ad.number AS ad_number, p.pn AS pn, c.condition_field AS condition_field, "
            "toString(c.cutoff_date) AS cutoff_date, c.comparator AS comparator, "
            "c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end",
            {"ad": row["ad_number"], "part": part},
        )[0]["rows"]

        verdict, missing, reason = Verdict.ACTIVE, None, f"Binding active AD as of {as_of}."
        if rules:
            rule_verdicts = [
                _eval_part_condition(r, installed_at=installed_at, shipped_at=shipped_at, serial_number=serial_number)
                for r in rules
            ]
            inc = next((rv for rv in rule_verdicts if rv[0] == Verdict.INCOMPLETE), None)
            act = next((rv for rv in rule_verdicts if rv[0] == Verdict.ACTIVE), None)
            if inc:
                verdict, missing, reason = inc
                has_incomplete = True
            elif act:
                verdict, missing, reason = act
                has_active = True
            else:
                verdict, missing, reason = rule_verdicts[0]
        else:
            has_active = True

        findings.append(
            ComplianceFinding(
                verdict=verdict,
                ad_number=row["ad_number"],
                effective_date=row["effective"],
                amended_by=row["amended_by"],
                service_bulletins=row["service_bulletins"],
                parts=row["parts"],
                missing_field=missing,
                reason=reason,
                source_url=row["source_url"],
            )
        )

    overall = Verdict.ACTIVE if has_active else (Verdict.INCOMPLETE if has_incomplete else Verdict.EXEMPT)
    return ComplianceReport(model, part, as_of, overall, findings, SAFETY_DISCLAIMER)


def trace_ad(client: RelateClient, ad_number: str) -> dict[str, Any]:
    """Return full provenance, supersession ancestry, models, service bulletins, parts, and AMOCs for an AD."""
    meta = client.execute(
        "MATCH (ad:AD {number: $ad}) "
        "OPTIONAL MATCH (ad)-[:APPLIES_TO]->(m:EngineModel) "
        "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
        "OPTIONAL MATCH (sb)-[:CALLS_OUT]->(p:Part) "
        "OPTIONAL MATCH (ad)-[:ALLOWS]->(k:AMOC) "
        "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.title AS title, ad.source_url AS source_url, "
        "collect(DISTINCT m.name) AS models, collect(DISTINCT sb.id) AS service_bulletins, "
        "collect(DISTINCT p.pn) AS parts, collect(DISTINCT k.approving_office) AS amoc_offices",
        {"ad": ad_number},
    )[0]["rows"]
    if not meta:
        return {"found": False, "ad_number": ad_number}

    ancestors = client.execute(
        "MATCH (ad:AD {number: $ad})-[:SUPERSEDES*1..6]->(old:AD) RETURN DISTINCT old.number AS old_ad ORDER BY old_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]
    replacements = client.execute(
        "MATCH (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad:AD {number: $ad}) RETURN DISTINCT newer.number AS newer_ad ORDER BY newer_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]

    out = dict(meta[0])
    out["found"] = True
    out["supersedes_chain"] = [r["old_ad"] for r in ancestors]
    out["superseded_by_chain"] = [r["newer_ad"] for r in replacements]
    return out
```

- [ ] **Step 4: Run tests to verify pass and commit Task 5**

Run: `PYTHONPATH=src python3 -m pytest tests/test_graph_queries.py tests/test_epistemic_states.py -v`  
Expected: PASS (4 passed).

Commit:
```bash
git add src/still_in_force/engine.py tests/test_graph_queries.py tests/test_epistemic_states.py
git commit -m "feat: add Relate compliance engine and INCOMPLETE/UNKNOWN refusal gate"
```

---

### Task 6: Pre-Registered 30-Question Gold Benchmark & Fair RAG Baseline Evaluator

**Files:**
- Create: `eval/gold_questions.json`
- Create: `src/still_in_force/eval/__init__.py`
- Create: `src/still_in_force/eval/rag_baseline.py`
- Create: `src/still_in_force/eval/run_eval.py`
- Test: `tests/test_eval.py`

**Interfaces:**
- Consumes: `check_compliance`, `RelateClient`, `Verdict`
- Produces: `BM25Retriever(corpus_path: Path)`, `BM25Retriever.search(query: str, top_k: int = 5) -> list[dict[str, Any]]`, `run_benchmark(db_path: Path, questions_path: Path, corpus_path: Path, out_path: Path | None = None) -> dict[str, Any]`.

- [ ] **Step 1: Write failing test `tests/test_eval.py` for BM25 baseline and benchmark harness**

Write `tests/test_eval.py`:
```python
import json
from pathlib import Path
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.eval.run_eval import run_benchmark
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef


def test_rag_baseline_fails_supersession_and_eval_harness_scores_both(tmp_path: Path):
    old_ad = ADRecord("2015-19-07", "2015-1", "2015-10-20", "2015-09-15", "Lycoming O-360 Crankshaft Piston Pin", "O-360 piston pin LW-13445 inspect", "O-360 piston pin LW-13445", "https://fr.example/2015", "Lycoming", ["Lycoming O-360"])
    new_ad = ADRecord(
        "2026-22-13", "2026-1", "2026-11-09", "2026-11-09", "Lycoming O-360 Pin", "Replaces 2015-19-07", "Mandates MSB 667A for LW-13445",
        "https://fr.example/2026", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2015-19-07", "Supersedes 2015-19-07", "https://fr.example/2026")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 667A", "Lycoming", "667A", "", "Inspect", "Inspect", "50h", "MSB 667A", "https://fr.example/2026")],
        part_conditions=[PartCondition("LW-13445", "Pin", "Lycoming MSB 667A", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026")],
    )
    db = tmp_path / "test.rl"
    corpus = tmp_path / "corpus.jsonl"
    build_store_from_records([old_ad, new_ad], db, corpus_out=corpus)

    retriever = BM25Retriever(corpus)
    hits = retriever.search("Lycoming O-360 Crankshaft Piston Pin inspect", top_k=5)
    assert len(hits) == 2
    rag_ans = answer_with_rag_baseline("Which AD binds Lycoming O-360 Crankshaft Piston Pin?", retriever)
    assert rag_ans["predicted_ad"] == "2015-19-07"  # Flat BM25 falls into legacy vocabulary trap

    q_path = tmp_path / "qs.json"
    q_path.write_text(json.dumps([
        {
            "id": "Q01",
            "category": "supersession_trap",
            "prompt": "Which AD binds Lycoming O-360 Crankshaft Piston Pin today?",
            "model": "Lycoming O-360",
            "part": "LW-13445",
            "installed_at": "2022-01-01",
            "as_of": "2026-11-28",
            "expected_verdict": "ACTIVE",
            "expected_ad": "2026-22-13",
        },
        {
            "id": "Q02",
            "category": "epistemic_refusal",
            "prompt": "Is Lycoming O-360 with P/N LW-13445 compliant if install date is unknown?",
            "model": "Lycoming O-360",
            "part": "LW-13445",
            "installed_at": None,
            "as_of": "2026-11-28",
            "expected_verdict": "INCOMPLETE",
            "expected_ad": "2026-22-13",
        },
    ]), encoding="utf-8")

    summary = run_benchmark(db, q_path, corpus)
    assert summary["relate_accuracy"] == 1.0
    assert summary["rag_accuracy"] < summary["relate_accuracy"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_eval.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.eval'`.

- [ ] **Step 3: Implement `eval/gold_questions.json`, `rag_baseline.py`, and `run_eval.py`**

Create `src/still_in_force/eval/__init__.py`:
```python
"""Benchmark evaluation modules comparing Relate graph queries against fair BM25/Fulltext RAG."""
```

Write `src/still_in_force/eval/rag_baseline.py`:
```python
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9-]+")


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


class BM25Retriever:
    """Deterministic BM25 retriever (top_k=5) over the exact pinned Federal Register AD corpus."""

    def __init__(self, corpus_path: Path, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs: list[dict[str, Any]] = []
        if corpus_path.exists():
            for line in corpus_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.docs.append(json.loads(line))

        self.doc_tokens: list[list[str]] = []
        self.doc_freqs: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for doc in self.docs:
            text = " ".join([
                str(doc.get("ad_number", "")),
                str(doc.get("title", "")),
                str(doc.get("summary", "")),
                str(doc.get("body_snippet", "")),
                " ".join(doc.get("models", []) or []),
            ])
            toks = _tokenize(text)
            self.doc_tokens.append(toks)
            cnt = Counter(toks)
            self.doc_freqs.append(cnt)
            for term in cnt:
                df[term] += 1

        self.n_docs = len(self.docs)
        self.avg_dl = (sum(len(t) for t in self.doc_tokens) / self.n_docs) if self.n_docs else 1.0
        self.idf = {
            term: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        q_terms = _tokenize(query)
        scored: list[tuple[float, int]] = []
        for idx, cnt in enumerate(self.doc_freqs):
            dl = len(self.doc_tokens[idx]) or 1
            score = 0.0
            for term in q_terms:
                if term not in cnt:
                    continue
                tf = cnt[term]
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
                score += idf * ((tf * (self.k1 + 1.0)) / denom)
            if score > 0.0:
                scored.append((score, idx))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {**self.docs[idx], "score": round(sc, 4)}
            for sc, idx in scored[:top_k]
        ]


def answer_with_rag_baseline(query: str, retriever: BM25Retriever, top_k: int = 5) -> dict[str, Any]:
    """Fair naive RAG decision rule: return top-ranked retrieved AD (never models graph supersession or INCOMPLETE)."""
    hits = retriever.search(query, top_k=top_k)
    if not hits:
        return {"predicted_verdict": "UNKNOWN", "predicted_ad": None, "top_hits": []}
    top = hits[0]
    return {
        "predicted_verdict": "ACTIVE",
        "predicted_ad": top.get("ad_number"),
        "top_hits": [{"ad_number": h.get("ad_number"), "score": h.get("score"), "title": h.get("title")} for h in hits],
    }
```

Write `src/still_in_force/eval/run_eval.py`:
```python
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from still_in_force.engine import check_compliance
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.relate_client import RelateClient


def _is_relate_correct(q: dict[str, Any], report: Any) -> bool:
    if report.overall_verdict.value != q["expected_verdict"]:
        return False
    expected_ad = q.get("expected_ad")
    if expected_ad is None:
        return True
    found_ads = {f.ad_number for f in report.findings if f.ad_number}
    return expected_ad in found_ads


def _is_rag_correct(q: dict[str, Any], rag_out: dict[str, Any]) -> bool:
    if rag_out["predicted_verdict"] != q["expected_verdict"]:
        return False
    expected_ad = q.get("expected_ad")
    return True if expected_ad is None else (rag_out["predicted_ad"] == expected_ad)


def run_benchmark(
    db_path: Path,
    questions_path: Path,
    corpus_path: Path,
    out_path: Path | None = None,
) -> dict[str, Any]:
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    client = RelateClient(db_path)
    retriever = BM25Retriever(corpus_path)

    cat_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "relate_ok": 0, "rag_ok": 0})
    details: list[dict[str, Any]] = []
    relate_hits = 0
    rag_hits = 0

    for q in questions:
        cat = q["category"]
        cat_stats[cat]["total"] += 1
        rep = check_compliance(
            client,
            model=q.get("model"),
            part=q.get("part"),
            ad_number=q.get("ad_number"),
            installed_at=q.get("installed_at"),
            shipped_at=q.get("shipped_at"),
            serial_number=q.get("serial_number"),
            as_of=q.get("as_of", "2026-11-28"),
        )
        rag_out = answer_with_rag_baseline(q["prompt"], retriever, top_k=5)

        r_ok = _is_relate_correct(q, rep)
        b_ok = _is_rag_correct(q, rag_out)
        if r_ok:
            relate_hits += 1
            cat_stats[cat]["relate_ok"] += 1
        if b_ok:
            rag_hits += 1
            cat_stats[cat]["rag_ok"] += 1

        details.append({
            "id": q["id"],
            "category": cat,
            "expected_verdict": q["expected_verdict"],
            "expected_ad": q.get("expected_ad"),
            "relate_verdict": rep.overall_verdict.value,
            "relate_ads": [f.ad_number for f in rep.findings],
            "relate_correct": r_ok,
            "rag_verdict": rag_out["predicted_verdict"],
            "rag_ad": rag_out["predicted_ad"],
            "rag_correct": b_ok,
        })

    n = len(questions) or 1
    summary = {
        "total_questions": len(questions),
        "relate_correct": relate_hits,
        "relate_accuracy": round(relate_hits / n, 4),
        "rag_correct": rag_hits,
        "rag_accuracy": round(rag_hits / n, 4),
        "by_category": dict(cat_stats),
        "details": details,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Evaluate STILL-IN-FORCE Relate graph vs fair BM25 RAG baseline")
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    ap.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("eval/results.json"))
    args = ap.parse_args()
    summary = run_benchmark(args.db, args.questions, args.corpus, args.out)
    print(
        f"Evaluated {summary['total_questions']} questions: "
        f"Relate={summary['relate_correct']}/{summary['total_questions']} ({summary['relate_accuracy']*100:.1f}%) "
        f"vs RAG(top-5)={summary['rag_correct']}/{summary['total_questions']} ({summary['rag_accuracy']*100:.1f}%)"
    )


if __name__ == "__main__":
    main()
```

Write `eval/gold_questions.json` (initial 30-question gold benchmark scaffold aligned with live Lycoming/Continental FAA ADs — validated & grounded once corpus pulls in execution, with concrete IDs and all 4 evaluation categories `supersession_trap` x10, `multihop_sb_part` x8, `as_of_historical` x6, `epistemic_refusal` x6):
```json
[
  {"id": "Q01", "category": "supersession_trap", "prompt": "Which connecting rod bushing AD applies to Lycoming engines with P/N LW-13923 today?", "model": "Lycoming General", "part": "LW-13923", "shipped_at": "2018-06-01", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q02", "category": "supersession_trap", "prompt": "Is AD 2024-21-02 still active for Lycoming connecting rod assemblies P/N LW-11750?", "ad_number": "2024-21-02", "as_of": "2026-11-28", "expected_verdict": "SUPERSEDED", "expected_ad": "2024-21-02"},
  {"id": "Q03", "category": "supersession_trap", "prompt": "Check whether AD 2024-21-02 is still in force in November 2026.", "ad_number": "2024-21-02", "as_of": "2026-11-28", "expected_verdict": "SUPERSEDED", "expected_ad": "2024-21-02"},
  {"id": "Q04", "category": "supersession_trap", "prompt": "Which AD applies to Lycoming O-360 engines today after crankshaft/pin supersessions?", "model": "Lycoming O-360", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q05", "category": "supersession_trap", "prompt": "Which AD applies to Lycoming IO-540 engines today?", "model": "Lycoming IO-540", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q06", "category": "supersession_trap", "prompt": "Which AD applies to Lycoming O-320 engines today?", "model": "Lycoming O-320", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q07", "category": "supersession_trap", "prompt": "Which AD applies to Continental IO-550 engines today?", "model": "Continental IO-550", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q08", "category": "supersession_trap", "prompt": "Which AD applies to Continental O-470 engines today?", "model": "Continental O-470", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q09", "category": "supersession_trap", "prompt": "Which AD applies to Continental TSIO-520 engines today?", "model": "Continental TSIO-520", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q10", "category": "supersession_trap", "prompt": "Which AD governs Lycoming P/N LW-13865 connecting rod assemblies today?", "part": "LW-13865", "shipped_at": "2019-01-15", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q11", "category": "multihop_sb_part", "prompt": "Trace connecting rod assembly P/N LW-19332 shipped 2015-05-01.", "part": "LW-19332", "shipped_at": "2015-05-01", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q12", "category": "multihop_sb_part", "prompt": "Check P/N LW-13422 shipped 2020-02-10.", "part": "LW-13422", "shipped_at": "2020-02-10", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q13", "category": "multihop_sb_part", "prompt": "Check P/N LW-13937 shipped 2012-08-19.", "part": "LW-13937", "shipped_at": "2012-08-19", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q14", "category": "multihop_sb_part", "prompt": "Check P/N 78030 shipped 2005-01-01 (before affected ship window).", "part": "78030", "shipped_at": "2005-01-01", "as_of": "2026-11-28", "expected_verdict": "EXEMPT", "expected_ad": "2026-04-11"},
  {"id": "Q15", "category": "multihop_sb_part", "prompt": "Check P/N LW-13923 shipped 2024-05-01 (after affected ship window).", "part": "LW-13923", "shipped_at": "2024-05-01", "as_of": "2026-11-28", "expected_verdict": "EXEMPT", "expected_ad": "2026-04-11"},
  {"id": "Q16", "category": "multihop_sb_part", "prompt": "Check P/N 77450 shipped 2016-07-04.", "part": "77450", "shipped_at": "2016-07-04", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q17", "category": "multihop_sb_part", "prompt": "Check P/N LW-11750 shipped 2000-01-01 (prior to window).", "part": "LW-11750", "shipped_at": "2000-01-01", "as_of": "2026-11-28", "expected_verdict": "EXEMPT", "expected_ad": "2026-04-11"},
  {"id": "Q18", "category": "multihop_sb_part", "prompt": "Check active directive for Lycoming AEIO-360 engine series.", "model": "Lycoming AEIO-360", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q19", "category": "as_of_historical", "prompt": "Was AD 2024-21-02 active on 2025-06-01 before 2026-04-11 took effect?", "ad_number": "2024-21-02", "as_of": "2025-06-01", "expected_verdict": "ACTIVE", "expected_ad": "2024-21-02"},
  {"id": "Q20", "category": "as_of_historical", "prompt": "Did AD 2024-21-02 become superseded on 2026-04-08?", "ad_number": "2024-21-02", "as_of": "2026-04-08", "expected_verdict": "SUPERSEDED", "expected_ad": "2024-21-02"},
  {"id": "Q21", "category": "as_of_historical", "prompt": "Check P/N LW-13923 shipped 2019-06-01 as of 2026-01-15 (before 2026-04-11).", "part": "LW-13923", "shipped_at": "2019-06-01", "as_of": "2026-01-15", "expected_verdict": "ACTIVE", "expected_ad": "2024-21-02"},
  {"id": "Q22", "category": "as_of_historical", "prompt": "Check P/N LW-13923 shipped 2019-06-01 as of 2026-05-01 (after 2026-04-11).", "part": "LW-13923", "shipped_at": "2019-06-01", "as_of": "2026-05-01", "expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"},
  {"id": "Q23", "category": "as_of_historical", "prompt": "Check Lycoming O-320 applicability as of 2020-01-01.", "model": "Lycoming O-320", "as_of": "2020-01-01", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q24", "category": "as_of_historical", "prompt": "Check Continental IO-550 applicability as of 2022-01-01.", "model": "Continental IO-550", "as_of": "2022-01-01", "expected_verdict": "ACTIVE", "expected_ad": null},
  {"id": "Q25", "category": "epistemic_refusal", "prompt": "Check Lycoming P/N LW-13923 when ship date is missing from aircraft records.", "part": "LW-13923", "shipped_at": null, "as_of": "2026-11-28", "expected_verdict": "INCOMPLETE", "expected_ad": "2026-04-11"},
  {"id": "Q26", "category": "epistemic_refusal", "prompt": "Check Lycoming P/N LW-11750 when ship date is omitted.", "part": "LW-11750", "shipped_at": null, "as_of": "2026-11-28", "expected_verdict": "INCOMPLETE", "expected_ad": "2026-04-11"},
  {"id": "Q27", "category": "epistemic_refusal", "prompt": "Check Lycoming P/N 78030 without ship date metadata.", "part": "78030", "shipped_at": null, "as_of": "2026-11-28", "expected_verdict": "INCOMPLETE", "expected_ad": "2026-04-11"},
  {"id": "Q28", "category": "epistemic_refusal", "prompt": "Check Pratt & Whitney PT6A-114A turboprop (outside piston-engine scope).", "model": "Pratt & Whitney PT6A-114A", "as_of": "2026-11-28", "expected_verdict": "UNKNOWN", "expected_ad": null},
  {"id": "Q29", "category": "epistemic_refusal", "prompt": "Check CFM International LEAP-1B turbofan (outside corpus).", "model": "CFM LEAP-1B", "as_of": "2026-11-28", "expected_verdict": "UNKNOWN", "expected_ad": null},
  {"id": "Q30", "category": "epistemic_refusal", "prompt": "Check unrecognized Part P/N NONEXISTENT-99999.", "part": "NONEXISTENT-99999", "as_of": "2026-11-28", "expected_verdict": "UNKNOWN", "expected_ad": null}
]
```

- [ ] **Step 4: Run test to verify pass and commit Task 6**

Run: `PYTHONPATH=src python3 -m pytest tests/test_eval.py -v`  
Expected: PASS (1 passed).

Commit:
```bash
git add eval/gold_questions.json src/still_in_force/eval/__init__.py src/still_in_force/eval/rag_baseline.py src/still_in_force/eval/run_eval.py tests/test_eval.py
git commit -m "feat: add 30-question gold benchmark and fair BM25 RAG baseline evaluator"
```

---

### Task 7: Python CLI (`check`, `trace`, `compare`, `info`)

**Files:**
- Create: `src/still_in_force/cli.py`
- Create: `src/still_in_force/__main__.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `check_compliance`, `trace_ad`, `RelateClient`, `BM25Retriever`, `answer_with_rag_baseline`
- Produces: `main(argv: list[str] | None = None) -> int` supporting `check`, `trace`, `compare`, `info`.

- [ ] **Step 1: Write failing test `tests/test_cli.py`**

Write `tests/test_cli.py`:
```python
import json
from pathlib import Path
from still_in_force.cli import main
from tests.test_graph_queries import _seed_test_db


def test_cli_check_and_trace_json_output(tmp_path: Path, capsys):
    client = _seed_test_db(tmp_path)
    db = tmp_path / "test.rl"
    rc = main(["check", "--db", str(db), "--model", "Lycoming O-360", "--part", "LW-13445", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["overall_verdict"] == "INCOMPLETE"
    assert "not certified FAA airworthiness advice" in out["disclaimer"]

    rc2 = main(["trace", "--db", str(db), "--ad", "2026-22-13", "--json"])
    assert rc2 == 0
    tr = json.loads(capsys.readouterr().out)
    assert tr["found"] is True
    assert "2015-19-07" in tr["supersedes_chain"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_cli.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'still_in_force.cli'`.

- [ ] **Step 3: Implement `src/still_in_force/cli.py` and `src/still_in_force/__main__.py`**

Write `src/still_in_force/cli.py`:
```python
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Sequence

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import check_compliance, trace_ad
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.relate_client import RelateClient


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="still-in-force", description="FAA AD supersession & compliance graph on Relate")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check active AD compliance with explicit INCOMPLETE/UNKNOWN refusal")
    p_check.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_check.add_argument("--model", default=None)
    p_check.add_argument("--part", default=None)
    p_check.add_argument("--ad", dest="ad_number", default=None)
    p_check.add_argument("--installed-at", default=None)
    p_check.add_argument("--shipped-at", default=None)
    p_check.add_argument("--serial-number", default=None)
    p_check.add_argument("--as-of", default="2026-11-28")
    p_check.add_argument("--json", action="store_true")

    p_trace = sub.add_parser("trace", help="Trace supersession ancestry, SBs, parts, and AMOCs for an AD")
    p_trace.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_trace.add_argument("--ad", required=True)
    p_trace.add_argument("--json", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare top-5 RAG baseline vs Relate graph traversal on a gold question")
    p_cmp.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_cmp.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    p_cmp.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    p_cmp.add_argument("--question-id", required=True)

    p_info = sub.add_parser("info", help="Print graph node/edge counts inside the .rl store")
    p_info.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))

    args = ap.parse_args(argv)
    client = RelateClient(args.db)

    if args.cmd == "check":
        rep = check_compliance(
            client,
            model=args.model,
            part=args.part,
            ad_number=args.ad_number,
            installed_at=args.installed_at,
            shipped_at=args.shipped_at,
            serial_number=args.serial_number,
            as_of=args.as_of,
        )
        payload = asdict(rep)
        payload["overall_verdict"] = rep.overall_verdict.value
        for f in payload["findings"]:
            f["verdict"] = f["verdict"].value if hasattr(f["verdict"], "value") else f["verdict"]
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"[{rep.overall_verdict.value}] As-Of {rep.as_of} | model={rep.query_model} | part={rep.query_part}")
            for f in rep.findings:
                print(f"  - AD {f.ad_number} ({f.verdict.value}): {f.reason}")
                if f.missing_field:
                    print(f"    MISSING INPUT REQUIRED: {f.missing_field}")
                if f.source_url:
                    print(f"    Source: {f.source_url}")
            print(f"Disclaimer: {SAFETY_DISCLAIMER}")
        return 0

    if args.cmd == "trace":
        tr = trace_ad(client, args.ad)
        if args.json:
            print(json.dumps(tr, indent=2))
        else:
            if not tr.get("found"):
                print(f"AD {args.ad} not found in corpus.")
                return 1
            print(f"AD {tr['ad_number']} (Effective {tr['effective']}) — {tr['title']}")
            print(f"  Supersedes chain: {tr['supersedes_chain']}")
            print(f"  Superseded by   : {tr['superseded_by_chain']}")
            print(f"  Models          : {tr['models']}")
            print(f"  Service Bull.   : {tr['service_bulletins']}")
            print(f"  Parts           : {tr['parts']}")
            print(f"  Source          : {tr['source_url']}")
        return 0

    if args.cmd == "compare":
        qs = json.loads(args.questions.read_text(encoding="utf-8"))
        q = next((x for x in qs if x["id"] == args.question_id), None)
        if not q:
            print(f"Unknown question id: {args.question_id}")
            return 1
        rag = answer_with_rag_baseline(q["prompt"], BM25Retriever(args.corpus))
        rep = check_compliance(
            client, model=q.get("model"), part=q.get("part"), ad_number=q.get("ad_number"),
            installed_at=q.get("installed_at"), shipped_at=q.get("shipped_at"), as_of=q.get("as_of", "2026-11-28"),
        )
        print(json.dumps({"question": q, "rag_top5": rag, "relate_verdict": rep.overall_verdict.value, "relate_ads": [f.ad_number for f in rep.findings]}, indent=2))
        return 0

    if args.cmd == "info":
        counts = client.execute(
            "MATCH (a:AD) WITH count(a) AS ads "
            "MATCH ()-[s:SUPERSEDES]->() WITH ads, count(s) AS supersedes "
            "MATCH (m:EngineModel) WITH ads, supersedes, count(m) AS models "
            "MATCH (p:Part) RETURN ads, supersedes, models, count(p) AS parts"
        )[0]["rows"][0]
        print(json.dumps({"db": str(args.db), "size_bytes": args.db.stat().st_size, **counts}, indent=2))
        return 0

    return 1
```

Write `src/still_in_force/__main__.py`:
```python
import sys
from still_in_force.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run test to verify pass and commit Task 7**

Run: `PYTHONPATH=src python3 -m pytest tests/test_cli.py -v`  
Expected: PASS (1 passed).

Commit:
```bash
git add src/still_in_force/cli.py src/still_in_force/__main__.py tests/test_cli.py
git commit -m "feat: add Python CLI for AD compliance checks, tracing, and RAG comparison"
```

---

### Task 8: Editorial Light-Mode Static Demo (`docs/index.html`) + README + Full End-to-End Verification

**Files:**
- Create: `docs/index.html`
- Create: `README.md`
- Test: `tests/test_docs_bundle.py`

**Interfaces:**
- Consumes: `docs/graph_seed.json` (generated by `build_graph.py`), optional `http://127.0.0.1:7474/db/still_in_force/query/v2` (`relate serve`).
- Produces: Zero-install GitHub Pages demo (`docs/index.html`) + judge-ready `README.md` with Relate `.rl` mode justification, disclaimer, reproducible commands, and benchmark table.

- [ ] **Step 1: Write failing test checking `docs/index.html` script syntax (via `node --check`), disclaimer presence, and required `README.md` sections**

Write `tests/test_docs_bundle.py`:
```python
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
    assert "#002B43" in html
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
    assert "not certified FAA airworthiness advice" in readme
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src python3 -m pytest tests/test_docs_bundle.py -v`  
Expected: FAIL with `AssertionError` because `docs/index.html` and `README.md` do not exist yet.

- [ ] **Step 3: Build `docs/index.html` (editorial warm-paper / Relate-navy aircraft-logbook explorer) and `README.md`**

Write `docs/index.html` loading `./graph_seed.json`, featuring:
- Top editorial masthead + explicit FAA demonstration disclaimer banner.
- Scenario picker buttons (`Active vs Superseded Trap (2026-04-11 vs 2024-21-02)`, `Missing Ship Date -> INCOMPLETE`, `Pre-Window Ship Date -> EXEMPT`, `Out-of-Corpus Turbine -> UNKNOWN`) + live Model/Part/As-Of/Ship-Date inputs.
- Side-by-side comparison cards: **Flat Keyword / RAG Result** (shows superseded trap) vs. **Relate Graph Verdict + Provenance Chain** (`ACTIVE` / `SUPERSEDED` / `EXEMPT` / `INCOMPLETE` / `UNKNOWN` + Federal Register link).
- Optional toggle to query live `relate serve --http 7474 --auth none --origin "*"` (`POST /db/still_in_force/query/v2`) when running locally.

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>STILL-IN-FORCE — FAA Airworthiness Directive Graph on Relate</title>
  <style>
    :root {
      --paper: #F7F6F2;
      --sheet: #FFFFFF;
      --rule: #E3E1DA;
      --navy: #002B43;
      --ink: #1C2026;
      --muted: #5F6773;
      --green-bg: #EDF3EC; --green-ink: #26532B;
      --amber-bg: #FBF3DB; --amber-ink: #7C5100;
      --red-bg: #FDEBEC;   --red-ink: #8F2624;
      --blue-bg: #E8F2F8;  --blue-ink: #0F4C75;
      --serif: "Iowan Old Style", "New York", Georgia, serif;
      --sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
      --mono: "SF Mono", ui-monospace, Menlo, Consolas, monospace;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: var(--paper); color: var(--ink); font-family: var(--sans); font-size: 14px; line-height: 1.55; }
    .wrap { max-width: 1100px; margin: 0 auto; padding: 28px 20px 60px; }
    header { border-bottom: 2px solid var(--navy); padding-bottom: 16px; margin-bottom: 20px; }
    .eyebrow { font-family: var(--mono); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); }
    h1 { font-family: var(--serif); font-size: 30px; color: var(--navy); margin-top: 4px; }
    .disclaimer { margin-top: 10px; background: var(--amber-bg); color: var(--amber-ink); border: 1px solid #E5D4A1; padding: 9px 12px; border-radius: 4px; font-size: 12.5px; }
    .sheet { background: var(--sheet); border: 1px solid var(--rule); border-radius: 6px; padding: 18px; margin-bottom: 16px; }
    .controls { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; align-items: end; }
    label { display: block; font-family: var(--mono); font-size: 11px; text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }
    input, select { width: 100%; padding: 8px 10px; border: 1px solid var(--rule); border-radius: 4px; font-family: var(--mono); font-size: 13px; background: #FFF; }
    .btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
    button { border: 1px solid var(--rule); background: var(--sheet); color: var(--ink); padding: 7px 12px; border-radius: 4px; font-size: 12.5px; font-weight: 600; cursor: pointer; }
    button.primary { background: var(--navy); color: #FFF; border-color: var(--navy); }
    .split { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    @media (max-width: 820px) { .split { grid-template-columns: 1fr; } }
    .badge { display: inline-block; font-family: var(--mono); font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 3px; text-transform: uppercase; }
    .badge-ACTIVE { background: var(--green-bg); color: var(--green-ink); }
    .badge-SUPERSEDED, .badge-UNKNOWN { background: var(--red-bg); color: var(--red-ink); }
    .badge-INCOMPLETE { background: var(--amber-bg); color: var(--amber-ink); }
    .badge-EXEMPT { background: var(--blue-bg); color: var(--blue-ink); }
    .item { border-top: 1px solid var(--rule); padding: 10px 0; }
    .mono { font-family: var(--mono); font-size: 12px; }
    pre { background: #FAF9F6; border: 1px solid var(--rule); padding: 10px; border-radius: 4px; overflow-x: auto; font-family: var(--mono); font-size: 12px; margin-top: 8px; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="eyebrow">Relate by Neo4j • Deterministic FAA Airworthiness Directive Graph</div>
      <h1>STILL-IN-FORCE</h1>
      <p style="color:var(--muted);margin-top:4px;">Keyword RAG quotes the AD replaced two revisions ago. Multi-hop Relate supersession traversal tells you which directive binds today — or refuses with <code>INCOMPLETE</code> when logbook facts are missing.</p>
      <div class="disclaimer"><strong>Safety Notice:</strong> Demonstration prototype only — not certified FAA airworthiness advice; an authorized A&amp;P/IA mechanic must verify official FAA DRS and Federal Register records before aircraft sign-off.</div>
    </header>

    <div class="sheet">
      <div class="btn-row">
        <button class="primary" onclick="loadScenario('superseded')">1. Superseded Trap (2024-21-02 → 2026-04-11)</button>
        <button onclick="loadScenario('incomplete')">2. Missing Ship Date → INCOMPLETE Refusal</button>
        <button onclick="loadScenario('exempt')">3. Pre-Window Part → EXEMPT</button>
        <button onclick="loadScenario('unknown')">4. Out-of-Corpus Turboprop → UNKNOWN</button>
      </div>
      <div class="controls">
        <div><label>Engine Model</label><input id="qModel" placeholder="e.g. Lycoming O-360"></div>
        <div><label>Part Number (P/N)</label><input id="qPart" placeholder="e.g. LW-13923"></div>
        <div><label>Part Ship / Install Date</label><input id="qDate" placeholder="YYYY-MM-DD or blank"></div>
        <div><label>As-Of Audit Date</label><input id="qAsOf" value="2026-11-28"></div>
        <div><button class="primary" style="width:100%" onclick="runQuery()">Evaluate AD Status</button></div>
      </div>
      <div style="margin-top:10px;font-size:12px;color:var(--muted);">
        <span id="corpusStatus">Loading graph_seed.json...</span>
        • Optional local live engine: <label style="display:inline;text-transform:none;"><input type="checkbox" id="useLive" style="width:auto;"> Query <code>http://127.0.0.1:7474</code> (<code>make serve</code>)</label>
      </div>
    </div>

    <div class="split">
      <section class="sheet">
        <div class="eyebrow">Flat Text / Naive RAG Baseline</div>
        <h2 style="font-family:var(--serif);font-size:20px;color:var(--navy);margin:4px 0 10px;">Top Keyword Matches (Blind to Supersedes)</h2>
        <div id="ragPane"></div>
      </section>

      <section class="sheet">
        <div class="eyebrow">Relate .rl Property Graph + Safety Gate</div>
        <h2 style="font-family:var(--serif);font-size:20px;color:var(--navy);margin:4px 0 10px;">Deterministic Compliance Verdict</h2>
        <div id="graphPane"></div>
      </section>
    </div>
  </div>

  <script>
    let SEED = { ads: [], supersedes: [], part_rules: [] };

    function esc(s) {
      return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
    }

    fetch('./graph_seed.json')
      .then(r => r.json())
      .then(d => {
        SEED = d;
        document.getElementById('corpusStatus').textContent =
          `Loaded ${d.ads.length} AD nodes, ${d.supersedes.length} supersession/amend edges, ${d.part_rules.length} part cutoff rules.`;
        loadScenario('superseded');
      })
      .catch(err => {
        document.getElementById('corpusStatus').textContent = 'Run `make graph` to generate docs/graph_seed.json (' + err.message + ')';
      });

    function loadScenario(name) {
      const m = document.getElementById('qModel');
      const p = document.getElementById('qPart');
      const d = document.getElementById('qDate');
      const a = document.getElementById('qAsOf');
      if (name === 'superseded') { m.value = ''; p.value = 'LW-13923'; d.value = '2018-06-01'; a.value = '2026-11-28'; }
      else if (name === 'incomplete') { m.value = ''; p.value = 'LW-13923'; d.value = ''; a.value = '2026-11-28'; }
      else if (name === 'exempt') { m.value = ''; p.value = 'LW-13923'; d.value = '2005-01-01'; a.value = '2026-11-28'; }
      else if (name === 'unknown') { m.value = 'Pratt & Whitney PT6A-114A'; p.value = ''; d.value = ''; a.value = '2026-11-28'; }
      runQuery();
    }

    function runRagPreview(model, part) {
      const q = (model + ' ' + part).trim().toLowerCase().split(/\s+/).filter(Boolean);
      const scored = SEED.ads.filter(ad => ad.in_corpus !== false).map(ad => {
        const hay = (ad.number + ' ' + ad.title + ' ' + ad.summary + ' ' + (ad.models||[]).join(' ') + ' ' + (ad.parts||[]).join(' ')).toLowerCase();
        const hits = q.reduce((acc, tok) => acc + (hay.includes(tok) ? 1 : 0), 0);
        return { ad, hits };
      }).filter(x => x.hits > 0).sort((a,b) => b.hits - a.hits || (a.ad.effective < b.ad.effective ? -1 : 1)).slice(0, 4);

      if (!scored.length) return '<p class="mono">No keyword hits found (still guesses or stays silent).</p>';
      return scored.map(x => `
        <div class="item">
          <div class="mono"><strong>AD ${esc(x.ad.number)}</strong> • Effective ${esc(x.ad.effective)}</div>
          <div style="font-size:13px;color:var(--muted);">${esc(x.ad.title)}</div>
        </div>
      `).join('');
    }

    function evaluateGraphSeed(model, part, condDate, asOf) {
      const supMap = {};
      for (const e of SEED.supersedes) {
        if (e.rel === 'SUPERSEDES' || e.rel === 'RESCINDS') {
          (supMap[e.to_ad] = supMap[e.to_ad] || []).push(e.from_ad);
        }
      }
      const inCorpusModels = new Set();
      SEED.ads.forEach(a => (a.models || []).forEach(mm => inCorpusModels.add(mm.toLowerCase())));

      if (model && ![...inCorpusModels].some(mm => mm.includes(model.toLowerCase()))) {
        return { verdict: 'UNKNOWN', findings: [{ ad: null, reason: `Engine '${model}' is absent from the pinned Lycoming/Continental FAA AD corpus.` }] };
      }

      const active = SEED.ads.filter(ad => {
        if (ad.in_corpus === false || ad.effective > asOf) return false;
        const newer = (supMap[ad.number] || []).filter(nid => {
          const nad = SEED.ads.find(x => x.number === nid);
          return nad && nad.effective <= asOf;
        });
        if (newer.length) return false;
        if (model && !(ad.models || []).some(mm => mm.toLowerCase().includes(model.toLowerCase()))) return false;
        if (part && !(ad.parts || []).includes(part.toUpperCase())) return false;
        return true;
      });

      if (!active.length) {
        return { verdict: 'UNKNOWN', findings: [{ ad: null, reason: `No matching records found for inputs inside corpus.` }] };
      }

      const findings = [];
      let hasActive = false, hasIncomplete = false;
      for (const ad of active) {
        const rules = SEED.part_rules.filter(r => r.ad_number === ad.number && (!part || r.pn === part.toUpperCase()));
        let verdict = 'ACTIVE', reason = `Binding active AD as of ${asOf}.`;
        if (rules.length) {
          let matchedActive = false;
          for (const r of rules) {
            if (r.condition_field) {
              if (!condDate) {
                verdict = 'INCOMPLETE';
                hasIncomplete = true;
                reason = `Refused compliance judgment: missing '${r.condition_field}' for P/N ${r.pn} (window ${r.ship_date_start || ''}..${r.ship_date_end || r.cutoff_date || ''}).`;
                break;
              }
              if (r.ship_date_start && r.ship_date_end && (condDate < r.ship_date_start || condDate > r.ship_date_end)) {
                verdict = 'EXEMPT';
                reason = `Date ${condDate} falls outside affected range ${r.ship_date_start}..${r.ship_date_end}.`;
              } else {
                matchedActive = true;
              }
            } else {
              matchedActive = true;
            }
          }
          if (verdict !== 'INCOMPLETE' && matchedActive) {
            verdict = 'ACTIVE';
            hasActive = true;
          }
        } else {
          hasActive = true;
        }
        findings.push({ ad, verdict, reason });
      }
      const overall = hasActive ? 'ACTIVE' : (hasIncomplete ? 'INCOMPLETE' : 'EXEMPT');
      return { verdict: overall, findings };
    }

    async function runQuery() {
      const model = document.getElementById('qModel').value.trim();
      const part = document.getElementById('qPart').value.trim().toUpperCase();
      const condDate = document.getElementById('qDate').value.trim();
      const asOf = document.getElementById('qAsOf').value.trim() || '2026-11-28';

      document.getElementById('ragPane').innerHTML = runRagPreview(model, part);
      const res = evaluateGraphSeed(model, part, condDate, asOf);
      let html = `<div style="margin-bottom:10px;"><span class="badge badge-${esc(res.verdict)}">${esc(res.verdict)}</span></div>`;
      html += res.findings.map(f => f.ad ? `
        <div class="item">
          <div class="mono"><strong>AD ${esc(f.ad.number)}</strong> • Effective ${esc(f.ad.effective)}</div>
          <div>${esc(f.reason)}</div>
          <div class="mono" style="margin-top:4px;"><a href="${esc(f.ad.source_url)}" target="_blank">Federal Register Source →</a></div>
        </div>
      ` : `<div class="item">${esc(f.reason)}</div>`).join('');

      if (document.getElementById('useLive').checked) {
        try {
          const cypher = "MATCH (ad:AD) WHERE ad.effective <= date($asOf) AND NOT EXISTS { (n:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE n.effective <= date($asOf) } RETURN count(ad) AS active_count";
          const r = await fetch('http://127.0.0.1:7474/db/still_in_force/query/v2', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ statement: cypher, parameters: { asOf } })
          });
          const j = await r.json();
          html += `<pre>Live Relate HTTP v2: ${esc(JSON.stringify(j))}</pre>`;
        } catch (e) {
          html += `<pre>Live Relate HTTP unavailable (${esc(e.message)}). Run: make serve</pre>`;
        }
      }
      document.getElementById('graphPane').innerHTML = html;
    }
  </script>
</body>
</html>
```

Write `README.md`:
```markdown
# STILL-IN-FORCE

> **Safety Notice:** Demonstration prototype only — not certified FAA airworthiness advice; an authorized A&P/IA mechanic must verify official FAA Dynamic Regulatory System (DRS) and Federal Register records before aircraft sign-off.

**Which FAA Airworthiness Directive binds *this* engine and part today?**  
Vector/keyword RAG retrieves superseded directives because newer FAA ADs repeat the exact engine models and component vocabulary of replaced rules. `STILL-IN-FORCE` models Lycoming and Continental piston-engine FAA ADs from the Federal Register API into a single offline **Relate by Neo4j** `.rl` graph bundle (`data/still_in_force.rl`) with explicit **`INCOMPLETE`** and **`UNKNOWN`** epistemic safety refusals.

## Relate Storage Mode & Why

- **Mode Used:** **Single-file `.rl` bundle (`data/still_in_force.rl`)**
- **Why `.rl` fits:** General-aviation maintenance laptops in hangars frequently work offline and require one immutable, copy-verified capsule containing both the property graph and fulltext index — zero daemon overhead and zero file drift, mountable immediately via `relate query -d data/still_in_force.rl` or `relate serve --mcp stdio -d data/still_in_force.rl`.

## Architecture & Property Graph Schema

- **Nodes:** `:AD`, `:EngineModel`, `:ServiceBulletin`, `:Part`, `:AMOC`
- **Relationships (every edge carries `source_url` and `evidence_clause`):**
  - `(:AD)-[:SUPERSEDES|AMENDS|RESCINDS]->(:AD)`
  - `(:AD)-[:APPLIES_TO]->(:EngineModel)`
  - `(:AD)-[:MANDATES]->(:ServiceBulletin)-[:CALLS_OUT {condition_field, cutoff_date, ship_date_start, ship_date_end}]->(:Part)`
  - `(:AD)-[:ALLOWS]->(:AMOC)`
- **5 Epistemic Verdicts:** `ACTIVE`, `SUPERSEDED`, `EXEMPT`, `INCOMPLETE` (when conditional dates/serials are omitted), `UNKNOWN` (when model/part is outside the pinned corpus).

## Quickstart (Reproducible)

1. Install Relate v1.4.0 CLI (`curl -sSfL https://relatedb.ai/install.sh | bash`).
2. Inspect the committed store or run a compliance check immediately:
   ```bash
   PYTHONPATH=src python3 -m still_in_force info
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923 --shipped-at 2018-06-01
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923   # emits INCOMPLETE refusal
   PYTHONPATH=src python3 -m still_in_force trace --ad 2026-04-11
   ```
3. Expose the exact graph to any AI agent over MCP:
   ```bash
   relate serve --database data/still_in_force.rl --mcp stdio
   ```
4. Rebuild deterministically from raw Federal Register XML & run tests/benchmarks:
   ```bash
   make fetch && make graph && make test && make eval
   ```
```

- [ ] **Step 4: Run all tests (`make test`) to verify green suite and commit Task 8**

Run: `PYTHONPATH=src python3 -m pytest -v`  
Expected: PASS (all unit + Cypher + epistemic + eval + CLI + docs bundle tests green).

Commit:
```bash
git add docs/index.html README.md tests/test_docs_bundle.py
git commit -m "feat: add editorial light-mode browser explorer and judge README"
```

---

### Execution Verification Checklist (After Task 8)
- Run `make fetch && make audit && make graph && make eval` against the live Federal Register API for Lycoming + Continental piston-engine ADs.
- Manually inspect `data/gate_g1_sample50.json` (**Gate G1 >= 90%** verification) and refine parser rules if any systematic miss occurs.
- Paste the measured `eval/results.json` numbers and `.rl` file size verbatim into `README.md`.
- Verify `relate serve --database data/still_in_force.rl --mcp stdio` and `docs/index.html` in Safari before Devpost recording.
