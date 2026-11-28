from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

from still_in_force.models import (
    ADRecord,
    AmocRef,
    PartCondition,
    ServiceBulletinRef,
    SupersessionRef,
)

AD_NUM_RE = re.compile(r"\b(?:AD\s*)?((?:19\d{2}|20\d{2}|\d{2})-\d{2}-\d{2}(?:R\d+)?)\b", re.IGNORECASE)
MONTH_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})\b"
)
NUMERIC_DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")

# Piston engine model patterns for Lycoming & Continental
LYC_MODEL_RE = re.compile(
    r"\b((?:AEIO|AIO|GO|GSO|HIO|HO|IGSO|IGO|IO|IVO|LHIO|LIO|LO|LTIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TVO|VO|VSO)-\d{3,4}(?:-[A-Z0-9]+)?)\b"
)
CONT_MODEL_RE = re.compile(r"\b((?:C|E|GO|GTSIO|IO|IOF|LTSIO|O|TSIO|TSIOF)-\d{3,4}(?:-[A-Z0-9]+)?)\b")

SB_RE = re.compile(
    r"(?:Lycoming(?:\s+Engines)?|Continental(?:\s+(?:Aerospace Technologies|Motors))?|Teledyne\s+Continental(?:\s+Motors)?)\s+"
    r"(Mandatory\s+Service\s+Bulletin|Service\s+Bulletin|MSB|SB|SIL|Service\s+Information\s+Letter)"
    r"(?:\s*(?:No\.?\s*)?(?:\((?:MSB|SB|SIL)\)\s*)?(?:No\.?\s*)?)([A-Z]{0,3}\d{1,4}(?:-\d{1,3})?[A-Z]?)",
    re.IGNORECASE,
)

PN_RE = re.compile(
    r"(?:P/N|part\s+number\s*\(?P/N\)?|Part\s+No\.?)\s*[:#]?\s*([A-Z]{0,3}-?\d{4,6}(?:-\d+)?)",
    re.IGNORECASE,
)
PN_ROW_RE = re.compile(
    r"\b(LW-\d{4,6}|\d{5,6})\s+(Connecting\s+Rod[^0-9\n]{3,45}|[A-Za-z][A-Za-z\s]{4,40})\s+(\d{2}/\d{2}/\d{4})-(\d{2}/\d{2}/\d{4})"
)
AMOC_OFFICE_RE = re.compile(r"The\s+Manager,\s+([^,.;\n]+(?:Branch|Office)[^,.;\n]*)", re.IGNORECASE)

SUP_TRIGGER_RE = re.compile(
    r"\b(supersedes|superseding|replaces|removing\s+airworthiness\s+directive|amends|amending|rescinds|rescinding|withdraws)\b",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bNo\.)(?<!\bRev\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bInc\.)(?<!\bCorp\.)(?<!\bU\.S\.)(?<=[.;])\s+",
    re.IGNORECASE,
)


def normalize_ad_number(raw: str) -> str:
    """Normalize an AD identifier such as 'AD 98-02-08' to '1998-02-08'."""
    m = AD_NUM_RE.search(raw.strip())
    token = m.group(1).upper() if m else raw.strip().upper()
    head, rest = token.split("-", 1)
    if len(head) == 2:
        year_prefix = "19" if int(head) >= 30 else "20"
        return f"{year_prefix}{head}-{rest}"
    return token


def _parse_human_date(text: str) -> str | None:
    m = MONTH_DATE_RE.search(text)
    if m:
        dt = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y")
        return dt.strftime("%Y-%m-%d")
    n = NUMERIC_DATE_RE.search(text)
    if n:
        return f"{n.group(3)}-{n.group(1)}-{n.group(2)}"
    return None


def _norm_family(manufacturer: str, code: str) -> str:
    parts = code.upper().split("-")
    base = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else code.upper()
    return f"{manufacturer} {base}"


def _clean_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT_RE.split(text) if s.strip()]


def _relation_for_keyword(keyword: str) -> str:
    low = keyword.lower()
    if low.startswith(("supersed", "replac", "removing")):
        return "SUPERSEDES"
    if low.startswith("amend"):
        return "AMENDS"
    return "RESCINDS"


def _detect_manufacturer(full_text: str, meta: dict[str, Any]) -> str:
    low = full_text.lower()
    if "lycoming" in low and "continental" not in low:
        return "Lycoming"
    if "continental" in low and "lycoming" not in low:
        return "Continental"
    return str(meta.get("query_term") or ("Lycoming" if "lycoming" in low else "Continental"))


def _extract_supersessions(text: str, ad_number: str, source_url: str) -> list[SupersessionRef]:
    refs: list[SupersessionRef] = []
    seen: set[tuple[str, str]] = set()
    for sent in _split_sentences(text):
        triggers = [(m.start(), _relation_for_keyword(m.group(1))) for m in SUP_TRIGGER_RE.finditer(sent)]
        if not triggers:
            continue
        for m in AD_NUM_RE.finditer(sent):
            target = normalize_ad_number(m.group(1))
            if target == ad_number:
                continue
            preceding = [rel for pos, rel in triggers if pos <= m.start()]
            rel_type = preceding[-1] if preceding else triggers[0][1]
            key = (rel_type, target)
            if key not in seen:
                seen.add(key)
                refs.append(SupersessionRef(rel_type, target, sent[:360], source_url))
    return refs


def _extract_models(full_text: str, manufacturer: str) -> list[str]:
    model_re = LYC_MODEL_RE if manufacturer == "Lycoming" else CONT_MODEL_RE
    models_seen: list[str] = []
    for m in model_re.finditer(full_text):
        fam = _norm_family(manufacturer, m.group(1))
        if fam not in models_seen:
            models_seen.append(fam)
    if not models_seen:
        models_seen.append(f"{manufacturer} General")
    return models_seen


def _extract_service_bulletins(full_text: str, manufacturer: str, source_url: str) -> list[ServiceBulletinRef]:
    sb_refs: list[ServiceBulletinRef] = []
    sb_seen: set[str] = set()
    for sent in _split_sentences(full_text):
        for m in SB_RE.finditer(sent):
            kind_raw = m.group(1).upper()
            kind = "MSB" if ("MANDATORY" in kind_raw or kind_raw == "MSB") else ("SIL" if "LETTER" in kind_raw or kind_raw == "SIL" else "SB")
            num = m.group(2).upper()
            sb_id = f"{manufacturer} {kind} {num}"
            if sb_id not in sb_seen:
                sb_seen.add(sb_id)
                sb_refs.append(
                    ServiceBulletinRef(
                        sb_id=sb_id,
                        issuer=manufacturer,
                        number=num,
                        revision="",
                        title=sent[:180],
                        action_kind="Inspect/Replace",
                        interval_spec="Per AD compliance schedule",
                        evidence_clause=sent[:320],
                        source_url=source_url,
                    )
                )
    return sb_refs


def _extract_part_conditions(
    full_reg: str,
    full_text: str,
    primary_sb: str,
    source_url: str,
) -> list[PartCondition]:
    parts: list[PartCondition] = []
    parts_by_pn: dict[str, int] = {}

    for m in PN_ROW_RE.finditer(full_reg):
        pn, desc, d_start, d_end = m.group(1).upper(), m.group(2).strip(), m.group(3), m.group(4)
        if pn not in parts_by_pn:
            parts_by_pn[pn] = len(parts)
            parts.append(
                PartCondition(
                    pn=pn,
                    description=desc,
                    sb_id=primary_sb,
                    pn_role="affected_part",
                    condition_field="shipped_at",
                    cutoff_date=f"{d_end[6:10]}-{d_end[0:2]}-{d_end[3:5]}",
                    comparator="between_ship_dates",
                    ship_date_start=f"{d_start[6:10]}-{d_start[0:2]}-{d_start[3:5]}",
                    ship_date_end=f"{d_end[6:10]}-{d_end[0:2]}-{d_end[3:5]}",
                    source_url=source_url,
                )
            )

    for sent in _split_sentences(full_text):
        s_low = sent.lower()
        cutoff = None
        cond_field = None
        comp = None
        if "installed" in s_low and any(k in s_low for k in ("before", "after", "prior to", "on or after")):
            cutoff = _parse_human_date(sent)
            cond_field = "installed_at"
            base_comp = ">=" if ("on or after" in s_low or "after" in s_low) else "<"
            if any(neg in s_low for neg in ("not applicable", "does not apply", "exempt")):
                comp = "<" if base_comp == ">=" else ">="
            else:
                comp = base_comp
        elif "serial number" in s_low or "s/n" in s_low:
            cond_field = "serial_number"
            comp = "in_range"

        for m in PN_RE.finditer(sent):
            pn = m.group(1).upper()
            new_cond = PartCondition(
                pn=pn,
                description="Affected AD Part",
                sb_id=primary_sb,
                pn_role="affected_part",
                condition_field=cond_field,
                cutoff_date=cutoff,
                comparator=comp,
                source_url=source_url,
            )
            if pn not in parts_by_pn:
                parts_by_pn[pn] = len(parts)
                parts.append(new_cond)
            else:
                idx = parts_by_pn[pn]
                existing = parts[idx]
                if (
                    existing.condition_field != "shipped_at"
                    and existing.cutoff_date is None
                    and cond_field in ("installed_at", "shipped_at")
                    and cutoff is not None
                ):
                    parts[idx] = new_cond
    return parts


def _extract_amocs(full_reg: str, ad_number: str, source_url: str) -> list[AmocRef]:
    for sent in _split_sentences(full_reg):
        m = AMOC_OFFICE_RE.search(sent)
        if m:
            office = m.group(1).strip()
            return [AmocRef(ref=f"AMOC-{ad_number}", approving_office=office, evidence_clause=sent[:320], source_url=source_url)]
    return []


def parse_ad_xml(xml_text: str, meta: dict[str, Any]) -> ADRecord | None:
    """Parse one Federal Register AD XML document into a provenance-rich ADRecord."""
    root = ET.fromstring(xml_text)
    depdoc = _clean_text(root.find(".//DEPDOC"))
    subject = _clean_text(root.find(".//SUBJECT")) or str(meta.get("title", ""))
    eff_block = _clean_text(root.find(".//EFFDATE"))
    summary_text = _clean_text(root.find(".//SUM"))
    full_reg = " ".join(_clean_text(el) for el in root.findall(".//REGTEXT"))
    full_text = " ".join(p for p in (subject, summary_text, full_reg) if p)

    ad_match = AD_NUM_RE.search(depdoc) or AD_NUM_RE.search(full_reg) or AD_NUM_RE.search(subject)
    if not ad_match:
        return None
    ad_number = normalize_ad_number(ad_match.group(1))
    manufacturer = _detect_manufacturer(full_text, meta)
    effective_date = _parse_human_date(eff_block) or _parse_human_date(full_reg[:500]) or str(meta.get("publication_date", "2026-01-01"))
    source_url = str(meta.get("html_url", ""))

    sup_refs = _extract_supersessions(f"{summary_text} {full_reg}".strip(), ad_number, source_url)
    models_seen = _extract_models(full_text, manufacturer)
    sb_refs = _extract_service_bulletins(full_text, manufacturer, source_url)
    primary_sb = sb_refs[0].sb_id if sb_refs else f"{manufacturer} AD {ad_number} Direct"
    parts = _extract_part_conditions(full_reg, full_text, primary_sb, source_url)
    amocs = _extract_amocs(full_reg, ad_number, source_url)
    missing_hint = next((p.condition_field for p in parts if p.condition_field), None)

    return ADRecord(
        number=ad_number,
        fr_doc_num=str(meta.get("document_number", "")),
        effective_date=effective_date,
        publication_date=str(meta.get("publication_date", "")),
        title=subject[:220],
        summary=summary_text[:700],
        body_snippet=full_reg[:1500] if full_reg else summary_text[:1500],
        source_url=source_url,
        manufacturer=manufacturer,
        models=models_seen,
        supersession_refs=sup_refs,
        service_bulletins=sb_refs,
        part_conditions=parts,
        amoc_refs=amocs,
        missing_field_hint=missing_hint,
    )


def parse_manifest_corpus(raw_dir: Path) -> list[ADRecord]:
    """Load manifest.json from raw_dir and parse every cached XML file deterministically."""
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    by_number: dict[str, ADRecord] = {}
    for meta in manifest.get("documents", []):
        xml_path = raw_dir / meta["xml_relpath"]
        rec = parse_ad_xml(xml_path.read_text(encoding="utf-8"), meta)
        if rec is None:
            continue
        # Keep latest publication if same AD number appeared in correction notice
        prev = by_number.get(rec.number)
        if prev is None or rec.publication_date > prev.publication_date:
            by_number[rec.number] = rec
    return sorted(by_number.values(), key=lambda r: (r.effective_date, r.number), reverse=True)
