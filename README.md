<img src="docs/clearprop-mark.svg" width="48" height="48" alt="ClearProp mark" align="left" />

# ClearProp *(Still-In-Force Engine)*

> **Live Interactive WASM App:** https://akavinash-aizeroone.github.io/ClearProp/ · **GitHub:** https://github.com/akavinash-aizeroone/ClearProp  
> **Safety Notice:** Demonstration prototype only — not certified FAA airworthiness advice; verify official FAA DRS and Federal Register records before aircraft sign-off.

**ClearProp** (*"Clear Prop!"* startup safety clearance + **Prop**erty-Graph verification) answers one question cleanly: **Which FAA, EASA & CASA Australia Airworthiness Directive binds *this* aircraft, engine, and part *today* — or on any historical date?**  
Flat keyword, TF-IDF, and even 4096-D neural embedding RAG retrieve **superseded directives** because newer FAA Airworthiness Directives repeat the exact engine models and part numbers of the rules they replace.

`ClearProp` (`still-in-force`) compiles **256 parsed FAA Federal Register piston-engine ADs**, **344 multi-authority directives (`296` EASA + `48` CASA Australia)**, **53 canonical GA airframe-to-engine links**, **1,783,149 FAA SDR + 333,750 Transport Canada CADORS rows (`5,603` piston accidents / `1,021` fatalities) + 11,373 UK AAIB reports (`1,956` piston-matched) + 16.41M FAA 2025 GA Survey piston hours**, and **256 64-D JL-projected Mistral AD vectors** into a single **1,249,280-byte (~1.2 MB) offline Relate by Neo4j `.rl` graph capsule** (`data/still_in_force.rl`) — and runs **100% client-side in the browser via `@relate/relate-wasm@1.6.0`** with deterministic **`INCOMPLETE`** and **`UNKNOWN`** epistemic safety refusals.

## Relate Storage Modes & Why

1. **Single-File `.rl` Bundle (`data/still_in_force.rl`, 1,249,280 bytes / ~1.2 MB):**
   General-aviation maintenance laptops in hangars and FBOs frequently operate offline and require one immutable, copy-verified capsule containing both the property graph, native 64-D cosine vector index (`ad_emb_idx`), and native Lucene fulltext indexes (`ad_text_ft`, `easa_text_ft`) — zero daemon overhead and zero file drift. Exports cleanly to a **2,569-file Obsidian-compatible Markdown Vault (`make vault`)**.
2. **In-Browser WebAssembly (`@relate/relate-wasm@1.6.0` in `docs/relate-worker.js`):**
   Static GitHub Pages boots an in-memory `RelateDb()` inside a dedicated Web Worker in ~385–420 ms from compact `docs/graph_seed.json` (`1.4 MB`), wrapped in a persistent left-rail workflow sidebar (`00`–`07` topic navigation + mobile drawer) and beginner-friendly 6-stop Guided Story (`Simple 15yo+` ↔ `Aviation Pro` depth toggle, interactive Rule Family Tree, animated Time Machine law flip, honest-refusal live simulator, unburied Hangar Logbook & Fleet Batch Audit, 64-D Vector + BM25 RRF search, Pre-AD Signal Radar, inline SHA-256 PROV-O receipt inspector, and printable § 91.417 worksheets) locally with zero backend servers.

## Property Graph Schema

```mermaid
flowchart LR
  AC["AircraftType (53)"] -->|POWERED_BY| EM["EngineModel (450)"]
  AD["AD (295, +64D vec)"] -->|APPLIES_TO| EM
  AD -->|SUPERSEDES / RESCINDS / AMENDS 137| AD
  AD -->|MANDATES| SB["ServiceBulletin (193)"]
  SB -->|CALLS_OUT + rule window| PT["Part (918)"]
  AD -->|ALLOWS| AM["AMOC (237)"]
  EA["AuthorityDirective EASA+CASA (344)"] -->|MIRRORS| AD
  EA -->|APPLIES_TO| EM
  DS["DefectSignal SDR/CADORS/AAIB (69)"] -->|CORROBORATES| AD
```

- **5 Deterministic Epistemic Verdicts:**
  - `ACTIVE`: Effective as of `as_of`, not superseded/rescinded along cycle-safe paths within `1..20` hops, and satisfied by available part/date/serial facts (sorted by urgency tier `BEFORE_FURTHER_FLIGHT` first, plus near-boundary ±30-day & SAT missing-fact coalesced advisories).
  - `SUPERSEDED`: Replaced or rescinded by a newer AD effective on or before `as_of`.
  - `EXEMPT`: Out of scope for the queried engine/part, not yet effective as of `as_of`, or outside affected manufacture/install dates or serial ranges.
  - `INCOMPLETE`: Refuses to guess when required applicability metadata (`shipped_at`, `installed_at`, or `serial_number`) is omitted.
  - `UNKNOWN`: Refuses to extrapolate when the queried AD, aircraft, engine model, or part number is absent from the pinned corpus.

## Where the Data Lives

- **Primary Persistent Relate Store:** `data/still_in_force.rl` (`1,249,280` bytes / `~1.2 MB`, committed directly to git for immediate inspection with `relate serve` or `make test`).
- **Browser WASM Seed Snapshot:** `docs/graph_seed.json` (`1,470,244` bytes / `~1.4 MB`, booted client-side by `@relate/relate-wasm@1.6.0` in `docs/relate-worker.js`).
- **Multi-Authority & Telemetry Datasets:** `data/easa_piston.json` (`296` EASA directives), `data/casa_piston.json` (`48` CASA instruments), `data/field_signals.json` (`40` SDR/CADORS/AAIB/GA-Survey clusters), `data/ecfr_anchors.json` (14 CFR §§ 39/43/91), `data/ad_embeddings.json` (`256` 64-D vectors), and `data/eval_corpus.jsonl`.
- **Markdown Vault Export:** Run `make vault` to generate `2,569` interlinked Markdown notes in `data/markdown_vault/`.

## Quickstart (Reproducible)

### Prerequisites
- **Relate CLI:** **Relate v1.4.0** (`curl -sSfL https://relatedb.ai/install.sh | bash`)
- **Python:** `Python >= 3.11` (`pytest` required for the test suite)
- **No API Keys Required:** Runs 100% deterministically and offline against `data/still_in_force.rl` and `docs/vendor/relate-wasm/` with no paid API keys required.

1. **Clone & Verify Relate + Run Full 81-Test Suite + 67-Question Benchmark + Gate G1 Audit + Vault Export:**
   ```bash
   git clone https://github.com/akavinash-aizeroone/ClearProp.git
   cd ClearProp
   relate --version
   make test && make eval && make audit && make vault
   ```
2. **Run Deterministic CLI Checks, Logbook Parsing, Fleet Batch Audits, Hybrid Vector+BM25 Search, Radar & EASA/CASA Cross-Checks:**
   ```bash
   PYTHONPATH=src python3 -m still_in_force info
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923 --shipped-at 2018-06-01 --receipt --logbook
   PYTHONPATH=src python3 -m still_in_force check --paste "N172SP Cessna 172S, Lyc IO-360-L2A, P/N LW-13923, SHIP 2018-06-01"
   PYTHONPATH=src python3 -m still_in_force check --part LW-13923                    # emits INCOMPLETE refusal
   PYTHONPATH=src python3 -m still_in_force check --aircraft "Diamond DA42"
   PYTHONPATH=src python3 -m still_in_force fleet --paste $'N172SP, Cessna 172S, Lycoming IO-360-L2A, LW-13923, , 2018-06-01\nN42DA, Diamond DA42, , , , '
   PYTHONPATH=src python3 -m still_in_force search --query "connecting rod bushing failure" --hybrid
   PYTHONPATH=src python3 -m still_in_force radar --limit 5
   PYTHONPATH=src python3 -m still_in_force easa --model "Lycoming O-360"            # EASA + CASA directives
   PYTHONPATH=src python3 -m still_in_force trace --ad 2026-04-11
   PYTHONPATH=src python3 -m still_in_force compare --question-id Q01
   ```
3. **Expose the `.rl` bundle via MCP stdio (8-tool domain MCP or native Relate MCP) & local HTTP v2:**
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

## Measured Corpus & 67-Question Gold + Adversarial Benchmark

- **Committed Store (`data/still_in_force.rl`, 1,249,280 bytes / ~1.2 MB):** `256` parsed FAA ADs (`295` `:AD` nodes including pre-1994/Emergency stubs, with `256` 64-D embeddings in `ad_emb_idx`), `137` temporal edges (`134` `:SUPERSEDES`, `2` `:RESCINDS`, `1` `:AMENDS`), `450` `:EngineModel` nodes, `918` `:Part` nodes (`1,097` comparator-scoped `:CALLS_OUT` rules across `193` `:ServiceBulletin` nodes), `344` `:AuthorityDirective` nodes (`296` EASA + `48` CASA Australia), `53` `:AircraftType` nodes, and `69` `:DefectSignal` nodes.
- **Offline Obsidian Markdown Vault (`make vault`):** Exports `2,569` interlinked Markdown files to `data/markdown_vault/`.
- **Gate G1 Extraction Audit (`tests/fixtures/audit_sample_50.json`):** `50/50` (`100.0%`) verified extraction & provenance checks, plus Benford interval-digit check and manifest sync (automatically validates committed fixture on cold clones without `data/raw/`, or re-samples raw XMLs after `make fetch`).
- **Unit & Integration Test Suite (`make test`):** `81/81` tests passing, covering parser, atomic graph build, cycle-safe multi-hop traversals, epistemic refusals, logbook/fleet batch parsing, Benford checks, cold-clone audit fallback, multi-authority/hybrid vector search, 8-tool MCP server, docs WASM/JS parity, and benchmark harness.

### 6-System Benchmark (`eval/gold_questions.json` 55 Qs + `eval/adversarial_questions.json` 12 Qs)

| Engine / Baseline | Core Accuracy (55 Qs) | False-Active on Superseded | Unsafe Guess on Incomplete |
|---|---:|---:|---:|
| **Relate Temporal-Provenance Graph** | **55/55 (100.0%, 95% CI [93.5%, 100.0%])** | **0.0%** | **0.0%** |
| NVIDIA NIM Dense + LLM Reader (`nemotron-3.5-embed-8b` + `nemotron-3.5-bolt-e4b`) | 18/55 (32.7%) | 39.1% | 50.0% |
| Okapi BM25 Sparse RAG (`k1=1.5, b=0.75`, `top_k=5`) | 17/55 (30.9%, McNemar p < 1e-8) | 51.9% | 100.0% |
| Hybrid RRF (`BM25 + TF-IDF`, `k=60`, `top_k=5`) | 15/55 (27.3%, McNemar p < 1e-8) | 55.6% | 100.0% |
| TF-IDF Vector Cosine RAG (`top_k=5`) | 14/55 (25.4%, McNemar p < 1e-8) | 77.8% | 100.0% |
| NVIDIA NIM Dense 4096-D Vector RAG (`nemotron-3.5-embed-8b`) | 12/55 (21.8%) | 74.1% | 100.0% |

- **Adversarial Stress Split (`eval/adversarial_questions.json`, `Q56–Q67`, `12` Qs):** Relate **`12/12 (100.0%)`** vs BM25 `1/12 (8.3%, McNemar p = 9.77e-4)` | Vector Cosine `2/12 (16.7%)` | Hybrid RRF `1/12 (8.3%)`.
- **Combined 67-Question Suite:** Relate **`67/67 (100.0%, 95% CI [94.6%, 100.0%])`** vs BM25 `18/67 (26.9%)`, Vector Cosine `16/67 (23.9%)`, Hybrid RRF `16/67 (23.9%)` (McNemar exact `p < 1e-14` vs all three).

#### Breakdown by Failure Category

| Category | Questions | Relate | NIM LLM+RAG | BM25 | Hybrid RRF | TF-IDF | NIM Dense 4096-D |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Supersession traps** (`Q01`–`Q10`, `Q31`–`Q34`, `Q46`–`Q47`, `Q51`) | 17 | **17/17 (100.0%)** | 9/17 (52.9%) | 7/17 (41.2%) | 7/17 (41.2%) | 6/17 (35.3%) | 6/17 (35.3%) |
| **Multi-hop SB / Part / Airframe / PMA** (`Q11`–`Q18`, `Q35`–`Q38`, `Q48`–`Q50`, `Q52`) | 16 | **16/16 (100.0%)** | 3/16 (18.8%) | 6/16 (37.5%) | 6/16 (37.5%) | 6/16 (37.5%) | 5/16 (31.3%) |
| **Point-in-time `as_of` historical audits** (`Q19`–`Q24`, `Q39`–`Q41`, `Q53`–`Q54`) | 11 | **11/11 (100.0%)** | 3/11 (27.3%) | 4/11 (36.4%) | 2/11 (18.2%) | 2/11 (18.2%) | 1/11 (9.1%) |
| **Epistemic refusals (`INCOMPLETE` & `UNKNOWN`)** (`Q25`–`Q30`, `Q42`–`Q45`, `Q55`) | 11 | **11/11 (100.0%)** | 3/11 (27.3%) | 0/11 (0.0%) | 0/11 (0.0%) | 0/11 (0.0%) | 0/11 (0.0%) |

Re-run `make eval` (updates `eval/results.json`) or inspect individual comparisons with `PYTHONPATH=src python3 -m still_in_force compare --question-id Q01`.

## Domain MCP Tools (`still-in-force-mcp`) & Provenance Receipts

Running `make serve-mcp` (configured in `.mcp.json`) launches a zero-dependency JSON-RPC 2.0 MCP stdio server exposing **8 deterministic aviation tools** alongside `relate serve --database data/still_in_force.rl --mcp stdio`:

| MCP Tool | Purpose |
|---|---|
| `check_airworthiness` | Evaluates aircraft/engine/part/AD compliance with `ACTIVE`/`SUPERSEDED`/`EXEMPT`/`INCOMPLETE`/`UNKNOWN` verdicts, urgency tiers, boundary advisories, EASA/CASA links, and optional SHA-256 PROV-O receipts |
| `trace_supersession_chain` | Traces cycle-safe multi-hop replacement ancestry (`SUPERSEDES`/`RESCINDS`/`AMENDS`), Service Bulletins, Parts, and AMOCs |
| `search_directives_fulltext` | Hybrid `ad_emb_idx` 64-D vector + Lucene `ad_text_ft`/`easa_text_ft` RRF search with automatic superseded-trap exclusion |
| `cross_check_easa` | Resolves mirrored European EASA and Australian CASA directives & SIBs |
| `get_field_failure_signals` | Queries linked FAA SDR + Transport Canada CADORS accident/fatality defect telemetry |
| `batch_audit_fleet` | Audits an entire fleet CSV or logbook batch offline with grounding counts |
| `parse_logbook_entry` | Deterministically extracts tail number, airframe, engine model, P/N, S/N, and ship/install dates from mechanic shorthand |
| `get_pre_ad_signal_radar` | Ranks 40 exposure-normalized pre-AD defect clusters per 100k flight hours across FAA 2025 GA Survey, SDR, CADORS, and UK AAIB |

Every compliance determination can emit a deterministic **W3C PROV-O JSON receipt (`still-in-force/prov-o-receipt/v1`)** anchored to **14 CFR §§ 39, 43.9, and 91.417 (`data/ecfr_anchors.json`)** with a SHA-256 digest and printable **§ 91.417 AD Compliance Logbook** worksheet.

## Repository Structure

```text
ClearProp/
├── Makefile                        # fetch | enrich | audit | graph | vault | test | eval | serve | serve-mcp
├── .mcp.json                       # Native Relate MCP + 8-tool still-in-force-mcp config
├── pyproject.toml                  # Python >= 3.11 packaging & console entrypoint
├── data/
│   ├── still_in_force.rl           # Committed Relate v1.4.0 store (~1.2 MB)
│   ├── easa_piston.json            # 296 EASA piston/propeller directives & SIBs
│   ├── casa_piston.json            # 48 Australian CASA piston/propeller instruments
│   ├── field_signals.json          # 40 exposure-normalized SDR/CADORS/AAIB/GA-Survey signal clusters
│   ├── ecfr_anchors.json           # 14 CFR §§ 39, 43, 91 regulatory text anchors
│   ├── ad_embeddings.json          # 256 64-D JL-projected Mistral AD vectors
│   └── eval_corpus.jsonl           # 256 parsed FAA AD corpus records for baseline retrieval
├── docs/
│   ├── index.html                  # Zero-install Left-Rail Relate WASM 1.6.0 explorer (GitHub Pages)
│   ├── relate-worker.js            # Dedicated Web Worker running in-memory RelateDb()
│   ├── graph_seed.json             # Compact deterministic graph snapshot loaded by WASM worker
│   ├── clearprop-mark.svg          # Geometric ClearProp emblem
│   └── vendor/relate-wasm/         # Vendored @relate/relate-wasm@1.6.0 runtime
├── eval/
│   ├── gold_questions.json         # 55 verified gold questions (traps, multi-hop, as_of, refusals)
│   ├── adversarial_questions.json  # 12 adversarial stress questions (Q56–Q67)
│   ├── nim_baseline_cache.json     # Cached NVIDIA NIM dense + LLM baseline outputs
│   └── results.json                # Reproducible 6-system evaluation summary
├── src/still_in_force/
│   ├── engine.py                   # Cycle-safe Cypher traversals, epistemic verdicts, EASA/SDR queries
│   ├── compliance_ops.py           # Hybrid vector+BM25 RRF search, fleet batch, radar, PROV-O receipts
│   ├── mcp_server.py               # 8-tool JSON-RPC 2.0 stdio MCP server
│   ├── cli.py                      # check | trace | search | easa | fleet | radar | vault | compare | info
│   ├── relate_client.py            # Parameterized Relate CLI (--mode envelope) wrapper
│   ├── models.py                   # Typed graph records, part rule conditions & findings
│   ├── ingest/                     # fetch.py, parser.py, enrich_authorities.py, logbook_parser.py, audit_g1.py, build_graph.py
│   └── eval/                       # rag_baseline.py (BM25/TF-IDF/RRF/NIM), run_eval.py (CI + McNemar)
└── tests/                          # 81 pytest tests + fixtures (audit_sample_50.json, ad_2026_04_11.xml)
```

## Relate Capabilities, Third-Party Tools & AI Tools Used

- **Relate by Neo4j (`v1.4.0` CLI + `@relate/relate-wasm@1.6.0`):**
  - Single-file `.rl` bundle storage (`data/still_in_force.rl`) for offline hangar/FBO portability
  - In-browser WebAssembly `RelateDb` running inside a Web Worker (`docs/relate-worker.js`)
  - Cypher 25 variable-length path traversals (`[:SUPERSEDES|AMENDS|RESCINDS*1..20]`) with cycle-safe BFS and parameterized queries (`--mode envelope`)
  - Native Relate Vector Index (`ad_emb_idx`, 64-D cosine via `CALL db.index.vector.queryNodes`) fused with Lucene Fulltext Indexes (`ad_text_ft`, `easa_text_ft` via `CALL db.index.fulltext.queryNodes`)
  - Model Context Protocol server (`relate serve --database data/still_in_force.rl --mcp stdio` + domain `still-in-force-mcp` with 8 tools), Markdown Vault export (`make vault`, 2,569 files), and local HTTP v2 (`relate serve --database data/still_in_force.rl --http 7474 --auth none --origin "*"`)
- **Third-Party Tools & Public Aviation Data Sources:**
  - **Federal Register Public API & XML Corpus** (U.S. FAA Airworthiness Directives) & **eCFR Title 14 §§ 39/43/91** regulatory anchors (`data/ecfr_anchors.json`)
  - **EASA & CASA Australia Safety Publications** (`easa_piston.json` — 296 directives; `casa_piston.json` — 48 piston/prop AD instruments)
  - **FAA SDR (1.78M rows), Transport Canada CADORS (333,750 rows; 5,603 piston accidents / 1,021 fatalities), UK AAIB (11,373 reports / 1,956 piston-matched), & FAA 2025 GA Survey (16.41M piston hours)** (`field_signals.json` — 40 pre-AD signal clusters)
  - **Mistral (`mistral-embed` -> 64-D JL vectors in `data/ad_embeddings.json`)** for offline hybrid vector + BM25 search; **NVIDIA NIM** (`nvidia/nemotron-3.5-embed-8b` + `nvidia/nemotron-3.5-bolt-e4b`) used strictly as external RAG evaluation baselines (`eval/nim_baseline_cache.json`)
- **AI Tools Used:**
  - AI coding assistants (Claude, Gemini, NVIDIA NIM, and Mistral via Antigravity) were used during development and 40-expert council review for parser edge-case analysis, vector/UI architecture, test scaffolding, and statistical hardening. All AD parsing, Cypher queries, epistemic refusal logic, Gate G1 checks, and benchmark scores are deterministic and verified offline by `make test` (`81/81`) and `make eval` (`55/55` core + `12/12` adversarial = `67/67`).

## Prior Work & Contest Period Disclosure

- All code, tests, evaluation fixtures, and the committed `.rl` graph bundle in this repository were built during the **Relate by Neo4j Hackathon** Contest Period (November 11 – December 11, 2026).
- External inputs consist solely of public Federal Register XML/eCFR documents, public EASA/CASA/FAA SDR/TC CADORS/UK AAIB/GA Survey aviation datasets, Relate CLI (`v1.4.0`), `@relate/relate-wasm@1.6.0`, and `pytest`.

## License

Released under the [MIT License](LICENSE).
