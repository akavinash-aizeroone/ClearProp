from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from still_in_force.ingest.parser import parse_manifest_corpus
from still_in_force.models import ADRecord, PartCondition
from still_in_force.relate_client import RelateClient, cypher_str


def _fallback_url(primary: str, rec: ADRecord) -> str:
    """Return a non-empty provenance source URL, falling back to the AD URL or number."""
    return primary.strip() or rec.source_url.strip() or rec.number


def _fallback_clause(primary: str, rec: ADRecord) -> str:
    """Return a non-empty provenance evidence clause, falling back to the AD title or number."""
    return primary.strip() or rec.title.strip() or rec.number


def _part_evidence_clause(part: PartCondition, rec: ADRecord) -> str:
    """Build a non-empty evidence clause for a CALLS_OUT edge."""
    explicit = getattr(part, "evidence_clause", "")
    if explicit and explicit.strip():
        return explicit.strip()
    part_desc = f"{part.description} ({part.pn})".strip() if part.description else part.pn
    default_clause = f"{part_desc} per {part.sb_id}".strip() if (part_desc and part.sb_id) else (part_desc or part.sb_id)
    return _fallback_clause(default_clause, rec)


def _ad_node_and_detail_statements(
    rec: ADRecord, ad_vectors: dict[str, list[float]] | None = None
) -> list[str]:
    """Generate Cypher statements for one AD node and its model, SB, part, and AMOC edges."""
    ad_url = _fallback_url("", rec)
    ad_clause = _fallback_clause("", rec)
    vec = (ad_vectors or {}).get(rec.number)
    vec_clause = f", a.embedding = {json.dumps(vec)}" if vec else ""
    stmts: list[str] = [
        f"MERGE (a:AD {{number: {cypher_str(rec.number)}}}) "
        f"SET a.fr_doc_num = {cypher_str(rec.fr_doc_num)}, "
        f"a.effective = date({cypher_str(rec.effective_date)}), "
        f"a.published = {cypher_str(rec.publication_date)}, "
        f"a.title = {cypher_str(rec.title)}, "
        f"a.summary = {cypher_str(rec.summary)}, "
        f"a.body_snippet = {cypher_str(rec.body_snippet)}, "
        f"a.manufacturer = {cypher_str(rec.manufacturer)}, "
        f"a.source_url = {cypher_str(ad_url)}, "
        f"a.missing_field_hint = {cypher_str(rec.missing_field_hint)}, "
        f"a.compliance_interval = {cypher_str(rec.compliance_interval)}, "
        f"a.terminating_action = {'true' if rec.terminating_action else 'false'}, "
        f"a.urgency_tier = {cypher_str(getattr(rec, 'urgency_tier', 'STANDARD'))}, "
        f"a.date_estimated = {'true' if getattr(rec, 'date_estimated', False) else 'false'}, "
        f"a.in_corpus = true{vec_clause};"
    ]

    for model in rec.models:
        model_mfr = (
            model.split(" ", 1)[0]
            if model.startswith(("Lycoming ", "Continental ", "Rotax ", "Piper "))
            else rec.manufacturer
        )
        stmts.append(
            f"MERGE (m:EngineModel {{name: {cypher_str(model)}}}) "
            f"SET m.manufacturer = {cypher_str(model_mfr)};"
        )
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (m:EngineModel {{name: {cypher_str(model)}}}) "
            f"MERGE (a)-[r:APPLIES_TO]->(m) "
            f"SET r.source_url = {cypher_str(ad_url)}, "
            f"r.evidence_clause = {cypher_str(ad_clause)};"
        )

    for sb in rec.service_bulletins:
        sb_url = _fallback_url(sb.source_url, rec)
        sb_clause = _fallback_clause(sb.evidence_clause, rec)
        stmts.append(
            f"MERGE (s:ServiceBulletin {{id: {cypher_str(sb.sb_id)}}}) "
            f"SET s.issuer = {cypher_str(sb.issuer)}, s.number = {cypher_str(sb.number)}, s.source_url = {cypher_str(sb_url)};"
        )
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (s:ServiceBulletin {{id: {cypher_str(sb.sb_id)}}}) "
            f"MERGE (a)-[r:MANDATES]->(s) "
            f"SET r.action_kind = {cypher_str(sb.action_kind)}, "
            f"r.evidence_clause = {cypher_str(sb_clause)}, "
            f"r.source_url = {cypher_str(sb_url)};"
        )

    for part in rec.part_conditions:
        part_url = _fallback_url(part.source_url, rec)
        part_clause = _part_evidence_clause(part, rec)
        stmts.append(
            f"MERGE (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}) "
            f"ON CREATE SET s.issuer = {cypher_str(rec.manufacturer)}, s.source_url = {cypher_str(part_url)};"
        )
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}) "
            f"MERGE (a)-[m:MANDATES]->(s) "
            f"ON CREATE SET m.action_kind = 'Inspect/Replace', "
            f"m.evidence_clause = {cypher_str(ad_clause)}, m.source_url = {cypher_str(part_url)};"
        )
        stmts.append(
            f"MERGE (p:Part {{pn: {cypher_str(part.pn)}}}) "
            f"SET p.description = {cypher_str(part.description)};"
        )
        cutoff_cypher = f"date({cypher_str(part.cutoff_date)})" if part.cutoff_date else "null"
        rule_key = (
            f"{rec.number}:{part.condition_field or 'direct'}:{part.comparator or ''}:"
            f"{part.ship_date_start or ''}:{part.ship_date_end or ''}:"
            f"{part.cutoff_date or ''}:{part.serial_range or ''}"
        )
        stmts.append(
            f"MATCH (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}), (p:Part {{pn: {cypher_str(part.pn)}}}) "
            f"MERGE (s)-[c:CALLS_OUT {{source_ad: {cypher_str(rec.number)}, rule_key: {cypher_str(rule_key)}}}]->(p) "
            f"SET c.pn_role = {cypher_str(part.pn_role)}, c.condition_field = {cypher_str(part.condition_field)}, "
            f"c.cutoff_date = {cutoff_cypher}, c.comparator = {cypher_str(part.comparator)}, "
            f"c.ship_date_start = {cypher_str(part.ship_date_start)}, c.ship_date_end = {cypher_str(part.ship_date_end)}, "
            f"c.serial_range = {cypher_str(part.serial_range)}, "
            f"c.evidence_clause = {cypher_str(part_clause)}, c.source_url = {cypher_str(part_url)};"
        )

    for amoc in rec.amoc_refs:
        amoc_url = _fallback_url(amoc.source_url, rec)
        amoc_clause = _fallback_clause(amoc.evidence_clause, rec)
        stmts.append(
            f"MERGE (k:AMOC {{ref: {cypher_str(amoc.ref)}}}) "
            f"SET k.approving_office = {cypher_str(amoc.approving_office)};"
        )
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (k:AMOC {{ref: {cypher_str(amoc.ref)}}}) "
            f"MERGE (a)-[r:ALLOWS]->(k) "
            f"SET r.evidence_clause = {cypher_str(amoc_clause)}, r.source_url = {cypher_str(amoc_url)};"
        )

    return stmts


def _supersession_statements(rec: ADRecord) -> list[str]:
    """Generate Cypher statements for supersession, amendment, and rescission edges."""
    stmts: list[str] = []
    for sup in rec.supersession_refs:
        sup_url = _fallback_url(sup.source_url, rec)
        sup_clause = _fallback_clause(sup.evidence_clause, rec)
        stmts.append(
            f"MERGE (t:AD {{number: {cypher_str(sup.target_ad)}}}) "
            f"ON CREATE SET t.effective = date('1980-01-01'), t.in_corpus = false, "
            f"t.title = {cypher_str('Referenced Prior AD ' + sup.target_ad)}, t.source_url = {cypher_str(sup_url)};"
        )
        rel_name = sup.relation_type if sup.relation_type in ("SUPERSEDES", "AMENDS", "RESCINDS") else "SUPERSEDES"
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(rec.number)}}}), (t:AD {{number: {cypher_str(sup.target_ad)}}}) "
            f"MERGE (a)-[r:{rel_name}]->(t) "
            f"SET r.evidence_clause = {cypher_str(sup_clause)}, r.source_url = {cypher_str(sup_url)};"
        )
    return stmts


def _easa_statements(
    easa_items: list[dict], known_ads: set[str], *, default_agency: str = "EASA"
) -> list[str]:
    """Generate Cypher statements for EASA/CASA cross-authority directives, SIBs, and links."""
    stmts: list[str] = []
    for item in easa_items:
        eid = str(item.get("id") or "").strip()
        if not eid:
            continue
        agency = str(item.get("agency") or default_agency).strip() or default_agency
        default_url = "https://www.legislation.gov.au/" if agency == "CASA" else "https://ad.easa.europa.eu/"
        url = str(item.get("source_url") or default_url).strip()
        eff = str(item.get("effective_date") or "").strip()
        eff_expr = f"date({cypher_str(eff)})" if len(eff) == 10 and eff[4] == "-" and eff[7] == "-" else "null"
        stmts.append(
            f"MERGE (e:AuthorityDirective {{id: {cypher_str(eid)}}}) "
            f"SET e.ad_number = {cypher_str(item.get('ad_number'))}, "
            f"e.agency = {cypher_str(agency)}, e.kind = {cypher_str(item.get('kind') or 'AD')}, "
            f"e.effective = {eff_expr}, e.effective_str = {cypher_str(eff)}, "
            f"e.subject = {cypher_str(item.get('subject'))}, "
            f"e.type_designation = {cypher_str(item.get('type_designation'))}, "
            f"e.ata_chapter = {cypher_str(item.get('ata_chapter'))}, "
            f"e.issued_by = {cypher_str(item.get('issued_by') or agency)}, "
            f"e.superseded_by_faa = {cypher_str(item.get('superseded_by_faa'))}, "
            f"e.superseded_by_easa = {cypher_str(item.get('superseded_by_easa'))}, "
            f"e.source_url = {cypher_str(url)};"
        )
        for model in item.get("models") or []:
            mfr = model.split(" ", 1)[0] if " " in model else "General"
            stmts.append(
                f"MERGE (m:EngineModel {{name: {cypher_str(model)}}}) "
                f"ON CREATE SET m.manufacturer = {cypher_str(mfr)};"
            )
            stmts.append(
                f"MATCH (e:AuthorityDirective {{id: {cypher_str(eid)}}}), (m:EngineModel {{name: {cypher_str(model)}}}) "
                f"MERGE (e)-[r:APPLIES_TO]->(m) "
                f"SET r.source_url = {cypher_str(url)}, r.agency = {cypher_str(agency)};"
            )
        mirrors = item.get("mirrors_faa")
        if mirrors and mirrors in known_ads:
            stmts.append(
                f"MATCH (e:AuthorityDirective {{id: {cypher_str(eid)}}}), (a:AD {{number: {cypher_str(mirrors)}}}) "
                f"MERGE (e)-[r:MIRRORS]->(a) SET r.source_url = {cypher_str(url)};"
            )
        sup_faa = item.get("superseded_by_faa")
        if sup_faa and sup_faa in known_ads:
            stmts.append(
                f"MATCH (e:AuthorityDirective {{id: {cypher_str(eid)}}}), (a:AD {{number: {cypher_str(sup_faa)}}}) "
                f"MERGE (a)-[r:SUPERSEDES]->(e) "
                f"SET r.source_url = {cypher_str(url)}, r.evidence_clause = {cypher_str(item.get('subject') or sup_faa)};"
            )
    return stmts


def _field_signal_statements(signals: dict, known_ads: set[str]) -> list[str]:
    """Generate Cypher statements for AircraftType airframes and SDR/CADORS DefectSignal nodes."""
    stmts: list[str] = []
    for row in signals.get("aircraft_types") or []:
        ac = str(row.get("aircraft") or "").strip()
        eng = str(row.get("engine_model") or "").strip()
        cnt = int(row.get("observed_count") or 0)
        src = str(row.get("source") or "TC-CCARCS / FAA SDR")
        if not ac or not eng:
            continue
        mfr = eng.split(" ", 1)[0] if " " in eng else "General"
        stmts.append(
            f"MERGE (ac:AircraftType {{name: {cypher_str(ac)}}}) "
            f"SET ac.source = {cypher_str(src)};"
        )
        stmts.append(
            f"MERGE (m:EngineModel {{name: {cypher_str(eng)}}}) "
            f"ON CREATE SET m.manufacturer = {cypher_str(mfr)};"
        )
        stmts.append(
            f"MATCH (ac:AircraftType {{name: {cypher_str(ac)}}}), (m:EngineModel {{name: {cypher_str(eng)}}}) "
            f"MERGE (ac)-[r:POWERED_BY]->(m) "
            f"SET r.observed_count = {cnt}, r.source = {cypher_str(src)};"
        )

    for ad_num, info in (signals.get("ad_sdr") or {}).items():
        if ad_num not in known_ads:
            continue
        cnt = int(info.get("sdr_count") or 0)
        samples = info.get("samples") or []
        sample_txt = str(samples[0]) if samples else ""
        did = f"SDR-AD-{ad_num}"
        stmts.append(
            f"MATCH (a:AD {{number: {cypher_str(ad_num)}}}) "
            f"SET a.sdr_count = {cnt}, a.sdr_sample = {cypher_str(sample_txt)};"
        )
        stmts.append(
            f"MERGE (d:DefectSignal {{id: {cypher_str(did)}}}) "
            f"SET d.entity_kind = 'AD', d.key = {cypher_str(ad_num)}, "
            f"d.sdr_count = {cnt}, d.sample = {cypher_str(sample_txt)}, d.source = 'FAA SDR 1980-2026';"
        )
        stmts.append(
            f"MATCH (d:DefectSignal {{id: {cypher_str(did)}}}), (a:AD {{number: {cypher_str(ad_num)}}}) "
            f"MERGE (d)-[r:CORROBORATES]->(a) SET r.sdr_count = {cnt}, r.source = 'FAA SDR';"
        )

    for pn, cnt in (signals.get("part_sdr") or {}).items():
        stmts.append(
            f"MATCH (p:Part {{pn: {cypher_str(pn)}}}) SET p.sdr_count = {int(cnt)};"
        )

    for model, msig in (signals.get("model_signals") or {}).items():
        sdr_c = int(msig.get("sdr_count") or 0)
        cad_c = int(msig.get("cadors_count") or 0)
        acc_c = int(msig.get("cadors_accidents") or 0)
        fat_c = int(msig.get("cadors_fatalities") or 0)
        pwr_c = int(msig.get("cadors_powerplant_events") or 0)
        rate = float(msig.get("sdr_per_100k_fleet_hours") or 0.0)
        if sdr_c == 0 and cad_c == 0 and acc_c == 0:
            continue
        stmts.append(
            f"MATCH (m:EngineModel {{name: {cypher_str(model)}}}) "
            f"SET m.sdr_count = {sdr_c}, m.cadors_count = {cad_c}, "
            f"m.cadors_accidents = {acc_c}, m.cadors_fatalities = {fat_c}, "
            f"m.cadors_powerplant_events = {pwr_c}, m.sdr_per_100k_fleet_hours = {rate};"
        )
    ga = signals.get("ga_survey_2025") or {}
    if ga.get("total_piston_flight_hours"):
        stmts.append(
            f"MERGE (d:DefectSignal {{id: 'GA-SURVEY-2025-PISTON'}}) "
            f"SET d.entity_kind = 'FLEET_EXPOSURE', d.key = 'PISTON_2025', "
            f"d.total_hours = {float(ga['total_piston_flight_hours'])}, "
            f"d.active_aircraft = {float(ga.get('total_piston_active_aircraft') or 0)}, "
            f"d.source = {cypher_str(str(ga.get('source') or 'FAA 2025 GA Survey'))};"
        )
    aaib = signals.get("uk_aaib") or {}
    if aaib.get("piston_matched_reports"):
        stmts.append(
            f"MERGE (d:DefectSignal {{id: 'UK-AAIB-PISTON-CORPUS'}}) "
            f"SET d.entity_kind = 'INVESTIGATION', d.key = 'UK_AAIB', "
            f"d.report_count = {int(aaib['piston_matched_reports'])}, "
            f"d.total_scanned = {int(aaib.get('total_scanned') or 0)}, "
            f"d.source = 'UK AAIB Official Reports';"
        )
    return stmts


def _export_seed_json(
    client: RelateClient,
    seed_out: Path,
    *,
    signals_data: dict[str, Any] | None = None,
    embeddings_data: dict[str, Any] | None = None,
    ecfr_data: dict[str, Any] | None = None,
) -> None:
    """Export UI seed JSON directly from the built Relate store."""
    seed_out.parent.mkdir(parents=True, exist_ok=True)
    ads_rows = client.execute(
        "MATCH (a:AD) OPTIONAL MATCH (a)-[:APPLIES_TO]->(m:EngineModel) "
        "OPTIONAL MATCH (a)-[:MANDATES]->(sb:ServiceBulletin) "
        "OPTIONAL MATCH (sb)-[c:CALLS_OUT]->(p:Part) "
        "WHERE c IS NULL OR coalesce(c.source_ad, a.number) = a.number "
        "RETURN a.number AS number, toString(a.effective) AS effective, a.title AS title, "
        "a.summary AS summary, a.manufacturer AS manufacturer, a.source_url AS source_url, "
        "a.missing_field_hint AS missing_field_hint, a.compliance_interval AS compliance_interval, "
        "coalesce(a.terminating_action, false) AS terminating_action, "
        "coalesce(a.urgency_tier, 'STANDARD') AS urgency_tier, a.in_corpus AS in_corpus, "
        "coalesce(a.sdr_count, 0) AS sdr_count, coalesce(a.sdr_sample, '') AS sdr_sample, "
        "a.embedding AS embedding, "
        "collect(DISTINCT m.name) AS models, collect(DISTINCT sb.id) AS service_bulletins, "
        "collect(DISTINCT p.pn) AS parts ORDER BY effective DESC, number DESC"
    )[0]["rows"]
    sup_rows = client.execute(
        "MATCH (n:AD)-[r:SUPERSEDES|AMENDS|RESCINDS]->(o:AD) "
        "RETURN n.number AS from_ad, type(r) AS rel, o.number AS to_ad, r.evidence_clause AS clause, r.source_url AS source_url"
    )[0]["rows"]
    part_rules = client.execute(
        "MATCH (a:AD)-[:MANDATES]->(sb:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
        "WHERE coalesce(c.source_ad, a.number) = a.number "
        "RETURN a.number AS ad_number, sb.id AS sb_id, p.pn AS pn, p.description AS description, "
        "c.condition_field AS condition_field, toString(c.cutoff_date) AS cutoff_date, "
        "c.comparator AS comparator, c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end, "
        "c.serial_range AS serial_range, coalesce(p.sdr_count, 0) AS sdr_count, c.source_url AS source_url"
    )[0]["rows"]
    easa_rows = client.execute(
        "MATCH (e:AuthorityDirective) "
        "OPTIONAL MATCH (e)-[:APPLIES_TO]->(m:EngineModel) "
        "OPTIONAL MATCH (e)-[:MIRRORS]->(a:AD) "
        "RETURN e.id AS id, e.ad_number AS ad_number, coalesce(e.agency, 'EASA') AS agency, "
        "e.kind AS kind, e.effective_str AS effective, "
        "e.subject AS subject, e.type_designation AS type_designation, e.ata_chapter AS ata_chapter, "
        "e.superseded_by_faa AS superseded_by_faa, e.superseded_by_easa AS superseded_by_easa, "
        "e.source_url AS source_url, a.number AS mirrors_faa, collect(DISTINCT m.name) AS models "
        "ORDER BY effective DESC, ad_number DESC"
    )[0]["rows"]
    aircraft_rows = client.execute(
        "MATCH (ac:AircraftType)-[r:POWERED_BY]->(m:EngineModel) "
        "RETURN ac.name AS aircraft, m.name AS engine_model, r.observed_count AS observed_count, r.source AS source "
        "ORDER BY observed_count DESC, aircraft ASC"
    )[0]["rows"]
    model_rows = client.execute(
        "MATCH (m:EngineModel) WHERE coalesce(m.sdr_count, 0) > 0 OR coalesce(m.cadors_count, 0) > 0 "
        "RETURN m.name AS model, coalesce(m.sdr_count, 0) AS sdr_count, coalesce(m.cadors_count, 0) AS cadors_count, "
        "coalesce(m.cadors_accidents, 0) AS cadors_accidents, coalesce(m.cadors_fatalities, 0) AS cadors_fatalities, "
        "coalesce(m.cadors_powerplant_events, 0) AS cadors_powerplant_events, "
        "coalesce(m.sdr_per_100k_fleet_hours, 0.0) AS sdr_per_100k_fleet_hours"
    )[0]["rows"]

    search_vocab: dict[str, Any] | None = None
    if embeddings_data and embeddings_data.get("vocab_centroids"):
        idf = embeddings_data.get("idf") or {}
        centroids = embeddings_data.get("vocab_centroids") or {}
        # Keep top 450 high-signal domain tokens so Graph Seed stays fast & compact in WASM
        top_tokens = sorted(centroids.keys(), key=lambda t: idf.get(t, 0.0), reverse=True)[:450]
        search_vocab = {
            "dimensions": int(embeddings_data.get("dimensions") or 64),
            "idf": {t: idf[t] for t in top_tokens if t in idf},
            "centroids": {t: centroids[t] for t in top_tokens},
        }

    seed_payload: dict[str, Any] = {
        "ads": ads_rows,
        "supersedes": sup_rows,
        "part_rules": part_rules,
        "easa": easa_rows,
        "aircraft_types": aircraft_rows,
        "model_signals": model_rows,
        "sources": (signals_data or {}).get("sources") or {},
        "ga_survey_2025": (signals_data or {}).get("ga_survey_2025") or {},
        "pre_ad_signal_clusters": ((signals_data or {}).get("pre_ad_signal_clusters") or [])[:12],
        "ecfr_anchors": ecfr_data or {},
    }
    if search_vocab:
        seed_payload["search_vocab"] = search_vocab
    seed_out.write_text(json.dumps(seed_payload, separators=(",", ":")), encoding="utf-8")


def _export_eval_corpus(client: RelateClient, corpus_out: Path) -> None:
    """Export in-corpus AD documents as JSONL directly from the built Relate store."""
    corpus_out.parent.mkdir(parents=True, exist_ok=True)
    doc_rows = client.execute(
        "MATCH (a:AD) WHERE coalesce(a.in_corpus, true) = true "
        "OPTIONAL MATCH (a)-[:APPLIES_TO]->(m:EngineModel) "
        "RETURN a.number AS ad_number, toString(a.effective) AS effective, a.title AS title, "
        "a.summary AS summary, a.body_snippet AS body_snippet, a.source_url AS source_url, "
        "collect(DISTINCT m.name) AS models ORDER BY effective DESC, ad_number DESC"
    )[0]["rows"]
    lines = [json.dumps(r) for r in doc_rows]
    corpus_out.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")


def build_store_from_records(
    records: list[ADRecord],
    db_path: Path | str,
    *,
    seed_out: Path | None = None,
    corpus_out: Path | None = None,
    easa_path: Path | None = None,
    casa_path: Path | None = None,
    signals_path: Path | None = None,
    embeddings_path: Path | None = None,
    ecfr_path: Path | None = None,
) -> dict[str, int]:
    """Deterministically recreate a clean atomic Relate .rl graph from parsed ADRecords + enrichments."""
    is_memory = str(db_path) == ":memory:"
    db_file = Path(db_path)
    if is_memory:
        target_db: Path | str = ":memory:"
    else:
        db_file.parent.mkdir(parents=True, exist_ok=True)
        target_db = db_file.with_name(f".{db_file.stem}.{os.getpid()}.tmp{db_file.suffix or '.rl'}")
        if target_db.exists():
            target_db.unlink()

    emb_data: dict[str, Any] | None = None
    ad_vectors: dict[str, list[float]] | None = None
    if embeddings_path is not None and embeddings_path.exists():
        emb_data = json.loads(embeddings_path.read_text(encoding="utf-8"))
        ad_vectors = emb_data.get("ad_vectors") or {}

    sig_data: dict[str, Any] | None = None
    if signals_path is not None and signals_path.exists():
        sig_data = json.loads(signals_path.read_text(encoding="utf-8"))

    ecfr_data: dict[str, Any] | None = None
    if ecfr_path is not None and ecfr_path.exists():
        ecfr_data = json.loads(ecfr_path.read_text(encoding="utf-8"))

    try:
        client = RelateClient(target_db)
        client.init_schema()

        stmts: list[str] = []
        for rec in records:
            stmts.extend(_ad_node_and_detail_statements(rec, ad_vectors=ad_vectors))
        for rec in records:
            stmts.extend(_supersession_statements(rec))

        known_ads = {r.number for r in records}
        easa_count = 0
        if easa_path is not None and easa_path.exists():
            easa_items = json.loads(easa_path.read_text(encoding="utf-8"))
            easa_count = len(easa_items)
            stmts.extend(_easa_statements(easa_items, known_ads, default_agency="EASA"))
        casa_count = 0
        if casa_path is not None and casa_path.exists():
            casa_items = json.loads(casa_path.read_text(encoding="utf-8"))
            casa_count = len(casa_items)
            stmts.extend(_easa_statements(casa_items, known_ads, default_agency="CASA"))
        if sig_data is not None:
            stmts.extend(_field_signal_statements(sig_data, known_ads))

        client.execute_script(stmts, batch_size=35)
        # Integrity check before atomic swap
        chk = client.execute("MATCH (a:AD) RETURN count(a) AS c")[0]["rows"]
        if records and (not chk or int(chk[0].get("c", 0)) < len(records)):
            raise RuntimeError("Relate store integrity check failed before atomic commit")

        if seed_out is not None:
            _export_seed_json(client, seed_out, signals_data=sig_data, embeddings_data=emb_data, ecfr_data=ecfr_data)
        if corpus_out is not None:
            _export_eval_corpus(client, corpus_out)

        if not is_memory:
            os.replace(target_db, db_file)

        return {"ads": len(records), "easa": easa_count, "casa": casa_count, "vectors": len(ad_vectors or {})}
    except Exception:
        if not is_memory and Path(target_db).exists():
            Path(target_db).unlink()
        raise


def main() -> None:
    """CLI entry point to build the Relate .rl store and exports from raw Federal Register XML."""
    ap = argparse.ArgumentParser(description="Build deterministic Relate .rl store from Federal Register + EASA + CASA + telemetry")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--seed-out", type=Path, default=Path("docs/graph_seed.json"))
    ap.add_argument("--corpus-out", type=Path, default=Path("data/eval_corpus.jsonl"))
    ap.add_argument("--easa-path", type=Path, default=Path("data/easa_piston.json"))
    ap.add_argument("--casa-path", type=Path, default=Path("data/casa_piston.json"))
    ap.add_argument("--signals-path", type=Path, default=Path("data/field_signals.json"))
    ap.add_argument("--embeddings-path", type=Path, default=Path("data/ad_embeddings.json"))
    ap.add_argument("--ecfr-path", type=Path, default=Path("data/ecfr_anchors.json"))
    args = ap.parse_args()
    records = parse_manifest_corpus(args.raw_dir)
    stats = build_store_from_records(
        records,
        args.db,
        seed_out=args.seed_out,
        corpus_out=args.corpus_out,
        easa_path=args.easa_path if args.easa_path.exists() else None,
        casa_path=args.casa_path if args.casa_path.exists() else None,
        signals_path=args.signals_path if args.signals_path.exists() else None,
        embeddings_path=args.embeddings_path if args.embeddings_path.exists() else None,
        ecfr_path=args.ecfr_path if args.ecfr_path.exists() else None,
    )
    print(
        f"Built Relate store {args.db} atomically: {stats['ads']} FAA ADs + "
        f"{stats['easa']} EASA + {stats['casa']} CASA + {stats['vectors']} 64-D vectors"
    )


if __name__ == "__main__":
    main()
