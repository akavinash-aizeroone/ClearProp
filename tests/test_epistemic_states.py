from pathlib import Path

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import check_compliance
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, Verdict
from still_in_force.relate_client import RelateClient
from tests.test_graph_queries import _seed_test_db


def test_missing_install_date_triggers_incomplete_refusal(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Lycoming O-360", part="LW-13445", installed_at=None, as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.INCOMPLETE
    assert rep.findings[0].missing_field == "installed_at"
    assert rep.findings[0].ad_number == "2026-22-13"
    assert rep.disclaimer == SAFETY_DISCLAIMER


def test_pre_cutoff_install_date_proves_exempt(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Lycoming O-360", part="LW-13445", installed_at="2020-05-01", as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.EXEMPT
    assert rep.disclaimer == SAFETY_DISCLAIMER


def test_out_of_corpus_entity_returns_unknown_not_compliant(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    rep = check_compliance(client, model="Pratt & Whitney PT6A-114A", as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.UNKNOWN
    assert rep.disclaimer == SAFETY_DISCLAIMER

    part_rep = check_compliance(client, part="NONEXISTENT-PN", as_of="2026-11-28")
    assert part_rep.overall_verdict == Verdict.UNKNOWN
    assert part_rep.disclaimer == SAFETY_DISCLAIMER

    ad_rep = check_compliance(client, ad_number="1900-01-01", as_of="2026-11-28")
    assert ad_rep.overall_verdict == Verdict.UNKNOWN
    assert ad_rep.disclaimer == SAFETY_DISCLAIMER


def test_ship_date_and_serial_number_refusals_and_exemptions(tmp_path: Path):
    ship_ad = ADRecord(
        "2025-05-01",
        "2025-1",
        "2025-06-01",
        "2025-05-15",
        "Continental Ship Window",
        "Ship window rule",
        "Body",
        "https://fr.example/2025-05-01",
        "Continental",
        ["Continental IO-550"],
        service_bulletins=[
            ServiceBulletinRef("Continental SB 25-1", "Continental", "25-1", "", "Inspect", "Inspect", "Once", "Per SB", "https://fr.example/2025-05-01")
        ],
        part_conditions=[
            PartCondition(
                "654321",
                "Starter Adapter",
                "Continental SB 25-1",
                "affected_part",
                "shipped_at",
                ship_date_start="2023-01-01",
                ship_date_end="2024-12-31",
                source_url="https://fr.example/2025-05-01",
            )
        ],
    )
    serial_ad = ADRecord(
        "2025-08-02",
        "2025-2",
        "2025-08-15",
        "2025-08-01",
        "Lycoming Serial Gate",
        "Serial rule",
        "Body",
        "https://fr.example/2025-08-02",
        "Lycoming",
        ["Lycoming IO-360"],
        service_bulletins=[
            ServiceBulletinRef("Lycoming SB 25-2", "Lycoming", "25-2", "", "Inspect", "Inspect", "Once", "Per SB", "https://fr.example/2025-08-02")
        ],
        part_conditions=[
            PartCondition(
                "LW-99999",
                "Crankshaft",
                "Lycoming SB 25-2",
                "affected_part",
                "serial_number",
                source_url="https://fr.example/2025-08-02",
            )
        ],
    )
    db = tmp_path / "epistemic.rl"
    build_store_from_records([ship_ad, serial_ad], db)
    client = RelateClient(db)

    missing_ship = check_compliance(client, model="Continental IO-550", part="654321", as_of="2026-11-28")
    assert missing_ship.overall_verdict == Verdict.INCOMPLETE
    assert missing_ship.findings[0].missing_field == "shipped_at"

    outside_ship = check_compliance(client, model="Continental IO-550", part="654321", shipped_at="2022-06-01", as_of="2026-11-28")
    assert outside_ship.overall_verdict == Verdict.EXEMPT

    inside_ship = check_compliance(client, model="Continental IO-550", part="654321", shipped_at="2024-06-01", as_of="2026-11-28")
    assert inside_ship.overall_verdict == Verdict.ACTIVE

    missing_serial = check_compliance(client, model="Lycoming IO-360", part="LW-99999", as_of="2026-11-28")
    assert missing_serial.overall_verdict == Verdict.INCOMPLETE
    assert missing_serial.findings[0].missing_field == "serial_number"

    with_serial = check_compliance(client, model="Lycoming IO-360", part="LW-99999", serial_number="L-12345-51A", as_of="2026-11-28")
    assert with_serial.overall_verdict == Verdict.ACTIVE
