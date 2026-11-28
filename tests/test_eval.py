import json
from collections import Counter
from pathlib import Path

from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.eval.run_eval import run_benchmark
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict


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

    out_path = tmp_path / "results.json"
    summary = run_benchmark(db, q_path, corpus, out_path=out_path)
    assert summary["relate_accuracy"] == 1.0
    assert summary["rag_accuracy"] < summary["relate_accuracy"]
    assert out_path.exists()
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert "error_breakdown" in written
    assert written["error_breakdown"]["relate_error_count"] == 0
    assert written["error_breakdown"]["rag_error_count"] == 2
    assert len(written["error_breakdown"]["rag_errors"]) == 2
    assert written["error_breakdown"]["rag_errors"][0]["id"] == "Q01"


def test_gold_questions_schema_and_distribution():
    gold_path = Path(__file__).resolve().parents[1] / "eval" / "gold_questions.json"
    assert gold_path.exists()
    questions = json.loads(gold_path.read_text(encoding="utf-8"))
    assert isinstance(questions, list)
    assert len(questions) == 30

    expected_counts = {
        "supersession_trap": 10,
        "multihop_sb_part": 8,
        "as_of_historical": 6,
        "epistemic_refusal": 6,
    }
    cat_counts = Counter(q["category"] for q in questions)
    assert dict(cat_counts) == expected_counts

    valid_verdicts = {v.value for v in Verdict}
    seen_ids: set[str] = set()
    for q in questions:
        assert isinstance(q["id"], str) and q["id"] not in seen_ids
        seen_ids.add(q["id"])
        assert q["category"] in expected_counts
        assert isinstance(q["prompt"], str) and q["prompt"].strip()
        assert isinstance(q["as_of"], str) and len(q["as_of"]) == 10
        assert q["expected_verdict"] in valid_verdicts
        assert "expected_ad" in q
        assert q["expected_ad"] is None or isinstance(q["expected_ad"], str)
        assert any(q.get(k) for k in ("model", "part", "ad_number"))
