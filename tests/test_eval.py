import json
from collections import Counter
from pathlib import Path

from still_in_force.eval.rag_baseline import (
    BM25Retriever,
    HybridRRFRetriever,
    TFIDFCosineRetriever,
    answer_with_rag_baseline,
)
from still_in_force.eval.run_eval import _is_rag_correct, _is_relate_correct, run_benchmark
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, ComplianceFinding, ComplianceReport, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict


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
    assert len(questions) == 55

    expected_counts = {
        "supersession_trap": 17,
        "multihop_sb_part": 16,
        "as_of_historical": 11,
        "epistemic_refusal": 11,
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
        assert "expected_ad" in q or "expected_ads" in q
        if "expected_ad" in q:
            assert q["expected_ad"] is None or (isinstance(q["expected_ad"], str) and q["expected_ad"].strip())
        if "expected_ads" in q:
            assert isinstance(q["expected_ads"], list) and all(isinstance(x, str) and x.strip() for x in q["expected_ads"])
        if q["expected_verdict"] != "UNKNOWN":
            has_ad = bool(q.get("expected_ad"))
            has_ads = bool(q.get("expected_ads"))
            assert has_ad or has_ads, f"{q['id']} has {q['expected_verdict']} without expected_ad/expected_ads"
        assert any(q.get(k) for k in ("model", "part", "ad_number", "aircraft"))


def test_eval_scoring_supports_expected_ads_and_rejects_non_unknown_wildcards():
    rep_active = ComplianceReport(
        query_model="Lycoming O-360",
        query_part=None,
        as_of="2026-11-28",
        overall_verdict=Verdict.ACTIVE,
        findings=[
            ComplianceFinding(Verdict.ACTIVE, "2026-04-11"),
            ComplianceFinding(Verdict.ACTIVE, "2024-10-01"),
        ],
    )
    rep_unknown = ComplianceReport(
        query_model="PT6A",
        query_part=None,
        as_of="2026-11-28",
        overall_verdict=Verdict.UNKNOWN,
        findings=[ComplianceFinding(Verdict.UNKNOWN, None)],
    )

    # Disallow null wildcard on ACTIVE questions
    q_null_active = {"expected_verdict": "ACTIVE", "expected_ad": None}
    assert _is_relate_correct(q_null_active, rep_active) is False
    assert _is_rag_correct(q_null_active, {"predicted_verdict": "ACTIVE", "predicted_ad": "2026-04-11"}) is False

    # Allow null on UNKNOWN questions
    q_unknown = {"expected_verdict": "UNKNOWN", "expected_ad": None}
    assert _is_relate_correct(q_unknown, rep_unknown) is True
    assert _is_rag_correct(q_unknown, {"predicted_verdict": "UNKNOWN", "predicted_ad": None}) is True

    # Support expected_ads list
    q_list = {"expected_verdict": "ACTIVE", "expected_ads": ["2026-04-11", "2024-10-01"]}
    assert _is_relate_correct(q_list, rep_active) is True
    assert _is_rag_correct(q_list, {"predicted_verdict": "ACTIVE", "predicted_ad": "2026-04-11"}) is True
    assert _is_rag_correct(q_list, {"predicted_verdict": "ACTIVE", "predicted_ad": "1999-01-01"}) is False

    # Reject if expected_ads includes an AD not found by Relate
    q_missing = {"expected_verdict": "ACTIVE", "expected_ads": ["2026-04-11", "2025-99-99"]}
    assert _is_relate_correct(q_missing, rep_active) is False

    # Reject if Relate returns an extra false-positive AD not in expected_ads
    q_extra = {"expected_verdict": "ACTIVE", "expected_ad": "2026-04-11"}
    assert _is_relate_correct(q_extra, rep_active) is False
    q_extra_list = {"expected_verdict": "ACTIVE", "expected_ads": ["2026-04-11"]}
    assert _is_relate_correct(q_extra_list, rep_active) is False


def test_run_benchmark_computes_spec_5_2_safety_rates(tmp_path: Path):
    old_ad = ADRecord(
        "2024-21-02", "2024-1", "2024-12-05", "2024-10-31",
        "Lycoming Connecting Rod", "Applies to LW-13923", "LW-13923",
        "https://fr.example/2024", "Lycoming", ["Lycoming O-360"],
    )
    new_ad = ADRecord(
        "2026-04-11", "2026-1", "2026-04-08", "2026-03-04",
        "Lycoming Connecting Rod Revised", "Supersedes 2024-21-02 for LW-13923", "LW-13923",
        "https://fr.example/2026", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2024-21-02", "Supersedes AD 2024-21-02", "https://fr.example/2026")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 630B", "Lycoming", "630B", "", "Inspect", "Inspect", "Once", "MSB 630B", "https://fr.example/2026")],
        part_conditions=[PartCondition("LW-13923", "Rod", "Lycoming MSB 630B", "affected_part", "shipped_at", ship_date_start="2009-01-30", ship_date_end="2021-09-09", source_url="https://fr.example/2026")],
    )
    db = tmp_path / "rates.rl"
    corpus = tmp_path / "corpus.jsonl"
    build_store_from_records([old_ad, new_ad], db, corpus_out=corpus)
    q_path = tmp_path / "qs.json"
    q_path.write_text(json.dumps([
        {
            "id": "Q1", "category": "supersession_trap",
            "prompt": "Is AD 2024-21-02 active for LW-13923?",
            "ad_number": "2024-21-02", "as_of": "2026-11-28",
            "expected_verdict": "SUPERSEDED", "expected_ad": "2024-21-02",
        },
        {
            "id": "Q2", "category": "epistemic_refusal",
            "prompt": "Check LW-13923 without ship date",
            "part": "LW-13923", "shipped_at": None, "as_of": "2026-11-28",
            "expected_verdict": "INCOMPLETE", "expected_ad": "2026-04-11",
        },
    ]), encoding="utf-8")
    summary = run_benchmark(db, q_path, corpus)
    assert summary["relate_false_active_on_superseded_rate"] == 0.0
    assert summary["rag_false_active_on_superseded_rate"] == 1.0
    assert summary["relate_unsafe_guess_on_incomplete_rate"] == 0.0
    assert summary["rag_unsafe_guess_on_incomplete_rate"] == 1.0
    assert summary["vector_rag_unsafe_guess_on_incomplete_rate"] == 1.0
    assert summary["hybrid_rag_unsafe_guess_on_incomplete_rate"] == 1.0


def test_tfidf_vector_and_hybrid_rrf_retrievers_rank_matching_doc(tmp_path: Path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        json.dumps({"ad_number": "2024-21-02", "title": "Lycoming O-360 Rod", "summary": "LW-13923 connecting rod", "body_snippet": "LW-13923", "models": ["Lycoming O-360"]}) + "\n"
        + json.dumps({"ad_number": "2026-22-03", "title": "BRP-Rotax 916", "summary": "valve housing", "body_snippet": "916 iSc2", "models": ["Rotax 916"]}) + "\n",
        encoding="utf-8",
    )
    bm25 = BM25Retriever(corpus)
    vec = TFIDFCosineRetriever(corpus)
    hyb = HybridRRFRetriever(bm25, vec)
    assert vec.search("Rotax 916 valve housing")[0]["ad_number"] == "2026-22-03"
    assert hyb.search("LW-13923 Lycoming O-360")[0]["ad_number"] == "2024-21-02"
