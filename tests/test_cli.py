import json
import os
import subprocess
import sys
from pathlib import Path

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.cli import main
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.models import ADRecord
from still_in_force.relate_client import RelateClient
from tests.test_graph_queries import _seed_test_db


def test_cli_check_and_trace_json_output(tmp_path: Path, capsys):
    _seed_test_db(tmp_path)
    db = tmp_path / "test.rl"
    rc = main(["check", "--db", str(db), "--model", "Lycoming O-360", "--part", "LW-13445", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["overall_verdict"] == "INCOMPLETE"
    assert SAFETY_DISCLAIMER == out["disclaimer"]

    rc2 = main(["trace", "--db", str(db), "--ad", "2026-22-13", "--json"])
    assert rc2 == 0
    tr = json.loads(capsys.readouterr().out)
    assert tr["found"] is True
    assert "2015-19-07" in tr["supersedes_chain"]
    assert tr["disclaimer"] == SAFETY_DISCLAIMER


def test_cli_check_and_trace_text_output_and_missing_ad(tmp_path: Path, capsys):
    _seed_test_db(tmp_path)
    db = tmp_path / "test.rl"

    rc = main(["check", "--db", str(db), "--model", "Lycoming O-360", "--part", "LW-13445"])
    assert rc == 0
    txt = capsys.readouterr().out
    assert "[INCOMPLETE]" in txt
    assert "MISSING INPUT REQUIRED: installed_at" in txt
    assert SAFETY_DISCLAIMER in txt

    rc_trace = main(["trace", "--db", str(db), "--ad", "2026-22-13"])
    assert rc_trace == 0
    trace_txt = capsys.readouterr().out
    assert "AD 2026-22-13" in trace_txt
    assert "AMOC Offices" in trace_txt
    assert SAFETY_DISCLAIMER in trace_txt

    rc_missing = main(["trace", "--db", str(db), "--ad", "9999-99-99"])
    assert rc_missing == 1
    assert "not found" in capsys.readouterr().out


def test_cli_compare_and_unknown_question(tmp_path: Path, capsys):
    _seed_test_db(tmp_path)
    db = tmp_path / "test.rl"
    questions_path = tmp_path / "questions.json"
    corpus_path = tmp_path / "corpus.jsonl"

    questions_path.write_text(
        json.dumps([
            {
                "id": "Q1",
                "prompt": "Check Lycoming O-360 LW-13445",
                "model": "Lycoming O-360",
                "part": "LW-13445",
                "installed_at": "2022-01-01",
                "as_of": "2026-11-28",
            }
        ]),
        encoding="utf-8",
    )
    corpus_path.write_text(
        json.dumps({
            "ad_number": "2026-22-13",
            "title": "Current O-360 Pin",
            "summary": "Mandates MSB 667A for LW-13445",
            "body_snippet": "Lycoming O-360 LW-13445",
            "models": ["Lycoming O-360"],
        }) + "\n",
        encoding="utf-8",
    )

    rc = main([
        "compare",
        "--db", str(db),
        "--questions", str(questions_path),
        "--corpus", str(corpus_path),
        "--question-id", "Q1",
    ])
    assert rc == 0
    cmp_out = json.loads(capsys.readouterr().out)
    assert cmp_out["relate_verdict"] == "ACTIVE"
    assert "2026-22-13" in cmp_out["relate_ads"]
    assert cmp_out["rag_top5"]["predicted_ad"] == "2026-22-13"
    assert cmp_out["disclaimer"] == SAFETY_DISCLAIMER

    rc_bad = main([
        "compare",
        "--db", str(db),
        "--questions", str(questions_path),
        "--corpus", str(corpus_path),
        "--question-id", "NOPE",
    ])
    assert rc_bad == 1
    bad_captured = capsys.readouterr()
    assert "Unknown question id: NOPE" in (bad_captured.err + bad_captured.out)
    assert SAFETY_DISCLAIMER in (bad_captured.err + bad_captured.out)


def test_cli_info_handles_zero_supersessions_and_empty_store(tmp_path: Path, capsys):
    empty_db = tmp_path / "empty.rl"
    RelateClient(empty_db).init_schema()
    rc_empty = main(["info", "--db", str(empty_db)])
    assert rc_empty == 0
    empty_info = json.loads(capsys.readouterr().out)
    assert empty_info["ads"] == 0
    assert empty_info["supersedes"] == 0
    assert empty_info["models"] == 0
    assert empty_info["parts"] == 0
    assert empty_info["disclaimer"] == SAFETY_DISCLAIMER

    single_db = tmp_path / "single.rl"
    build_store_from_records(
        [
            ADRecord(
                "2020-01-01",
                "2020-1",
                "2020-02-01",
                "2020-01-15",
                "Single AD",
                "No supersession",
                "Body",
                "https://fr.example/2020",
                "Lycoming",
                ["Lycoming O-320"],
            )
        ],
        single_db,
    )
    rc_single = main(["info", "--db", str(single_db)])
    assert rc_single == 0
    single_info = json.loads(capsys.readouterr().out)
    assert single_info["ads"] == 1
    assert single_info["supersedes"] == 0
    assert single_info["models"] == 1
    assert single_info["parts"] == 0

    seeded_dir = tmp_path / "seeded"
    seeded_dir.mkdir()
    _seed_test_db(seeded_dir)
    rc_seeded = main(["info", "--db", str(seeded_dir / "test.rl")])
    assert rc_seeded == 0
    seeded_info = json.loads(capsys.readouterr().out)
    assert seeded_info["ads"] == 3
    assert seeded_info["supersedes"] == 2
    assert seeded_info["models"] == 1
    assert seeded_info["parts"] == 1


def test_module_entrypoint_help():
    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = f"{src_dir}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir
    proc = subprocess.run(
        [sys.executable, "-m", "still_in_force", "--help"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0
    assert "still-in-force" in proc.stdout
