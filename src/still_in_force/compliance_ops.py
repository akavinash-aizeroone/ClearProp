from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from still_in_force.models import ComplianceFinding, ComplianceReport, Verdict
from still_in_force.relate_client import RelateClient

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,}")
_RANGE_NUM_RE = re.compile(r"\b(\d{3,10})\s*(?:-|to|through|thru)\s*(\d{3,10})\b", re.I)


@lru_cache(maxsize=4)
def _load_json_cached(path_str: str) -> dict[str, Any]:
    p = Path(path_str)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _resolve_data_file(rel: str) -> Path:
    candidates = [
        Path(rel),
        Path(__file__).resolve().parents[2] / rel,
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def embed_query_offline(query: str, embeddings_path: Path | None = None) -> list[float] | None:
    """Embed a free-text query deterministically into the 64-D corpus semantic vector space (zero runtime API)."""
    ep = embeddings_path or _resolve_data_file("data/ad_embeddings.json")
    data = _load_json_cached(str(ep))
    centroids = data.get("vocab_centroids") or {}
    idf = data.get("idf") or {}
    dim = int(data.get("dimensions") or 64)
    if not centroids:
        return None
    toks = TOKEN_RE.findall((query or "").lower())
    vec = [0.0] * dim
    hits = 0
    for tok in toks:
        if tok in centroids:
            w = float(idf.get(tok, 1.0))
            c = centroids[tok]
            for i in range(dim):
                vec[i] += w * float(c[i])
            hits += 1
        elif "-" in tok:
            for sub in tok.split("-"):
                if sub in centroids:
                    w = float(idf.get(sub, 1.0)) * 0.7
                    c = centroids[sub]
                    for i in range(dim):
                        vec[i] += w * float(c[i])
                    hits += 1
    if hits == 0:
        return None
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 5) for v in vec]


def _extract_leading_digits(raw: str | None) -> int | None:
    if not raw:
        return None
    m = re.search(r"(\d{3,10})", str(raw).strip())
    return int(m.group(1)) if m else None


def compute_boundary_advisories(
    ad_number: str,
    *,
    effective_date: str | None,
    rules: list[dict[str, Any]],
    as_of: str | None,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
) -> list[dict[str, Any]]:
    """Surface non-blocking typo/near-boundary callouts (+-14d date or +-5 serial)."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def _add(kind: str, detail: str) -> None:
        key = (ad_number, kind, detail)
        if key not in seen:
            seen.add(key)
            out.append({"ad_number": ad_number, "kind": kind, "message": detail})

    if as_of and effective_date:
        try:
            d_eff = date.fromisoformat(str(effective_date)[:10])
            d_asof = date.fromisoformat(str(as_of)[:10])
            delta = (d_asof - d_eff).days
            if 0 < abs(delta) <= 14:
                _add(
                    "near_effective_date",
                    f"AD {ad_number}: Check date {as_of} is within {abs(delta)} day(s) of AD effective date {effective_date}; verify logbook date.",
                )
        except ValueError:
            pass

    for r in rules:
        field_name = str(r.get("condition_field") or "")
        for cond_val, raw_in in (
            (r.get("cutoff_date"), shipped_at if "ship" in field_name else installed_at),
            (r.get("ship_date_start"), shipped_at),
            (r.get("ship_date_end"), shipped_at),
        ):
            if not cond_val or not raw_in:
                continue
            try:
                dc = date.fromisoformat(str(cond_val)[:10])
                di = date.fromisoformat(str(raw_in)[:10])
                delta = abs((di - dc).days)
                if 0 <= delta <= 14:
                    _add(
                        "near_cutoff_date",
                        f"AD {ad_number}: Input date {raw_in} is within {delta} day(s) of rule boundary {cond_val}; double-check log entry for typos.",
                    )
            except ValueError:
                pass

        sn_rng = r.get("serial_range")
        sn_num = _extract_leading_digits(serial_number)
        if sn_rng and sn_num is not None:
            for lo_s, hi_s in _RANGE_NUM_RE.findall(str(sn_rng)):
                lo, hi = int(lo_s), int(hi_s)
                if (0 < lo - sn_num <= 5) or (0 < sn_num - hi <= 5):
                    _add(
                        "near_serial_boundary",
                        f"AD {ad_number}: Serial {serial_number} sits within 5 units of affected range {lo_s}-{hi_s}; verify data plate.",
                    )
    return out


def coalesce_findings(findings: list[ComplianceFinding]) -> tuple[dict[str, list[str]], list[dict[str, Any]], dict[str, Any]]:
    """Coalesce minimal missing fields, shared Service Bulletins, and operational summary counts."""
    missing_map: dict[str, list[str]] = {}
    sb_map: dict[str, dict[str, Any]] = {}
    counts = {"ACTIVE": 0, "SUPERSEDED": 0, "EXEMPT": 0, "INCOMPLETE": 0, "UNKNOWN": 0}
    urgency = {"BEFORE_FURTHER_FLIGHT": 0, "URGENT_TIS": 0, "RECURRING": 0, "STANDARD": 0}

    for f in findings:
        v = f.verdict.value if hasattr(f.verdict, "value") else str(f.verdict)
        if v in counts:
            counts[v] += 1
        u = getattr(f, "urgency_tier", "STANDARD") or "STANDARD"
        if v == "ACTIVE" and u in urgency:
            urgency[u] += 1
        if v == "INCOMPLETE" and f.missing_field and f.ad_number:
            missing_map.setdefault(f.missing_field, [])
            if f.ad_number not in missing_map[f.missing_field]:
                missing_map[f.missing_field].append(f.ad_number)
        if v in ("ACTIVE", "INCOMPLETE") and f.ad_number:
            for sb in f.service_bulletins:
                entry = sb_map.setdefault(sb, {"sb_id": sb, "ad_numbers": [], "parts": []})
                if f.ad_number not in entry["ad_numbers"]:
                    entry["ad_numbers"].append(f.ad_number)
                for p in f.parts:
                    if p not in entry["parts"]:
                        entry["parts"].append(p)

    sorted_missing = dict(sorted(missing_map.items(), key=lambda kv: len(kv[1]), reverse=True))
    shared_sbs = sorted(sb_map.values(), key=lambda x: len(x["ad_numbers"]), reverse=True)
    summary = {
        "verdict_counts": counts,
        "urgency_counts": urgency,
        "total_findings": len(findings),
        "grounding_ads": urgency["BEFORE_FURTHER_FLIGHT"],
    }
    return sorted_missing, shared_sbs, summary


def build_compliance_receipt(
    report: ComplianceReport,
    *,
    db_path: str | Path | None = None,
    shipped_at: str | None = None,
    installed_at: str | None = None,
    serial_number: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic SHA-256 W3C PROV-O style compliance proof receipt."""
    query_obj = {
        "aircraft": report.query_aircraft,
        "model": report.query_model,
        "part": report.query_part,
        "as_of": report.as_of,
        "shipped_at": shipped_at,
        "installed_at": installed_at,
        "serial_number": serial_number,
    }
    query_hash = hashlib.sha256(json.dumps(query_obj, sort_keys=True).encode("utf-8")).hexdigest()

    store_hash = "memory"
    if db_path and str(db_path) != ":memory:" and Path(db_path).is_file():
        h = hashlib.sha256()
        with Path(db_path).open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        store_hash = h.hexdigest()

    provenance_rows = [
        {
            "ad_number": f.ad_number,
            "verdict": f.verdict.value if hasattr(f.verdict, "value") else str(f.verdict),
            "urgency_tier": getattr(f, "urgency_tier", "STANDARD"),
            "effective_date": f.effective_date,
            "superseded_by": f.superseded_by,
            "amended_by": f.amended_by,
            "service_bulletins": f.service_bulletins,
            "parts": f.parts,
        }
        for f in report.findings
    ]
    core_payload = {
        "schema": "still-in-force/prov-o-receipt/v1",
        "regulation_basis": ["14 CFR 39.13", "14 CFR 43.9", "14 CFR 91.417(a)(2)(v)"],
        "query": query_obj,
        "query_hash": query_hash,
        "store_sha256": store_hash,
        "overall_verdict": report.overall_verdict.value,
        "provenance": provenance_rows,
    }
    receipt_hash = hashlib.sha256(json.dumps(core_payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        **core_payload,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "receipt_hash": receipt_hash,
    }


def verify_compliance_receipt(receipt: dict[str, Any], db_path: str | Path | None = None) -> dict[str, Any]:
    """Verify integrity hash and store SHA-256 binding of a previously exported ComplianceReceipt."""
    core_keys = ("schema", "regulation_basis", "query", "query_hash", "store_sha256", "overall_verdict", "provenance")
    core = {k: receipt.get(k) for k in core_keys}
    expected_qhash = hashlib.sha256(json.dumps(receipt.get("query"), sort_keys=True).encode("utf-8")).hexdigest()
    expected_rhash = hashlib.sha256(json.dumps(core, sort_keys=True).encode("utf-8")).hexdigest()

    store_ok = True
    if db_path and str(db_path) != ":memory:" and Path(db_path).is_file():
        h = hashlib.sha256()
        with Path(db_path).open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        store_ok = receipt.get("store_sha256") == h.hexdigest()

    query_ok = receipt.get("query_hash") == expected_qhash
    hash_ok = receipt.get("receipt_hash") == expected_rhash
    return {
        "valid": bool(query_ok and hash_ok and store_ok),
        "query_hash_ok": query_ok,
        "receipt_hash_ok": hash_ok,
        "store_sha256_ok": store_ok,
    }


def load_ecfr_anchors(ecfr_path: Path | None = None) -> list[dict[str, str]]:
    ep = ecfr_path or _resolve_data_file("data/ecfr_anchors.json")
    data = _load_json_cached(str(ep))
    return list(data.values()) if isinstance(data, dict) else []


def get_pre_ad_signal_radar(
    client: RelateClient,
    *,
    signals_path: Path | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Surface exposure-normalized defect signals, CADORS fatalities, and UK AAIB corroboration."""
    sp = signals_path or _resolve_data_file("data/field_signals.json")
    sig = _load_json_cached(str(sp))
    clusters = (sig.get("pre_ad_signal_clusters") or [])[:limit]
    if not clusters:
        rows = client.execute(
            "MATCH (m:EngineModel) WHERE coalesce(m.sdr_count, 0) > 0 OR coalesce(m.cadors_count, 0) > 0 "
            "RETURN m.name AS model, coalesce(m.sdr_count, 0) AS sdr_count, coalesce(m.cadors_count, 0) AS cadors_count, "
            "coalesce(m.cadors_accidents, 0) AS cadors_accidents, coalesce(m.cadors_fatalities, 0) AS cadors_fatalities, "
            "coalesce(m.sdr_per_100k_fleet_hours, 0.0) AS sdr_per_100k_fleet_hours "
            "ORDER BY cadors_fatalities DESC, sdr_count DESC LIMIT $lim",
            {"lim": limit},
        )[0]["rows"]
        clusters = rows
    return {
        "sources": sig.get("sources") or {},
        "ga_survey_2025": sig.get("ga_survey_2025") or {},
        "uk_aaib_recent": ((sig.get("uk_aaib") or {}).get("recent_samples") or [])[:5],
        "clusters": clusters,
    }


def search_directives_hybrid(
    client: RelateClient,
    query: str,
    *,
    as_of: str = "2026-11-28",
    limit: int = 10,
    rrf_k: int = 60,
    embeddings_path: Path | None = None,
) -> dict[str, Any]:
    """Fuse native Relate Lucene fulltext + Relate VECTOR INDEX (ad_emb_idx) via RRF + supersession filter."""
    from still_in_force.engine import _get_superseding_ads_as_of, _sanitize_lucene_query

    q_ft = _sanitize_lucene_query(query)
    if not q_ft:
        return {"query": "", "as_of": as_of, "active_hits": [], "superseded_traps_filtered": [], "easa_hits": [], "search_mode": "hybrid_rrf"}

    bm25_rows = client.execute(
        "CALL db.index.fulltext.queryNodes('ad_text_ft', $q) YIELD node, score "
        "WITH node AS ad, score "
        "WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf) "
        "RETURN ad.number AS ad_number, ad.title AS title, toString(ad.effective) AS effective, "
        "coalesce(ad.sdr_count, 0) AS sdr_count, coalesce(ad.urgency_tier, 'STANDARD') AS urgency_tier, score "
        "ORDER BY score DESC LIMIT $lim",
        {"q": q_ft, "asOf": as_of, "lim": max(15, limit * 2)},
    )[0]["rows"]

    vec_rows: list[dict[str, Any]] = []
    qvec = embed_query_offline(query, embeddings_path=embeddings_path)
    if qvec is not None:
        try:
            vec_rows = client.execute(
                "CALL db.index.vector.queryNodes('ad_emb_idx', $k, $qvec) YIELD node, score "
                "WITH node AS ad, score "
                "WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf) "
                "RETURN ad.number AS ad_number, ad.title AS title, toString(ad.effective) AS effective, "
                "coalesce(ad.sdr_count, 0) AS sdr_count, coalesce(ad.urgency_tier, 'STANDARD') AS urgency_tier, score",
                {"k": max(15, limit * 2), "qvec": qvec, "asOf": as_of},
            )[0]["rows"]
        except Exception:
            vec_rows = []

    fused: dict[str, dict[str, Any]] = {}
    for rank, row in enumerate(bm25_rows, start=1):
        num = row["ad_number"]
        item = fused.setdefault(num, {**row, "rrf_score": 0.0, "bm25_score": float(row.get("score") or 0.0), "vector_score": 0.0})
        item["rrf_score"] += 1.0 / (rrf_k + rank)
    for rank, row in enumerate(vec_rows, start=1):
        num = row["ad_number"]
        item = fused.setdefault(num, {**row, "rrf_score": 0.0, "bm25_score": 0.0, "vector_score": float(row.get("score") or 0.0)})
        item["vector_score"] = max(item["vector_score"], float(row.get("score") or 0.0))
        item["rrf_score"] += 1.0 / (rrf_k + rank)

    ranked = sorted(fused.values(), key=lambda r: (r["rrf_score"], r["bm25_score"]), reverse=True)[:limit]
    active_hits: list[dict[str, Any]] = []
    traps: list[dict[str, Any]] = []
    for row in ranked:
        sup_by = _get_superseding_ads_as_of(client, row["ad_number"], as_of)
        item = {
            "ad_number": row["ad_number"],
            "title": row["title"],
            "effective": row["effective"],
            "sdr_count": row.get("sdr_count", 0),
            "urgency_tier": row.get("urgency_tier", "STANDARD"),
            "score": round(row["rrf_score"], 5),
            "bm25_score": round(row["bm25_score"], 4),
            "vector_score": round(row["vector_score"], 4),
            "superseded_by": sup_by,
        }
        if sup_by:
            traps.append(item)
        else:
            active_hits.append(item)

    easa_rows = client.execute(
        "CALL db.index.fulltext.queryNodes('easa_text_ft', $q) YIELD node, score "
        "RETURN node.ad_number AS ad_number, coalesce(node.agency, 'EASA') AS agency, node.kind AS kind, "
        "node.effective_str AS effective, node.subject AS subject, node.source_url AS source_url, score "
        "ORDER BY score DESC LIMIT 5",
        {"q": q_ft},
    )[0]["rows"]

    return {
        "query": q_ft,
        "as_of": as_of,
        "search_mode": "hybrid_vector_bm25_rrf" if vec_rows else "fulltext_bm25",
        "vector_hits_used": len(vec_rows),
        "active_hits": active_hits,
        "superseded_traps_filtered": traps,
        "easa_hits": easa_rows,
    }


def batch_audit_fleet(
    client: RelateClient,
    fleet_rows: list[dict[str, Any]],
    *,
    as_of: str = "2026-11-28",
    evaluator: Callable[..., ComplianceReport],
) -> dict[str, Any]:
    """Evaluate a multi-aircraft fleet roster and return aggregate grounding + missing-fact summary."""
    results: list[dict[str, Any]] = []
    counts = {"ACTIVE": 0, "INCOMPLETE": 0, "EXEMPT": 0, "SUPERSEDED": 0, "UNKNOWN": 0}
    grounding_tails: list[str] = []

    for idx, row in enumerate(fleet_rows, start=1):
        tail = str(row.get("tail") or row.get("tail_number") or f"TAIL-{idx}")
        rep = evaluator(
            client,
            model=row.get("model"),
            part=row.get("part"),
            ad_number=row.get("ad_number"),
            aircraft=row.get("aircraft"),
            installed_at=row.get("installed_at"),
            shipped_at=row.get("shipped_at"),
            serial_number=row.get("serial_number"),
            as_of=str(row.get("as_of") or as_of),
        )
        ov = rep.overall_verdict.value
        if ov in counts:
            counts[ov] += 1
        grounding_ads = [f.ad_number for f in rep.findings if f.verdict == Verdict.ACTIVE and f.urgency_tier == "BEFORE_FURTHER_FLIGHT" and f.ad_number]
        if grounding_ads:
            grounding_tails.append(tail)
        results.append(
            {
                "tail": tail,
                "aircraft": rep.query_aircraft,
                "model": rep.query_model,
                "part": rep.query_part,
                "overall_verdict": ov,
                "grounding_ads": grounding_ads,
                "active_ads": [f.ad_number for f in rep.findings if f.verdict == Verdict.ACTIVE and f.ad_number],
                "incomplete_fields": list(rep.coalesced_missing_fields.keys()),
                "findings_count": len(rep.findings),
            }
        )
    return {
        "as_of": as_of,
        "total_aircraft": len(results),
        "verdict_summary": counts,
        "grounding_tails": grounding_tails,
        "results": results,
    }


def export_markdown_vault(db_path: Path, out_dir: Path, relate_bin: str = "relate") -> dict[str, Any]:
    """Export the Relate .rl graph capsule into a git-diffable Obsidian Markdown Knowledge Vault."""
    resolved_bin = relate_bin
    if resolved_bin == "relate" and shutil.which("relate") is None:
        local_bin = Path.home() / ".local" / "bin" / "relate"
        if local_bin.exists():
            resolved_bin = str(local_bin)
    if out_dir.exists():
        shutil.rmtree(out_dir)

    with tempfile.TemporaryDirectory(prefix="sif_vault_prep_") as tmp_dir:
        staged_rl = Path(tmp_dir) / "staged.rl"
        subprocess.run([resolved_bin, "clone", str(db_path), str(staged_rl)], capture_output=True, text=True, check=True)
        stage_client = RelateClient(staged_rl, relate_bin=resolved_bin)
        stage_client.execute_script(
            [
                "MATCH (a:AD) SET a.name = a.number, a.title = a.number + ' - ' + left(coalesce(a.title, ''), 80);",
                "MATCH (e:AuthorityDirective) SET e.name = coalesce(e.agency, 'EASA') + '-' + coalesce(e.id, e.ad_number), e.title = left(coalesce(e.subject, ''), 120);",
                "MATCH (d:DefectSignal) SET d.name = d.id, d.title = d.id;",
                "MATCH (k:AMOC) SET k.name = k.ref;",
                "MATCH (p:Part) SET p.name = left(p.pn, 80);",
                "MATCH (s:ServiceBulletin) SET s.name = left(s.id, 80);",
                "MATCH (ac:AircraftType) SET ac.name = left(ac.name, 80);",
                "MATCH (m:EngineModel) SET m.name = left(m.name, 80);",
            ]
        )
        cmd = [
            resolved_bin,
            "-d",
            str(out_dir),
            "--load",
            str(staged_rl),
            "--snapshot-format",
            "markdown",
            "--markdown-body-properties",
            "AD=title;summary;body_snippet|AuthorityDirective=subject",
            "-c",
            "MATCH (a:AD) RETURN count(a) AS ad_nodes",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    md_files = list(out_dir.rglob("*.md"))
    return {"out_dir": str(out_dir), "markdown_files": len(md_files), "stdout": proc.stdout.strip()}
