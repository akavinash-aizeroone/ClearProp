from __future__ import annotations

from datetime import date
from typing import Any

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.models import ComplianceFinding, ComplianceReport, Verdict
from still_in_force.relate_client import RelateClient

_AD_RULES_QUERY = (
    "MATCH (ad:AD {number: $ad})-[:MANDATES]->(:ServiceBulletin)-[c:CALLS_OUT]->(p:Part) "
    "WHERE coalesce(c.source_ad, ad.number) = ad.number AND ($part IS NULL OR p.pn = $part) "
    "RETURN ad.number AS ad_number, p.pn AS pn, c.condition_field AS condition_field, "
    "toString(c.cutoff_date) AS cutoff_date, c.comparator AS comparator, "
    "c.ship_date_start AS ship_date_start, c.ship_date_end AS ship_date_end"
)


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
) -> ComplianceReport:
    """Build a ComplianceReport with the mandatory safety disclaimer attached."""
    return ComplianceReport(model, part, as_of, overall, findings, SAFETY_DISCLAIMER)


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
    """Return an UNKNOWN report if a provided model or part selector is absent from the corpus."""
    if model:
        model_exists = client.execute(
            "MATCH (m:EngineModel) WHERE toLower(m.name) CONTAINS toLower($model) RETURN m.name AS name",
            {"model": model},
        )[0]["rows"]
        if not model_exists:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.UNKNOWN,
                [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"Engine model '{model}' not found in pinned Lycoming/Continental FAA AD corpus.")],
            )

    if part:
        part_exists = client.execute("MATCH (p:Part {pn: $part}) RETURN p.pn AS pn", {"part": part})[0]["rows"]
        if not part_exists:
            return _make_report(
                model,
                part,
                as_of,
                Verdict.UNKNOWN,
                [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"Part P/N '{part}' not found in pinned Lycoming/Continental FAA AD corpus.")],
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
        "OPTIONAL MATCH (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) "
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
            [ComplianceFinding(Verdict.UNKNOWN, ad_number, reason=f"AD {ad_number} is absent from the pinned Lycoming/Continental FAA corpus.")],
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
            "MATCH (ad:AD {number: $ad})-[:APPLIES_TO]->(m:EngineModel) "
            "WHERE toLower(m.name) CONTAINS toLower($model) RETURN m.name AS name",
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
        "  AND NOT EXISTS { (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad) WHERE newer.effective <= date($asOf) } "
        + ("AND EXISTS { (ad)-[:APPLIES_TO]->(m:EngineModel) WHERE toLower(m.name) CONTAINS toLower($model) } " if model else "")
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
        return _make_report(
            model,
            part,
            as_of,
            Verdict.UNKNOWN,
            [ComplianceFinding(Verdict.UNKNOWN, None, reason=f"No active AD matches model={model}, part={part} as of {as_of} in corpus.")],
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

    model = model.strip() if model and model.strip() else None
    part = part.strip().upper() if part and part.strip() else None
    ad_number = ad_number.strip().upper() if ad_number and ad_number.strip() else None

    if not any((model, part, ad_number)):
        return _make_report(
            model,
            part,
            as_of,
            Verdict.UNKNOWN,
            [ComplianceFinding(Verdict.UNKNOWN, None, reason="At least one of model, part, or ad_number must be provided.")],
        )
    if ad_number:
        return _check_single_ad(
            client,
            ad_number,
            model=model,
            part=part,
            installed_at=installed_at,
            shipped_at=shipped_at,
            serial_number=serial_number,
            as_of=as_of,
        )
    return _check_model_or_part(
        client,
        model=model,
        part=part,
        installed_at=installed_at,
        shipped_at=shipped_at,
        serial_number=serial_number,
        as_of=as_of,
    )


def trace_ad(client: RelateClient, ad_number: str) -> dict[str, Any]:
    """Return full provenance, supersession ancestry, models, service bulletins, parts, and AMOCs for an AD."""
    ad_number = ad_number.strip().upper()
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
        "MATCH (ad:AD {number: $ad})-[:SUPERSEDES*1..6]->(old:AD) RETURN DISTINCT old.number AS old_ad ORDER BY old_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]
    replacements = client.execute(
        "MATCH (newer:AD)-[:SUPERSEDES|RESCINDS*1..6]->(ad:AD {number: $ad}) RETURN DISTINCT newer.number AS newer_ad ORDER BY newer_ad DESC",
        {"ad": ad_number},
    )[0]["rows"]

    out = dict(meta[0])
    out["found"] = True
    out["supersedes_chain"] = [r["old_ad"] for r in ancestors]
    out["superseded_by_chain"] = [r["newer_ad"] for r in replacements]
    return out
