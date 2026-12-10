import json
from pathlib import Path

from still_in_force.cli import main as cli_main
from still_in_force.engine import (
    check_compliance,
    cross_authority_easa,
    get_field_telemetry,
    resolve_aircraft_engine,
    search_directives_fulltext,
)
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.mcp_server import handle_mcp_request
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict
from still_in_force.relate_client import RelateClient


def _build_enriched_test_db(tmp_path: Path) -> RelateClient:
    old_ad = ADRecord(
        "2024-21-02",
        "2024-1",
        "2024-12-05",
        "2024-10-31",
        "Lycoming Connecting Rod",
        "Connecting rod bushing inspection for Lycoming O-360",
        "LW-13923 connecting rod bushing",
        "https://fr.example/2024-21-02",
        "Lycoming",
        ["Lycoming O-360"],
    )
    new_ad = ADRecord(
        "2026-04-11",
        "2026-1",
        "2026-04-08",
        "2026-03-04",
        "Lycoming Connecting Rod Bushing Revised",
        "Supersedes AD 2024-21-02 for connecting rod bushing",
        "LW-13923 MSB 630B",
        "https://fr.example/2026-04-11",
        "Lycoming",
        ["Lycoming O-360", "Lycoming IO-360-M1A"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2024-21-02", "Supersedes 2024-21-02", "https://fr.example/2026-04-11")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 630B", "Lycoming", "630B", "", "Inspect", "Inspect", "50h", "MSB 630B", "https://fr.example/2026-04-11")],
        part_conditions=[PartCondition("LW-13923", "Bushing", "Lycoming MSB 630B", "affected_part", "shipped_at", ship_date_start="2009-01-30", ship_date_end="2021-09-09", source_url="https://fr.example/2026-04-11")],
    )
    easa_path = tmp_path / "easa.json"
    easa_path.write_text(
        json.dumps([
            {
                "id": "EASA-US-2026-04-11",
                "ad_number": "US-2026-04-11",
                "kind": "AD",
                "effective_date": "2026-04-08",
                "subject": "Connecting Rod Bushing - Inspection",
                "type_designation": "LYCOMING ENGINES:O-360",
                "ata_chapter": "72",
                "issued_by": "US",
                "models": ["Lycoming O-360"],
                "mirrors_faa": "2026-04-11",
                "superseded_by_faa": None,
                "superseded_by_easa": None,
                "source_url": "https://ad.easa.europa.eu/",
            }
        ]),
        encoding="utf-8",
    )
    signals_path = tmp_path / "signals.json"
    signals_path.write_text(
        json.dumps({
            "ad_sdr": {"2026-04-11": {"sdr_count": 4, "samples": ["Found worn LW-13923 bushing"]}},
            "part_sdr": {"LW-13923": 7},
            "model_signals": {"Lycoming O-360": {"sdr_count": 120, "cadors_count": 15}},
            "aircraft_types": [{"aircraft": "Piper PA-28-181", "engine_model": "Lycoming O-360", "observed_count": 580, "source": "TC-CCARCS"}],
        }),
        encoding="utf-8",
    )
    db = tmp_path / "enriched.rl"
    build_store_from_records([old_ad, new_ad], db, easa_path=easa_path, signals_path=signals_path)
    return RelateClient(db)


def test_fulltext_search_filters_superseded_traps_and_surfaces_easa_and_sdr(tmp_path: Path):
    client = _build_enriched_test_db(tmp_path)
    res = search_directives_fulltext(client, "connecting rod", as_of="2026-11-28")
    active_nums = [h["ad_number"] for h in res["active_hits"]]
    trap_nums = [h["ad_number"] for h in res["superseded_traps_filtered"]]
    assert "2026-04-11" in active_nums
    assert "2024-21-02" in trap_nums
    assert any(e["ad_number"] == "US-2026-04-11" for e in res["easa_hits"])

    # Aircraft resolution -> EngineModel -> active FAA AD + EASA + field telemetry
    resolved = resolve_aircraft_engine(client, "Piper PA-28-181")
    assert resolved and resolved[0]["engine_model"] == "Lycoming O-360"
    rep = check_compliance(client, aircraft="Piper PA-28-181", part="LW-13923", shipped_at="2018-06-01")
    assert rep.overall_verdict == Verdict.ACTIVE
    assert rep.query_aircraft == "Piper PA-28-181"
    assert any(e["ad_number"] == "US-2026-04-11" for e in rep.easa_cross_checks)
    assert rep.field_telemetry.get("part_sdr_count") == 7

    # Unknown aircraft triggers explicit UNKNOWN refusal
    unk = check_compliance(client, aircraft="Boeing 787-9")
    assert unk.overall_verdict == Verdict.UNKNOWN

    # Telemetry and direct EASA helpers
    easa = cross_authority_easa(client, model="Lycoming O-360")
    assert easa and easa[0]["ad_number"] == "US-2026-04-11"
    tel = get_field_telemetry(client, model="Lycoming O-360", part="LW-13923", ad_numbers=["2026-04-11"])
    assert tel["model_sdr_count"] == 120
    assert tel["ad_sdr_signals"][0]["sdr_count"] == 4


def test_mcp_server_protocol_tools_list_and_calls(tmp_path: Path, capsys):
    client = _build_enriched_test_db(tmp_path)
    init = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, client)
    assert init["result"]["serverInfo"]["name"] == "still-in-force-mcp"

    listed = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, client)
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"check_airworthiness", "trace_supersession_chain", "search_directives_fulltext", "cross_check_easa", "get_field_failure_signals"} <= names

    call_inc = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_airworthiness", "arguments": {"part": "LW-13923"}}},
        client,
    )
    payload = json.loads(call_inc["result"]["content"][0]["text"])
    assert payload["overall_verdict"] == "INCOMPLETE"

    call_ft = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_directives_fulltext", "arguments": {"query": "connecting rod"}}},
        client,
    )
    ft_payload = json.loads(call_ft["result"]["content"][0]["text"])
    assert any(h["ad_number"] == "2024-21-02" for h in ft_payload["superseded_traps_filtered"])

    assert cli_main(["--help"] if False else ["search", "--db", str(tmp_path / "enriched.rl"), "--query", "connecting rod", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["active_hits"][0]["ad_number"] == "2026-04-11"
