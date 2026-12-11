from __future__ import annotations

import re
from datetime import date
from typing import Any

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.ingest.parser import normalize_ad_number
from still_in_force.models import ComplianceFinding, ComplianceReport, Verdict
from still_in_force.relate_client import RelateClient

_AD_RULES_QUERY = (
    "MATCH (ad:AD {number: $ad})-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
    "WHERE coalesce(c.source_ad, ad.number) = ad.number AND ($part IS NULL OR p.pn = $part) "
    "RETURN ad.number AS ad_number, p.pn AS pn, c.condition_field AS condition_field, "
    "toString(c.cutoff_date) AS cutoff_date, c.comparator AS comparator, "
    "c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end, "
    "c.serial_range AS serial_range"
)

_MODEL_MATCH_EXPR = (
    "(toLower(m.name) = toLower($model) "
    "OR toLower(m.name) ENDS WITH (' ' + toLower($model)) "
    "OR toLower(m.name) STARTS WITH (toLower($model) + '-') "
    "OR toLower(m.name) CONTAINS (' ' + toLower($model) + '-') "
    "OR toLower($model) STARTS WITH (toLower(m.name) + '-') "
    "OR (toLower(m.name) STARTS WITH 'rotax 91' "
    "AND (toLower(m.name) ENDS WITH '2a' OR toLower(m.name) ENDS WITH '2f' OR toLower(m.name) ENDS WITH '2s' OR toLower(m.name) ENDS WITH '4f') "
    "AND toLower($model) IN [toLower(m.name) + '1', toLower(m.name) + '2', toLower(m.name) + '3', toLower(m.name) + '4']))"
)


def _normalize_model_query(raw: str | None) -> str | None:
    """Normalize real-world legacy manufacturer aliases, FAA SDR codes, and spacing/zero-O typos in queries."""
    if not raw or not raw.strip():
        return None
    s = re.sub(r"\s+", " ", raw.strip()).rstrip("*")
    s = re.sub(r"^(?:Avco|Textron)\s+Lycoming\b", "Lycoming", s, flags=re.IGNORECASE)
    s = re.sub(r"^LYC\b", "Lycoming", s, flags=re.IGNORECASE)
    s = re.sub(r"^Teledyne\s+Continental(?:\s+Motors)?\b", "Continental", s, flags=re.IGNORECASE)
    s = re.sub(r"^Continental\s+(?:Motors|Aerospace(?:\s+Technologies)?)\b", "Continental", s, flags=re.IGNORECASE)
    s = re.sub(r"^(?:CONT|TCM|TELED)\b", "Continental", s, flags=re.IGNORECASE)
    s = re.sub(r"^(?:Bombardier|BRP)[-\s]*(?:Rotax|Powertrain)\b", "Rotax", s, flags=re.IGNORECASE)
    s = re.sub(r"^Rotax\s+ROTAX", "Rotax ", s, flags=re.IGNORECASE)
    s = re.sub(r"^(?:Thielert|THIELT|Technify(?:\s+Motors)?)\b", "Continental", s, flags=re.IGNORECASE)
    s = re.sub(r"^AUSTRO\b(?!\s+Engine\b)", "Austro Engine", s, flags=re.IGNORECASE)
    s = re.sub(r"^HARTZL\b", "Hartzell", s, flags=re.IGNORECASE)
    s = re.sub(r"^MCAULY\b", "McCauley", s, flags=re.IGNORECASE)
    s = re.sub(r"^SNSNCH\b", "Sensenich", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+SERIES$", "", s, flags=re.IGNORECASE)
    # Registry typo '0-320' -> 'O-320'
    s = re.sub(r"\b0-(\d{3,4})\b", r"O-\1", s)
    # Spaced/compact Thielert diesel 'TAE1250299' or 'TAE 125-02-99' -> 'TAE 125-02-99'
    s = re.sub(r"\bTAE\s*(\d{3})-?(\d{2})-?(\d{2,3})\b", r"TAE \1-\2-\3", s, flags=re.IGNORECASE)
    # Hyphenate compact or spaced piston model codes: 'IO 520' -> 'IO-520', 'O360J2A' -> 'O-360-J2A'
    s = re.sub(
        r"\b(AEIO|AIO|GO|GSO|GTSIO|HIO|HO|IGSO|IGO|IO|IOF|IVO|LHIO|LIO|LO|LTIO|LTSIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TSIO|TSIOF|TVO|VO|VSO)(?:[-\s]+)?(\d{3,4})(?:-?([A-Z]\w*))?\b",
        lambda m: f"{m.group(1)}-{m.group(2)}" + (f"-{m.group(3)}" if m.group(3) else ""),
        s,
        flags=re.IGNORECASE,
    )
    # Compact Hartzell propeller codes: 'HCC2YK2' / 'HCC2YR1BF' -> 'HC-C2YK-2' / 'HC-C2YR-1BF'
    s = re.sub(r"\bHC([CEFM]\d[A-Z]{2})-?([A-Z0-9]+)\b", r"HC-\1-\2", s, flags=re.IGNORECASE)
    s = re.sub(r"\bHC([CEFM]\d[A-Z]+)\b", r"HC-\1", s, flags=re.IGNORECASE)
    # Collapse space in Rotax variants like '912 ULS' -> '912ULS'
    s = re.sub(r"\b(91[2456])\s+(ULS|UL|IS|ISC\d?|A\d?|F\d?|S\d?)\b", r"\1\2", s, flags=re.IGNORECASE)
    return s


def _parse_iso_date(raw: str, field_name: str) -> date:
    """Parse an ISO YYYY-MM-DD date string or raise a contextual ValueError."""
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date for {field_name}: {raw!r} (expected YYYY-MM-DD).") from exc


def _make_report(
    model: str | None,
    part: str | None,
    as_of: str,
    overall: Verdict,
    findings: list[ComplianceFinding],
    *,
    aircraft: str | None = None,
    easa_cross_checks: list[dict[str, Any]] | None = None,
    field_telemetry: dict[str, Any] | None = None,
) -> ComplianceReport:
    """Build a ComplianceReport with the mandatory safety disclaimer attached."""
    return ComplianceReport(
        model,
        part,
        as_of,
        overall,
        findings,
        SAFETY_DISCLAIMER,
        query_aircraft=aircraft,
        easa_cross_checks=easa_cross_checks or [],
        field_telemetry=field_telemetry or {},
    )


def _sanitize_lucene_query(raw: str) -> str:
    """Escape Lucene special tokens while preserving meaningful alphanumeric search terms."""
    tokens = re.findall(r"[A-Za-z0-9]+", raw or "")
    return " ".join(tokens)


def resolve_aircraft_engine(client: RelateClient, aircraft: str) -> list[dict[str, Any]]:
    """Resolve an AircraftType name (exact or substring) to powered piston EngineModels."""
    clean = (aircraft or "").strip()
    if not clean:
        return []
    exact = client.execute(
        "MATCH (ac:AircraftType)-[r:POWERED_BY]->(m:EngineModel) "
        "WHERE toLower(ac.name) = toLower($aircraft) "
        "RETURN ac.name AS aircraft, m.name AS engine_model, "
        "coalesce(r.observed_count, 0) AS observed_count, coalesce(r.source, '') AS source "
        "ORDER BY observed_count DESC",
        {"aircraft": clean},
    )[0]["rows"]
    if exact:
        return exact
    return client.execute(
        "MATCH (ac:AircraftType)-[r:POWERED_BY]->(m:EngineModel) "
        "WHERE toLower(ac.name) CONTAINS toLower($aircraft) "
        "RETURN ac.name AS aircraft, m.name AS engine_model, "
        "coalesce(r.observed_count, 0) AS observed_count, coalesce(r.source, '') AS source "
        "ORDER BY observed_count DESC",
        {"aircraft": clean},
    )[0]["rows"]


def cross_authority_easa(
    client: RelateClient,
    *,
    model: str | None = None,
    ad_numbers: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Find EASA ADs and SIBs linked by EngineModel match or FAA AD mirror."""
    norm_model = _normalize_model_query(model)
    seen: dict[str, dict[str, Any]] = {}
    if norm_model:
        rows = client.execute(
            f"MATCH (e:AuthorityDirective)-[:APPLIES_TO]->(m:EngineModel) "
            f"WHERE {_MODEL_MATCH_EXPR} "
            "RETURN DISTINCT e.ad_number AS ad_number, e.kind AS kind, e.effective_str AS effective, "
            "e.subject AS subject, e.superseded_by_faa AS superseded_by_faa, "
            "e.superseded_by_easa AS superseded_by_easa, e.source_url AS source_url "
            "ORDER BY effective DESC, ad_number DESC LIMIT 12",
            {"model": norm_model},
        )[0]["rows"]
        for r in rows:
            seen[str(r["ad_number"])] = r
    if ad_numbers:
        rows = client.execute(
            "MATCH (e:AuthorityDirective)-[:MIRRORS]->(a:AD) "
            "WHERE a.number IN $ads "
            "RETURN DISTINCT e.ad_number AS ad_number, e.kind AS kind, e.effective_str AS effective, "
            "e.subject AS subject, e.superseded_by_faa AS superseded_by_faa, "
            "e.superseded_by_easa AS superseded_by_easa, e.source_url AS source_url, "
            "a.number AS mirrors_faa "
            "ORDER BY effective DESC, ad_number DESC LIMIT 12",
            {"ads": ad_numbers},
        )[0]["rows"]
        for r in rows:
            seen.setdefault(str(r["ad_number"]), r)
    return list(seen.values())[:12]


def get_field_telemetry(
    client: RelateClient,
    *,
    model: str | None = None,
    part: str | None = None,
    ad_numbers: list[str] | None = None,
) -> dict[str, Any]:
    """Retrieve aggregated FAA SDR and TC CADORS field signals linked to queried entities."""
    telemetry: dict[str, Any] = {}
    norm_model = _normalize_model_query(model)
    if norm_model:
        mrows = client.execute(
            f"MATCH (m:EngineModel) WHERE {_MODEL_MATCH_EXPR} "
            "RETURN sum(coalesce(m.sdr_count, 0)) AS sdr_count, sum(coalesce(m.cadors_count, 0)) AS cadors_count",
            {"model": norm_model},
        )[0]["rows"]
        if mrows and (mrows[0].get("sdr_count") or mrows[0].get("cadors_count")):
            telemetry["model_sdr_count"] = int(mrows[0]["sdr_count"] or 0)
            telemetry["model_cadors_count"] = int(mrows[0]["cadors_count"] or 0)
    if part:
        prows = client.execute(
            "MATCH (p:Part {pn: $part}) RETURN coalesce(p.sdr_count, 0) AS sdr_count",
            {"part": part.strip().upper()},
        )[0]["rows"]
        if prows and prows[0].get("sdr_count"):
            telemetry["part_sdr_count"] = int(prows[0]["sdr_count"])
    if ad_numbers:
        arows = client.execute(
            "MATCH (d:DefectSignal)-[:CORROBORATES]->(a:AD) WHERE a.number IN $ads "
            "RETURN a.number AS ad_number, d.sdr_count AS sdr_count, d.sample AS sample "
            "ORDER BY d.sdr_count DESC LIMIT 5",
            {"ads": ad_numbers},
        )[0]["rows"]
        if arows:
            telemetry["ad_sdr_signals"] = arows
    return telemetry


def search_directives_fulltext(
    client: RelateClient,
    query: str,
    *,
    as_of: str = "2026-11-28",
    limit: int = 12,
) -> dict[str, Any]:
    """Search FAA & EASA directives via Relate native FULLTEXT index, then filter supersessions in-graph."""
    _parse_iso_date(as_of, "as_of")
    clean_q = _sanitize_lucene_query(query)
    if not clean_q:
        return {"query": query, "as_of": as_of, "active_hits": [], "superseded_traps_filtered": [], "easa_hits": []}

    rows = client.execute(
        "CALL db.index.fulltext.queryNodes('ad_text_ft', $q) YIELD node, score "
        "WITH node AS ad, score "
        "WHERE coalesce(ad.in_corpus, true) = true AND ad.effective <= date($asOf) "
        "OPTIONAL MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) "
        "WHERE all(x IN nodes(sp) WHERE x.effective <= date($asOf)) "
        "WITH ad, score, collect(DISTINCT newer.number) AS superseded_by "
        "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.title AS title, "
        "ad.source_url AS source_url, coalesce(ad.sdr_count, 0) AS sdr_count, "
        "score, superseded_by "
        "ORDER BY score DESC LIMIT $limit",
        {"q": clean_q, "asOf": as_of, "limit": int(limit)},
    )[0]["rows"]

    active_hits = [r for r in rows if not r.get("superseded_by")]
    superseded_traps = [r for r in rows if r.get("superseded_by")]

    easa_hits = client.execute(
        "CALL db.index.fulltext.queryNodes('easa_text_ft', $q) YIELD node, score "
        "RETURN node.ad_number AS ad_number, node.kind AS kind, node.effective_str AS effective, "
        "node.subject AS subject, node.superseded_by_faa AS superseded_by_faa, "
        "node.superseded_by_easa AS superseded_by_easa, node.source_url AS source_url, score "
        "ORDER BY score DESC LIMIT 6",
        {"q": clean_q},
    )[0]["rows"]

    return {
        "query": query,
        "as_of": as_of,
        "active_hits": active_hits,
        "superseded_traps_filtered": superseded_traps,
        "easa_hits": easa_hits,
    }


def _serial_in_numeric_ranges(serial_number: str, serial_range: str | None) -> bool | None:
    """Return True/False if both serial and range are pure numeric bounds; None if non-numeric/ambiguous."""
    if not serial_range:
        return None
    s_clean = serial_number.strip()
    cleaned = re.sub(r"\b(?:serial\s+numbers?|S/Ns?|No\.?s?|inclusive|and\s+(?!up\b|higher\b)|or)\b", " ", serial_range, flags=re.IGNORECASE)
    chunks = [c.strip(" ,;") for c in re.split(r"[;,]", cleaned) if c.strip(" ,;")]
    if not chunks:
        return None
    if any(s_clean.upper() == c.upper() for c in chunks):
        return True
    if not re.fullmatch(r"\d+", s_clean):
        return None
    s_val = int(s_clean)

    intervals: list[tuple[int, int]] = []
    for chunk in chunks:
        up_m = re.fullmatch(r"(\d+)\s+and\s+(?:up|higher)", chunk, re.IGNORECASE)
        if up_m:
            intervals.append((int(up_m.group(1)), 10**18))
            continue
        rng = re.fullmatch(r"(\d+)\s*(through|thru|to|-)\s*(\d+)", chunk, re.IGNORECASE)
        if rng:
            lo_str, sep, hi_str = rng.group(1), rng.group(2), rng.group(3)
            lo, hi = int(lo_str), int(hi_str)
            # Hyphenated part/serial suffixes like '82976-01' are single IDs, never inverted numeric intervals [1, 82976]
            if sep == "-" and (lo > hi or (len(lo_str) >= 4 and len(hi_str) <= 2 and hi_str.startswith("0"))):
                return None
            if lo > hi:
                return None
            intervals.append((lo, hi))
            continue
        single = re.fullmatch(r"(\d+)", chunk)
        if single:
            v = int(single.group(1))
            intervals.append((v, v))
            continue
        return None

    return any(lo <= s_val <= hi for lo, hi in intervals)


def _eval_part_condition(
    rule: dict[str, Any],
    *,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
) -> tuple[Verdict, str | None, str]:
    """Evaluate a single part-level conditional applicability rule against caller facts."""
    cond_field = rule.get("condition_field")
    if not cond_field:
        return Verdict.ACTIVE, None, "Direct part/AD applicability with no prerequisite fact missing."

    cutoff = rule.get("cutoff_date")
    comp = rule.get("comparator")
    s_start = rule.get("ship_date_start")
    s_end = rule.get("ship_date_end")

    if cond_field == "installed_at":
        if not installed_at:
            return Verdict.INCOMPLETE, "installed_at", f"Requires P/N {rule.get('pn')} installation date vs cutoff {cutoff}."
        inst_dt = _parse_iso_date(installed_at, "installed_at")
        if cutoff:
            cutoff_dt = _parse_iso_date(cutoff, "cutoff_date")
            if comp == ">=" and inst_dt < cutoff_dt:
                return Verdict.EXEMPT, None, f"Installed {installed_at} before applicability cutoff {cutoff}."
            if comp == "<" and inst_dt >= cutoff_dt:
                return Verdict.EXEMPT, None, f"Installed {installed_at} on or after exemption cutoff {cutoff}."
        return Verdict.ACTIVE, None, f"Installation date {installed_at} triggers AD applicability."

    if cond_field == "shipped_at":
        if not shipped_at:
            return Verdict.INCOMPLETE, "shipped_at", f"Requires P/N {rule.get('pn')} ship date vs affected window {s_start or '..'}..{s_end or '..'}."
        ship_dt = _parse_iso_date(shipped_at, "shipped_at")
        if s_start and ship_dt < _parse_iso_date(s_start, "ship_date_start"):
            return Verdict.EXEMPT, None, f"Ship date {shipped_at} outside affected start {s_start}."
        if s_end and ship_dt > _parse_iso_date(s_end, "ship_date_end"):
            return Verdict.EXEMPT, None, f"Ship date {shipped_at} outside affected end {s_end}."
        return Verdict.ACTIVE, None, f"Ship date {shipped_at} falls inside affected range {s_start or '*'}..{s_end or '*'}."

    if cond_field == "serial_number":
        if not serial_number:
            return Verdict.INCOMPLETE, "serial_number", f"AD {rule.get('ad_number')} applicability depends on engine/component serial number."
        sn_range = rule.get("serial_range")
        in_rng = _serial_in_numeric_ranges(serial_number, sn_range)
        if in_rng is False:
            return Verdict.EXEMPT, None, f"Serial number {serial_number} is outside affected serial ranges ({sn_range})."
        if in_rng is True:
            return Verdict.ACTIVE, None, f"Serial number {serial_number} falls inside affected serial range ({sn_range})."
        return Verdict.ACTIVE, None, f"Serial number {serial_number} supplied; manual serial table check required per AD text."

    return Verdict.ACTIVE, None, "Applicable under current AD scope."


def _evaluate_ad_rules(
    client: RelateClient,
    ad_number: str,
    *,
    part: str | None,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
    default_reason: str,
    missing_hint: str | None = None,
) -> tuple[Verdict, str | None, str]:
    """Fetch and aggregate part-level conditional rules for one AD (INCOMPLETE > ACTIVE > EXEMPT)."""
    rules = client.execute(_AD_RULES_QUERY, {"ad": ad_number, "part": part})[0]["rows"]
    if not rules:
        hint_values = {
            "installed_at": installed_at,
            "shipped_at": shipped_at,
            "serial_number": serial_number,
        }
        if missing_hint in hint_values and not hint_values[missing_hint]:
            return (
                Verdict.INCOMPLETE,
                missing_hint,
                f"AD {ad_number} applicability depends on {missing_hint}; supply {missing_hint} to complete assessment.",
            )
        return Verdict.ACTIVE, None, default_reason

    verdicts = [
        _eval_part_condition(
            rule,
            installed_at=installed_at,
            shipped_at=shipped_at,
            serial_number=serial_number,
        )
        for rule in rules
    ]
    for target in (Verdict.INCOMPLETE, Verdict.ACTIVE):
        match = next((v for v in verdicts if v[0] == target), None)
        if match is not None:
            return match
    return verdicts[0]


def _check_corpus_selectors(
    client: RelateClient,
    *,
    model: str | None,
    part: str | None,
    as_of: str,
    ad_number: str | None = None,
) -> ComplianceReport | None:
    """Return an UNKNOWN report if a provided model or part selector is absent from the FAA AD corpus."""
    if model:
        model_exists = client.execute(
            f"MATCH (ad:AD)-[:APPLIES_TO]->(m:EngineModel) "
            f"WHERE coalesce(ad.in_corpus, true) = true AND {_MODEL_MATCH_EXPR} "
            f"RETURN m.name AS name LIMIT 1",
            {"model": model},
        )[0]["rows"]
        if not model_exists:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.UNKNOWN,
                [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"Engine model '{model}' not found in pinned FAA piston-engine AD corpus.")],
            )

    if part:
        part_exists = client.execute("MATCH (p:Part {pn: $part}) RETURN p.pn AS pn", {"part": part})[0]["rows"]
        if not part_exists:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.UNKNOWN,
                [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"Part P/N '{part}' not found in pinned FAA piston-engine AD corpus.")],
            )

    return None


def _single_ad_report(
    model: str | None,
    part: str | None,
    as_of: str,
    verdict: Verdict,
    row: dict[str, Any],
    reason: str,
    *,
    superseded_by: list[str] | None = None,
    missing_field: str | None = None,
) -> ComplianceReport:
    """Build a single-finding ComplianceReport from an AD metadata row."""
    finding = ComplianceFinding(
        verdict,
        row["ad_number"],
        row["effective"],
        superseded_by=superseded_by or [],
        amended_by=row["amended_by"],
        service_bulletins=row["service_bulletins"],
        parts=row["parts"],
        missing_field=missing_field,
        reason=reason,
        source_url=row["source_url"],
    )
    return _make_report(model, part, as_of, verdict, [finding])


def _check_single_ad(
    client: RelateClient,
    ad_number: str,
    *,
    model: str | None,
    part: str | None,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
    as_of: str,
) -> ComplianceReport:
    """Evaluate a direct single-AD lookup including supersession and conditional part gates."""
    rows = client.execute(
        "MATCH (ad:AD {number: $ad}) "
        "OPTIONAL MATCH p1 = (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) "
        "  WHERE all(x IN nodes(p1) WHERE x.effective <= date($asOf)) "
        "OPTIONAL MATCH (amender:AD)-[:AMENDS]->(ad) WHERE amender.effective <= date($asOf) "
        "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
        "OPTIONAL MATCH (sb)-[c:CALLS_OUT]->(p:Part) WHERE c IS NULL OR coalesce(c.source_ad, ad.number) = ad.number "
        "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.source_url AS source_url, "
        "coalesce(ad.in_corpus, true) AS in_corpus, "
        "collect(DISTINCT newer.number) AS superseded_by, collect(DISTINCT amender.number) AS amended_by, "
        "collect(DISTINCT sb.id) AS service_bulletins, collect(DISTINCT p.pn) AS parts, "
        "ad.missing_field_hint AS missing_hint",
        {"ad": ad_number, "asOf": as_of},
    )[0]["rows"]
    if not rows:
        return _make_report(
            model,
            part,
            as_of,
            Verdict.UNKNOWN,
            [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"AD {ad_number} is absent from the pinned FAA piston-engine corpus.")],
        )

    selector_unknown = _check_corpus_selectors(client, model=model, part=part, as_of=as_of, ad_number=ad_number)
    if selector_unknown is not None:
        return selector_unknown

    row = rows[0]
    if row["superseded_by"]:
        return _single_ad_report(
            model,
            part,
            as_of,
            Verdict.SUPERSEDED,
            row,
            f"AD {row['ad_number']} is superseded/rescinded as of {as_of} by {', '.join(row['superseded_by'])}.",
            superseded_by=row["superseded_by"],
        )

    if not row["in_corpus"]:
        return _make_report(
            model,
            part,
            as_of,
            Verdict.UNKNOWN,
            [
                ComplianceFinding(
                    Verdict.UNKNOWN,
                    ad_number,
                    reason=f"AD {ad_number} is only a referenced legacy stub outside the pinned FAA corpus.",
                    source_url=row["source_url"],
                )
            ],
        )

    if row["effective"] and _parse_iso_date(row["effective"], "effective_date") > _parse_iso_date(as_of, "as_of"):
        return _single_ad_report(
            model,
            part,
            as_of,
            Verdict.EXEMPT,
            row,
            f"AD {ad_number} is not yet effective as of {as_of} (effective {row['effective']}).",
        )

    if model:
        applies_model = client.execute(
            f"MATCH (ad:AD {{number: $ad}})-[:APPLIES_TO]->(m:EngineModel) "
            f"WHERE {_MODEL_MATCH_EXPR} RETURN m.name AS name",
            {"ad": ad_number, "model": model},
        )[0]["rows"]
        if not applies_model:
            return _single_ad_report(
                model,
                part,
                as_of,
                Verdict.EXEMPT,
                row,
                f"AD {ad_number} does not apply to engine model '{model}'.",
            )

    if part and part not in row["parts"]:
        return _single_ad_report(
            model,
            part,
            as_of,
            Verdict.EXEMPT,
            row,
            f"AD {ad_number} does not call out part P/N '{part}'.",
        )

    verdict, missing, reason = _evaluate_ad_rules(
        client,
        ad_number,
        part=part,
        installed_at=installed_at,
        shipped_at=shipped_at,
        serial_number=serial_number,
        default_reason=f"AD {ad_number} is in force as of {as_of}.",
        missing_hint=row["missing_hint"],
    )
    return _single_ad_report(model, part, as_of, verdict, row, reason, missing_field=missing)


def _check_model_or_part(
    client: RelateClient,
    *,
    model: str | None,
    part: str | None,
    installed_at: str | None,
    shipped_at: str | None,
    serial_number: str | None,
    as_of: str,
) -> ComplianceReport:
    """Resolve active in-force ADs for an engine model and/or part number as of a date."""
    selector_unknown = _check_corpus_selectors(client, model=model, part=part, as_of=as_of)
    if selector_unknown is not None:
        return selector_unknown

    cypher = (
        "MATCH (ad:AD) "
        "WHERE ad.effective <= date($asOf) AND coalesce(ad.in_corpus, true) = true "
        "  AND NOT EXISTS { MATCH sp = (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE all(x IN nodes(sp) WHERE x.effective <= date($asOf)) } "
        + (f"AND EXISTS {{ (ad)-[:APPLIES_TO]->(m:EngineModel) WHERE {_MODEL_MATCH_EXPR} }} " if model else "")
        + ("AND EXISTS { (ad)-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) WHERE p.pn = $part AND coalesce(c.source_ad, ad.number) = ad.number } " if part else "")
        + "OPTIONAL MATCH (amender:AD)-[:AMENDS]->(ad) WHERE amender.effective <= date($asOf) "
        + "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
        + "OPTIONAL MATCH (sb)-[c2:CALLS_OUT]->(pt:Part) WHERE c2 IS NULL OR coalesce(c2.source_ad, ad.number) = ad.number "
        + "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.source_url AS source_url, "
        + "ad.missing_field_hint AS missing_hint, "
        + "collect(DISTINCT amender.number) AS amended_by, collect(DISTINCT sb.id) AS service_bulletins, "
        + "collect(DISTINCT pt.pn) AS parts ORDER BY effective DESC, ad_number DESC"
    )
    params: dict[str, Any] = {"asOf": as_of}
    if model:
        params["model"] = model
    if part:
        params["part"] = part
    active_rows = client.execute(cypher, params)[0]["rows"]
    if not active_rows:
        # Entity exists in corpus (_check_corpus_selectors passed), so inspect why no AD is active as of asOf
        any_rows = client.execute(
            "MATCH (ad:AD) WHERE coalesce(ad.in_corpus, true) = true "
            + (f"AND EXISTS {{ (ad)-[:APPLIES_TO]->(m:EngineModel) WHERE {_MODEL_MATCH_EXPR} }} " if model else "")
            + ("AND EXISTS { (ad)-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) WHERE p.pn = $part AND coalesce(c.source_ad, ad.number) = ad.number } " if part else "")
            + "RETURN ad.number AS ad_number, toString(ad.effective) AS effective LIMIT 5",
            params,
        )[0]["rows"]
        if any_rows:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.EXEMPT,
                [ComplianceFinding(Verdict.EXEMPT, None, reason=f"All matching FAA directives for model={model}, part={part} in records are rescinded or not yet effective as of {as_of}.")],
            )
        return _make_report(
            model,
            part,
            as_of,
            Verdict.EXEMPT,
            [ComplianceFinding(Verdict.EXEMPT, None, reason=f"No matching directive connects engine model={model} with part={part} in these FAA records.")],
        )

    findings: list[ComplianceFinding] = []
    for row in active_rows:
        verdict, missing, reason = _evaluate_ad_rules(
            client,
            row["ad_number"],
            part=part,
            installed_at=installed_at,
            shipped_at=shipped_at,
            serial_number=serial_number,
            default_reason=f"Binding active AD as of {as_of}.",
            missing_hint=row["missing_hint"],
        )
        findings.append(
            ComplianceFinding(
                verdict=verdict,
                ad_number=row["ad_number"],
                effective_date=row["effective"],
                amended_by=row["amended_by"],
                service_bulletins=row["service_bulletins"],
                parts=row["parts"],
                missing_field=missing,
                reason=reason,
                source_url=row["source_url"],
            )
        )

    verdicts = {f.verdict for f in findings}
    if Verdict.ACTIVE in verdicts:
        overall = Verdict.ACTIVE
    elif Verdict.INCOMPLETE in verdicts:
        overall = Verdict.INCOMPLETE
    else:
        overall = Verdict.EXEMPT
    return _make_report(model, part, as_of, overall, findings)


def check_compliance(
    client: RelateClient,
    *,
    model: str | None = None,
    part: str | None = None,
    ad_number: str | None = None,
    aircraft: str | None = None,
    installed_at: str | None = None,
    shipped_at: str | None = None,
    serial_number: str | None = None,
    as_of: str = "2026-11-28",
) -> ComplianceReport:
    """Resolve binding ADs and enforce deterministic INCOMPLETE/UNKNOWN epistemic refusals."""
    _parse_iso_date(as_of, "as_of")
    if installed_at:
        _parse_iso_date(installed_at, "installed_at")
    if shipped_at:
        _parse_iso_date(shipped_at, "shipped_at")

    aircraft_clean = aircraft.strip() if aircraft and aircraft.strip() else None
    model = _normalize_model_query(model)
    part = part.strip().upper() if part and part.strip() else None
    ad_number = normalize_ad_number(ad_number) if ad_number and ad_number.strip() else None

    resolved_models: list[str] = []
    if aircraft_clean and not model:
        resolved = resolve_aircraft_engine(client, aircraft_clean)
        if not resolved:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.UNKNOWN,
                [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"Aircraft type '{aircraft_clean}' not found in pinned piston aircraft-to-engine registry.")],
                aircraft=aircraft_clean,
            )
        for r in resolved:
            nm = _normalize_model_query(r["engine_model"])
            if nm and nm not in resolved_models:
                resolved_models.append(nm)
        model = resolved_models[0]

    if not any((model, part, ad_number)):
        return _make_report(
            model,
            part,
            as_of,
            Verdict.UNKNOWN,
            [ComplianceFinding(Verdict.UNKNOWN, None, reason="At least one of model, part, ad_number, or aircraft must be provided.")],
            aircraft=aircraft_clean,
        )

    def _eval_for_model(m_name: str | None) -> ComplianceReport:
        if ad_number:
            return _check_single_ad(
                client,
                ad_number,
                model=m_name,
                part=part,
                installed_at=installed_at,
                shipped_at=shipped_at,
                serial_number=serial_number,
                as_of=as_of,
            )
        return _check_model_or_part(
            client,
            model=m_name,
            part=part,
            installed_at=installed_at,
            shipped_at=shipped_at,
            serial_number=serial_number,
            as_of=as_of,
        )

    if len(resolved_models) > 1:
        sub_reports = [_eval_for_model(m_name) for m_name in resolved_models]
        non_unknown = [sr for sr in sub_reports if sr.overall_verdict != Verdict.UNKNOWN]
        chosen = non_unknown if non_unknown else sub_reports
        rank = {Verdict.ACTIVE: 4, Verdict.INCOMPLETE: 3, Verdict.SUPERSEDED: 2, Verdict.EXEMPT: 1, Verdict.UNKNOWN: 0}
        merged_by_ad: dict[str, ComplianceFinding] = {}
        anon_findings: list[ComplianceFinding] = []
        for sr in chosen:
            for f in sr.findings:
                if not f.ad_number:
                    anon_findings.append(f)
                    continue
                prev = merged_by_ad.get(f.ad_number)
                if prev is None or rank.get(f.verdict, 0) > rank.get(prev.verdict, 0):
                    merged_by_ad[f.ad_number] = f
        merged_findings = list(merged_by_ad.values()) or anon_findings
        verdicts = {f.verdict for f in merged_findings}
        if Verdict.ACTIVE in verdicts:
            overall = Verdict.ACTIVE
        elif Verdict.INCOMPLETE in verdicts:
            overall = Verdict.INCOMPLETE
        elif Verdict.SUPERSEDED in verdicts:
            overall = Verdict.SUPERSEDED
        elif Verdict.EXEMPT in verdicts:
            overall = Verdict.EXEMPT
        else:
            overall = Verdict.UNKNOWN
        rep = _make_report(
            " | ".join(resolved_models),
            part,
            as_of,
            overall,
            merged_findings,
            aircraft=aircraft_clean,
        )
    else:
        rep = _eval_for_model(model)

    finding_ads = [f.ad_number for f in rep.findings if f.ad_number]
    rep.query_aircraft = aircraft_clean
    if rep.overall_verdict != Verdict.UNKNOWN:
        easa_seen: dict[str, dict[str, Any]] = {}
        for m_name in (resolved_models if len(resolved_models) > 1 else [model]):
            for e in cross_authority_easa(client, model=m_name, ad_numbers=finding_ads):
                easa_seen.setdefault(str(e["ad_number"]), e)
        rep.easa_cross_checks = list(easa_seen.values())[:12]
        rep.field_telemetry = get_field_telemetry(client, model=model, part=part, ad_numbers=finding_ads)
    return rep


def trace_ad(client: RelateClient, ad_number: str) -> dict[str, Any]:
    """Return full provenance, supersession ancestry, models, service bulletins, parts, and AMOCs for an AD."""
    ad_number = normalize_ad_number(ad_number)
    meta = client.execute(
        "MATCH (ad:AD {number: $ad}) "
        "OPTIONAL MATCH (ad)-[:APPLIES_TO]->(m:EngineModel) "
        "OPTIONAL MATCH (ad)-[:MANDATES]->(sb:ServiceBulletin) "
        "OPTIONAL MATCH (sb)-[c:CALLS_OUT]->(p:Part) WHERE c IS NULL OR coalesce(c.source_ad, ad.number) = ad.number "
        "OPTIONAL MATCH (ad)-[:ALLOWS]->(k:AMOC) "
        "RETURN ad.number AS ad_number, toString(ad.effective) AS effective, ad.title AS title, ad.source_url AS source_url, "
        "collect(DISTINCT m.name) AS models, collect(DISTINCT sb.id) AS service_bulletins, "
        "collect(DISTINCT p.pn) AS parts, collect(DISTINCT k.approving_office) AS amoc_offices",
        {"ad": ad_number},
    )[0]["rows"]
    if not meta:
        return {"found": False, "ad_number": ad_number}

    ancestors = client.execute(
        "MATCH (ad:AD {number: $ad})-[:SUPERSEDES|RESCINDS|AMENDS*1..6]->(old:AD) RETURN DISTINCT old.number AS old_ad ORDER BY old_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]
    replacements = client.execute(
        "MATCH (newer:AD)-[:SUPERSEDES|RESCINDS|AMENDS*1..6]->(ad:AD {number: $ad}) RETURN DISTINCT newer.number AS newer_ad ORDER BY newer_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]

    out = dict(meta[0])
    out["found"] = True
    out["supersedes_chain"] = [r["old_ad"] for r in ancestors]
    out["superseded_by_chain"] = [r["newer_ad"] for r in replacements]
    return out
