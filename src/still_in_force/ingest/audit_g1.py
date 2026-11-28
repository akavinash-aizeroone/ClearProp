from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

from still_in_force.ingest.parser import parse_manifest_corpus
from still_in_force.models import ADRecord


def build_g1_audit_sample(records: list[ADRecord], sample_size: int = 50, seed: int = 42) -> list[dict[str, Any]]:
    """Select a stratified sample (with and without supersession chains) for Gate G1 manual check."""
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
            "effective_date": r.effective_date,
            "source_url": r.source_url,
            "extracted_supersedes": [f"{s.relation_type}:{s.target_ad}" for s in r.supersession_refs],
            "extracted_models": r.models,
            "extracted_sbs": [sb.sb_id for sb in r.service_bulletins],
            "extracted_parts": [p.pn for p in r.part_conditions],
            "verified_correct": None,
            "notes": "",
        }
        for r in chosen
    ]


def main() -> None:
    """CLI entrypoint to write the stratified Gate G1 extraction audit sample JSON."""
    ap = argparse.ArgumentParser(description="Generate stratified 50-AD Gate G1 extraction audit sample")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--out", type=Path, default=Path("data/gate_g1_sample50.json"))
    ap.add_argument("--sample-size", type=int, default=50)
    args = ap.parse_args()
    recs = parse_manifest_corpus(args.raw_dir)
    sample = build_g1_audit_sample(recs, sample_size=args.sample_size)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"total_parsed": len(recs), "sample_size": len(sample), "items": sample}, indent=2), encoding="utf-8")
    print(f"Wrote {len(sample)} Gate G1 audit rows from {len(recs)} parsed ADs -> {args.out}")


if __name__ == "__main__":
    main()
