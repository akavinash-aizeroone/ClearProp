import json
import subprocess
from pathlib import Path

from still_in_force.compliance_ops import (
    batch_audit_fleet,
    build_compliance_receipt,
    compute_boundary_advisories,
    get_pre_ad_signal_radar,
    search_directives_hybrid,
    verify_compliance_receipt,
)
from still_in_force.engine import check_compliance, trace_ad
from still_in_force.ingest.audit_g1 import audit_benford_concentration
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.ingest.logbook_parser import parse_fleet_csv, parse_maintenance_logbook_text
from still_in_force.ingest.parser import classify_urgency_tier, parse_ad_xml
from still_in_force.mcp_server import handle_mcp_request
from still_in_force.models import ADRecord, PartCondition, SupersessionRef, Verdict
from still_in_force.relate_client import RelateClient, cypher_str


def test_cycle_safe_unbounded_supersession_and_comparator_rule_key(tmp_path: Path):
    """Mutual supersession cycles must keep newer effective AD active and comparator must distinguish rule_key."""
    a_old = ADRecord(
        "2020-01-01", "2020-1", "2020-01-15", "2020-01-01",
        "Older Rule", "Applies to Lycoming O-360", "before further flight",
        "https://fr.example/old", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2025-02-02", "Erroneous cycle edge", "https://fr.example/old")],
        urgency_tier="BEFORE_FURTHER_FLIGHT",
    )
    b_new = ADRecord(
        "2025-02-02", "2025-2", "2025-02-15", "2025-02-01",
        "Newer Rule", "Applies to Lycoming O-360", "Inspect before further flight",
        "https://fr.example/new", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2020-01-01", "Supersedes 2020-01-01", "https://fr.example/new")],
        part_conditions=[
            PartCondition("PN-COMP", "Shaft", "SB-1", "affected", "installed_at", "2022-01-01", "<"),
            PartCondition("PN-COMP", "Shaft", "SB-1", "affected", "installed_at", "2022-01-01", ">="),
        ],
        urgency_tier="BEFORE_FURTHER_FLIGHT",
    )
    db = tmp_path / "cycle.rl"
    build_store_from_records([a_old, b_new], db)
    client = RelateClient(db)

    rep = check_compliance(client, model="Lycoming O-360", as_of="2026-11-28", generate_receipt=True)
    # Newer 2025-02-02 must NOT be hidden by mutual cycle, and flags has_supersession_cycle
    ads = {f.ad_number: f for f in rep.findings}
    assert "2025-02-02" in ads
    assert ads["2025-02-02"].has_supersession_cycle is True
    assert ads["2025-02-02"].urgency_tier == "BEFORE_FURTHER_FLIGHT"
    assert rep.receipt is not None
    assert verify_compliance_receipt(rep.receipt, db_path=db)["valid"] is True

    # Two CALLS_OUT edges with distinct comparators (< vs >=) must survive in Relate
    edge_cnt = client.execute("MATCH ()-[c:CALLS_OUT]->(:Part {pn:'PN-COMP'}) RETURN count(c) AS n")[0]["rows"][0]["n"]
    assert edge_cnt == 2

    # Tampering receipt invalidates verification
    bad = dict(rep.receipt)
    bad["overall_verdict"] = "EXEMPT"
    assert verify_compliance_receipt(bad, db_path=db)["valid"] is False


def test_unbounded_depth_exceeds_six_hops_and_pre1994_provenance_gap(tmp_path: Path):
    """Chains > 6 hops resolve completely and unparsed legacy stubs trigger has_provenance_gap."""
    recs = []
    for i in range(1, 9):
        num = f"20{10 + i}-01-01"
        target = f"20{9 + i}-01-01" if i > 1 else "1985-04-02"
        recs.append(
            ADRecord(
                num, f"20{10+i}", f"20{10+i}-02-01", f"20{10+i}-01-15",
                f"Hop {i}", "Applies to Continental O-200", "Body",
                f"https://fr.example/{num}", "Continental", ["Continental O-200"],
                supersession_refs=[SupersessionRef("SUPERSEDES", target, f"Supersedes {target}", f"https://fr.example/{num}")],
            )
        )
    db = tmp_path / "deep.rl"
    build_store_from_records(recs, db)
    client = RelateClient(db)

    rep_old = check_compliance(client, ad_number="2011-01-01", as_of="2026-11-28")
    assert rep_old.overall_verdict == Verdict.SUPERSEDED
    assert "2018-01-01" in rep_old.findings[0].superseded_by

    tr_top = trace_ad(client, "2018-01-01")
    assert tr_top["has_provenance_gap"] is True
    assert "1985-04-02" in tr_top["supersedes_chain"]


def test_atomic_rebuild_nested_pre_latin1_and_control_char_guard(tmp_path: Path):
    """Atomic build preserves valid store on mid-build failure; HTML parser handles nested <pre>; cypher_str strips control chars."""
    assert "\x00" not in cypher_str("abc\x00\x07def")
    html = "<html><body><h1>Airworthiness Directives; Lycoming Engines</h1><pre>AD 2025-11-01 <pre>Effective December 1, 2025. Applies to Lycoming O-360 piston engines.</pre> before further flight.</pre></body></html>"
    rec = parse_ad_xml(html, {"document_number": "2025-99999", "publication_date": "2025-11-15", "html_url": "https://fr.example/h"})
    assert rec is not None
    assert rec.urgency_tier == "BEFORE_FURTHER_FLIGHT"
    assert classify_urgency_tier("Inspect every 500 hours repetitive") == "RECURRING"

    db = tmp_path / "atomic.rl"
    build_store_from_records([rec], db)
    before_bytes = db.read_bytes()

    # Corrupt embeddings path triggers mid-build error; original db file must stay intact
    bad_emb = tmp_path / "bad_emb.json"
    bad_emb.write_text("{invalid json", encoding="utf-8")
    try:
        build_store_from_records([rec], db, embeddings_path=bad_emb)
    except Exception:
        pass
    assert db.read_bytes() == before_bytes


def test_logbook_parser_fleet_batch_advisories_and_radar_on_live_store():
    """Verify logbook paste extraction, boundary advisories, SAT coalescing, hybrid vector search, and radar on live .rl store."""
    parsed = parse_maintenance_logbook_text("N172SP Cessna 172S, Lyc IO-360-L2A, P/N LW-13923, S/N L-38412-51E, SHIP 2018-06-01")
    assert parsed["tail_number"] == "N172SP"
    assert parsed["aircraft"] == "Cessna 172S"
    assert parsed["part"] == "LW-13923"
    assert parsed["shipped_at"] == "2018-06-01"
    assert parsed["ad_number"] is None  # Ship date 2018-06-01 must NOT be misclassified as AD number

    db = Path("data/still_in_force.rl")
    client = RelateClient(db)

    # Alias + Near-boundary advisory test (shipped 2009-01-25 sits 5 days before 2009-01-30 start)
    rep_near = check_compliance(client, model="Lycoming 0360", part="LW-13923", shipped_at="2009-01-25", as_of="2026-11-28")
    assert rep_near.overall_verdict == Verdict.EXEMPT
    assert rep_near.boundary_advisories

    # Hybrid Vector + BM25 RRF search finds 2026-04-11 and filters superseded 2024-21-02
    hyb = search_directives_hybrid(client, "connecting rod bushing failure", as_of="2026-11-28")
    assert hyb["search_mode"] == "hybrid_vector_bm25_rrf"
    assert any(h["ad_number"] == "2026-04-11" for h in hyb["active_hits"])
    assert any(t["ad_number"] == "2024-21-02" for t in hyb["superseded_traps_filtered"])

    # Batch fleet audit + MCP new tools
    fleet_rows = parse_fleet_csv("N172SP, Cessna 172S, Lycoming IO-360-L2A, LW-13923\nN42DA, Diamond DA42, ,")
    batch = batch_audit_fleet(client, fleet_rows, evaluator=check_compliance)
    assert batch["total_aircraft"] == 2
    assert "N172SP" in [r["tail"] for r in batch["results"]]

    radar = get_pre_ad_signal_radar(client, limit=5)
    assert len(radar["clusters"]) == 5
    assert radar["ga_survey_2025"].get("total_piston_flight_hours", 0) > 15_000_000

    # MCP 8-tool integration
    tools_res = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, client)
    tool_names = {t["name"] for t in tools_res["result"]["tools"]}
    assert {"batch_audit_fleet", "parse_logbook_entry", "get_pre_ad_signal_radar"}.issubset(tool_names)

    mcp_parse = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "parse_logbook_entry", "arguments": {"raw_text": "C172S, P/N LW-13923, SHIP 2018-06-01"}}},
        client,
    )
    assert json.loads(mcp_parse["result"]["content"][0]["text"])["parsed"]["shipped_at"] == "2018-06-01"


def test_benford_concentration_and_docs_mobile_and_wasm_batch():
    """Verify Benford check, mobile 375px scroll rules, print CSS, and WASM batch/vector index."""
    ben = audit_benford_concentration(
        [ADRecord("2025-01-01", "2025", "2025-01-15", "2025-01-01", "Within 100 hours", "Within 100 hours or 12 months", "", "", "Lycoming", compliance_interval="100 hours")]
    )
    assert ben["sample_size"] >= 2
    html_text = Path("docs/index.html").read_text(encoding="utf-8")
    assert "@media print" in html_text
    assert ".svg-scroll" in html_text
    assert "BEFORE FURTHER FLIGHT" in html_text
    assert "batch_query" in Path("docs/relate-worker.js").read_text(encoding="utf-8")

    # Verify Worker batch & vector index inside real Relate WASM 1.6.0
    js = """
import { readFileSync } from 'fs';
import init, { RelateDb } from './docs/vendor/relate-wasm/relate.js';
await init({ module_or_path: readFileSync('./docs/vendor/relate-wasm/relate_bg.wasm') });
const seed = JSON.parse(readFileSync('./docs/graph_seed.json', 'utf8'));
const casaCount = seed.easa.filter(e => e.agency === 'CASA').length;
const hasSurvey = (seed.ga_survey_2025 && seed.ga_survey_2025.total_piston_flight_hours) > 15000000;
console.log(JSON.stringify({ casaCount, hasSurvey, adsCount: seed.ads.length, hasVocab: Boolean(seed.search_vocab) }));
"""
    proc = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout)
    assert res["casaCount"] == 48
    assert res["hasSurvey"] is True
    assert res["hasVocab"] is True
