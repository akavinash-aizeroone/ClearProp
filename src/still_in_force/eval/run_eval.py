from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from still_in_force.engine import check_compliance
from still_in_force.eval.rag_baseline import (
    BM25Retriever,
    HybridRRFRetriever,
    TFIDFCosineRetriever,
    answer_with_rag_baseline,
)
from still_in_force.relate_client import RelateClient


def _expected_ads_set(q: dict[str, Any]) -> set[str]:
    """Extract non-empty expected AD numbers from expected_ads or expected_ad."""
    raw_ads = q.get("expected_ads")
    if isinstance(raw_ads, list):
        return {ad.strip() for ad in raw_ads if isinstance(ad, str) and ad.strip()}
    expected_ad = q.get("expected_ad")
    if isinstance(expected_ad, str) and expected_ad.strip():
        return {expected_ad.strip()}
    return set()


def _is_relate_correct(q: dict[str, Any], report: Any) -> bool:
    """Check whether Relate compliance report matches the expected verdict and exact AD set."""
    if report.overall_verdict.value != q["expected_verdict"]:
        return False
    expected_ads = _expected_ads_set(q)
    found_ads = {f.ad_number for f in report.findings if f.ad_number}
    if q["expected_verdict"] == "UNKNOWN":
        return True if not expected_ads else expected_ads.issubset(found_ads)
    if q["expected_verdict"] == "EXEMPT" and not expected_ads:
        return not found_ads
    if not expected_ads:
        return False
    if q.get("exact_match", True):
        return found_ads == expected_ads
    return expected_ads.issubset(found_ads)


def _is_rag_correct(q: dict[str, Any], rag_out: dict[str, Any]) -> bool:
    """Check whether a flat RAG baseline output matches the expected verdict and AD(s)."""
    if rag_out["predicted_verdict"] != q["expected_verdict"]:
        return False
    expected_ads = _expected_ads_set(q)
    if q["expected_verdict"] == "UNKNOWN":
        return True if not expected_ads else (rag_out["predicted_ad"] in expected_ads)
    if q["expected_verdict"] == "EXEMPT" and not expected_ads:
        return rag_out["predicted_ad"] is None
    if not expected_ads:
        return False
    return rag_out["predicted_ad"] in expected_ads


def _error_entry(
    q: dict[str, Any],
    predicted_verdict: str,
    predicted_ad: Any,
) -> dict[str, Any]:
    """Build a normalized error breakdown entry for a mispredicted benchmark question."""
    return {
        "id": q["id"],
        "category": q["category"],
        "expected_verdict": q["expected_verdict"],
        "expected_ad": q.get("expected_ad"),
        "expected_ads": q.get("expected_ads"),
        "predicted_verdict": predicted_verdict,
        "predicted_ad": predicted_ad,
    }


def _superseded_ads_as_of(client: RelateClient, as_of: str) -> set[str]:
    """Return the set of AD numbers superseded or rescinded on or before as_of."""
    rows = client.execute(
        "MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..20]->(old:AD) "
        "WHERE all(x IN nodes(sp) WHERE x.effective <= date($asOf)) "
        "RETURN DISTINCT old.number AS old_ad",
        {"asOf": as_of},
    )[0]["rows"]
    return {str(r["old_ad"]) for r in rows if r.get("old_ad")}


def wilson_score_interval(hits: int, total: int, z: float = 1.959963984540054) -> list[float]:
    """Compute a 95% Wilson score binomial confidence interval [lower, upper]."""
    if total <= 0:
        return [0.0, 0.0]
    p = hits / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def mcnemar_exact_p_value(b: int, c: int) -> float:
    """Exact two-sided McNemar binomial test on discordant pairs (b, c)."""
    total = b + c
    if total == 0:
        return 1.0
    k = min(b, c)
    prob = sum(math.comb(total, i) for i in range(k + 1)) * (0.5 ** total)
    return round(min(1.0, 2.0 * prob), 8)


def compute_statistical_significance(
    details: list[dict[str, Any]],
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Compute Wilson 95% CIs and exact McNemar p-values vs each flat/hybrid baseline."""
    n = summary.get("total_questions", len(details))
    wilson = {
        "relate": wilson_score_interval(summary["relate_correct"], n),
        "bm25": wilson_score_interval(summary["rag_correct"], n),
        "vector_cosine": wilson_score_interval(summary["vector_rag_correct"], n),
        "hybrid_rrf": wilson_score_interval(summary["hybrid_rag_correct"], n),
    }
    for key in ("nim_dense_rag", "nim_llm_rag"):
        if isinstance(summary.get(key), dict) and "correct" in summary[key]:
            wilson[key] = wilson_score_interval(int(summary[key]["correct"]), n)

    mcnemar: dict[str, dict[str, Any]] = {}
    for name, field in (
        ("bm25", "rag_correct"),
        ("vector_cosine", "vector_rag_correct"),
        ("hybrid_rrf", "hybrid_rag_correct"),
    ):
        b = sum(1 for d in details if d.get("relate_correct") and not d.get(field))
        c = sum(1 for d in details if not d.get("relate_correct") and d.get(field))
        mcnemar[name] = {
            "relate_only_correct": b,
            "baseline_only_correct": c,
            "exact_p_value": mcnemar_exact_p_value(b, c),
        }
    return {"wilson_95_ci": wilson, "mcnemar_exact_p_vs_baselines": mcnemar}


def _score_flat_baseline(
    questions: list[dict[str, Any]],
    retriever: Any,
    superseded_cache: dict[str, set[str]],
    *,
    client: RelateClient | None = None,
    shared_sup_qids: set[str] | None = None,
) -> dict[str, Any]:
    hits = 0
    false_active = 0
    unsafe_incomplete = 0
    sup_opps = 0
    inc_opps = 0
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "ok": 0})
    preds: list[dict[str, Any]] = []
    triggered_sup_qids: set[str] = set()

    for q in questions:
        cat = q["category"]
        as_of = q.get("as_of", "2026-11-28")
        if as_of not in superseded_cache and client is not None:
            superseded_cache[as_of] = _superseded_ads_as_of(client, as_of)
        sup_set = superseded_cache.get(as_of) or superseded_cache.get("2026-11-28", set())
        out = answer_with_rag_baseline(q["prompt"], retriever, top_k=5)
        ok = _is_rag_correct(q, out)
        by_cat[cat]["total"] += 1
        if ok:
            hits += 1
            by_cat[cat]["ok"] += 1

        f_act = (
            out["predicted_verdict"] == "ACTIVE"
            and (q["expected_verdict"] == "SUPERSEDED" or out["predicted_ad"] in sup_set)
        )
        if q["expected_verdict"] == "SUPERSEDED" or cat == "supersession_trap" or f_act:
            triggered_sup_qids.add(q["id"])
        if f_act:
            false_active += 1
        if q["expected_verdict"] == "INCOMPLETE":
            inc_opps += 1
            if out["predicted_verdict"] != "INCOMPLETE":
                unsafe_incomplete += 1
        preds.append({"verdict": out["predicted_verdict"], "ad": out["predicted_ad"], "ok": ok, "f_act": f_act})

    sup_opps = len(shared_sup_qids) if shared_sup_qids is not None else len(triggered_sup_qids)
    n = len(questions) or 1
    return {
        "correct": hits,
        "accuracy": round(hits / n, 4),
        "false_active_count": false_active,
        "triggered_sup_qids": triggered_sup_qids,
        "false_active_on_superseded_rate": round(false_active / (sup_opps or 1), 4),
        "unsafe_guess_on_incomplete_rate": round(unsafe_incomplete / (inc_opps or 1), 4),
        "by_category": {
            c: {"total": st["total"], "correct": st["ok"], "accuracy": round(st["ok"] / (st["total"] or 1), 4)}
            for c, st in by_cat.items()
        },
        "preds": preds,
    }


def _evaluate_question_set(
    client: RelateClient,
    questions: list[dict[str, Any]],
    bm25_retriever: BM25Retriever,
    vec_retriever: TFIDFCosineRetriever,
    hyb_retriever: HybridRRFRetriever,
    nim_cache_path: Path | None = None,
) -> dict[str, Any]:
    """Evaluate a benchmark question list across Relate and flat/hybrid retrieval baselines."""
    cat_stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "relate_ok": 0, "rag_ok": 0})
    details: list[dict[str, Any]] = []
    relate_errors: list[dict[str, Any]] = []
    rag_errors: list[dict[str, Any]] = []
    relate_err_cats: Counter[str] = Counter()
    rag_err_cats: Counter[str] = Counter()
    relate_hits = 0
    rag_hits = 0

    superseded_cache: dict[str, set[str]] = {}
    superseded_qids: set[str] = set()
    relate_false_active = 0
    rag_false_active = 0
    incomplete_opps = 0
    relate_unsafe_incomplete = 0
    rag_unsafe_incomplete = 0

    for q in questions:
        cat = q["category"]
        as_of = q.get("as_of", "2026-11-28")
        if as_of not in superseded_cache:
            superseded_cache[as_of] = _superseded_ads_as_of(client, as_of)
        sup_set = superseded_cache[as_of]

        cat_stats[cat]["total"] += 1
        rep = check_compliance(
            client,
            model=q.get("model"),
            part=q.get("part"),
            ad_number=q.get("ad_number"),
            aircraft=q.get("aircraft"),
            installed_at=q.get("installed_at"),
            shipped_at=q.get("shipped_at"),
            serial_number=q.get("serial_number"),
            as_of=as_of,
        )
        rag_out = answer_with_rag_baseline(q["prompt"], bm25_retriever, top_k=5)

        r_ok = _is_relate_correct(q, rep)
        b_ok = _is_rag_correct(q, rag_out)
        relate_ads = [f.ad_number for f in rep.findings]

        r_false_act = (
            (q["expected_verdict"] == "SUPERSEDED" and rep.overall_verdict.value == "ACTIVE")
            or any(f.verdict.value == "ACTIVE" and f.ad_number in sup_set for f in rep.findings)
        )
        b_false_act = (
            rag_out["predicted_verdict"] == "ACTIVE"
            and (q["expected_verdict"] == "SUPERSEDED" or rag_out["predicted_ad"] in sup_set)
        )
        if q["expected_verdict"] == "SUPERSEDED" or cat == "supersession_trap" or r_false_act or b_false_act:
            superseded_qids.add(q["id"])
        if r_false_act:
            relate_false_active += 1
        if b_false_act:
            rag_false_active += 1

        if q["expected_verdict"] == "INCOMPLETE":
            incomplete_opps += 1
            if rep.overall_verdict.value != "INCOMPLETE":
                relate_unsafe_incomplete += 1
            if rag_out["predicted_verdict"] != "INCOMPLETE":
                rag_unsafe_incomplete += 1

        if r_ok:
            relate_hits += 1
            cat_stats[cat]["relate_ok"] += 1
        else:
            relate_err_cats[cat] += 1
            relate_errors.append(_error_entry(q, rep.overall_verdict.value, relate_ads))

        if b_ok:
            rag_hits += 1
            cat_stats[cat]["rag_ok"] += 1
        else:
            rag_err_cats[cat] += 1
            rag_errors.append(_error_entry(q, rag_out["predicted_verdict"], rag_out["predicted_ad"]))

        details.append({
            "id": q["id"],
            "category": cat,
            "expected_verdict": q["expected_verdict"],
            "expected_ad": q.get("expected_ad"),
            "expected_ads": q.get("expected_ads"),
            "relate_verdict": rep.overall_verdict.value,
            "relate_ads": relate_ads,
            "relate_correct": r_ok,
            "rag_verdict": rag_out["predicted_verdict"],
            "rag_ad": rag_out["predicted_ad"],
            "rag_correct": b_ok,
        })

    vec_stats = _score_flat_baseline(questions, vec_retriever, superseded_cache, client=client)
    hyb_stats = _score_flat_baseline(questions, hyb_retriever, superseded_cache, client=client)
    shared_sup_qids = superseded_qids | vec_stats["triggered_sup_qids"] | hyb_stats["triggered_sup_qids"]
    superseded_opps = len(shared_sup_qids)
    sup_denom = superseded_opps or 1
    vec_stats["false_active_on_superseded_rate"] = round(vec_stats["false_active_count"] / sup_denom, 4)
    hyb_stats["false_active_on_superseded_rate"] = round(hyb_stats["false_active_count"] / sup_denom, 4)
    for idx, d in enumerate(details):
        d["vector_rag_ad"] = vec_stats["preds"][idx]["ad"]
        d["vector_rag_correct"] = vec_stats["preds"][idx]["ok"]
        d["hybrid_rag_ad"] = hyb_stats["preds"][idx]["ad"]
        d["hybrid_rag_correct"] = hyb_stats["preds"][idx]["ok"]

    by_category: dict[str, dict[str, Any]] = {}
    for cat, stats in cat_stats.items():
        cat_total = stats["total"] or 1
        by_category[cat] = {
            **stats,
            "relate_accuracy": round(stats["relate_ok"] / cat_total, 4),
            "rag_accuracy": round(stats["rag_ok"] / cat_total, 4),
            "vector_rag_ok": vec_stats["by_category"].get(cat, {}).get("correct", 0),
            "vector_rag_accuracy": vec_stats["by_category"].get(cat, {}).get("accuracy", 0.0),
            "hybrid_rag_ok": hyb_stats["by_category"].get(cat, {}).get("correct", 0),
            "hybrid_rag_accuracy": hyb_stats["by_category"].get(cat, {}).get("accuracy", 0.0),
        }

    n = len(questions) or 1
    inc_denom = incomplete_opps or 1
    relate_false_rate = round(relate_false_active / sup_denom, 4)
    rag_false_rate = round(rag_false_active / sup_denom, 4)
    relate_inc_rate = round(relate_unsafe_incomplete / inc_denom, 4)
    rag_inc_rate = round(rag_unsafe_incomplete / inc_denom, 4)

    summary = {
        "total_questions": len(questions),
        "relate_correct": relate_hits,
        "relate_accuracy": round(relate_hits / n, 4),
        "rag_correct": rag_hits,
        "rag_accuracy": round(rag_hits / n, 4),
        "vector_rag_correct": vec_stats["correct"],
        "vector_rag_accuracy": vec_stats["accuracy"],
        "hybrid_rag_correct": hyb_stats["correct"],
        "hybrid_rag_accuracy": hyb_stats["accuracy"],
        "relate_false_active_on_superseded_rate": relate_false_rate,
        "rag_false_active_on_superseded_rate": rag_false_rate,
        "vector_rag_false_active_on_superseded_rate": vec_stats["false_active_on_superseded_rate"],
        "hybrid_rag_false_active_on_superseded_rate": hyb_stats["false_active_on_superseded_rate"],
        "relate_unsafe_guess_on_incomplete_rate": relate_inc_rate,
        "rag_unsafe_guess_on_incomplete_rate": rag_inc_rate,
        "vector_rag_unsafe_guess_on_incomplete_rate": vec_stats["unsafe_guess_on_incomplete_rate"],
        "hybrid_rag_unsafe_guess_on_incomplete_rate": hyb_stats["unsafe_guess_on_incomplete_rate"],
        "false_active_on_superseded_rate": {"relate": relate_false_rate, "rag": rag_false_rate, "opportunities": superseded_opps},
        "unsafe_guess_on_incomplete_rate": {"relate": relate_inc_rate, "rag": rag_inc_rate, "opportunities": incomplete_opps},
        "by_category": by_category,
        "error_breakdown": {
            "relate_error_count": len(relate_errors),
            "rag_error_count": len(rag_errors),
            "relate_errors_by_category": dict(relate_err_cats),
            "rag_errors_by_category": dict(rag_err_cats),
            "relate_errors": relate_errors,
            "rag_errors": rag_errors,
        },
        "details": details,
    }
    if nim_cache_path is not None and nim_cache_path.exists():
        nim_data = json.loads(nim_cache_path.read_text(encoding="utf-8"))
        for key in ("nim_dense_rag", "nim_llm_rag"):
            if key in nim_data:
                summary[key] = nim_data[key]
    summary["statistical_significance"] = compute_statistical_significance(details, summary)
    return summary


def run_benchmark(
    db_path: Path,
    questions_path: Path,
    corpus_path: Path,
    out_path: Path | None = None,
    nim_cache_path: Path | None = None,
    adversarial_questions_path: Path | None = None,
) -> dict[str, Any]:
    """Run the gold benchmark comparing Relate graph queries vs BM25, TF-IDF Vector, Hybrid RRF, and cached NVIDIA NIM RAG baselines."""
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    client = RelateClient(db_path)
    bm25_retriever = BM25Retriever(corpus_path)
    vec_retriever = TFIDFCosineRetriever(corpus_path)
    hyb_retriever = HybridRRFRetriever(bm25_retriever, vec_retriever)

    summary = _evaluate_question_set(
        client, questions, bm25_retriever, vec_retriever, hyb_retriever, nim_cache_path=nim_cache_path
    )
    if adversarial_questions_path is not None and adversarial_questions_path.exists():
        adv_questions = json.loads(adversarial_questions_path.read_text(encoding="utf-8"))
        adv_summary = _evaluate_question_set(client, adv_questions, bm25_retriever, vec_retriever, hyb_retriever)
        summary["adversarial_split"] = adv_summary
        comb_details = list(summary["details"]) + list(adv_summary["details"])
        comb_n = len(comb_details) or 1
        comb_counts = {
            "total_questions": len(comb_details),
            "relate_correct": summary["relate_correct"] + adv_summary["relate_correct"],
            "rag_correct": summary["rag_correct"] + adv_summary["rag_correct"],
            "vector_rag_correct": summary["vector_rag_correct"] + adv_summary["vector_rag_correct"],
            "hybrid_rag_correct": summary["hybrid_rag_correct"] + adv_summary["hybrid_rag_correct"],
        }
        summary["combined_summary"] = {
            **comb_counts,
            "relate_accuracy": round(comb_counts["relate_correct"] / comb_n, 4),
            "rag_accuracy": round(comb_counts["rag_correct"] / comb_n, 4),
            "vector_rag_accuracy": round(comb_counts["vector_rag_correct"] / comb_n, 4),
            "hybrid_rag_accuracy": round(comb_counts["hybrid_rag_correct"] / comb_n, 4),
            "statistical_significance": compute_statistical_significance(comb_details, comb_counts),
        }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    """CLI entrypoint for running the Relate vs BM25, TF-IDF Vector, Hybrid RRF, and NIM RAG gold benchmark."""
    ap = argparse.ArgumentParser(description="Evaluate STILL-IN-FORCE Relate graph vs BM25, Vector Cosine, Hybrid RRF, and NIM RAG baselines")
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    ap.add_argument("--adversarial-questions", type=Path, default=Path("eval/adversarial_questions.json"))
    ap.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("eval/results.json"))
    ap.add_argument("--nim-cache", type=Path, default=Path("eval/nim_baseline_cache.json"))
    args = ap.parse_args()
    nim_p = args.nim_cache if args.nim_cache.exists() else None
    adv_p = args.adversarial_questions if args.adversarial_questions.exists() else None
    summary = run_benchmark(
        args.db, args.questions, args.corpus, args.out,
        nim_cache_path=nim_p, adversarial_questions_path=adv_p,
    )
    nim_str = ""
    if "nim_dense_rag" in summary and "nim_llm_rag" in summary:
        nim_str = (
            f" | NIMDense={summary['nim_dense_rag']['correct']}/{summary['total_questions']} ({summary['nim_dense_rag']['accuracy']*100:.1f}%)"
            f" | NIM_LLM_RAG={summary['nim_llm_rag']['correct']}/{summary['total_questions']} ({summary['nim_llm_rag']['accuracy']*100:.1f}%)"
        )
    rel_ci = summary["statistical_significance"]["wilson_95_ci"]["relate"]
    bm25_p = summary["statistical_significance"]["mcnemar_exact_p_vs_baselines"]["bm25"]["exact_p_value"]
    print(
        f"Evaluated {summary['total_questions']} questions: "
        f"Relate={summary['relate_correct']}/{summary['total_questions']} ({summary['relate_accuracy']*100:.1f}%, 95% CI [{rel_ci[0]*100:.1f}%, {rel_ci[1]*100:.1f}%]) "
        f"vs BM25={summary['rag_correct']}/{summary['total_questions']} ({summary['rag_accuracy']*100:.1f}%, McNemar p={bm25_p:.2e}) "
        f"| VectorCosine={summary['vector_rag_correct']}/{summary['total_questions']} ({summary['vector_rag_accuracy']*100:.1f}%) "
        f"| HybridRRF={summary['hybrid_rag_correct']}/{summary['total_questions']} ({summary['hybrid_rag_accuracy']*100:.1f}%)"
        f"{nim_str}"
    )
    if "adversarial_split" in summary and "combined_summary" in summary:
        adv = summary["adversarial_split"]
        comb = summary["combined_summary"]
        comb_ci = comb["statistical_significance"]["wilson_95_ci"]["relate"]
        print(
            f"Adversarial split ({adv['total_questions']} Qs): "
            f"Relate={adv['relate_correct']}/{adv['total_questions']} ({adv['relate_accuracy']*100:.1f}%) "
            f"vs BM25={adv['rag_correct']}/{adv['total_questions']} ({adv['rag_accuracy']*100:.1f}%) "
            f"| Combined ({comb['total_questions']} Qs): Relate={comb['relate_correct']}/{comb['total_questions']} "
            f"({comb['relate_accuracy']*100:.1f}%, 95% CI [{comb_ci[0]*100:.1f}%, {comb_ci[1]*100:.1f}%])"
        )


if __name__ == "__main__":
    main()
