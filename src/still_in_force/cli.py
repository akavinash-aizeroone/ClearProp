from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Sequence

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import (
    check_compliance,
    cross_authority_easa,
    search_directives_fulltext,
    trace_ad,
)
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.ingest.parser import normalize_ad_number
from still_in_force.relate_client import RelateClient

_INFO_QUERY = (
    "OPTIONAL MATCH (a:AD) WITH count(a) AS ads "
    "OPTIONAL MATCH ()-[s:SUPERSEDES]->() WITH ads, count(s) AS supersedes "
    "OPTIONAL MATCH (m:EngineModel) WITH ads, supersedes, count(m) AS models "
    "OPTIONAL MATCH (p:Part) WITH ads, supersedes, models, count(p) AS parts "
    "OPTIONAL MATCH (e:AuthorityDirective) WITH ads, supersedes, models, parts, count(e) AS easa_directives "
    "OPTIONAL MATCH (ac:AircraftType) WITH ads, supersedes, models, parts, easa_directives, count(ac) AS aircraft_types "
    "OPTIONAL MATCH (d:DefectSignal) RETURN ads, supersedes, models, parts, easa_directives, aircraft_types, count(d) AS defect_signals"
)


def _build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser and its subcommands."""
    ap = argparse.ArgumentParser(
        prog="still-in-force",
        description="FAA & EASA AD supersession, cross-authority & compliance graph on Relate",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check active AD compliance with explicit INCOMPLETE/UNKNOWN refusal")
    p_check.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_check.add_argument("--model", default=None)
    p_check.add_argument("--part", default=None)
    p_check.add_argument("--ad", dest="ad_number", default=None)
    p_check.add_argument("--aircraft", default=None)
    p_check.add_argument("--installed-at", default=None)
    p_check.add_argument("--shipped-at", default=None)
    p_check.add_argument("--serial-number", default=None)
    p_check.add_argument("--as-of", default="2026-11-28")
    p_check.add_argument("--json", action="store_true")

    p_trace = sub.add_parser("trace", help="Trace supersession ancestry, SBs, parts, and AMOCs for an AD")
    p_trace.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_trace.add_argument("--ad", required=True)
    p_trace.add_argument("--json", action="store_true")

    p_search = sub.add_parser("search", help="Fulltext symptom/keyword search filtered by Relate supersession traversal")
    p_search.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--as-of", default="2026-11-28")
    p_search.add_argument("--json", action="store_true")

    p_easa = sub.add_parser("easa", help="Cross-check parallel EASA ADs & SIBs by engine model or FAA AD number")
    p_easa.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_easa.add_argument("--model", default=None)
    p_easa.add_argument("--ad", dest="ad_number", default=None)
    p_easa.add_argument("--json", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare top-5 RAG baseline vs Relate graph traversal on a gold question")
    p_cmp.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_cmp.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    p_cmp.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    p_cmp.add_argument("--question-id", required=True)

    p_info = sub.add_parser("info", help="Print graph node/edge counts inside the .rl store")
    p_info.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))

    return ap


def _handle_check(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute the `check` subcommand and render JSON or human-readable output."""
    rep = check_compliance(
        client,
        model=args.model,
        part=args.part,
        ad_number=args.ad_number,
        aircraft=args.aircraft,
        installed_at=args.installed_at,
        shipped_at=args.shipped_at,
        serial_number=args.serial_number,
        as_of=args.as_of,
    )
    payload = asdict(rep)
    payload["overall_verdict"] = rep.overall_verdict.value
    payload["disclaimer"] = SAFETY_DISCLAIMER
    for finding in payload["findings"]:
        finding["verdict"] = finding["verdict"].value if hasattr(finding["verdict"], "value") else finding["verdict"]

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    ac_label = f" | aircraft={rep.query_aircraft}" if rep.query_aircraft else ""
    print(f"[{rep.overall_verdict.value}] As-Of {rep.as_of} | model={rep.query_model} | part={rep.query_part}{ac_label}")
    for finding in rep.findings:
        print(f"  - AD {finding.ad_number} ({finding.verdict.value}): {finding.reason}")
        if finding.missing_field:
            print(f"    MISSING INPUT REQUIRED: {finding.missing_field}")
        if finding.source_url:
            print(f"    Source: {finding.source_url}")
    if rep.easa_cross_checks:
        print(f"  EASA Cross-Authority ({len(rep.easa_cross_checks)}):")
        for e in rep.easa_cross_checks[:4]:
            print(f"    * {e['kind']} {e['ad_number']} ({e.get('effective', '')}): {e.get('subject', '')}")
    if rep.field_telemetry:
        print(f"  Field Signals (FAA SDR / CADORS): {json.dumps(rep.field_telemetry)}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_trace(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute the `trace` subcommand and render AD provenance or not-found status."""
    tr = {**trace_ad(client, args.ad), "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(tr, indent=2))
        return 0 if tr.get("found") else 1

    if not tr.get("found"):
        print(f"AD {args.ad} not found in corpus.")
        print(f"Disclaimer: {SAFETY_DISCLAIMER}")
        return 1

    print(f"AD {tr['ad_number']} (Effective {tr['effective']}) — {tr['title']}")
    print(f"  Supersedes chain: {tr['supersedes_chain']}")
    print(f"  Superseded by   : {tr['superseded_by_chain']}")
    print(f"  Models          : {tr['models']}")
    print(f"  Service Bull.   : {tr['service_bulletins']}")
    print(f"  Parts           : {tr['parts']}")
    print(f"  AMOC Offices    : {tr.get('amoc_offices', [])}")
    print(f"  Source          : {tr['source_url']}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_compare(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute the `compare` subcommand comparing BM25 RAG vs Relate graph traversal."""
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    question = next((item for item in questions if item["id"] == args.question_id), None)
    if not question:
        print(f"Unknown question id: {args.question_id}", file=sys.stderr)
        print(f"Disclaimer: {SAFETY_DISCLAIMER}", file=sys.stderr)
        return 1

    rag = answer_with_rag_baseline(question["prompt"], BM25Retriever(args.corpus))
    rep = check_compliance(
        client,
        model=question.get("model"),
        part=question.get("part"),
        ad_number=question.get("ad_number"),
        aircraft=question.get("aircraft"),
        installed_at=question.get("installed_at"),
        shipped_at=question.get("shipped_at"),
        serial_number=question.get("serial_number"),
        as_of=question.get("as_of", "2026-11-28"),
    )
    payload = {
        "question": question,
        "rag_top5": rag,
        "relate_verdict": rep.overall_verdict.value,
        "relate_ads": [finding.ad_number for finding in rep.findings],
        "disclaimer": SAFETY_DISCLAIMER,
    }
    print(json.dumps(payload, indent=2))
    return 0


def _handle_search(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute fulltext search via Relate `ad_text_ft` filtered by active supersession traversal."""
    res = {**search_directives_fulltext(client, args.query, as_of=args.as_of), "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Fulltext Query: {res['query']} | As-Of: {res['as_of']}")
    print(f"  Active FAA Hits ({len(res['active_hits'])}):")
    for h in res["active_hits"]:
        print(f"    + {h['ad_number']} (eff {h['effective']}, score={h['score']:.2f}, sdr={h['sdr_count']}): {h['title']}")
    if res["superseded_traps_filtered"]:
        print(f"  Superseded Keyword Traps Filtered Out ({len(res['superseded_traps_filtered'])}):")
        for s in res["superseded_traps_filtered"]:
            print(f"    x {s['ad_number']} -> replaced by {s['superseded_by']}")
    if res["easa_hits"]:
        print(f"  Parallel EASA Hits ({len(res['easa_hits'])}):")
        for e in res["easa_hits"]:
            print(f"    * {e['kind']} {e['ad_number']} ({e.get('effective', '')}): {e['subject']}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_easa(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute cross-authority EASA lookup by EngineModel or FAA AD number."""
    ads = [normalize_ad_number(args.ad_number)] if args.ad_number and args.ad_number.strip() else None
    hits = cross_authority_easa(client, model=args.model, ad_numbers=ads)
    payload = {"model": args.model, "ad_number": args.ad_number, "easa_directives": hits, "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print(f"EASA Cross-Authority ({len(hits)} hits):")
    for h in hits:
        print(f"  - {h['kind']} {h['ad_number']} ({h.get('effective', '')}): {h['subject']}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_info(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute the `info` subcommand returning node and edge counts in the `.rl` store."""
    rows = client.execute(_INFO_QUERY)[0]["rows"]
    counts = rows[0] if rows else {
        "ads": 0, "supersedes": 0, "models": 0, "parts": 0,
        "easa_directives": 0, "aircraft_types": 0, "defect_signals": 0,
    }
    size_bytes = args.db.stat().st_size if args.db.exists() else 0
    print(json.dumps({"db": str(args.db), "size_bytes": size_bytes, **counts, "disclaimer": SAFETY_DISCLAIMER}, indent=2))
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace, RelateClient], int]] = {
    "check": _handle_check,
    "trace": _handle_trace,
    "search": _handle_search,
    "easa": _handle_easa,
    "compare": _handle_compare,
    "info": _handle_info,
}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for `still-in-force` subcommands (`check`, `trace`, `compare`, `info`)."""
    args = _build_parser().parse_args(argv)
    handler = _HANDLERS.get(args.cmd)
    if handler is None:
        return 1
    client = RelateClient(args.db)
    try:
        return handler(args, client)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
