# STILL-IN-FORCE

> **Safety Notice:** Demonstration prototype only — not certified FAA airworthiness advice; verify official FAA DRS and Federal Register records before aircraft sign-off.

**Which FAA Airworthiness Directive binds *this* engine and part today?**  
Vector and keyword RAG retrieve superseded directives because newer FAA ADs repeat the exact engine models and component vocabulary of replaced rules. `STILL-IN-FORCE` models Lycoming and Continental piston-engine FAA ADs from the Federal Register API into a single offline **Relate by Neo4j** `.rl` graph bundle (`data/still_in_force.rl`) with deterministic **`INCOMPLETE`** and **`UNKNOWN`** epistemic safety refusals.

## Relate Storage Mode & Why

- **Mode Used:** **Single-file `.rl` bundle (`data/still_in_force.rl`)**
- **Why `.rl` fits offline hangar & FBO use:** General-aviation maintenance laptops in hangars and FBOs frequently operate without reliable internet connectivity and require one immutable, copy-verified capsule containing both the property graph and fulltext index — zero daemon overhead and zero file drift, immediately queryable via `relate query --database data/still_in_force.rl`, `relate serve --database data/still_in_force.rl --mcp stdio`, or `relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"`.

## Architecture & Property Graph Schema

- **Nodes:** `:AD`, `:EngineModel`, `:ServiceBulletin`, `:Part`, `:AMOC`
- **Relationships (every edge carries `source_url` and `evidence_clause`):**
  - `(:AD)-[:SUPERSEDES|AMENDS|RESCINDS]->(:AD)`
  - `(:AD)-[:APPLIES_TO]->(:EngineModel)`
  - `(:AD)-[:MANDATES]->(:ServiceBulletin)-[:CALLS_OUT {condition_field, cutoff_date, comparator, ship_date_start, ship_date_end}]->(:Part)`
  - `(:AD)-[:ALLOWS]->(:AMOC)`
- **5 Epistemic Verdicts:**
  - `ACTIVE`: Effective as of `as_of`, not superseded/rescinded within `1..6` hops, and satisfied by available part/date facts.
  - `SUPERSEDED`: Replaced or rescinded by a newer AD effective on or before `as_of`.
  - `EXEMPT`: Out of scope for the queried engine/part, not yet effective as of `as_of`, or outside the affected date cutoff/window.
  - `INCOMPLETE`: Refuses to guess when required applicability metadata (`shipped_at`, `installed_at`, or `serial_number`) is omitted.
  - `UNKNOWN`: Refuses to extrapolate when the queried AD, engine model, or part number is absent from the pinned corpus.

## Quickstart (Reproducible)

### Prerequisites & API Keys
- **Relate CLI:** **Relate v1.4.0** (`curl -sSfL https://relatedb.ai/install.sh | bash`)
- **Python:** `Python >= 3.11` (`pytest` required to run the test suite)
- **No API Keys Required:** `STILL-IN-FORCE` runs 100% deterministically and offline against the committed `.rl` store (`data/still_in_force.rl`) with **no LLM or paid API keys required**.

1. Verify **Relate v1.4.0** is installed:
   ```bash
   relate --version
   ```
2. Build the offline `.rl` graph bundle and UI seed from Federal Register XML, then run the test suite and 30-question benchmark:
   ```bash
   make fetch && make audit && make graph
   pytest -v
   make eval
   ```
3. Run deterministic compliance checks and provenance traces from the Python CLI:
   ```bash
   PYTHONPATH=src python3 -m still_in_force info
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923 --shipped-at 2018-06-01
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923   # emits INCOMPLETE refusal
   PYTHONPATH=src python3 -m still_in_force trace --ad 2026-04-11
   PYTHONPATH=src python3 -m still_in_force compare --question-id Q01
   ```
4. Expose the exact `.rl` store over MCP stdio or local HTTP v2 (`Relate v1.4.0`):
   ```bash
   relate serve --database data/still_in_force.rl --mcp stdio
   relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"
   ```
5. Open the zero-install editorial explorer in `docs/index.html` (reads `docs/graph_seed.json`, with an optional toggle to query the live local `http://127.0.0.1:7474/db/still_in_force/query/v2` endpoint started by `make serve`).

## Committed Store & Measured Benchmark Results

- **Pinned Federal Register Snapshot:** `213` raw documents fetched (`92` purified Lycoming/Continental piston-engine ADs parsed -> `110` `:AD` nodes including referenced legacy ADs, `39` `:SUPERSEDES` edges, `79` `:EngineModel` nodes, `73` `:Part` nodes)
- **Committed Bundle (`data/still_in_force.rl`):** `401,408` bytes (~`392 KB`, single offline capsule)
- **Gate G1 Extraction Audit (`50`-AD stratified sample in `tests/fixtures/audit_sample_50.json`):** `48/50` (`96.0%`) verified extraction & provenance checks (`>= 90%` threshold)
- **Safety Rates (Spec §5.2):**
  - `false_active_on_superseded_rate`: Relate **0.0%** (`0/12`) vs. BM25 RAG **50.0%** (`6/12`)
  - `unsafe_guess_on_incomplete_rate`: Relate **0.0%** (`0/3`) vs. BM25 RAG **100.0%** (`3/3`)

The 30-question gold benchmark in `eval/gold_questions.json` evaluates four failure classes against a fair `top_k=5` Okapi BM25 baseline (`k1=1.5, b=0.75`) over the identical in-corpus document set (`data/eval_corpus.jsonl`):

| Category | Questions | Relate Graph Accuracy | BM25 RAG (`top_k=5`) Accuracy |
|---|---:|---:|---:|
| **Supersession traps** (`Q01`–`Q10`) | 10 | **10/10 (100.0%)** | 6/10 (60.0%) |
| **Multi-hop SB / Part cutoff windows** (`Q11`–`Q18`) | 8 | **8/8 (100.0%)** | 0/8 (0.0%) |
| **Point-in-time `as_of` historical audits** (`Q19`–`Q24`) | 6 | **6/6 (100.0%)** | 1/6 (16.7%) |
| **Epistemic refusals (`INCOMPLETE` & `UNKNOWN`)** (`Q25`–`Q30`) | 6 | **6/6 (100.0%)** | 0/6 (0.0%) |
| **Overall** | **30** | **30/30 (100.0%)** | **7/30 (23.3%)** |

Re-run `make eval` (generates `eval/results.json`) or inspect individual comparisons with `PYTHONPATH=src python3 -m still_in_force compare --question-id Q01`.

## Relate Capabilities, Third-Party Tools & AI Tools Used

- **Relate by Neo4j (`v1.4.0`) Capabilities:**
  - Single-file `.rl` bundle storage (`data/still_in_force.rl`) for offline hangar/FBO portability
  - Cypher 25 variable-length path traversals (`[:SUPERSEDES|AMENDS|RESCINDS*1..6]`) and parameterized queries via `relate query --mode envelope`
  - Model Context Protocol server (`relate serve --database data/still_in_force.rl --mcp stdio`)
  - Local HTTP v2 endpoint (`relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"`)
- **Third-Party Tools & Data Sources:**
  - **Federal Register Public API & XML Corpus** (U.S. FAA Airworthiness Directives)
  - **Python 3.11+ Standard Library** (`xml.etree.ElementTree`, `urllib`, `json`, `subprocess`, `argparse`), **`pytest`** for unit/integration testing, and an in-repo **Okapi BM25 (`k1=1.5, b=0.75`)** baseline for benchmark comparison
  - **Zero-dependency static HTML/CSS/JS** editorial explorer (`docs/index.html` + `docs/graph_seed.json`)
- **AI Tools Used:**
  - AI coding assistants (Claude and Gemini via Antigravity) were used during development for parser edge-case analysis, test scaffolding, and documentation review. All AD parsing, Cypher queries, epistemic refusal logic, Gate G1 checks, and benchmark scores are deterministic and verified by `pytest -v` (55/55) and `make eval` (30/30).

## Prior Work & Contest Period Disclosure

- All code, tests, evaluation fixtures, and the committed `.rl` graph bundle in this repository were built during the **Relate by Neo4j Hackathon** Contest Period (November 11 – December 11, 2026).
- No prior personal codebase was reused. External inputs consist solely of public Federal Register API XML documents, Relate CLI (`v1.4.0`), and `pytest`.
