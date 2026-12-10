.PHONY: fetch audit graph test eval serve clean

PYTHON ?= python3
DB ?= data/still_in_force.rl

fetch:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.fetch --out-dir data/raw

audit:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.audit_g1 --raw-dir data/raw --out data/gate_g1_sample50.json --fixture-out tests/fixtures/audit_sample_50.json

graph:
	PYTHONPATH=src $(PYTHON) -m still_in_force.ingest.build_graph --raw-dir data/raw --db $(DB) --seed-out docs/graph_seed.json --corpus-out data/eval_corpus.jsonl

test:
	PYTHONPATH=src:. $(PYTHON) -m pytest -v

eval:
	PYTHONPATH=src $(PYTHON) -m still_in_force.eval.run_eval --db $(DB) --questions eval/gold_questions.json --corpus data/eval_corpus.jsonl --out eval/results.json

serve:
	relate serve --database $(DB) --http 7474 --auth none --origin "*"
