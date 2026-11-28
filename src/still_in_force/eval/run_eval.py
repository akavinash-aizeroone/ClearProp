from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from still_in_force.engine import check_compliance
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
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
    if not expected_ads:
        return False
    if q.get("exact_match", True):
        return found_ads == expected_ads
    return expected_ads.issubset(found_ads)


def _is_rag_correct(q: dict[str, Any], rag_out: dict[str, Any]) -> bool:
    """Check whether the BM25 RAG baseline output matches the expected verdict and AD(s)."""
    if rag_out["predicted_verdict"] != q["expected_verdict"]:
        return False
    expected_ads = _expected_ads_set(q)
    if q["expected_verdict"] == "UNKNOWN":
        return True if not expected_ads else (rag_out["predicted_ad"] in expected_ads)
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
        "MATCH (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(old:AD) "
        "WHERE newer.effective <= date($asOf) RETURN DISTINCT old.number AS old_ad",
        {"asOf": as_of},
    )[0]["rows"]
    return {str(r["old_ad"]) for r in rows if r.get("old_ad")}


def run_benchmark(
    db_path: Path,
    questions_path: Path,
    corpus_path: Path,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Run the 30-question gold benchmark comparing Relate graph queries vs BM25 RAG."""
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    client = RelateClient(db_path)
    retriever = BM25Retriever(corpus_path)

    cat_stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "relate_ok": 0, "rag_ok": 0})
    details: list[dict[str, Any]] = []
    relate_errors: list[dict[str, Any]] = []
    rag_errors: list[dict[str, Any]] = []
    relate_err_cats: Counter[str] = Counter()
    rag_err_cats: Counter[str] = Counter()
    relate_hits = 0
    rag_hits = 0

    superseded_cache: dict[str, set[str]] = {}
    superseded_opps = 0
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
            installed_at=q.get("installed_at"),
            shipped_at=q.get("shipped_at"),
            serial_number=q.get("serial_number"),
            as_of=as_of,
        )
        rag_out = answer_with_rag_baseline(q["prompt"], retriever, top_k=5)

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
            superseded_opps += 1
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

    by_category: dict[str, dict[str, Any]] = {}
    for cat, stats in cat_stats.items():
        cat_total = stats["total"] or 1
        by_category[cat] = {
            **stats,
            "relate_accuracy": round(stats["relate_ok"] / cat_total, 4),
            "rag_accuracy": round(stats["rag_ok"] / cat_total, 4),
        }

    n = len(questions) or 1
    sup_denom = superseded_opps or 1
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
        "relate_false_active_on_superseded_rate": relate_false_rate,
        "rag_false_active_on_superseded_rate": rag_false_rate,
        "relate_unsafe_guess_on_incomplete_rate": relate_inc_rate,
        "rag_unsafe_guess_on_incomplete_rate": rag_inc_rate,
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
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    """CLI entrypoint for running the Relate vs BM25 RAG gold benchmark."""
    ap = argparse.ArgumentParser(description="Evaluate STILL-IN-FORCE Relate graph vs fair BM25 RAG baseline")
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    ap.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("eval/results.json"))
    args = ap.parse_args()
    summary = run_benchmark(args.db, args.questions, args.corpus, args.out)
    print(
        f"Evaluated {summary['total_questions']} questions: "
        f"Relate={summary['relate_correct']}/{summary['total_questions']} ({summary['relate_accuracy']*100:.1f}%) "
        f"vs RAG(top-5)={summary['rag_correct']}/{summary['total_questions']} ({summary['rag_accuracy']*100:.1f}%)"
    )


if __name__ == "__main__":
    main()
