from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Sequence

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.compliance_ops import (
    batch_audit_fleet,
    export_markdown_vault,
    get_pre_ad_signal_radar,
    search_directives_hybrid,
)
from still_in_force.engine import (
    check_compliance,
    cross_authority_easa,
    search_directives_fulltext,
    trace_ad,
)
from still_in_force.eval.rag_baseline import BM25Retriever, answer_with_rag_baseline
from still_in_force.ingest.logbook_parser import parse_fleet_csv, parse_maintenance_logbook_text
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
    p_check.add_argument("--paste", default=None, help="Unstructured maintenance logbook string to parse automatically")
    p_check.add_argument("--as-of", default="2026-11-28")
    p_check.add_argument("--receipt", action="store_true", help="Attach deterministic SHA-256 W3C PROV-O proof receipt")
    p_check.add_argument("--logbook", action="store_true", help="Print 14 CFR § 43.9 / § 91.417 AD Compliance Logbook table")
    p_check.add_argument("--json", action="store_true")

    p_trace = sub.add_parser("trace", help="Trace supersession ancestry, SBs, parts, and AMOCs for an AD")
    p_trace.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_trace.add_argument("--ad", required=True)
    p_trace.add_argument("--json", action="store_true")

    p_search = sub.add_parser("search", help="Fulltext or Hybrid Vector+BM25 RRF search filtered by Relate supersession traversal")
    p_search.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--as-of", default="2026-11-28")
    p_search.add_argument("--hybrid", action="store_true", help="Fuse native Relate VECTOR INDEX + FULLTEXT index via RRF")
    p_search.add_argument("--json", action="store_true")

    p_easa = sub.add_parser("easa", help="Cross-check parallel EASA & CASA directives by engine model or FAA AD number")
    p_easa.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_easa.add_argument("--model", default=None)
    p_easa.add_argument("--ad", dest="ad_number", default=None)
    p_easa.add_argument("--json", action="store_true")

    p_fleet = sub.add_parser("fleet", help="Run zero-leak batch compliance audit over CSV or pasted logbook entries")
    p_fleet.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_fleet.add_argument("--csv", type=Path, default=None, help="Path to fleet CSV or logbook file")
    p_fleet.add_argument("--paste", default=None, help="Inline newline-separated fleet CSV/logbook text")
    p_fleet.add_argument("--as-of", default="2026-11-28")
    p_fleet.add_argument("--json", action="store_true")

    p_radar = sub.add_parser("radar", help="Inspect exposure-normalized Pre-AD Signal Radar (SDR + CADORS fatalities + GA Survey)")
    p_radar.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_radar.add_argument("--limit", type=int, default=12)
    p_radar.add_argument("--json", action="store_true")

    p_vault = sub.add_parser("vault", help="Export .rl graph into a human-inspectable Relate Markdown Vault")
    p_vault.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_vault.add_argument("--out", type=Path, default=Path("data/markdown_vault"))
    p_vault.add_argument("--json", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare top-5 RAG baseline vs Relate graph traversal on a gold question")
    p_cmp.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    p_cmp.add_argument("--questions", type=Path, default=Path("eval/gold_questions.json"))
    p_cmp.add_argument("--corpus", type=Path, default=Path("data/eval_corpus.jsonl"))
    p_cmp.add_argument("--question-id", required=True)

    p_info = sub.add_parser("info", help="Print graph node/edge counts inside the .rl store")
    p_info.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))

    return ap


def _handle_check(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute the `check` subcommand and render JSON, 14 CFR § 43.9 logbook, or human output."""
    model = args.model
    part = args.part
    ad_number = args.ad_number
    aircraft = args.aircraft
    installed_at = args.installed_at
    shipped_at = args.shipped_at
    serial_number = args.serial_number
    if getattr(args, "paste", None):
        parsed = parse_maintenance_logbook_text(args.paste)
        model = model or parsed.get("model")
        part = part or parsed.get("part")
        ad_number = ad_number or parsed.get("ad_number")
        aircraft = aircraft or parsed.get("aircraft")
        installed_at = installed_at or parsed.get("installed_at")
        shipped_at = shipped_at or parsed.get("shipped_at")
        serial_number = serial_number or parsed.get("serial_number")

    rep = check_compliance(
        client,
        model=model,
        part=part,
        ad_number=ad_number,
        aircraft=aircraft,
        installed_at=installed_at,
        shipped_at=shipped_at,
        serial_number=serial_number,
        as_of=args.as_of,
        generate_receipt=bool(getattr(args, "receipt", False)),
    )
    payload = asdict(rep)
    payload["overall_verdict"] = rep.overall_verdict.value
    payload["disclaimer"] = SAFETY_DISCLAIMER
    for finding in payload["findings"]:
        finding["verdict"] = finding["verdict"].value if hasattr(finding["verdict"], "value") else finding["verdict"]

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    if getattr(args, "logbook", False):
        print(f"# 14 CFR § 43.9 / § 91.417(a)(2)(v) AD Compliance Logbook ({rep.as_of})")
        print(f"Scope: model={rep.query_model} | aircraft={rep.query_aircraft} | part={rep.query_part}")
        print("| AD Number | Verdict | Urgency | Effective | Amended By | SBs / Next Action | What to Record |")
        print("|---|---|---|---|---|---|---|")
        for f in rep.findings:
            am = ", ".join(f.amended_by) if f.amended_by else "-"
            sb = ", ".join(f.service_bulletins[:2]) if f.service_bulletins else "-"
            print(
                f"| {f.ad_number or '-'} | {f.verdict.value} | {f.urgency_tier} | {f.effective_date or '-'} | "
                f"{am} | {sb} | {f.what_to_log or f.reason} |"
            )
        if rep.receipt:
            print(f"\nProof Receipt SHA-256: {rep.receipt['receipt_hash']}")
        print(f"\nDisclaimer: {SAFETY_DISCLAIMER}")
        return 0

    ac_label = f" | aircraft={rep.query_aircraft}" if rep.query_aircraft else ""
    print(f"[{rep.overall_verdict.value}] As-Of {rep.as_of} | model={rep.query_model} | part={rep.query_part}{ac_label}")
    for finding in rep.findings:
        tier_tag = f" [{finding.urgency_tier}]" if finding.urgency_tier != "STANDARD" else ""
        print(f"  - AD {finding.ad_number} ({finding.verdict.value}{tier_tag}): {finding.reason}")
        if finding.amended_by:
            print(f"    CAUTION — AMENDED BY: {', '.join(finding.amended_by)}")
        if finding.has_provenance_gap:
            print("    PROVENANCE GAP: Ancestry terminates at unparsed pre-1994 stub.")
        if finding.missing_field:
            print(f"    MISSING INPUT REQUIRED: {finding.missing_field}")
        if finding.what_to_log:
            print(f"    Logbook Entry: {finding.what_to_log}")
        if finding.source_url:
            print(f"    Source: {finding.source_url}")
    if rep.coalesced_missing_fields:
        print("  Minimal Missing Facts (Coalesced):")
        for field_name, ad_nums in rep.coalesced_missing_fields.items():
            print(f"    * Supply {field_name} -> resolves {len(ad_nums)} AD(s): {', '.join(ad_nums[:6])}")
    if rep.boundary_advisories:
        print("  Near-Boundary Typo Advisories (Non-Blocking):")
        for adv in rep.boundary_advisories[:4]:
            print(f"    ! {adv['message']}")
    if rep.authority_directives:
        print(f"  Cross-Authority Directives ({len(rep.authority_directives)}):")
        for e in rep.authority_directives[:5]:
            print(f"    * {e.get('agency', 'EASA')} {e['kind']} {e['ad_number']} ({e.get('effective', '')}): {e.get('subject', '')}")
    if rep.field_telemetry:
        print(f"  Field Signals (FAA SDR / CADORS / Survey): {json.dumps(rep.field_telemetry)}")
    if rep.receipt:
        print(f"  PROV-O Receipt SHA-256: {rep.receipt['receipt_hash']}")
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
    """Execute fulltext or native Vector+BM25 RRF search filtered by active supersession traversal."""
    fn = search_directives_hybrid if getattr(args, "hybrid", False) else search_directives_fulltext
    res = {**fn(client, args.query, as_of=args.as_of), "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Search ({res.get('search_mode', 'fulltext')}): {res['query']} | As-Of: {res['as_of']}")
    print(f"  Active FAA Hits ({len(res['active_hits'])}):")
    for h in res["active_hits"]:
        print(f"    + {h['ad_number']} (eff {h['effective']}, score={h['score']:.4f}, sdr={h['sdr_count']}): {h['title']}")
    if res["superseded_traps_filtered"]:
        print(f"  Superseded Keyword Traps Filtered Out ({len(res['superseded_traps_filtered'])}):")
        for s in res["superseded_traps_filtered"]:
            print(f"    x {s['ad_number']} -> replaced by {s['superseded_by']}")
    if res["easa_hits"]:
        print(f"  Parallel Authority Hits ({len(res['easa_hits'])}):")
        for e in res["easa_hits"]:
            print(f"    * {e.get('agency', 'EASA')} {e['kind']} {e['ad_number']} ({e.get('effective', '')}): {e['subject']}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_easa(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute cross-authority EASA/CASA lookup by EngineModel or FAA AD number."""
    ads = [normalize_ad_number(args.ad_number)] if args.ad_number and args.ad_number.strip() else None
    hits = cross_authority_easa(client, model=args.model, ad_numbers=ads)
    payload = {"model": args.model, "ad_number": args.ad_number, "easa_directives": hits, "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print(f"Cross-Authority Directives ({len(hits)} hits):")
    for h in hits:
        print(f"  - {h.get('agency', 'EASA')} {h['kind']} {h['ad_number']} ({h.get('effective', '')}): {h['subject']}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_fleet(args: argparse.Namespace, client: RelateClient) -> int:
    """Execute zero-leak batch fleet compliance audit across CSV or paste lines."""
    raw_txt = ""
    if args.csv and args.csv.exists():
        raw_txt = args.csv.read_text(encoding="utf-8", errors="replace")
    elif args.paste:
        raw_txt = args.paste
    rows = parse_fleet_csv(raw_txt)
    res = {**batch_audit_fleet(client, rows, as_of=args.as_of, evaluator=check_compliance), "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Fleet Batch Audit ({res['total_aircraft']} aircraft as of {res['as_of']}): {res['verdict_summary']}")
    for item in res["results"]:
        g_note = f" [GROUNDING: {', '.join(item['grounding_ads'])}]" if item["grounding_ads"] else ""
        print(f"  - {item['tail']} ({item['model'] or item['aircraft'] or item['part']}): {item['overall_verdict']}{g_note}")
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_radar(args: argparse.Namespace, client: RelateClient) -> int:
    """Show exposure-normalized Pre-AD Signal Radar across SDR, CADORS fatalities, and UK AAIB."""
    res = {**get_pre_ad_signal_radar(client, limit=args.limit), "disclaimer": SAFETY_DISCLAIMER}
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Pre-AD Signal Radar ({len(res['clusters'])} top risk clusters):")
    for c in res["clusters"]:
        print(
            f"  - {c['model']}: SDR={c.get('sdr_count', 0)} ({c.get('sdr_per_100k_fleet_hours', 0)}/100k hr) | "
            f"CADORS Acc={c.get('cadors_accidents', 0)} Fat={c.get('cadors_fatalities', 0)} | flag={c.get('signal_flag', 'CORROBORATED')}"
        )
    print(f"Disclaimer: {SAFETY_DISCLAIMER}")
    return 0


def _handle_vault(args: argparse.Namespace, _client: RelateClient) -> int:
    """Export Relate store into an Obsidian-compatible Markdown Vault."""
    res = {**export_markdown_vault(args.db, args.out), "disclaimer": SAFETY_DISCLAIMER}
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0
    print(f"Exported Markdown Vault to {res['out_dir']} ({res['markdown_files']} Markdown files)")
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
    "fleet": _handle_fleet,
    "radar": _handle_radar,
    "vault": _handle_vault,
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
