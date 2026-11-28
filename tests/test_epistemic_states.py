from pathlib import Path

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import check_compliance
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict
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


def test_combined_ad_number_with_unmatched_or_unknown_model_and_part(tmp_path: Path):
    lyc_ad = ADRecord(
        "2026-22-13",
        "2026-1",
        "2026-11-09",
        "2026-11-09",
        "Current O-360 Pin",
        "Mandates MSB 667A for LW-13445",
        "Body",
        "https://fr.example/2026",
        "Lycoming",
        ["Lycoming O-360"],
        service_bulletins=[
            ServiceBulletinRef("Lycoming MSB 667A", "Lycoming", "667A", "", "Inspect", "Inspect", "50h", "Per MSB 667A", "https://fr.example/2026")
        ],
        part_conditions=[
            PartCondition("LW-13445", "Piston Pin", "Lycoming MSB 667A", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026")
        ],
    )
    cont_ad = ADRecord(
        "2025-05-01",
        "2025-1",
        "2025-06-01",
        "2025-05-15",
        "Continental Starter",
        "Continental starter rule",
        "Body",
        "https://fr.example/2025",
        "Continental",
        ["Continental IO-550"],
        service_bulletins=[
            ServiceBulletinRef("Continental SB 25-1", "Continental", "25-1", "", "Inspect", "Inspect", "Once", "Per SB", "https://fr.example/2025")
        ],
        part_conditions=[
            PartCondition("654321", "Starter Adapter", "Continental SB 25-1", "affected_part", source_url="https://fr.example/2025")
        ],
    )
    db = tmp_path / "combined.rl"
    build_store_from_records([lyc_ad, cont_ad], db)
    client = RelateClient(db)

    # Unknown part/model alongside a valid AD must return UNKNOWN
    assert check_compliance(client, ad_number="2026-22-13", part="NONEXISTENT-PN", as_of="2026-11-28").overall_verdict == Verdict.UNKNOWN
    assert check_compliance(client, ad_number="2026-22-13", model="Pratt & Whitney PT6A-114A", as_of="2026-11-28").overall_verdict == Verdict.UNKNOWN

    # In-corpus part/model not covered by that AD must return EXEMPT
    assert check_compliance(client, ad_number="2026-22-13", part="654321", as_of="2026-11-28").overall_verdict == Verdict.EXEMPT
    assert check_compliance(client, ad_number="2026-22-13", model="Continental IO-550", as_of="2026-11-28").overall_verdict == Verdict.EXEMPT

    # Matching model + part evaluates normally
    assert check_compliance(client, ad_number="2026-22-13", model="Lycoming O-360", part="LW-13445", installed_at="2022-05-01", as_of="2026-11-28").overall_verdict == Verdict.ACTIVE

    # No selector provided returns UNKNOWN
    assert check_compliance(client, as_of="2026-11-28").overall_verdict == Verdict.UNKNOWN


def test_ad_level_missing_field_hint_without_part_rules(tmp_path: Path):
    hint_ad = ADRecord(
        "2025-11-04",
        "2025-11",
        "2025-11-01",
        "2025-10-15",
        "Serial-Gated AD Without Part Rules",
        "Applies to certain serial numbers",
        "Body",
        "https://fr.example/2025-11-04",
        "Lycoming",
        ["Lycoming TIO-540"],
        missing_field_hint="serial_number",
    )
    db = tmp_path / "hint.rl"
    build_store_from_records([hint_ad], db)
    client = RelateClient(db)

    direct_inc = check_compliance(client, ad_number="2025-11-04", as_of="2026-11-28")
    assert direct_inc.overall_verdict == Verdict.INCOMPLETE
    assert direct_inc.findings[0].missing_field == "serial_number"

    direct_act = check_compliance(client, ad_number="2025-11-04", serial_number="L-500-61", as_of="2026-11-28")
    assert direct_act.overall_verdict == Verdict.ACTIVE
    assert direct_act.findings[0].missing_field is None

    model_inc = check_compliance(client, model="Lycoming TIO-540", as_of="2026-11-28")
    assert model_inc.overall_verdict == Verdict.INCOMPLETE
    assert model_inc.findings[0].missing_field == "serial_number"

    model_act = check_compliance(client, model="Lycoming TIO-540", serial_number="L-500-61", as_of="2026-11-28")
    assert model_act.overall_verdict == Verdict.ACTIVE
    assert model_act.findings[0].missing_field is None


def test_legacy_stub_pre_effective_and_lt_comparator(tmp_path: Path):
    ad = ADRecord(
        "2024-10-02",
        "2024-10",
        "2024-06-01",
        "2024-05-15",
        "Pre-Cutoff Only Rule",
        "Supersedes 1999-01-01; applies before 2021-01-07",
        "Body",
        "https://fr.example/2024-10-02",
        "Lycoming",
        ["Lycoming O-320"],
        supersession_refs=[
            SupersessionRef("SUPERSEDES", "1999-01-01", "Supersedes AD 1999-01-01", "https://fr.example/2024-10-02")
        ],
        service_bulletins=[
            ServiceBulletinRef("Lycoming SB 600", "Lycoming", "600", "", "Inspect", "Inspect", "Once", "Per SB 600", "https://fr.example/2024-10-02")
        ],
        part_conditions=[
            PartCondition("LW-11111", "Valve", "Lycoming SB 600", "affected_part", "installed_at", "2021-01-07", "<", source_url="https://fr.example/2024-10-02")
        ],
    )
    db = tmp_path / "branches.rl"
    build_store_from_records([ad], db)
    client = RelateClient(db)

    # Legacy stub (in_corpus=false) before superseding AD's effective date -> UNKNOWN
    stub_rep = check_compliance(client, ad_number="1999-01-01", as_of="2010-01-01")
    assert stub_rep.overall_verdict == Verdict.UNKNOWN

    # Direct AD before its own effective date -> EXEMPT
    pre_eff = check_compliance(client, ad_number="2024-10-02", as_of="2024-01-01")
    assert pre_eff.overall_verdict == Verdict.EXEMPT

    # comparator == "<": before cutoff is ACTIVE, on/after cutoff is EXEMPT
    before_cutoff = check_compliance(client, ad_number="2024-10-02", part="LW-11111", installed_at="2020-05-01", as_of="2026-11-28")
    assert before_cutoff.overall_verdict == Verdict.ACTIVE

    on_cutoff = check_compliance(client, ad_number="2024-10-02", part="LW-11111", installed_at="2021-01-07", as_of="2026-11-28")
    assert on_cutoff.overall_verdict == Verdict.EXEMPT


def test_check_compliance_normalizes_lowercase_part_half_bounded_shipped_at_and_invalid_dates(tmp_path: Path):
    import pytest

    ad_half = ADRecord(
        "2025-09-01",
        "2025-9",
        "2025-09-15",
        "2025-09-01",
        "Half-Bounded Ship Rule",
        "Applies to P/N LW-55555 shipped on or after 2020-01-01",
        "Body",
        "https://fr.example/2025-09-01",
        "Lycoming",
        ["Lycoming O-360"],
        service_bulletins=[
            ServiceBulletinRef("Lycoming SB 900", "Lycoming", "900", "", "Inspect", "Inspect", "Once", "Per SB 900", "https://fr.example/2025-09-01")
        ],
        part_conditions=[
            PartCondition(
                "LW-55555",
                "Connecting Rod",
                "Lycoming SB 900",
                "affected_part",
                "shipped_at",
                ship_date_start="2020-01-01",
                ship_date_end=None,
                source_url="https://fr.example/2025-09-01",
            )
        ],
    )
    db = tmp_path / "half.rl"
    build_store_from_records([ad_half], db)
    client = RelateClient(db)

    # Lowercase + whitespace part normalization
    lower_active = check_compliance(client, part="  lw-55555 ", shipped_at="2021-05-01", as_of="2026-11-28")
    assert lower_active.overall_verdict == Verdict.ACTIVE

    # Before half-bounded start -> EXEMPT
    lower_exempt = check_compliance(client, part="lw-55555", shipped_at="2019-12-31", as_of="2026-11-28")
    assert lower_exempt.overall_verdict == Verdict.EXEMPT

    # Invalid ISO date raises contextual ValueError
    with pytest.raises(ValueError, match="as_of"):
        check_compliance(client, part="LW-55555", shipped_at="2021-05-01", as_of="2026-99-99")
    with pytest.raises(ValueError, match="shipped_at"):
        check_compliance(client, part="LW-55555", shipped_at="not-a-date", as_of="2026-11-28")
