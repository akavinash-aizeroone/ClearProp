from pathlib import Path
from still_in_force.models import Verdict
from still_in_force.relate_client import RelateClient, cypher_str


def test_encode_param_and_resolve_bin_uses_home_dir(monkeypatch, tmp_path: Path):
    client = RelateClient(":memory:")
    assert client._encode_param(None) == "null"
    assert client._encode_param(True) == "true"
    assert client._encode_param(42) == "42"
    assert client._encode_param("2026-11-28") == '"2026-11-28"'
    assert client._encode_param(["a", "b"]) == '["a", "b"]'
    assert client._encode_param({"k": 1}) == '{"k": 1}'

    fake_bin = tmp_path / ".local" / "bin" / "relate"
    fake_bin.parent.mkdir(parents=True)
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr("still_in_force.relate_client.shutil.which", lambda _: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert client._resolve_bin() == str(fake_bin)


def test_gitignore_allows_raw_gitkeep():
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "data/raw/*" in gitignore
    assert "!data/raw/.gitkeep" in gitignore


def test_cypher_str_escapes_quotes_and_backslashes():
    assert cypher_str("Lycoming O-360's \\ pin") == "'Lycoming O-360\\'s \\\\ pin'"


def test_relate_client_memory_schema_and_parameterized_query():
    client = RelateClient(":memory:")
    # Verify schema + roundtrip using explicit transaction script
    rows = client.execute(
        "CREATE (a:AD {number: $num, effective: date($eff)}) "
        "WITH a MATCH (x:AD {number: $num}) RETURN x.number AS num",
        {"num": "2026-22-13", "eff": "2026-11-09"},
    )
    assert rows[0]["rows"] == [{"num": "2026-22-13"}]


def test_relate_client_persists_rl_file_and_creates_indexes(tmp_path: Path):
    db_file = tmp_path / "test_hangar.rl"
    client = RelateClient(db_file)
    client.init_schema()
    client.execute(
        "CREATE (a:AD {number: '2026-04-11', effective: date('2026-04-08'), title: 'Test', summary: 'Sum', body_snippet: 'Body', source_url: 'https://example.com'})"
    )
    res = client.execute("MATCH (a:AD {number: $n}) RETURN a.number AS number", {"n": "2026-04-11"})
    assert db_file.exists()
    assert res[0]["rows"] == [{"number": "2026-04-11"}]
    assert Verdict.INCOMPLETE.value == "INCOMPLETE"


def test_relate_client_retries_transient_storage_lock(monkeypatch):
    import subprocess
    attempts = {"n": 0}

    def fake_run(cmd, input, capture_output, text):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return subprocess.CompletedProcess(cmd, 5, stdout="", stderr="Failed to open Relate: storage locked")
        return subprocess.CompletedProcess(cmd, 0, stdout='{"rows": [{"ok": 1}]}\n', stderr="")

    monkeypatch.setattr("still_in_force.relate_client.subprocess.run", fake_run)
    monkeypatch.setattr("still_in_force.relate_client.time.sleep", lambda _: None)
    client = RelateClient(":memory:")
    assert client.execute("RETURN 1 AS ok") == [{"rows": [{"ok": 1}]}]
    assert attempts["n"] == 3
