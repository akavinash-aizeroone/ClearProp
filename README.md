# STILL-IN-FORCE

> **Safety Notice:** Demonstration prototype only — not certified FAA airworthiness advice; verify official FAA DRS and Federal Register records before aircraft sign-off.

**Which FAA & EASA Airworthiness Directive binds *this* aircraft, engine, and part *today* — or on any historical date?**  
Flat keyword, TF-IDF, and even 4096-D neural embedding RAG retrieve **superseded directives** because newer FAA Airworthiness Directives repeat the exact engine models and part numbers of the rules they replace.

`STILL-IN-FORCE` compiles **256 parsed FAA Federal Register piston-engine ADs**, **296 EASA piston/propeller ADs & SIBs**, **53 canonical GA airframe-to-engine links**, and **1,783,149 FAA Service Difficulty Report (SDR) + 333,750 Transport Canada CADORS rows** into a single **1,000 KB (~1.0 MB) offline Relate by Neo4j `.rl` graph capsule** (`data/still_in_force.rl`) — and runs **100% client-side in the browser via `@relate/relate-wasm@1.6.0`** with deterministic **`INCOMPLETE`** and **`UNKNOWN`** epistemic safety refusals.

## Relate Storage Modes & Why

1. **Single-File `.rl` Bundle (`data/still_in_force.rl`, 1,024,000 bytes / ~1.0 MB):**
   General-aviation maintenance laptops in hangars and FBOs frequently operate offline and require one immutable, copy-verified capsule containing both the property graph and native Lucene fulltext indexes (`ad_text_ft`, `easa_text_ft`) — zero daemon overhead and zero file drift.
2. **In-Browser WebAssembly (`@relate/relate-wasm@1.6.0` in `docs/relate-worker.js`):**
   Static GitHub Pages boots an in-memory `RelateDb()` inside a dedicated Web Worker in ~335 ms from `docs/graph_seed.json`, executing identical openCypher 25 traversals and `CALL db.index.fulltext.queryNodes(...)` queries locally in ~140 ms with zero backend servers.

## Property Graph Schema

```mermaid
flowchart LR
  AC["AircraftType (53)"] -->|POWERED_BY| EM["EngineModel (447)"]
  AD["AD (295)"] -->|APPLIES_TO| EM
  AD -->|SUPERSEDES / RESCINDS / AMENDS 134| AD
  AD -->|MANDATES| SB["ServiceBulletin"]
  SB -->|CALLS_OUT| PT["Part (918)"]
  AD -->|ALLOWS| AM["AMOC"]
  EA["AuthorityDirective EASA (296)"] -->|MIRRORS| AD
  EA -->|APPLIES_TO| EM
  DS["DefectSignal SDR/CADORS (67)"] -->|CORROBORATES| AD
```

- **5 Deterministic Epistemic Verdicts:**
  - `ACTIVE`: Effective as of `as_of`, not superseded/rescinded within `1..6` hops, and satisfied by available part/date/serial facts.
  - `SUPERSEDED`: Replaced or rescinded by a newer AD effective on or before `as_of`.
  - `EXEMPT`: Out of scope for the queried engine/part, not yet effective as of `as_of`, or outside affected manufacture/install dates or serial ranges.
  - `INCOMPLETE`: Refuses to guess when required applicability metadata (`shipped_at`, `installed_at`, or `serial_number`) is omitted.
  - `UNKNOWN`: Refuses to extrapolate when the queried AD, aircraft, engine model, or part number is absent from the pinned corpus.

## Quickstart (Reproducible)

### Prerequisites
- **Relate CLI:** **Relate v1.4.0** (`curl -sSfL https://relatedb.ai/install.sh | bash`)
- **Python:** `Python >= 3.11` (`pytest` required for the test suite)
- **No API Keys Required:** Runs 100% deterministically and offline against `data/still_in_force.rl` and `docs/vendor/relate-wasm/` with no paid API keys required.

1. **Verify Relate & run the full 75-test + 55-question eval + Gate G1 audit:**
   ```bash
   relate --version
   make test && make eval && make audit
   ```
2. **Run deterministic CLI checks, airframe resolution, fulltext search, and EASA cross-checks:**
   ```bash
   PYTHONPATH=src python3 -m still_in_force info
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923 --shipped-at 2018-06-01
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923                    # emits INCOMPLETE refusal
   PYTHONPATH=src python3 -m still_in_force check --aircraft "Diamond DA42" --installed-at 2025-01-01 --serial-number 12345
   PYTHONPATH=src python3 -m still_in_force search "connecting rod"                  # fulltext + supersession filter
   PYTHONPATH=src python3 -m still_in_force easa --model "Lycoming O-360"
   PYTHONPATH=src python3 -m still_in_force trace --ad 2026-04-11
   PYTHONPATH=src python3 -m still_in_force compare --question-id Q01
   ```
3. **Expose the `.rl` bundle via MCP stdio (domain MCP or native Relate MCP) & local HTTP v2:**
   ```bash
   make serve-mcp
   relate serve --database data/still_in_force.rl --mcp stdio
   relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"
   ```
4. **Launch the zero-install Relate WASM web app (`docs/index.html`):**
   ```bash
   python3 -m http.server 8080 -d docs
   # Open http://localhost:8080/ (runs @relate/relate-wasm@1.6.0 in-browser; optional HTTP 7474 live toggle)
   ```

## Measured Corpus & 55-Question Gold Benchmark

- **Committed Store (`data/still_in_force.rl`, 1,024,000 bytes / ~1.0 MB):** `256` parsed FAA ADs (`295` `:AD` nodes including pre-1994/Emergency stubs), `134` `:SUPERSEDES|RESCINDS|AMENDS` edges, `447` `:EngineModel` nodes, `918` `:Part` nodes, `296` EASA `:AuthorityDirective` nodes, `53` `:AircraftType` nodes, and `67` `:DefectSignal` nodes.
- **Gate G1 Extraction Audit (`tests/fixtures/audit_sample_50.json`):** `50/50` (`100.0%`) verified extraction & provenance checks.
- **Unit & Integration Test Suite (`make test`):** `75/75` tests passing, covering parser, graph queries, epistemic refusals, adversarial regressions, multi-authority/fulltext/MCP, docs WASM/JS parity, and benchmark harness.

### 6-System Benchmark (`eval/gold_questions.json`, 55 Questions)

| Engine / Baseline | Accuracy | False-Active on Superseded | Unsafe Guess on Incomplete |
|---|---:|---:|---:|
| **Relate Temporal-Provenance Graph** | **55/55 (100.0%)** | **0.0%** | **0.0%** |
| NVIDIA NIM Dense + LLM Reader (`nemotron-3.5-embed-8b` + `nemotron-3.5-bolt-e4b`) | 18/55 (32.7%) | 39.1% | 50.0% |
| Okapi BM25 Sparse RAG (`k1=1.5, b=0.75`, `top_k=5`) | 17/55 (30.9%) | 51.9% | 100.0% |
| Hybrid RRF (`BM25 + TF-IDF`, `k=60`, `top_k=5`) | 15/55 (27.3%) | 55.6% | 100.0% |
| TF-IDF Vector Cosine RAG (`top_k=5`) | 14/55 (25.4%) | 77.8% | 100.0% |
| NVIDIA NIM Dense 4096-D Vector RAG (`nemotron-3.5-embed-8b`) | 12/55 (21.8%) | 74.1% | 100.0% |

#### Breakdown by Failure Category

| Category | Questions | Relate | NIM LLM+RAG | BM25 | Hybrid RRF | TF-IDF | NIM Dense 4096-D |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Supersession traps** (`Q01`–`Q10`, `Q31`–`Q34`, `Q46`–`Q47`, `Q51`) | 17 | **17/17 (100.0%)** | 9/17 (52.9%) | 7/17 (41.2%) | 7/17 (41.2%) | 6/17 (35.3%) | 6/17 (35.3%) |
| **Multi-hop SB / Part / Airframe / PMA** (`Q11`–`Q18`, `Q35`–`Q38`, `Q48`–`Q50`, `Q52`) | 16 | **16/16 (100.0%)** | 3/16 (18.8%) | 6/16 (37.5%) | 6/16 (37.5%) | 6/16 (37.5%) | 5/16 (31.3%) |
| **Point-in-time `as_of` historical audits** (`Q19`–`Q24`, `Q39`–`Q41`, `Q53`–`Q54`) | 11 | **11/11 (100.0%)** | 3/11 (27.3%) | 4/11 (36.4%) | 2/11 (18.2%) | 2/11 (18.2%) | 1/11 (9.1%) |
| **Epistemic refusals (`INCOMPLETE` & `UNKNOWN`)** (`Q25`–`Q30`, `Q42`–`Q45`, `Q55`) | 11 | **11/11 (100.0%)** | 3/11 (27.3%) | 0/11 (0.0%) | 0/11 (0.0%) | 0/11 (0.0%) | 0/11 (0.0%) |

Re-run `make eval` (updates `eval/results.json`) or inspect individual comparisons with `PYTHONPATH=src python3 -m still_in_force compare --question-id Q01`.

## Relate Capabilities, Third-Party Tools & AI Tools Used

- **Relate by Neo4j (`v1.4.0` CLI + `@relate/relate-wasm@1.6.0`):**
  - Single-file `.rl` bundle storage (`data/still_in_force.rl`) for offline hangar/FBO portability
  - In-browser WebAssembly `RelateDb` running inside a Web Worker (`docs/relate-worker.js`)
  - Cypher 25 variable-length path traversals (`[:SUPERSEDES|AMENDS|RESCINDS*1..6]`) and parameterized queries (`--mode envelope`)
  - Native Lucene Fulltext Indexes (`ad_text_ft`, `easa_text_ft`) queried via `CALL db.index.fulltext.queryNodes(...)`
  - Model Context Protocol server (`relate serve --database data/still_in_force.rl --mcp stdio` + domain `still-in-force-mcp`) and local HTTP v2 (`relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"`)
- **Third-Party Tools & Public Aviation Data Sources:**
  - **Federal Register Public API & XML Corpus** (U.S. FAA Airworthiness Directives)
  - **EASA Safety Publications** (`easa_piston.json` — 296 piston/propeller ADs & SIBs)
  - **FAA Service Difficulty Reports (SDR, 1.78M rows) & Transport Canada CADORS / CCARCS** (`field_signals.json`)
  - **NVIDIA NIM** (`nvidia/nemotron-3.5-embed-8b` + `nvidia/nemotron-3.5-bolt-e4b`) used strictly as external RAG evaluation baselines (`eval/nim_baseline_cache.json`)
- **AI Tools Used:**
  - AI coding assistants (Claude and Gemini via Antigravity) were used during development for parser edge-case analysis, test scaffolding, and documentation review. All AD parsing, Cypher queries, epistemic refusal logic, Gate G1 checks, and benchmark scores are deterministic and verified by `make test` (`75/75`) and `make eval` (`55/55`).

## Prior Work & Contest Period Disclosure

- All code, tests, evaluation fixtures, and the committed `.rl` graph bundle in this repository were built during the **Relate by Neo4j Hackathon** Contest Period (November 11 – December 11, 2026).
- External inputs consist solely of public Federal Register XML documents, public EASA/FAA SDR/TC CADORS aviation datasets, Relate CLI (`v1.4.0`), `@relate/relate-wasm@1.6.0`, and `pytest`.
