# STILL-IN-FORCE — Architectural Design Specification

**Date:** 2026-11-28  
**Project:** `still-in-force` (Relate by Neo4j Hackathon Entry)  
**Target Cutoff:** Submission by **Dec 10, 2026 @ 21:00 IST** (official deadline Dec 11 @ 18:00 PST / Dec 12 @ 07:30 IST)  
**Safety Disclaimer Requirement:** Demonstration prototype for deterministic regulatory-graph evaluation only — **not** certified FAA airworthiness advice; an authorized A&P/IA mechanic must verify official FAA Dynamic Regulatory System (DRS) and Federal Register records before aircraft sign-off.

---

## 1. Problem Definition ("The Definition Gap")

General-aviation mechanics, Inspectors with Authorization (IA), and Part 145 repair stations must comply with FAA Airworthiness Directives (ADs), which are legally binding under 14 CFR Part 39. AD compliance is **not** a document-retrieval problem; it is a **point-in-time supersession and conditional-applicability traversal problem**:

1. **Vector/BM25 RAG fails by design:** When AD `2026-22-13` supersedes AD `2015-19-07` (which itself superseded `2011-26-04`), the newer directive repeats the engine models (`Lycoming O-360`, `IO-540`, etc.), component nouns, and preamble background of the replaced ADs. Semantic similarity ranks replaced directives alongside or above active ones, surfacing obsolete inspection intervals or exempt serial cutoffs.
2. **Silence on missing aircraft facts is dangerous:** Real FAA ADs routinely hinge on logbook state (e.g., `AD 2026-22-13` mandates `Lycoming MSB 667A` on connecting rod piston pin `P/N LW-13445` *unless* installed before `2021-01-07`, or conditionally based on engine serial number / hours since overhaul). If an operator omits `pin_installed_at`, returning either `"COMPLIANT"` or `"EXEMPT"` is wrong — the only defensible output is an explicit **`INCOMPLETE`** verdict naming the exact missing fact and the source AD clause.

`STILL-IN-FORCE` solves this by modeling the FAA Federal Register AD corpus as a deterministic **Relate property graph** (`.rl` hangar capsule) where AI or CLI callers can query, and **deterministic Cypher rules decide** (`ACTIVE`, `SUPERSEDED`, `EXEMPT`, `INCOMPLETE`, or `UNKNOWN`).

---

## 2. Corpus Scope & Deterministic Ingestion Pipeline (`make graph`)

### 2.1 Authorized Open Dataset
* **Source:** U.S. Federal Register public API (`https://www.federalregister.gov/api/v1/documents.json` + `full_text_xml_url`, US government public-domain work under 17 U.S.C. § 105).
* **Scope Boundary:** All FAA Airworthiness Directives matching piston-engine manufacturers **`Lycoming`** and **`Continental`** (~400–500 AD documents). This boundary is tight enough to yield crisp supersession chains and Service Bulletin references while fitting comfortably inside a `< 15 MB` `.rl` store.
* **Snapshot Pinning:** Raw API index JSON and XML files are cached locally under `data/raw/` with an immutable manifest (`data/raw/manifest.json` storing `fetched_at`, SHA-256 digests, and document count). `make graph` builds deterministically from the pinned raw snapshot (`make fetch` refreshes raw files intentionally).

### 2.2 Ingestion Architecture (`src/still_in_force/ingest/`)
Broken into small single-purpose modules:
1. `fetch.py` — Polite, cached Federal Register downloader (rate-limited with exponential backoff on 429/503; stores JSON + XML in `data/raw/`).
2. `parser.py` — Deterministic XML parser (regex + XML element rules over Federal Register `RULE`/`PREAMB` structure, no unverified LLM hallucination on primary edges). Extracts:
   * AD number normalized to `YYYY-NN-NN` (including amendment suffixes if present), Federal Register document number, `effective_date`, `publication_date`, `docket_id`, `cfr_amendment`, `source_url`, title, and body excerpt.
   * `SUPERSEDES`, `AMENDS`, and `RESCINDS` references parsed from `<SUM>`, `<DATES>`, and `14 CFR Part 39` amendatory instruction paragraphs, storing the matched sentence (`evidence_clause`) and `source_url` on every edge.
   * Normalized `EngineModel` identifiers (e.g., `Lycoming O-320`, `Lycoming O-360`, `Lycoming IO-540`, `Continental IO-550`, `Continental O-470`, family series).
   * `ServiceBulletin` callouts (`Lycoming MSB 667A`, `Continental SB...`, revision markers).
   * Component `Part` numbers (`P/N LW-13445`, etc.) and conditional applicability triggers (`cutoff_date`, `condition_field` such as `installed_at`, `serial_number`, `hours_since_overhaul`, and structured `rule_kind`).
   * `AMOC` (Alternative Method of Compliance) office/notice references where explicitly linked.
3. `build_graph.py` — Generates deterministic Cypher statements (`CREATE`/`MERGE` batched cleanly) into a fresh staging store `data/still_in_force.rl` via `relate query -d data/still_in_force.rl`, applies indexes (`AD.number`, `EngineModel.name`, `ServiceBulletin.id`, `Part.pn`, `FULLTEXT INDEX` on AD title/summary/body), and exports `docs/graph_seed.json` (plus `data/eval_corpus.jsonl` for the RAG baseline) from the built `.rl` store.

### 2.3 Gate G1 Extraction Quality Bar (Due Dec 1)
* Manually audit a stratified random sample of **50 parsed ADs** (`tests/fixtures/audit_sample_50.json`).
* **Pass Criteria:** `>= 90%` precision/recall on `(AD -> SUPERSEDES -> AD)`, `(AD -> APPLIES_TO -> EngineModel)`, and `(AD -> MANDATES -> ServiceBulletin)`. Every relationship must carry non-empty `source_url` and `evidence_clause`.

---

## 3. Relate Storage Mode & Property Graph Schema

### 3.1 Relate Mode Choice & Justification (Mandatory Devpost Rule)
* **Selected Mode:** **Single-file `.rl` bundle** (`data/still_in_force.rl`).
* **Why `.rl` fits this domain better than `:memory:` or directory-split storage:** Aircraft maintenance laptops in hangars and FBOs frequently operate offline or behind restrictive shop networks and need a single immutable, copy-verified artifact (`still_in_force.rl`, `< 15 MB`) containing both the graph and fulltext index — zero runtime server setup, zero multi-file drift, directly mountable by `relate query -d data/still_in_force.rl` and `relate serve --mcp stdio -d data/still_in_force.rl`.

### 3.2 Node Labels & Properties
* `(:AD { number, fr_doc_num, effective, published, status_raw, title, summary, body_snippet, source_url, incomplete_condition, missing_field_hint })`
  * `effective` stored as Relate `date('YYYY-MM-DD')` for native temporal comparisons.
* `(:EngineModel { name, manufacturer, family })`
* `(:ServiceBulletin { id, issuer, number, revision, title, source_url })`
* `(:Part { pn, description })`
* `(:AMOC { ref, approving_office, notes })`

### 3.3 Relationship Types & Properties
* `(:AD)-[:SUPERSEDES { evidence_clause, source_url }]->(:AD)`
* `(:AD)-[:AMENDS { evidence_clause, source_url }]->(:AD)`
* `(:AD)-[:RESCINDS { evidence_clause, source_url }]->(:AD)`
* `(:AD)-[:APPLIES_TO { applicability_scope, source_url }]->(:EngineModel)`
* `(:AD)-[:MANDATES { action_kind, interval_spec, evidence_clause, source_url }]->(:ServiceBulletin)`
* `(:ServiceBulletin)-[:CALLS_OUT { pn_role, condition_field, cutoff_date, comparator, source_url }]->(:Part)`
* `(:AD)-[:ALLOWS { evidence_clause, source_url }]->(:AMOC)`

### 3.4 Indexes (Verified on Relate v1.4.0)
```cypher
CREATE INDEX ad_number_idx IF NOT EXISTS FOR (a:AD) ON (a.number);
CREATE INDEX model_name_idx IF NOT EXISTS FOR (m:EngineModel) ON (m.name);
CREATE INDEX sb_id_idx IF NOT EXISTS FOR (s:ServiceBulletin) ON (s.id);
CREATE INDEX part_pn_idx IF NOT EXISTS FOR (p:Part) ON (p.pn);
CREATE FULLTEXT INDEX ad_text_ft IF NOT EXISTS FOR (a:AD) ON EACH [a.title, a.summary, a.body_snippet];
```

---

## 4. Core Query Contract & Epistemic Safety State (`INCOMPLETE` / `UNKNOWN`)

All production queries run in plain, portable openCypher verified against `Relate v1.4.0` (`--mode envelope` returning `{columns, columnTypes, rows, truncated, timings}`).

### 4.1 Five Verdict States
Every user/agent compliance check resolves to an explicit enum verdict backed by graph proof paths:
1. **`ACTIVE`** — Matches model/part, `ad.effective <= date($asOf)`, no active superseding or rescinding chain (`NOT EXISTS { (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) }`), any active `[:AMENDS]` edges from newer ADs are surfaced in an `amended_by` list alongside the verdict, and all required conditional parameters were supplied and triggered applicability.
2. **`SUPERSEDED`** — Directive existed on or before `$asOf`, but a valid `[:SUPERSEDES*1..6]` chain reaches a newer effective AD (`active_replacement` returned alongside full chain).
3. **`EXEMPT`** — Active AD/SB rule contains a date/serial/part condition that was explicitly evaluated using caller-supplied logbook data and proven outside applicability (e.g., `date($installedAt) < date('2021-01-07')`).
4. **`INCOMPLETE`** — Active AD/SB carries a conditional rule (`condition_field` non-null) and the caller supplied `null` or omitted that aircraft fact (`$installedAt IS NULL`, etc.). Returns the missing parameter name, triggering AD, SB, P/N, and `source_url` — **never guesses compliant**.
5. **`UNKNOWN`** — Queried `EngineModel`, `AD`, or `Part` is absent from the pinned corpus snapshot (out-of-corpus airframe/turbine/avionics or unrecognized part number), returning explicit corpus coverage metadata (`Lycoming/Continental FAA ADs only`) rather than returning empty silence that mimics `"no ADs apply"`.

---

## 5. Evaluation Design (Proving Graph Superiority Over Fair RAG)

### 5.1 Pre-Registered Held-Out Gold Benchmark (`eval/gold_questions.json`)
Written **before** tuning parser heuristics or queries, containing **30 test questions** across 4 categories:
1. **Supersession Traps (10 questions):** Queries phrased using legacy AD vocabulary/intervals where flat retrieval returns the replaced AD. Expects exact `activeAD` + full superseded ancestor set.
2. **Multi-Hop SB → Part → Cutoff Chains (8 questions):** 3–5 hop questions joining EngineModel ← AD → ServiceBulletin → Part (`cutoff_date` / `AMOC`).
3. **As-Of Historical Compliance (6 questions):** Same engine queried at two different dates (`$asOf` before vs. after superseding effective date), testing point-in-time accuracy.
4. **Epistemic Refusal Cases (6 questions):** Missing install date / missing serial number (`INCOMPLETE`) and out-of-scope turbine/Cessna airframe queries (`UNKNOWN`).

### 5.2 Fair RAG Baseline (`src/still_in_force/eval/rag_baseline.py`)
* Runs over the **exact same pinned Federal Register AD corpus** (`data/eval_corpus.jsonl`), chunked cleanly at AD-section granularity (`top_k = 5`).
* Supports two transparent, reproducible baseline scorers (no cherry-picking):
  1. **BM25 / TF-IDF + Relate Fulltext (`top_k=5`)** — zero external API dependency so any judge reproduces numbers deterministically in seconds (`make eval`).
  2. **Optional Dense Embedding (`sentence-transformers` / API embedder, `top_k=5`)** when available, using the identical prompt template asking the baseline to identify active vs. superseded directives and abstain when aircraft logbook dates are missing.
* Outputs structured comparison metrics (`accuracy_overall`, per-category accuracy, `false_active_on_superseded_rate`, `unsafe_guess_on_incomplete_rate`) to `eval/results.json` and formatted Markdown tables for `README.md`.

---

## 6. Judge-Facing Surfaces (Hybrid Architecture)

### 6.1 Python CLI + Relate Engine Driver (`src/still_in_force/cli.py`)
Clean commands runnable immediately after cloning + installing `relate`:
* `python -m still_in_force check --model "Lycoming O-360" --as-of 2026-11-28`
* `python -m still_in_force check --model "Lycoming O-360" --part LW-13445 --installed-at 2020-05-01` (`EXEMPT`)
* `python -m still_in_force check --model "Lycoming O-360" --part LW-13445` (`INCOMPLETE`)
* `python -m still_in_force trace --ad 2026-22-13` (prints full supersession ancestry + SBs + Parts + Federal Register URLs)
* `python -m still_in_force compare --question-id Q01` (side-by-side RAG top-5 chunks vs. Relate graph proof path)

### 6.2 Native Relate MCP & Local HTTP Bridge
* Documented 1-line MCP launch for Claude Desktop / Cursor / Antigravity:
  ```bash
  relate serve --database data/still_in_force.rl --mcp stdio
  ```
* Plus optional read-only HTTP bridge for live browser queries:
  ```bash
  relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"
  ```

### 6.3 Static GitHub Pages Interactive Explorer (`docs/index.html`)
* Follows an **aviation maintenance logbook / technical editorial light UI** (`#F7F6F2` paper, `#FFFFFF` inspection cards, `#002B43` FAA/Relate navy, crisp monospace AD numbers and status tags — zero AI-slop dark/neon clutter).
* Loads `docs/graph_seed.json` (exported directly from `data/still_in_force.rl` during `make graph`) so judges experience a **zero-install 5-second demo** on GitHub Pages:
  * Pick pre-loaded scenarios (e.g., *O-360 Active AD Check*, *2015 Superseded Trap*, *LW-13445 Missing Install Date -> `INCOMPLETE`*, *Point-in-Time As-Of Slider*), or search any of the 400+ parsed ADs/Models/Parts.
  * Displays side-by-side comparison: **Flat RAG Top-5 Hit (Confidently Wrong / Stale AD)** vs. **Relate 4-Hop Graph Traversal + Proof Path**.
  * Optional `"Live Relate Server (127.0.0.1:7474)"` switch executing real Cypher against `relate serve` HTTP Query API v2 (`POST /db/still_in_force/query/v2`) when running locally.

---

## 7. Standalone Repository Layout (`ClearProp`)

```text
still-in-force/
├── Makefile                        # make fetch | make graph | make test | make eval | make serve
├── README.md                       # FAA disclaimer, .rl mode justification, benchmark table, reproducible quickstart
├── pyproject.toml                  # Clean Python 3.11+ package metadata (pytest)
├── data/
│   ├── raw/                        # Pinned Federal Register JSON/XML cache + manifest.json (gitignored large raw XML if >35MB or compact gzipped)
│   └── still_in_force.rl           # Committed Relate v1.4.0 store (< 15 MB)
├── docs/
│   ├── superpowers/specs/          # Design specifications
│   ├── index.html                  # Editorial GitHub Pages static demo (zero install)
│   └── graph_seed.json             # Deterministic UI snapshot exported from still_in_force.rl
├── eval/
│   ├── gold_questions.json         # 30 pre-registered evaluation questions + ground truth
│   └── results.json                # Reproducible Relate vs. RAG baseline metrics
├── src/still_in_force/
│   ├── __init__.py
│   ├── __main__.py
│   ├── relate_client.py            # Subprocess Relate --mode envelope + parameterized Cypher runner
│   ├── cli.py                      # check / trace / compare / info CLI commands
│   ├── ingest/
│   │   ├── fetch.py                # Federal Register API + XML downloader
│   │   ├── parser.py               # Deterministic XML/regex extractor with provenance clauses
│   │   └── build_graph.py          # Populates still_in_force.rl, indexes, exports graph_seed.json
│   └── eval/
│       ├── rag_baseline.py         # Fair top-k=5 BM25/Fulltext + optional dense baseline
│       └── run_eval.py             # Evaluates Relate vs. Baseline across all 30 gold questions
└── tests/
    ├── test_parser.py              # Unit tests against real Federal Register XML fixtures
    ├── test_graph_queries.py       # Integration tests running Cypher on ephemeral :memory: / test .rl
    └── test_epistemic_states.py    # Regression tests verifying INCOMPLETE / UNKNOWN / EXEMPT / SUPERSEDED
```

---

## 8. Milestones & Risk Controls

| Date | Milestone | Gate / Verification |
|---|---|---|
| **Nov 28** | Spec approved + repo initialized + 30 gold questions drafted (`eval/gold_questions.json`) | Spec committed; zero code written before spec sign-off |
| **Nov 29–30** | Pull full Lycoming + Continental corpus via Federal Register API & build `parser.py` + `build_graph.py` | Hand-audit 50 random ADs (**Gate G1: >= 90% extraction accuracy**) |
| **Dec 1–2** | Finalize deterministic `make graph` producing `data/still_in_force.rl` + unit/Cypher test suite | All `pytest` suites green; `.rl` store `< 50 MB` |
| **Dec 3–4** | Build CLI (`check`, `trace`, `compare`) + RAG baseline + `make eval` benchmark numbers | Reproducible 30-question table generated & audited |
| **Dec 5–6** | Build editorial light-mode `docs/index.html` + GitHub Pages deployment + test MCP stdio (`relate serve --mcp stdio`) | Clean browser test + live `relate serve` test |
| **Dec 7** | Feature freeze + clean-clone verification (`git clone` into fresh directory & run `make test && make eval`) | Fresh clone reproduces README instructions verbatim |
| **Dec 8–9** | Record 100-second 3-beat demo video + finalize README + verify GitHub `relate` topic tag | Video <= 120s showing wrong LLM -> graph flip -> clean terminal run |
| **Dec 10, 21:00 IST** | Submit to Devpost (~35h buffer before Dec 12 07:30 IST cutoff) | All 4 Devpost deliverables verified |
