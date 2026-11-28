from __future__ import annotations

import argparse
import json
from pathlib import Path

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


def _ad_node_and_detail_statements(rec: ADRecord) -> list[str]:
    """Generate Cypher statements for one AD node and its model, SB, part, and AMOC edges."""
    ad_url = _fallback_url("", rec)
    ad_clause = _fallback_clause("", rec)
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
        f"a.in_corpus = true;"
    ]

    for model in rec.models:
        model_mfr = model.split(" ", 1)[0] if model.startswith(("Lycoming ", "Continental ")) else rec.manufacturer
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
        stmts.append(
            f"MATCH (s:ServiceBulletin {{id: {cypher_str(part.sb_id)}}}), (p:Part {{pn: {cypher_str(part.pn)}}}) "
            f"MERGE (s)-[c:CALLS_OUT {{source_ad: {cypher_str(rec.number)}}}]->(p) "
            f"SET c.pn_role = {cypher_str(part.pn_role)}, c.condition_field = {cypher_str(part.condition_field)}, "
            f"c.cutoff_date = {cutoff_cypher}, c.comparator = {cypher_str(part.comparator)}, "
            f"c.ship_date_start = {cypher_str(part.ship_date_start)}, c.ship_date_end = {cypher_str(part.ship_date_end)}, "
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


def _export_seed_json(client: RelateClient, seed_out: Path) -> None:
    """Export UI seed JSON directly from the built Relate store."""
    seed_out.parent.mkdir(parents=True, exist_ok=True)
    ads_rows = client.execute(
        "MATCH (a:AD) OPTIONAL MATCH (a)-[:APPLIES_TO]->(m:EngineModel) "
        "OPTIONAL MATCH (a)-[:MANDATES]->(sb:ServiceBulletin) "
        "OPTIONAL MATCH (sb)-[c:CALLS_OUT]->(p:Part) "
        "WHERE c IS NULL OR coalesce(c.source_ad, a.number) = a.number "
        "RETURN a.number AS number, toString(a.effective) AS effective, a.title AS title, "
        "a.summary AS summary, a.manufacturer AS manufacturer, a.source_url AS source_url, "
        "a.missing_field_hint AS missing_field_hint, a.in_corpus AS in_corpus, "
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
        "c.comparator AS comparator, c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end, c.source_url AS source_url"
    )[0]["rows"]
    seed_out.write_text(
        json.dumps({"ads": ads_rows, "supersedes": sup_rows, "part_rules": part_rules}, indent=2),
        encoding="utf-8",
    )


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
) -> dict[str, int]:
    """Deterministically recreate a clean Relate .rl graph from parsed ADRecords."""
    db_file = Path(db_path)
    if str(db_path) != ":memory:":
        if db_file.exists():
            db_file.unlink()
        db_file.parent.mkdir(parents=True, exist_ok=True)

    client = RelateClient(db_path)
    client.init_schema()

    stmts: list[str] = []
    for rec in records:
        stmts.extend(_ad_node_and_detail_statements(rec))
    # Second pass: create supersession/amendment/rescission links (creating placeholder legacy nodes if outside fetch window)
    for rec in records:
        stmts.extend(_supersession_statements(rec))

    client.execute_script(stmts, batch_size=35)

    if seed_out is not None:
        _export_seed_json(client, seed_out)
    if corpus_out is not None:
        _export_eval_corpus(client, corpus_out)

    return {"ads": len(records)}


def main() -> None:
    """CLI entry point to build the Relate .rl store and exports from raw Federal Register XML."""
    ap = argparse.ArgumentParser(description="Build deterministic Relate .rl store from Federal Register snapshot")
    ap.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    ap.add_argument("--seed-out", type=Path, default=Path("docs/graph_seed.json"))
    ap.add_argument("--corpus-out", type=Path, default=Path("data/eval_corpus.jsonl"))
    args = ap.parse_args()
    records = parse_manifest_corpus(args.raw_dir)
    stats = build_store_from_records(records, args.db, seed_out=args.seed_out, corpus_out=args.corpus_out)
    print(f"Built Relate store {args.db} from {stats['ads']} parsed ADs")


if __name__ == "__main__":
    main()
