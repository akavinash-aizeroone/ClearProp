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
        "MATCH (n:AD)-[r:SUPERSEDES]->(o:AD) RETURN n.number AS newer, o.number AS older, r.source_url AS url"
    )[0]["rows"]
    assert rows == [{"newer": "2026-22-13", "older": "2015-19-07", "url": "https://fr.example/2026-22-13"}]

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
        "RETURN type(r) AS rel, r.source_url AS url"
    )[0]["rows"]
    assert edge_rows
    assert all(row["url"] == "https://fr.example/2024-10-05" for row in edge_rows)
