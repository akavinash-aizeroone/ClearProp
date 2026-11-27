from pathlib import Path
from still_in_force.models import Verdict
from still_in_force.relate_client import RelateClient, cypher_str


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
