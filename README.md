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

1. Install **Relate v1.4.0** CLI:
   ```bash
   curl -sSfL https://relatedb.ai/install.sh | bash
   ```
2. Build the offline `.rl` graph bundle and UI seed from Federal Register XML, then run the test suite and 30-question benchmark:
   ```bash
   make fetch && make audit && make graph && make test && make eval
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

## Benchmark Evaluation (`eval/gold_questions.json`)

The 30-question gold benchmark in `eval/gold_questions.json` evaluates four failure classes against a fair BM25 keyword RAG baseline (`src/still_in_force/eval/rag_baseline.py`) on the identical in-corpus document set (`data/eval_corpus.jsonl`):
- **Supersession traps** (`Q01`–`Q10`)
- **Multi-hop Service Bulletin / Part cutoff windows** (`Q11`–`Q18`)
- **Point-in-time `as_of` historical audits** (`Q19`–`Q24`)
- **Epistemic refusals (`INCOMPLETE` & `UNKNOWN`)** (`Q25`–`Q30`)

Run `make eval` to generate `eval/results.json` with exact side-by-side accuracy and refusal metrics for your built `data/still_in_force.rl` store.
