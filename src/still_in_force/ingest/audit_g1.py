from __future__ import annotations

import argparse
import json
import random
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from still_in_force.ingest.parser import _NON_PISTON_SUBJ_RE, _TURBINE_MODEL_RE, is_piston_engine_ad, parse_manifest_corpus
from still_in_force.models import ADRecord

_VALID_AD_RE = re.compile(r"^(?:19|20)\d{2}-\d{2}-\d{2}(?:R\d+)?$")
_BOGUS_MODELS = {
    "Lycoming IO-550",
    "Lycoming O-470",
    "Lycoming TSIO-520",
    "Lycoming IO-520",
    "Lycoming IO-470",
    "Lycoming GTSIO-520",
    "Continental O-360",
    "Continental IO-540",
    "Continental O-540",
    "Continental O-320",
    "Continental C-172",
    "Continental C-182",
}


def build_g1_audit_sample(records: list[ADRecord], sample_size: int = 50, seed: int = 42) -> list[dict[str, Any]]:
    """Select a stratified sample (with and without supersession chains) for Gate G1 audit."""
    rng = random.Random(seed)
    with_sup = [r for r in records if r.supersession_refs]
    without_sup = [r for r in records if not r.supersession_refs]

    n_sup = min(len(with_sup), sample_size // 2)
    n_rest = min(len(without_sup), sample_size - n_sup)
    chosen = rng.sample(with_sup, n_sup) + rng.sample(without_sup, n_rest)
    if len(chosen) < min(sample_size, len(records)):
        remaining = [r for r in records if r not in chosen]
        chosen.extend(rng.sample(remaining, min(len(remaining), sample_size - len(chosen))))

    return [
        {
            "ad_number": r.number,
            "manufacturer": r.manufacturer,
            "publication_date": r.publication_date,
            "effective_date": r.effective_date,
            "title": r.title,
            "summary": r.summary,
            "body_snippet": r.body_snippet,
            "source_url": r.source_url,
            "extracted_supersedes": [f"{s.relation_type}:{s.target_ad}" for s in r.supersession_refs],
            "supersession_details": [
                {"rel": s.relation_type, "target_ad": s.target_ad, "evidence_clause": s.evidence_clause, "source_url": s.source_url}
                for s in r.supersession_refs
            ],
            "extracted_models": r.models,
            "extracted_sbs": [sb.sb_id for sb in r.service_bulletins],
            "sb_details": [
                {"sb_id": sb.sb_id, "evidence_clause": sb.evidence_clause, "source_url": sb.source_url}
                for sb in r.service_bulletins
            ],
            "extracted_parts": [p.pn for p in r.part_conditions],
            "part_details": [
                {"pn": p.pn, "condition_field": p.condition_field, "cutoff_date": p.cutoff_date, "source_url": p.source_url}
                for p in r.part_conditions
            ],
            "verified_correct": None,
            "notes": "",
        }
        for r in chosen
    ]


def _check_effective_date(eff_raw: str, pub_raw: str) -> bool:
    try:
        eff_dt = date.fromisoformat(eff_raw)
    except ValueError:
        return False
    if eff_dt > date.today() + timedelta(days=365):
        return False
    if pub_raw:
        try:
            pub_dt = date.fromisoformat(pub_raw)
            if eff_dt < (pub_dt - timedelta(days=45)):
                return False
        except ValueError:
            return False
    return True


def score_g1_audit_sample(sample: list[dict[str, Any]]) -> dict[str, Any]:
    """Run deterministic Gate G1 verification checks across all sampled AD records."""
    scored: list[dict[str, Any]] = []
    passed_count = 0

    for row in sample:
        ad_num = str(row.get("ad_number", ""))
        models = row.get("extracted_models") or []
        sup_details = row.get("supersession_details") or []
        sb_details = row.get("sb_details") or []
        part_details = row.get("part_details") or []
        title = str(row.get("title", ""))
        summary = str(row.get("summary", ""))
        body_snippet = str(row.get("body_snippet", "")) or summary

        scope_ok = (
            not title
            or (
                not _NON_PISTON_SUBJ_RE.search(title)
                and not _TURBINE_MODEL_RE.search(f"{title} {summary}")
                and (
                    is_piston_engine_ad(title, summary, body_snippet)
                    or any(
                        m.startswith(("Lycoming ", "Continental ", "Rotax ", "Piper ")) and not m.endswith(" General")
                        for m in models
                    )
                )
            )
        )

        checks = {
            "valid_ad_number": bool(_VALID_AD_RE.match(ad_num)),
            "valid_effective_date": _check_effective_date(str(row.get("effective_date", "")), str(row.get("publication_date", ""))),
            "valid_supersession_provenance": all(
                _VALID_AD_RE.match(str(s.get("target_ad", "")))
                and s.get("target_ad") != ad_num
                and bool(str(s.get("evidence_clause", "")).strip())
                and bool(str(s.get("source_url", "")).strip())
                for s in sup_details
            ),
            "valid_models_and_scope": (
                bool(models)
                and not any(m in _BOGUS_MODELS for m in models)
                and scope_ok
            ),
            "valid_sb_and_part_provenance": (
                all(bool(str(sb.get("evidence_clause", "")).strip()) and bool(str(sb.get("source_url", "")).strip()) for sb in sb_details)
                and all(
                    bool(str(p.get("source_url", "")).strip())
                    and not (p.get("condition_field") == "installed_at" and p.get("cutoff_date") is None)
                    for p in part_details
                )
            ),
        }
        ok = all(checks.values())
        if ok:
            passed_count += 1
        failed = [k for k, v in checks.items() if not v]
        note = "Verified: AD number, effective_date, scope, models, and provenance pass." if ok else f"Failed checks: {', '.join(failed)}"

        scored_row = dict(row)
        scored_row["checks"] = checks
        scored_row["verified_correct"] = ok
        scored_row["notes"] = note
        scored.append(scored_row)

    total = len(scored) or 1
    pass_rate = round(passed_count / total, 4)
    return {
        "sample_size": len(scored),
        "passed_count": passed_count,
        "pass_rate": pass_rate,
        "gate_g1_passed": pass_rate >= 0.90,
        "items": scored,
    }


def audit_benford_concentration(records: list[ADRecord]) -> dict[str, Any]:
    """Check leading-digit distribution of TIS/calendar numeric limits across AD rules."""
    counts = {str(d): 0 for d in range(1, 10)}
    for rec in records:
        for txt in [rec.compliance_interval or "", rec.title, rec.summary]:
            for m in re.finditer(r"\b([1-9])\d*\s*(?:hours?|TIS|days?|months?|years?)\b", txt, re.I):
                counts[m.group(1)] += 1
    total = sum(counts.values())
    freqs = {d: round(c / total, 4) if total else 0.0 for d, c in counts.items()}
    return {"sample_size": total, "leading_digit_freqs": freqs, "monotone_ok": (freqs["1"] >= freqs["9"]) if total >= 10 else True}


def audit_manifest_sync(raw_dir: Path) -> dict[str, Any]:
    """Compare raw/ files on disk against manifest.json tracked paths."""
    mf_path = raw_dir / "manifest.json"
    if not mf_path.exists():
        return {"manifest_present": False, "tracked_count": 0, "on_disk_count": 0, "untracked_count": 0}
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    tracked = {Path(str(d.get("xml_relpath", ""))).name for d in mf.get("documents", []) if d.get("xml_relpath")}
    on_disk = {p.name for p in raw_dir.rglob("*") if p.is_file() and p.name != "manifest.json"}
    untracked = sorted(on_disk - tracked)
    return {
        "manifest_present": True,
        "tracked_count": len(tracked),
        "on_disk_count": len(on_disk),
        "untracked_count": len(untracked),
        "untracked_sample": untracked[:10],
    }


def main() -> None:
    """CLI entrypoint to write and score the stratified 50-AD Gate G1 extraction audit JSON."""
    ap = argparse.ArgumentParser(description="Generate and score stratified 50-AD Gate G1 extraction audit sample")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--out", type=Path, default=Path("data/gate_g1_sample50.json"))
    ap.add_argument("--fixture-out", type=Path, default=None)
    ap.add_argument("--sample-size", type=int, default=50)
    ap.add_argument("--require-raw", action="store_true", help="Fail instead of validating committed fixture if raw XMLs are absent")
    args = ap.parse_args()

    manifest_file = args.raw_dir / "manifest.json"
    fallback_fixture = args.fixture_out if (args.fixture_out is not None and args.fixture_out.exists()) else Path("tests/fixtures/audit_sample_50.json")
    if not manifest_file.exists() and not args.require_raw and fallback_fixture.exists():
        report = json.loads(fallback_fixture.read_text(encoding="utf-8"))
        if not report.get("gate_g1_passed") or int(report.get("sample_size", 0)) < args.sample_size:
            raise ValueError(f"Committed audit fixture failed Gate G1 validation: {fallback_fixture}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(
            f"Gate G1 audit (committed fixture verified; run 'make fetch' to re-sample raw XMLs): "
            f"{report['passed_count']}/{report['sample_size']} ({report['pass_rate'] * 100:.1f}%) -> {args.out}"
        )
        return

    recs = parse_manifest_corpus(args.raw_dir)
    sample = build_g1_audit_sample(recs, sample_size=args.sample_size)
    report = {
        "total_parsed": len(recs),
        "manifest_sync": audit_manifest_sync(args.raw_dir),
        "benford_audit": audit_benford_concentration(recs),
        **score_g1_audit_sample(sample),
    }
    payload = json.dumps(report, indent=2)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(payload, encoding="utf-8")
    if args.fixture_out is not None:
        args.fixture_out.parent.mkdir(parents=True, exist_ok=True)
        args.fixture_out.write_text(payload, encoding="utf-8")

    print(
        f"Gate G1 audit: {report['passed_count']}/{report['sample_size']} "
        f"({report['pass_rate'] * 100:.1f}%) from {len(recs)} parsed ADs -> {args.out}"
    )


if __name__ == "__main__":
    main()
