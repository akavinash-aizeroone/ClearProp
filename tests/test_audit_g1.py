from __future__ import annotations

import json
from pathlib import Path

from still_in_force.ingest.audit_g1 import build_g1_audit_sample, score_g1_audit_sample
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef


def test_audit_g1_scores_clean_and_defective_records():
    clean = ADRecord(
        number="2026-04-11",
        fr_doc_num="2026-04281",
        effective_date="2026-04-08",
        publication_date="2026-03-04",
        title="Airworthiness Directives; Lycoming Engines",
        summary="Supersedes AD 2024-21-02 for Lycoming O-360 reciprocating engines.",
        body_snippet="Applies to Lycoming O-360 engines.",
        source_url="https://fr.example/2026-04-11",
        manufacturer="Lycoming",
        models=["Lycoming O-360"],
        supersession_refs=[SupersessionRef("SUPERSEDES", "2024-21-02", "Supersedes AD 2024-21-02", "https://fr.example/2026-04-11")],
        service_bulletins=[ServiceBulletinRef("Lycoming MSB 630B", "Lycoming", "630B", "", "Inspect", "Inspect", "Once", "MSB 630B", "https://fr.example/2026-04-11")],
        part_conditions=[PartCondition("LW-13923", "Rod", "Lycoming MSB 630B", "affected_part", "shipped_at", ship_date_start="2009-01-30", ship_date_end="2021-09-09", source_url="https://fr.example/2026-04-11")],
    )
    dirty_model = ADRecord(
        number="2022-16-03",
        fr_doc_num="2022-16371",
        effective_date="2022-08-15",
        publication_date="2022-07-29",
        title="Airworthiness Directives; Continental and Lycoming Engines",
        summary="Applies to Continental IO-550.",
        body_snippet="Applies to Continental IO-550.",
        source_url="https://fr.example/2022-16-03",
        manufacturer="Lycoming",
        models=["Lycoming IO-550"],
    )
    dirty_date = ADRecord(
        number="2014-23-03",
        fr_doc_num="2014-26706",
        effective_date="1978-10-30",
        publication_date="2014-11-13",
        title="Airworthiness Directives; Piper Aircraft, Inc.",
        summary="Applies to Lycoming TIGO-541.",
        body_snippet="Applies to Lycoming TIGO-541.",
        source_url="https://fr.example/2014-23-03",
        manufacturer="Lycoming",
        models=["Lycoming TIGO-541"],
    )

    sample = build_g1_audit_sample([clean, dirty_model, dirty_date], sample_size=3, seed=42)
    report = score_g1_audit_sample(sample)
    assert report["sample_size"] == 3
    assert report["passed_count"] == 1
    by_num = {item["ad_number"]: item for item in report["items"]}
    assert by_num["2026-04-11"]["verified_correct"] is True
    assert by_num["2022-16-03"]["verified_correct"] is False
    assert by_num["2014-23-03"]["verified_correct"] is False


def test_committed_audit_sample_50_meets_gate_g1():
    fixture = Path(__file__).resolve().parent / "fixtures" / "audit_sample_50.json"
    assert fixture.exists()
    data = json.loads(fixture.read_text(encoding="utf-8"))
    assert data["sample_size"] == 50
    assert data["gate_g1_passed"] is True
    assert data["pass_rate"] >= 0.90


def test_audit_g1_cli_cold_clone_fallback_when_raw_missing(tmp_path: Path):
    """audit_g1 CLI must succeed cleanly on a cold clone without data/raw/manifest.json by validating the committed fixture."""
    import subprocess
    import sys

    out_json = tmp_path / "gate_g1.json"
    proc = subprocess.run(
        [
            sys.executable, "-m", "still_in_force.ingest.audit_g1",
            "--raw-dir", str(tmp_path / "missing_raw"),
            "--fixture-out", "tests/fixtures/audit_sample_50.json",
            "--out", str(out_json),
        ],
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": "src"},
    )
    assert proc.returncode == 0, proc.stderr
    assert out_json.exists()
    assert json.loads(out_json.read_text(encoding="utf-8"))["passed_count"] == 50
