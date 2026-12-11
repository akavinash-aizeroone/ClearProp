from __future__ import annotations

import csv
import io
import re
from typing import Any

from still_in_force.ingest.parser import AD_NUM_RE, normalize_ad_number

_TAIL_RE = re.compile(r"\b(N\d{1,5}[A-Z]{0,2}|C-[A-Z]{4}|G-[A-Z]{4}|VH-[A-Z]{3})\b", re.I)
_AIRCRAFT_HINT_RE = re.compile(
    r"\b((?:Cessna|C)\s*[-]?\s*(?:150|152|172|177|180|182|206|210)[A-Z0-9-]*|"
    r"Piper\s*PA-?\d{2}[A-Z0-9-]*|PA-?\d{2}[A-Z0-9-]*|"
    r"Diamond\s*DA\s*(?:20|40|42)[A-Z0-9-]*|DA-?(?:20|40|42)|"
    r"Beech(?:craft)?\s*(?:33|35|36|55|58|A36|G36)[A-Z0-9-]*|"
    r"Mooney\s*M20[A-Z0-9-]*|Cirrus\s*SR2[02][A-Z0-9-]*)\b",
    re.I,
)
_ENGINE_HINT_RE = re.compile(
    r"\b((?:(?:Avco|Textron)?\s*Lycoming|LYC|(?:Teledyne)?\s*Continental|TCM|CONT|Rotax|BRP-Rotax|Thielert|Austro(?:\s+Engine)?|Hartzell|McCauley|Sensenich)?"
    r"\s*(?:AEIO|AIO|GO|GSO|GTSIO|HIO|HO|IGSO|IGO|IO|IOF|IVO|LHIO|LIO|LO|LTIO|LTSIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TSIO|TSIOF|TVO|VO|VSO|0)[-\s]?\d{3,4}(?:-[A-Z0-9]+)?|"
    r"(?:Rotax\s*)?91[2456]\s*(?:UL|ULS|iS|iSc\d?|A\d?|F\d?|S\d?)|"
    r"TAE\s*125-\d{2}-\d{2,3}|HC-[A-Z0-9-]+|E4(?:P|-[A-C])?)\b",
    re.I,
)
_PN_LABELED_RE = re.compile(r"\b(?:P/?N|PART\s*(?:NO\.?|NUMBER)?)\s*[:#=]?\s*([A-Z0-9][A-Z0-9-]{2,24})\b", re.I)
_SN_LABELED_RE = re.compile(r"\b(?:S/?N|SERIAL\s*(?:NO\.?|NUMBER)?)\s*[:#=]?\s*([A-Z0-9][A-Z0-9-]{2,24})\b", re.I)
_SHIP_DATE_RE = re.compile(
    r"\b(?:SHIP(?:PED)?|MFG|MANUFACTUR(?:ED|E)|DOM|DATE\s+OF\s+MFG)\s*[:#=]?\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b",
    re.I,
)
_INST_DATE_RE = re.compile(
    r"\b(?:INST(?:ALLED)?|C/?W|COMPLIED(?:\s+WITH)?|DATE)\s*[:#=]?\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b",
    re.I,
)
_BARE_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b")


def _to_iso_date(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", s)
    if m:
        mm, dd, yyyy = m.groups()
        return f"{yyyy}-{mm}-{dd}"
    return None


def _clean_aircraft_hint(raw: str) -> str:
    s = re.sub(r"\s+", " ", raw).strip()
    s = re.sub(r"^C[-\s]?(150|152|172|177|180|182|206|210)\b", r"Cessna \1", s, flags=re.I)
    s = re.sub(r"^DA[-\s]?(20|40|42)\b", r"Diamond DA\1", s, flags=re.I)
    s = re.sub(r"^(PA-?\d{2})", lambda m: f"Piper {m.group(1).upper()}", s, flags=re.I)
    return s


_AD_EXPLICIT_RE = re.compile(r"\bAD(?:\s*(?:NO\.?|#|:))?\s*((?:1[89]\d{2}|2\d{3}|\d{2})-\d{2}-\d{2}(?:\s*R\d+)?)\b", re.I)


def parse_maintenance_logbook_text(raw_text: str) -> dict[str, Any]:
    """Deterministically extract aircraft, engine, P/N, S/N, ship/install dates, and AD refs from unstructured log text."""
    text = (raw_text or "").strip()
    if not text:
        return {}

    tail_m = _TAIL_RE.search(text)
    ac_m = _AIRCRAFT_HINT_RE.search(text)
    eng_m = _ENGINE_HINT_RE.search(text)
    pn_m = _PN_LABELED_RE.search(text)
    sn_m = _SN_LABELED_RE.search(text)
    ship_m = _SHIP_DATE_RE.search(text)
    inst_m = _INST_DATE_RE.search(text)

    shipped_at = _to_iso_date(ship_m.group(1)) if ship_m else None
    installed_at = _to_iso_date(inst_m.group(1)) if inst_m else None
    if not installed_at and not shipped_at:
        bare = _BARE_DATE_RE.search(text)
        if bare:
            installed_at = _to_iso_date(bare.group(1))

    # Avoid mistaking an ISO date like 'SHIP 2018-06-01' for an AD number unless explicitly prefixed by 'AD'
    scrubbed_dates = re.sub(
        r"\b(?:SHIP(?:PED)?|MFG|MANUFACTUR(?:ED|E)|DOM|DATE\s+OF\s+MFG|INST(?:ALLED)?|DATE)\s*[:#=]?\s*\d{4}-\d{2}-\d{2}\b",
        " ",
        text,
        flags=re.I,
    )
    ad_m = _AD_EXPLICIT_RE.search(text)
    if not ad_m:
        cand = AD_NUM_RE.search(scrubbed_dates)
        if cand and cand.group(1) not in (shipped_at, installed_at):
            ad_m = cand

    model = re.sub(r"\s+", " ", eng_m.group(1)).strip() if eng_m else None
    if model and model.upper().startswith(("LYC ", "TCM ", "CONT ")):
        model = re.sub(r"^LYC\b", "Lycoming", model, flags=re.I)
        model = re.sub(r"^(?:TCM|CONT)\b", "Continental", model, flags=re.I)

    return {
        "tail_number": tail_m.group(1).upper() if tail_m else None,
        "aircraft": _clean_aircraft_hint(ac_m.group(1)) if ac_m else None,
        "model": model,
        "part": pn_m.group(1).upper() if pn_m else None,
        "serial_number": sn_m.group(1).upper() if sn_m else None,
        "shipped_at": shipped_at,
        "installed_at": installed_at,
        "ad_number": normalize_ad_number(ad_m.group(1)) if ad_m else None,
    }


def parse_fleet_csv(raw_csv: str) -> list[dict[str, Any]]:
    """Parse fleet CSV (or paste-log lines) into structured compliance audit items."""
    lines = [ln for ln in (raw_csv or "").splitlines() if ln.strip()]
    if not lines:
        return []
    first_low = lines[0].lower()
    has_header = any(tok in first_low for tok in ("tail", "aircraft", "model", "part", "serial"))
    rows: list[dict[str, Any]] = []
    if has_header:
        reader = csv.DictReader(io.StringIO("\n".join(lines)))
        for idx, r in enumerate(reader, start=1):
            norm = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            rows.append(
                {
                    "tail": norm.get("tail") or norm.get("tail_number") or norm.get("registration") or f"ROW-{idx}",
                    "aircraft": norm.get("aircraft") or norm.get("aircraft_type") or None,
                    "model": norm.get("model") or norm.get("engine_model") or norm.get("engine") or None,
                    "part": norm.get("part") or norm.get("pn") or norm.get("part_number") or None,
                    "shipped_at": _to_iso_date(norm.get("shipped_at") or norm.get("ship_date")),
                    "installed_at": _to_iso_date(norm.get("installed_at") or norm.get("install_date")),
                    "serial_number": norm.get("serial_number") or norm.get("serial") or norm.get("sn") or None,
                    "ad_number": normalize_ad_number(norm["ad_number"]) if norm.get("ad_number") else None,
                }
            )
        return rows

    for idx, ln in enumerate(lines, start=1):
        parts = [c.strip() for c in next(csv.reader([ln]))]
        if len(parts) >= 2 and not re.search(r"\b(?:P/?N|S/?N|C/?W|INST)\b", ln, re.I):
            rows.append(
                {
                    "tail": parts[0] or f"ROW-{idx}",
                    "aircraft": parts[1] if len(parts) > 1 and parts[1] else None,
                    "model": parts[2] if len(parts) > 2 and parts[2] else None,
                    "part": parts[3] if len(parts) > 3 and parts[3] else None,
                    "serial_number": parts[4] if len(parts) > 4 and parts[4] else None,
                    "installed_at": _to_iso_date(parts[5]) if len(parts) > 5 and parts[5] else None,
                    "shipped_at": _to_iso_date(parts[6]) if len(parts) > 6 and parts[6] else None,
                }
            )
        else:
            parsed = parse_maintenance_logbook_text(ln)
            rows.append(
                {
                    "tail": parsed.get("tail_number") or f"ENTRY-{idx}",
                    "aircraft": parsed.get("aircraft"),
                    "model": parsed.get("model"),
                    "part": parsed.get("part"),
                    "serial_number": parsed.get("serial_number"),
                    "installed_at": parsed.get("installed_at"),
                    "shipped_at": parsed.get("shipped_at"),
                    "ad_number": parsed.get("ad_number"),
                }
            )
    return rows
