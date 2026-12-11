from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any


import re

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def cypher_str(value: str | None) -> str:
    """Escape a Python string into a single-quoted Cypher string literal."""
    if value is None:
        return "null"
    cleaned = _CTRL_RE.sub("", value.replace("\t", " "))
    escaped = cleaned.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "")
    return f"'{escaped}'"


SCHEMA_STATEMENTS = [
    "CREATE INDEX ad_number_idx IF NOT EXISTS FOR (a:AD) ON (a.number);",
    "CREATE INDEX model_name_idx IF NOT EXISTS FOR (m:EngineModel) ON (m.name);",
    "CREATE INDEX sb_id_idx IF NOT EXISTS FOR (s:ServiceBulletin) ON (s.id);",
    "CREATE INDEX part_pn_idx IF NOT EXISTS FOR (p:Part) ON (p.pn);",
    "CREATE INDEX easa_id_idx IF NOT EXISTS FOR (e:AuthorityDirective) ON (e.id);",
    "CREATE INDEX aircraft_name_idx IF NOT EXISTS FOR (ac:AircraftType) ON (ac.name);",
    "CREATE INDEX defect_id_idx IF NOT EXISTS FOR (d:DefectSignal) ON (d.id);",
    "CREATE FULLTEXT INDEX ad_text_ft IF NOT EXISTS FOR (a:AD) ON EACH [a.title, a.summary, a.body_snippet];",
    "CREATE FULLTEXT INDEX easa_text_ft IF NOT EXISTS FOR (e:AuthorityDirective) ON EACH [e.subject, e.type_designation];",
    "CREATE VECTOR INDEX ad_emb_idx IF NOT EXISTS FOR (a:AD) ON (a.embedding) OPTIONS {indexConfig: {`vector.dimensions`: 64, `vector.similarity_function`: 'cosine'}};",
]


class RelateClient:
    """Thin subprocess driver executing Cypher via `relate query --mode envelope`."""

    def __init__(self, db_path: str | Path, relate_bin: str = "relate") -> None:
        self.db_path = str(db_path)
        self.relate_bin = relate_bin

    def _resolve_bin(self) -> str:
        if self.relate_bin == "relate" and shutil.which("relate") is None:
            local_bin = Path.home() / ".local" / "bin" / "relate"
            if local_bin.exists():
                return str(local_bin)
        return self.relate_bin

    def _encode_param(self, value: Any) -> str:
        if value is None:
            return "null"
        if isinstance(value, (bool, int, float, str, list, dict)):
            return json.dumps(value)
        return str(value)

    def execute(self, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run one or more Cypher statements via stdin and return parsed JSON envelopes."""
        cmd = [self._resolve_bin(), "query", "-d", self.db_path, "--mode", "envelope", "--max-rows", "0"]
        if params:
            for k, v in params.items():
                # Relate --param parses JSON scalars; explicit JSON quotes keep string dates typed as strings
                cmd.extend(["--param", f"{k}={self._encode_param(v)}"])

        proc: subprocess.CompletedProcess[str] | None = None
        for attempt in range(6):
            proc = subprocess.run(cmd, input=query, capture_output=True, text=True)
            if proc.returncode == 0:
                break
            if "storage locked" in proc.stderr.lower() and attempt < 5:
                time.sleep(0.05 * (2**attempt))
                continue
            raise RuntimeError(f"Relate query failed (exit {proc.returncode}): {proc.stderr.strip()}")
        assert proc is not None

        envelopes: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            env = json.loads(line)
            if env.get("error"):
                raise RuntimeError(f"Relate Cypher error: {env['error']}")
            envelopes.append(env)
        return envelopes

    def execute_script(self, statements: list[str], batch_size: int = 40) -> list[dict[str, Any]]:
        """Execute a sequence of write statements cleanly in bounded batches."""
        results: list[dict[str, Any]] = []
        for i in range(0, len(statements), batch_size):
            batch = "\n".join(s if s.rstrip().endswith(";") else f"{s};" for s in statements[i : i + batch_size])
            results.extend(self.execute(batch))
        return results

    def init_schema(self) -> None:
        """Create idempotent property and fulltext indexes on the Relate store."""
        self.execute_script(SCHEMA_STATEMENTS)
