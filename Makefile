.PHONY: fetch enrich audit graph vault test eval serve serve-mcp clean

PYTHON ?= $(shell command -v python3)
PYTEST ?= $(shell command -v pytest >/dev/null 2>&1 && echo pytest || echo "$(PYTHON) -m pytest")
DB ?= data/still_in_force.rl

fetch:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.fetch --out-dir data/raw --resolve-refs

enrich:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.enrich_authorities

audit:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.audit_g1 --raw-dir data/raw --out data/gate_g1_sample50.json --fixture-out tests/fixtures/audit_sample_50.json

graph:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.build_graph --raw-dir data/raw --db $(DB) --seed-out docs/graph_seed.json --corpus-out data/eval_corpus.jsonl --easa-path data/easa_piston.json --casa-path data/casa_piston.json --signals-path data/field_signals.json --embeddings-path data/ad_embeddings.json --ecfr-path data/ecfr_anchors.json

vault:
	PYTHONPATH=src $(PYTHON) -m still_in_force vault --db $(DB) --out data/markdown_vault

test:
	PYTHONPATH=src:. $(PYTEST) -v

eval:
	PYTHONPATH=src $(PYTHON) -m still_in_force.eval.run_eval --db $(DB) --questions eval/gold_questions.json --adversarial-questions eval/adversarial_questions.json --corpus data/eval_corpus.jsonl --out eval/results.json --nim-cache eval/nim_baseline_cache.json

serve:
	relate serve --database $(DB) --http 7474 --auth none --origin "*"

serve-mcp:
	PYTHONPATH=src $(PYTHON) -m still_in_force.mcp_server --db $(DB)

clean:
	rm -rf .pytest_cache
	find src tests -name "__pycache__" -type d -prune -exec rm -rf {} +
