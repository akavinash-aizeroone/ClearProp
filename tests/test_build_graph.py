import json
from pathlib import Path
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord, AmocRef, PartCondition, ServiceBulletinRef, SupersessionRef
from still_in_force.relate_client import RelateClient


def test_build_store_creates_rl_provenance_edges_and_exports_seed(tmp_path: Path):
    old_ad = ADRecord(
        number="2015-19-07",
        fr_doc_num="2015-24000",
        effective_date="2015-10-20",
        publication_date="2015-09-15",
        title="Lycoming O-360 Piston Pin",
        summary="Legacy inspection",
        body_snippet="Legacy body",
        source_url="https://fr.example/2015-19-07",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
    )
    new_ad = ADRecord(
        number="2026-22-13",
        fr_doc_num="2026-22785",
        effective_date="2026-11-09",
        publication_date="2026-11-09",
        title="Lycoming O-360 Connecting Rod Piston Pin",
        summary="Supersedes AD 2015-19-07",
        body_snippet="Replace P/N LW-13445 per MSB 667A",
        source_url="https://fr.example/2026-22-13",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
        supersession_refs=[
            SupersessionRef("SUPERSEDES", "2015-19-07", "This AD supersedes AD 2015-19-07.", "https://fr.example/2026-22-13")
        ],
        service_bulletins=[
            ServiceBulletinRef(
                "Lycoming MSB 667A",
                "Lycoming",
                "667A",
                "",
                "Inspect pin",
                "Inspect",
                "50h",
                "Per MSB 667A",
                "https://fr.example/2026-22-13",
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
                source_url="https://fr.example/2026-22-13",
            )
        ],
        amoc_refs=[
            AmocRef("AMOC-2026-22-13", "East Certification Branch", "Manager, East Certification Branch", "https://fr.example/2026-22-13")
        ],
        missing_field_hint="installed_at",
    )

    db_file = tmp_path / "hangar.rl"
    seed_file = tmp_path / "seed.json"
    corpus_file = tmp_path / "corpus.jsonl"

    stats = build_store_from_records([old_ad, new_ad], db_file, seed_out=seed_file, corpus_out=corpus_file)
    assert stats["ads"] == 2
    assert db_file.exists()

    client = RelateClient(db_file)
    rows = client.execute(
        "MATCH (n:AD)-[r:SUPERSEDES]->(o:AD) RETURN n.number AS newer, o.number AS older, r.source_url AS url, r.evidence_clause AS clause"
    )[0]["rows"]
    assert rows == [
        {
            "newer": "2026-22-13",
            "older": "2015-19-07",
            "url": "https://fr.example/2026-22-13",
            "clause": "This AD supersedes AD 2015-19-07.",
        }
    ]

    prov_rows = client.execute(
        "MATCH ()-[r:SUPERSEDES|APPLIES_TO|MANDATES|CALLS_OUT|ALLOWS]->() "
        "RETURN type(r) AS rel, r.source_url AS url, r.evidence_clause AS clause"
    )[0]["rows"]
    assert {"SUPERSEDES", "APPLIES_TO", "MANDATES", "CALLS_OUT", "ALLOWS"}.issubset({row["rel"] for row in prov_rows})
    assert all(isinstance(row["url"], str) and row["url"].strip() for row in prov_rows)
    assert all(isinstance(row["clause"], str) and row["clause"].strip() for row in prov_rows)

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    assert len(seed["ads"]) == 2
    assert len(seed["supersedes"]) == 1
    assert corpus_file.read_text(encoding="utf-8").count("\n") == 2


def test_build_store_handles_legacy_placeholders_and_null_cutoff(tmp_path: Path):
    ad = ADRecord(
        number="2024-10-05",
        fr_doc_num="2024-11111",
        effective_date="2024-05-01",
        publication_date="2024-04-15",
        title="Continental IO-550 Cylinder",
        summary="Amends AD 1999-01-02 and rescinds AD 1998-03-04",
        body_snippet="Inspect P/N 654321",
        source_url="https://fr.example/2024-10-05",
        manufacturer="Continental",
        models=["Continental IO-550"],
        supersession_refs=[
            SupersessionRef("AMENDS", "1999-01-02", "Amends AD 1999-01-02.", "https://fr.example/2024-10-05"),
            SupersessionRef("RESCINDS", "1998-03-04", "Rescinds AD 1998-03-04.", "https://fr.example/2024-10-05"),
        ],
        part_conditions=[
            PartCondition(
                "654321",
                "Cylinder Assembly",
                "Continental AD 2024-10-05 Direct",
                "affected_part",
                condition_field=None,
                cutoff_date=None,
                comparator=None,
                source_url="https://fr.example/2024-10-05",
            )
        ],
    )

    db_file = tmp_path / "hangar.rl"
    seed_file = tmp_path / "seed.json"
    corpus_file = tmp_path / "corpus.jsonl"

    stats = build_store_from_records([ad], db_file, seed_out=seed_file, corpus_out=corpus_file)
    assert stats["ads"] == 1

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    # 1 in-corpus AD + 2 referenced legacy placeholder ADs
    assert len(seed["ads"]) == 3
    assert len(seed["supersedes"]) == 2
    assert len(seed["part_rules"]) == 1
    assert seed["part_rules"][0]["cutoff_date"] is None
    # corpus_out excludes out-of-corpus placeholder ADs
    corpus_lines = [json.loads(line) for line in corpus_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [row["ad_number"] for row in corpus_lines] == ["2024-10-05"]

    client = RelateClient(db_file)
    edge_rows = client.execute(
        "MATCH ()-[r:APPLIES_TO|MANDATES|CALLS_OUT|AMENDS|RESCINDS]->() "
        "RETURN type(r) AS rel, r.source_url AS url, r.evidence_clause AS clause"
    )[0]["rows"]
    assert edge_rows
    assert all(row["url"] == "https://fr.example/2024-10-05" for row in edge_rows)
    assert all(isinstance(row["clause"], str) and row["clause"].strip() for row in edge_rows)


def test_build_store_provenance_fallbacks_across_all_seven_edge_types(tmp_path: Path):
    ad = ADRecord(
        number="2026-99-01",
        fr_doc_num="2026-99001",
        effective_date="2026-10-01",
        publication_date="2026-09-15",
        title="",
        summary="Fallback provenance test",
        body_snippet="Test body",
        source_url="",
        manufacturer="Lycoming",
        models=["Lycoming O-320"],
        supersession_refs=[
            SupersessionRef("SUPERSEDES", "2010-01-01", "", ""),
            SupersessionRef("AMENDS", "2011-02-02", "", ""),
            SupersessionRef("RESCINDS", "2012-03-03", "", ""),
        ],
        service_bulletins=[
            ServiceBulletinRef("Lycoming SB 100", "Lycoming", "100", "", "SB Title", "Inspect", "25h", "", ""),
        ],
        part_conditions=[
            PartCondition("PN-001", "", "Lycoming SB 100", "affected_part", source_url=""),
        ],
        amoc_refs=[
            AmocRef("AMOC-2026-99-01", "NY ACO", "", ""),
        ],
    )

    db_file = tmp_path / "fallback.rl"
    build_store_from_records([ad], db_file)

    client = RelateClient(db_file)
    rows = client.execute(
        "MATCH ()-[r:SUPERSEDES|AMENDS|RESCINDS|APPLIES_TO|MANDATES|CALLS_OUT|ALLOWS]->() "
        "RETURN type(r) AS rel, r.source_url AS url, r.evidence_clause AS clause"
    )[0]["rows"]
    expected_rels = {"SUPERSEDES", "AMENDS", "RESCINDS", "APPLIES_TO", "MANDATES", "CALLS_OUT", "ALLOWS"}
    assert {row["rel"] for row in rows} == expected_rels
    assert all(isinstance(row["url"], str) and row["url"].strip() for row in rows)
    assert all(isinstance(row["clause"], str) and row["clause"].strip() for row in rows)


def test_calls_out_isolated_across_ads_sharing_service_bulletin(tmp_path: Path):
    ad_old = ADRecord(
        number="2024-21-02",
        fr_doc_num="2024-1",
        effective_date="2024-12-05",
        publication_date="2024-11-01",
        title="Connecting Rods Old",
        summary="Old window",
        body_snippet="Old body",
        source_url="https://fr.example/2024-21-02",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
        service_bulletins=[
            ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Oil inspect", "Inspect", "50h", "Per MSB 480F", "https://fr.example/2024-21-02"),
        ],
        part_conditions=[
            PartCondition("LW-13923", "Connecting Rod", "Lycoming MSB 480F", "affected_part", "shipped_at", "2015-11-17", "between_ship_dates", "2009-01-30", "2015-11-17", "https://fr.example/2024-21-02"),
        ],
    )
    ad_new = ADRecord(
        number="2026-04-11",
        fr_doc_num="2026-1",
        effective_date="2026-04-08",
        publication_date="2026-03-04",
        title="Connecting Rods Expanded",
        summary="Supersedes 2024-21-02",
        body_snippet="Expanded body",
        source_url="https://fr.example/2026-04-11",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2024-21-02", "Supersedes AD 2024-21-02", "https://fr.example/2026-04-11")],
        service_bulletins=[
            ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Oil inspect", "Inspect", "50h", "Per MSB 480F", "https://fr.example/2026-04-11"),
        ],
        part_conditions=[
            PartCondition("LW-13923", "Connecting Rod", "Lycoming MSB 480F", "affected_part", "shipped_at", "2021-09-09", "between_ship_dates", "2009-01-30", "2021-09-09", "https://fr.example/2026-04-11"),
        ],
    )
    ad_pin = ADRecord(
        number="2026-22-13",
        fr_doc_num="2026-2",
        effective_date="2026-11-24",
        publication_date="2026-11-09",
        title="Piston Pin",
        summary="Piston pin LW-13445",
        body_snippet="Pin body",
        source_url="https://fr.example/2026-22-13",
        manufacturer="Lycoming",
        models=["Lycoming O-320"],
        service_bulletins=[
            ServiceBulletinRef("Lycoming MSB 480F", "Lycoming", "480F", "", "Oil inspect", "Inspect", "50h", "Per MSB 480F", "https://fr.example/2026-22-13"),
        ],
        part_conditions=[
            PartCondition("LW-13445", "Piston Pin", "Lycoming MSB 480F", "affected_part", "installed_at", "2021-01-07", ">=", source_url="https://fr.example/2026-22-13"),
        ],
    )

    db_file = tmp_path / "shared_sb.rl"
    seed_file = tmp_path / "seed.json"
    # Build with newer AD first, then older AD, to ensure older AD never overwrites newer AD's edge
    build_store_from_records([ad_new, ad_old, ad_pin], db_file, seed_out=seed_file)

    client = RelateClient(db_file)
    edge_rows = client.execute(
        "MATCH (:ServiceBulletin {id: 'Lycoming MSB 480F'})-[c:CALLS_OUT]->(p:Part) "
        "RETURN c.source_ad AS source_ad, p.pn AS pn, c.ship_date_end AS ship_end "
        "ORDER BY source_ad, pn"
    )[0]["rows"]
    assert edge_rows == [
        {"source_ad": "2024-21-02", "pn": "LW-13923", "ship_end": "2015-11-17"},
        {"source_ad": "2026-04-11", "pn": "LW-13923", "ship_end": "2021-09-09"},
        {"source_ad": "2026-22-13", "pn": "LW-13445", "ship_end": None},
    ]

    seed = json.loads(seed_file.read_text(encoding="utf-8"))
    ads_by_num = {a["number"]: a for a in seed["ads"]}
    assert ads_by_num["2026-04-11"]["parts"] == ["LW-13923"]
    assert ads_by_num["2026-22-13"]["parts"] == ["LW-13445"]
    rules_by_ad = {(r["ad_number"], r["pn"]): r for r in seed["part_rules"]}
    assert set(rules_by_ad.keys()) == {
        ("2024-21-02", "LW-13923"),
        ("2026-04-11", "LW-13923"),
        ("2026-22-13", "LW-13445"),
    }
    assert rules_by_ad[("2026-04-11", "LW-13923")]["ship_date_end"] == "2021-09-09"
