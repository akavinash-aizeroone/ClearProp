from pathlib import Path

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import check_compliance, trace_ad
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import (
    ADRecord,
    AmocRef,
    PartCondition,
    ServiceBulletinRef,
    SupersessionRef,
    Verdict,
)
from still_in_force.relate_client import RelateClient


def _seed_test_db(tmp_path: Path) -> RelateClient:
    r1 = ADRecord(
        "2011-26-04",
        "2011-1",
        "2012-01-17",
        "2011-12-13",
        "Legacy O-360 Pin",
        "Old rule",
        "Old body",
        "https://fr.example/2011",
        "Lycoming",
        ["Lycoming O-360"],
    )
    r2 = ADRecord(
        "2015-19-07",
        "2015-1",
        "2015-10-20",
        "2015-09-15",
        "Superseded O-360 Pin",
        "Replaces 2011-26-04",
        "Middle body",
        "https://fr.example/2015",
        "Lycoming",
        ["Lycoming O-360"],
        supersession_refs=[
            SupersessionRef("SUPERSEDES", "2011-26-04", "Replaces AD 2011-26-04", "https://fr.example/2015")
        ],
    )
    r3 = ADRecord(
        "2026-22-13",
        "2026-1",
        "2026-11-09",
        "2026-11-09",
        "Current O-360 Pin",
        "Supersedes 2015-19-07",
        "Mandates MSB 667A for LW-13445",
        "https://fr.example/2026",
        "Lycoming",
        ["Lycoming O-360"],
        supersession_refs=[
            SupersessionRef("SUPERSEDES", "2015-19-07", "Supersedes AD 2015-19-07", "https://fr.example/2026")
        ],
        service_bulletins=[
            ServiceBulletinRef(
                "Lycoming MSB 667A",
                "Lycoming",
                "667A",
                "",
                "Inspect",
                "Inspect",
                "50h",
                "Per MSB 667A",
                "https://fr.example/2026",
            )
        ],
        part_conditions=[
            PartCondition(
                "LW-13445",
                "Piston Pin",
                "Lycoming MSB 667A",
                "affected_part",
                "installed_at",
                "2021-01-07",
                ">=",
                source_url="https://fr.example/2026",
            )
        ],
        amoc_refs=[
            AmocRef(
                "AMOC-2026-22-13",
                "East Certification Branch",
                "Manager, East Certification Branch",
                "https://fr.example/2026",
            )
        ],
        missing_field_hint="installed_at",
    )
    db = tmp_path / "test.rl"
    build_store_from_records([r1, r2, r3], db)
    return RelateClient(db)


def test_point_in_time_supersession_and_trace(tmp_path: Path):
    client = _seed_test_db(tmp_path)
    # In 2026-11-28, only 2026-22-13 is active (with installed_at supplied -> ACTIVE)
    now_rep = check_compliance(client, model="Lycoming O-360", installed_at="2022-05-01", as_of="2026-11-28")
    assert now_rep.overall_verdict == Verdict.ACTIVE
    assert now_rep.disclaimer == SAFETY_DISCLAIMER
    assert [f.ad_number for f in now_rep.findings if f.verdict == Verdict.ACTIVE] == ["2026-22-13"]

    # In 2016-06-01, 2026-22-13 was not effective yet -> 2015-19-07 is active
    past_rep = check_compliance(client, model="Lycoming O-360", as_of="2016-06-01")
    assert past_rep.disclaimer == SAFETY_DISCLAIMER
    assert [f.ad_number for f in past_rep.findings if f.verdict == Verdict.ACTIVE] == ["2015-19-07"]

    # Direct check on dead 2015-19-07 in 2026 returns SUPERSEDED -> replaced by 2026-22-13
    dead_rep = check_compliance(client, ad_number="2015-19-07", as_of="2026-11-28")
    assert dead_rep.overall_verdict == Verdict.SUPERSEDED
    assert dead_rep.disclaimer == SAFETY_DISCLAIMER
    assert "2026-22-13" in dead_rep.findings[0].superseded_by

    tr = trace_ad(client, "2026-22-13")
    assert tr["found"] is True
    assert "2015-19-07" in tr["supersedes_chain"]
    assert "2011-26-04" in tr["supersedes_chain"]
    assert "East Certification Branch" in tr["amoc_offices"]

    missing_tr = trace_ad(client, "9999-99-99")
    assert missing_tr == {"found": False, "ad_number": "9999-99-99"}


def test_part_only_query_and_direct_ad_conditional_eval(tmp_path: Path):
    client = _seed_test_db(tmp_path)

    part_rep = check_compliance(client, part="LW-13445", installed_at="2022-05-01", as_of="2026-11-28")
    assert part_rep.overall_verdict == Verdict.ACTIVE
    assert part_rep.findings[0].ad_number == "2026-22-13"
    assert part_rep.disclaimer == SAFETY_DISCLAIMER

    ad_inc = check_compliance(client, ad_number="2026-22-13", as_of="2026-11-28")
    assert ad_inc.overall_verdict == Verdict.INCOMPLETE
    assert ad_inc.findings[0].missing_field == "installed_at"
    assert ad_inc.disclaimer == SAFETY_DISCLAIMER

    ad_exempt = check_compliance(client, ad_number="2026-22-13", installed_at="2020-05-01", as_of="2026-11-28")
    assert ad_exempt.overall_verdict == Verdict.EXEMPT
    assert ad_exempt.disclaimer == SAFETY_DISCLAIMER


def test_rescinds_traversal_marks_rescinded_ad_superseded(tmp_path: Path):
    old_ad = ADRecord(
        "2018-01-01",
        "2018-1",
        "2018-02-01",
        "2018-01-15",
        "Original O-540 Rule",
        "Original rule",
        "Body",
        "https://fr.example/2018",
        "Lycoming",
        ["Lycoming O-540"],
    )
    rescinding_ad = ADRecord(
        "2024-05-01",
        "2024-1",
        "2024-03-01",
        "2024-02-15",
        "Rescission of 2018-01-01",
        "Rescinds AD 2018-01-01",
        "Body",
        "https://fr.example/2024",
        "Lycoming",
        ["Lycoming O-540"],
        supersession_refs=[
            SupersessionRef("RESCINDS", "2018-01-01", "Rescinds AD 2018-01-01", "https://fr.example/2024")
        ],
    )
    db = tmp_path / "rescind.rl"
    build_store_from_records([old_ad, rescinding_ad], db)
    client = RelateClient(db)

    before = check_compliance(client, ad_number="2018-01-01", as_of="2023-01-01")
    assert before.overall_verdict == Verdict.ACTIVE

    after = check_compliance(client, ad_number="2018-01-01", as_of="2026-11-28")
    assert after.overall_verdict == Verdict.SUPERSEDED
    assert "2024-05-01" in after.findings[0].superseded_by

    model_rep = check_compliance(client, model="Lycoming O-540", as_of="2026-11-28")
    assert [f.ad_number for f in model_rep.findings] == ["2024-05-01"]

    tr = trace_ad(client, "2018-01-01")
    assert "2024-05-01" in tr["superseded_by_chain"]


def test_shared_sb_calls_out_does_not_leak_parts_or_overwrite_windows(tmp_path: Path):
    ad_old = ADRecord(
        "2024-21-02", "2024-1", "2024-12-05", "2024-11-01", "Old Rods", "Old", "Body",
        "https://fr.example/2024", "Lycoming", ["Lycoming O-360"],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Inspect", "Inspect", "50h", "MSB 480F", "https://fr.example/2024")],
        part_conditions=[PartCondition("LW-13923", "Rod", "Lycoming MSB 480F", "affected_part", "shipped_at", "2015-11-17", "between_ship_dates", "2009-01-30", "2015-11-17", "https://fr.example/2024")],
    )
    ad_new = ADRecord(
        "2026-04-11", "2026-1", "2026-04-08", "2026-03-04", "New Rods", "Supersedes 2024-21-02", "Body",
        "https://fr.example/2026-04", "Lycoming", ["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2024-21-02", "Supersedes AD 2024-21-02", "https://fr.example/2026-04")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Inspect", "Inspect", "50h", "MSB 480F", "https://fr.example/2026-04")],
        part_conditions=[PartCondition("LW-13923", "Rod", "Lycoming MSB 480F", "affected_part", "shipped_at", "2021-09-09", "between_ship_dates", "2009-01-30", "2021-09-09", "https://fr.example/2026-04")],
    )
    ad_pin = ADRecord(
        "2026-22-13", "2026-2", "2026-11-24", "2026-11-09", "Piston Pin", "Pin LW-13445", "Body",
        "https://fr.example/2026-22", "Lycoming", ["Lycoming O-320"],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Inspect", "Inspect", "50h", "MSB 480F", "https://fr.example/2026-22")],
        part_conditions=[PartCondition("LW-13445", "Pin", "Lycoming MSB 480F", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026-22")],
    )
    db = tmp_path / "shared.rl"
    build_store_from_records([ad_new, ad_old, ad_pin], db)
    client = RelateClient(db)

    # 2018-06-01 is outside 2024-21-02's 2015-11-17 end, but INSIDE 2026-04-11's 2021-09-09 end,
    # and must NOT return 2026-22-13 even though both mandate Lycoming MSB 480F.
    rep = check_compliance(client, part="LW-13923", shipped_at="2018-06-01", as_of="2026-11-28")
    assert rep.overall_verdict == Verdict.ACTIVE
    assert [f.ad_number for f in rep.findings] == ["2026-04-11"]
    assert rep.findings[0].parts == ["LW-13923"]

    # Direct check on 2026-22-13 with LW-13923 must be EXEMPT (not leaked through MSB 480F)
    pin_other_part = check_compliance(client, ad_number="2026-22-13", part="LW-13923", as_of="2026-11-28")
    assert pin_other_part.overall_verdict == Verdict.EXEMPT

    tr = trace_ad(client, "2026-22-13")
    assert tr["parts"] == ["LW-13445"]
