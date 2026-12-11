from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from still_in_force.models import (
    ADRecord,
    AmocRef,
    PartCondition,
    ServiceBulletinRef,
    SupersessionRef,
)

AD_NUM_RE = re.compile(r"\b(?:AD\s*)?((?:1[89]\d{2}|2\d{3}|\d{2})-\d{2}-\d{2}(?:\s*R\d+)?)\b", re.IGNORECASE)
MONTH_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})\b"
)
NUMERIC_DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")

# Piston engine model patterns for Lycoming, Continental, Rotax, and Technify/Thielert
LYC_MODEL_RE = re.compile(
    r"\b((?:AEIO|AIO|GO|GSO|HIO|HO|IGSO|IGO|IO|IVO|LHIO|LIO|LO|LTIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TVO|VO|VSO)-\d{3,4}(?:-[A-Z0-9]+)?)\b"
)
CONT_MODEL_RE = re.compile(
    r"\b((?:C-(?:75|85|90|115|125|140|145)|E-(?:165|185|225))(?:-[A-Z0-9]+)?|"
    r"(?:GO|GTSIO|IO|IOF|LTSIO|O|TSIO|TSIOF)-\d{3,4}(?:-[A-Z0-9]+)?)\b"
)
ROTAX_MODEL_RE = re.compile(
    r"\b((?:912|914|915|916)(?:\s*(?:A|F|S|UL|ULS|iS|iSc|iSc2|iSc3|A[1-4]|F[2-4]|S[2-4]|C24))+(?:\s*[A-Z0-9]{1,3})?|"
    r"Rotax\s+(?:912|914|915|916)(?:\s*[A-Za-z0-9-]+){0,2})\b",
    re.IGNORECASE,
)
TECH_MODEL_RE = re.compile(r"\b((?:TAE\s*125-\d{2}-\d{2,3}|CD-\d{3}(?:-\d+)?))\b", re.IGNORECASE)
AUSTRO_MODEL_RE = re.compile(r"(?<!MSB-)(?<!-)\b(E4(?:P|-[A-C])?)\b(?![-/]\d|-[A-Z]-\d)", re.IGNORECASE)
PROP_MODEL_RE = re.compile(
    r"\b(HC-(?!(?:SB|ASB|SL|SIL)-)[A-Z0-9]{1,4}[A-Z0-9-]*|MTV-\d{1,2}[A-Z0-9-]*|[A-Z]?\d[A-Z]\d{3,4}(?:/[A-Z0-9-]+)?|B\dD\d{4}[A-Z0-9-]*)\b"
)
PIPER_PISTON_AIRFRAME_RE = re.compile(r"\b(PA-(?:32R-301T|46-350P|28-\d{3}[A-Z]?|34-\d{3}T?|44-\d{3}T?))\b", re.IGNORECASE)

_LYC_ONLY_PREFIXES = ("AEIO", "AIO", "GSO", "HIO", "HO", "IGSO", "IGO", "IVO", "LHIO", "LIO", "LO", "LTIO", "LTO", "SO", "TEO", "TIGO", "TIO", "TIVO", "TO", "TVO", "VO", "VSO")
_LYC_ONLY_DISPS = {"235", "290", "320", "340", "390", "435", "480", "540", "541", "580", "720"}
_CONT_ONLY_PREFIXES = ("C", "E", "GTSIO", "IOF", "LTSIO", "TSIO", "TSIOF")
_CONT_ONLY_DISPS = {"200", "240", "300", "346", "470", "520", "550"}

_NON_PISTON_SUBJ_RE = re.compile(
    r"\b(?:boeing|airbus|mcdonnell\s+douglas|honeywell|alliedsignal|koito|goodrich|b/e\s+aerospace|"
    r"rolls-royce\s+plc|bell\s+helicopter|continental\s+copters|allison\s+(?:model\s+)?250|"
    r"raytheon\s+model\s+beech\s+400|md\s+helicopters|standby\s+vacuum|"
    r"turboshaft|turboprop|turbofan|turbine\s+engines?)\b",
    re.IGNORECASE,
)
_TURBINE_MODEL_RE = re.compile(
    r"\b(?:alf\s*502|lf\s*507|t53\w*|t55\w*|lts\s*101\w*|ltp\s*101\w*|rb\s*211\w*|leap-?1\w*|pt6\w*)\b",
    re.IGNORECASE,
)
_NOISE_CONT_RE = re.compile(r"\bcontinental\s+(?:united\s+states|u\.?s\.?|airlines|copters)\b", re.IGNORECASE)
_MFR_TARGET_RE = re.compile(
    r"\b(?:lycoming|teledyne\s+continental|continental\s+(?:motors|aerospace|engines?|(?:gtsio|io|iof|ltsio|tsio|tsiof|o|go|c|e)-\d{2,4})|"
    r"brp-rotax|brp-powertrain|bombardier-rotax|rotax\s+(?:aircraft\s+engines|91[2456])|technify\s+motors|thielert|austro\s+engine|"
    r"hartzell\s+propeller|mccauley\s+propeller|sensenich\s+propeller|mt-propeller|"
    r"superior\s+air\s+parts|engine\s+components|kelly\s+aerospace|janaero\s+devices|aero\s+advantage|"
    r"precision\s+airmotive|bendix|aerospace\s+welding\s+minneapolis)\b",
    re.IGNORECASE,
)
_PISTON_CTX_RE = re.compile(
    r"\b(?:reciprocating|piston|connecting\s+rod|crankshaft|cylinder|magneto|fuel\s+inject|fuel\s+servo|fuel\s+regulator|"
    r"turbocharger|propeller|exhaust|v-band|muffler|intake\s+valve|induction|valve\s+housing|vacuum\s+pump|shutoff\s+valve)\b",
    re.IGNORECASE,
)
_EFF_DATE_CLAUSE_RE = re.compile(
    r"(?:\(a\)\s*Effective\s+Date|Effective\s+Date\s*\(a\)|Effective\s*[:\s]|"
    r"(?:this\s+(?:airworthiness\s+directive\s*\(AD\)|AD)\s+)?(?:is|becomes)\s+effective(?:\s+on)?)"
    r"\s*[:\s]*([^.;\n]{0,80})",
    re.IGNORECASE,
)
_EFF_PAREN_DATE_RE = re.compile(
    r"((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})\s*"
    r"\(the\s+effective\s+date\s+of\s+this\s+AD\)",
    re.IGNORECASE,
)
_MFR_ANCHOR_RE = re.compile(
    r"\b(Teledyne\s+Continental(?:\s+Motors)?|Continental\s+Aerospace\s+Technologies|Continental\s+Motors|Continental|"
    r"Textron\s+Lycoming|Avco\s+Lycoming|Lycoming(?:\s+Engines)?|"
    r"BRP-Rotax|BRP-Powertrain|Bombardier-Rotax|Rotax|Technify\s+Motors|Thielert|Austro\s+Engine|"
    r"Hartzell(?:\s+Propeller)?|McCauley(?:\s+Propeller)?|Sensenich(?:\s+Propeller)?|MT-Propeller|"
    r"Kelly\s+Aerospace|JanAero\s+Devices|Precision\s+Airmotive|Bendix)\b",
    re.IGNORECASE,
)

SB_RE = re.compile(
    r"(Lycoming(?:\s+Engines)?|Continental(?:\s+(?:Aerospace Technologies|Motors))?|Teledyne\s+Continental(?:\s+Motors)?|"
    r"BRP-Rotax|BRP-Powertrain|Bombardier-Rotax|Rotax|Technify\s+Motors|Austro\s+Engine|"
    r"Hartzell(?:\s+Propeller(?:\s+Inc\.?)?)?|McCauley(?:\s+Propeller(?:\s+Systems)?)?|Sensenich|MT-Propeller|"
    r"Kelly\s+Aerospace|Precision\s+Airmotive|Bendix|"
    r"Aerospace\s+Welding\s+Minneapolis(?:\s*\(AWI\))?|AWI)\s+"
    r"(Mandatory\s+Service\s+Bulletin|Alert\s+Service\s+Bulletin|Service\s+Bulletin|Service\s+Instruction|Service\s+Information\s+Letter|ASB|MSB|SB|SIL|SI)"
    r"(?:\s*(?:No\.?\s*)?(?:\((?:ASB|MSB|SB|SIL|SI)\)\s*)?(?:No\.?\s*)?)([A-Z]{0,4}-?\d{1,4}(?:-[A-Z0-9]{1,4})?[A-Z]?)",
    re.IGNORECASE,
)

# Matches P/N clauses including comma/or-separated lists such as "part numbers (P/Ns) SA52000-A1, SA52000-A20P, or SA55000-A20P"
PN_CLAUSE_RE = re.compile(
    r"(?:P/Ns?|part\s+numbers?\s*(?:\(?P/Ns?\)?)?|Part\s+No\.?s?)\s*[:#]?\s*"
    r"([^.;\n]{2,260})",
    re.IGNORECASE,
)
PN_TOKEN_RE = re.compile(
    r"\b(\d{2,3}-\d{4,6}-[A-Z0-9]{1,10}(?:-[A-Z0-9]{1,5})*|[A-Z]{1,4}-?\d{3,7}(?:-[A-Z0-9]{1,5})*|\d{2,3}[A-Z]?\d{4,6}(?:-[A-Z0-9]{1,4})*|\d{5,6}(?:-[A-Z0-9]{1,4})?)\b"
)
PN_ROW_RE = re.compile(
    r"\b(LW-\d{4,6}|[A-Z]{1,3}\d{4,6}(?:-[A-Z0-9]{1,4})?|\d{5,6})\s+"
    r"(Connecting\s+Rod[^0-9\n]{3,45}|[A-Za-z][A-Za-z\s]{4,40})\s+"
    r"(\d{2}/\d{2}/\d{4})-(\d{2}/\d{2}/\d{4})"
)
TIS_INTERVAL_RE = re.compile(
    r"\b((?:before\s+further\s+flight|within\s+(?:the\s+next\s+)?\d+(?:,\d{3})?\s+hours?\s+(?:time-in-service|TIS)|"
    r"at\s+(?:the\s+)?next\s+(?:overhaul|annual\s+inspection|100-hour\s+inspection)|"
    r"not\s+to\s+exceed\s+\d+(?:,\d{3})?\s+hours?\s+(?:time-in-service|TIS)))\b",
    re.IGNORECASE,
)
# Requires at least one digit in every serial boundary so English stopwords ('listed', 'of', 'that') never match
_SN_TOK = r"(?=[A-Z0-9.-]*\d)[A-Z0-9.-]{2,20}"
_SN_ITEM = (
    rf"{_SN_TOK}(?:\s*(?:through|thru|to|-)\s*{_SN_TOK}(?:\s*,?\s*inclusive)?"
    rf"|\s+and\s+(?:up|higher))?"
)
SN_RANGE_RE = re.compile(
    rf"\b(?:serial\s+numbers?|S/Ns?)\s*(?:No\.?s?\s*)?[:#]?\s*"
    rf"({_SN_ITEM}(?:\s*(?:[;,]\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+){_SN_ITEM})*)",
    re.IGNORECASE,
)
AMOC_OFFICE_RE = re.compile(r"The\s+Manager,\s+([^,.;\n]+(?:Branch|Office)[^,.;\n]*)", re.IGNORECASE)

SUP_TRIGGER_RE = re.compile(
    r"\b(supersedes|superseding|replaces|revises|revising|removing\s+airworthiness\s+directive|removing\s+amendment|amends|amending|rescinds|rescinding|withdraws)\b",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bNo\.)(?<!\bRev\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bInc\.)(?<!\bCorp\.)(?<!\bU\.S\.)(?<=\.)\s+",
    re.IGNORECASE,
)

_PN_STOPWORDS = {
    "FAA", "AD", "CFR", "FR", "USA", "STC", "PMA", "TIS", "AMOC", "NOTE", "PART", "MODEL",
    "SERIAL", "NUMBER", "NUMBERS", "NONE", "THROUGH", "AND", "OR", "WITH", "ON", "FOR",
}


def normalize_ad_number(raw: str) -> str:
    """Normalize an AD identifier such as 'AD 98-02-08' or '2007-04-19 R1' to '1998-02-08' / '2007-04-19R1'."""
    m = AD_NUM_RE.search(raw.strip())
    token = m.group(1).upper() if m else raw.strip().upper()
    token = re.sub(r"\s+", "", token)
    if "-" not in token:
        return token
    head, rest = token.split("-", 1)
    if len(head) == 2:
        year_prefix = "19" if int(head) >= 30 else "20"
        return f"{year_prefix}{head}-{rest}"
    return token


def _parse_mmddyyyy(raw: str) -> str | None:
    """Validate and convert an MM/DD/YYYY string to ISO YYYY-MM-DD."""
    try:
        return datetime.strptime(raw.strip(), "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _parse_human_date(text: str) -> str | None:
    m = MONTH_DATE_RE.search(text)
    if m:
        try:
            dt = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass
    n = NUMERIC_DATE_RE.search(text)
    if n:
        try:
            dt = datetime.strptime(f"{n.group(1)}/{n.group(2)}/{n.group(3)}", "%m/%d/%Y")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return None
    return None


def _is_valid_pn_token(tok: str) -> bool:
    u = tok.upper().strip(".,;:()")
    if len(u) < 5 or u in _PN_STOPWORDS:
        return False
    if AD_NUM_RE.fullmatch(u):
        return False
    if re.fullmatch(r"\d{4}", u):
        return False
    if re.fullmatch(r"\d{2}-\d{2}", u) or re.fullmatch(r"\d{2}/\d{2}/\d{4}", u):
        return False
    # Exclude engine model codes (O-360, IO-540, TIO540-J2BD, TSIO-520), SB numbers (SB-912-040), and FR docket numbers
    if LYC_MODEL_RE.fullmatch(u) or CONT_MODEL_RE.fullmatch(u):
        return False
    if re.match(r"^(?:ASB|MSB|SB|SIL|SI)-?\d", u):
        return False
    if re.match(r"^(?:AEIO|AIO|GO|GSO|GTSIO|HIO|HO|IGSO|IGO|IO|IOF|IVO|LHIO|LIO|LO|LTIO|LTSIO|LTO|O|SO|TEO|TIGO|TIO|TIVO|TO|TSIO|TSIOF|TVO|VO|VSO)-?\d{3,4}(?:-[A-Z0-9]+)?$", u):
        return False
    if re.fullmatch(r"(?:19|20)\d{2}-\d{4,6}", u):
        return False
    if re.fullmatch(r"\d{2}-\d{2}-\d{2}", u):
        return False
    # Must contain at least 3 digits so plain words never match
    return sum(ch.isdigit() for ch in u) >= 3


def _extract_pns_from_clause(clause: str) -> list[str]:
    out: list[str] = []
    # Trim clause at common verb/preposition/serial/batch boundaries so serials/batches aren't scraped as part numbers
    cut = re.split(
        r"\b(?:installed|are\s+affected|that\s+are|manufactured|shipped|serial\s+numbers?|S/Ns?|(?:and\s+)?(?:batch|lot)\s+numbers?)\b",
        clause,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    for m in PN_TOKEN_RE.finditer(cut):
        tok = m.group(1).upper()
        if _is_valid_pn_token(tok) and tok not in out:
            out.append(tok)
    return out


def _clean_sn_range(raw: str | None) -> str | None:
    """Drop empty, model-like, or non-numeric strings from extracted serial range hints."""
    if not raw:
        return None
    s = raw.strip(" ;,.")
    if not any(ch.isdigit() for ch in s):
        return None
    if re.fullmatch(r"(?:S/Ns?|serial\s+numbers?)\s*[:#]?\s*91[2456][A-Z]\d?", s, re.IGNORECASE):
        return None
    return s[:220]


def _extract_effective_date(eff_block: str, full_reg: str, publication_date: str) -> str:
    """Extract the AD effective date anchored on EFFDATE or explicit Effective Date clauses."""
    if eff_block:
        for sent in _split_sentences(eff_block):
            if "effective" in sent.lower():
                parsed = _parse_human_date(sent)
                if parsed:
                    return parsed
        parsed = _parse_human_date(eff_block)
        if parsed:
            return parsed

    for m in _EFF_DATE_CLAUSE_RE.finditer(full_reg):
        parsed = _parse_human_date(m.group(1))
        if parsed:
            return parsed

    paren = _EFF_PAREN_DATE_RE.search(full_reg)
    if paren:
        parsed = _parse_human_date(paren.group(1))
        if parsed:
            return parsed

    return publication_date or "2026-01-01"


def is_piston_engine_ad(subject: str, summary: str, full_reg: str) -> bool:
    """Return True only if the AD targets piston/reciprocating engine or engine-mounted PMA/accessory scope."""
    subj_low = subject.lower()
    if _NON_PISTON_SUBJ_RE.search(subject) and not (
        "reciprocating" in subj_low or "piston" in subj_low or "teledyne continental" in subj_low
    ):
        return False
    combined = _NOISE_CONT_RE.sub(" ", f"{subject} {summary} {full_reg}")
    if "except helicopters equipped with a lycoming" in combined.lower():
        return False
    if _TURBINE_MODEL_RE.search(f"{subject} {summary}"):
        return False

    subj_clean = _NOISE_CONT_RE.sub(" ", subject).lower()
    if any(
        k in subj_clean
        for k in (
            "lycoming",
            "continental",
            "superior air parts",
            "engine components",
            "kelly aerospace",
            "janaero",
            "aero advantage",
            "precision airmotive",
            "bendix",
            "brp-rotax",
            "brp-powertrain",
            "bombardier-rotax",
            "rotax",
            "technify motors",
            "thielert",
            "austro engine",
            "hartzell",
            "mccauley",
            "sensenich",
            "mt-propeller",
            "pa-32r-301t",
            "pa-34-200t",
            "pa-34-220t",
            "pa-44-180",
            "pa-46-350p",
            "lc41-550fg",
            "lc42-550fg",
            "17-30",
        )
    ):
        return True

    summ_low = summary.lower()
    if "airspeed indicator" in summ_low or "passenger door" in summ_low:
        return False
    scope_text = _NOISE_CONT_RE.sub(" ", f"{summary} {full_reg}")
    return bool(_MFR_TARGET_RE.search(scope_text) and _PISTON_CTX_RE.search(scope_text))


def _norm_family(manufacturer: str, code: str) -> str:
    parts = code.upper().split("-")
    base = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else code.upper()
    return f"{manufacturer} {base}"


def _is_compatible_model(manufacturer: str, code: str) -> bool:
    parts = code.upper().split("-")
    if len(parts) < 2:
        return False
    prefix, disp = parts[0], parts[1][:3]
    if manufacturer == "Lycoming":
        return not (prefix in _CONT_ONLY_PREFIXES or disp in _CONT_ONLY_DISPS)
    if prefix in _LYC_ONLY_PREFIXES or disp in _LYC_ONLY_DISPS:
        return False
    return not (prefix == "O" and disp == "360")


def _clean_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT_RE.split(text) if s.strip()]


def _relation_for_keyword(keyword: str) -> str:
    low = keyword.lower()
    if low.startswith(("supersed", "replac", "revis", "removing")):
        return "SUPERSEDES"
    if low.startswith("amend"):
        return "AMENDS"
    return "RESCINDS"


def _detect_manufacturer(full_text: str, meta: dict[str, Any]) -> str:
    cleaned = _NOISE_CONT_RE.sub(" ", full_text).lower()
    subject_low = str(meta.get("title", "") or "").lower()
    if any(tok in cleaned for tok in ("brp-rotax", "brp-powertrain", "bombardier-rotax", "rotax")):
        if "lycoming" not in cleaned and "continental" not in cleaned:
            return "Rotax"
    if "austro engine" in cleaned:
        return "Austro Engine"
    if "hartzell" in subject_low or ("hartzell" in cleaned and "lycoming" not in cleaned and "continental" not in cleaned):
        return "Hartzell"
    if "mccauley" in subject_low or ("mccauley" in cleaned and "lycoming" not in cleaned and "continental" not in cleaned):
        return "McCauley"
    if "sensenich" in subject_low or "sensenich" in cleaned:
        return "Sensenich"
    if "mt-propeller" in subject_low or "mt-propeller" in cleaned:
        return "MT-Propeller"
    if "kelly aerospace" in subject_low or "janaero" in subject_low:
        return "Kelly Aerospace"
    if "bendix" in subject_low:
        return "Bendix"
    if "precision airmotive" in subject_low:
        return "Precision Airmotive"
    if "technify motors" in cleaned or "thielert" in cleaned:
        return "Continental"
    has_lyc = "lycoming" in cleaned
    has_cont = "continental" in cleaned
    if has_lyc and not has_cont:
        return "Lycoming"
    if has_cont and not has_lyc:
        return "Continental"
    q_term = str(meta.get("query_term") or "").lower()
    if "rotax" in q_term:
        return "Rotax"
    if "hartzell" in q_term:
        return "Hartzell"
    if "mccauley" in q_term:
        return "McCauley"
    if "austro" in q_term:
        return "Austro Engine"
    if "kelly" in q_term:
        return "Kelly Aerospace"
    if "continental" in q_term:
        return "Continental"
    if "lycoming" in q_term:
        return "Lycoming"
    return "Lycoming" if has_lyc else ("Continental" if has_cont else "General Aviation")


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


def _expand_shared_series(text: str) -> str:
    """Expand compact FAA series lists like 'O-, IO-, LO-, and AEIO-360' into explicit codes."""
    def _repl(m: re.Match[str]) -> str:
        prefixes = re.findall(r"\b([A-Z]{1,6})(?=-|$)", m.group(1))
        disp = m.group(2)
        return " ".join(f"{p}-{disp}" for p in prefixes)
    return re.sub(r"\b((?:[A-Z]{1,6}-,\s*(?:(?:and|or)\s+)?)+[A-Z]{1,6})-(\d{3,4})\b", _repl, text)


def _extract_models(full_text: str, manufacturer: str) -> list[str]:
    """Extract normalized EngineModel names attributed per manufacturer context."""
    cleaned = _expand_shared_series(_NOISE_CONT_RE.sub(" ", full_text))
    models_seen: list[str] = []

    for sent in _split_sentences(cleaned):
        anchors = list(_MFR_ANCHOR_RE.finditer(sent))
        if not anchors:
            segments = [(manufacturer, sent)]
        else:
            segments = []
            if anchors[0].start() > 0:
                segments.append((manufacturer, sent[: anchors[0].start()]))
            for idx, anc in enumerate(anchors):
                end = anchors[idx + 1].start() if idx + 1 < len(anchors) else len(sent)
                alow = anc.group(1).lower()
                if "rotax" in alow:
                    seg_mfr = "Rotax"
                elif "austro" in alow:
                    seg_mfr = "Austro Engine"
                elif "hartzell" in alow:
                    seg_mfr = "Hartzell"
                elif "mccauley" in alow:
                    seg_mfr = "McCauley"
                elif "sensenich" in alow:
                    seg_mfr = "Sensenich"
                elif "mt-propeller" in alow:
                    seg_mfr = "MT-Propeller"
                elif "continental" in alow or "technify" in alow or "thielert" in alow:
                    seg_mfr = "Continental"
                elif "lycoming" in alow:
                    seg_mfr = "Lycoming"
                else:
                    seg_mfr = manufacturer
                segments.append((seg_mfr, sent[anc.start() : end]))

        for seg_mfr, seg_text in segments:
            if seg_mfr == "Rotax":
                for m in ROTAX_MODEL_RE.finditer(seg_text):
                    tok = re.sub(r"^Rotax\s+", "", m.group(1).strip(), flags=re.IGNORECASE)
                    tok = re.sub(r"\s+", " ", tok).strip()
                    tok = re.sub(r"\b(91[24])\s+(ULS|UL|A\d?|F\d?|S\d?)\b", r"\1\2", tok, flags=re.IGNORECASE)
                    fam = f"Rotax {tok.split()[0]}"
                    if fam not in models_seen:
                        models_seen.append(fam)
                continue

            if seg_mfr == "Austro Engine" or "austro" in seg_text.lower():
                for m in AUSTRO_MODEL_RE.finditer(seg_text):
                    fam = f"Austro Engine {m.group(1).upper()}"
                    if fam not in models_seen:
                        models_seen.append(fam)
                if seg_mfr == "Austro Engine":
                    continue

            if seg_mfr in ("Hartzell", "McCauley", "Sensenich", "MT-Propeller"):
                for m in PROP_MODEL_RE.finditer(seg_text):
                    tok = m.group(1).upper()
                    if not AD_NUM_RE.fullmatch(tok):
                        fam = f"{seg_mfr} {tok}"
                        if fam not in models_seen:
                            models_seen.append(fam)
                continue

            if "technify" in seg_text.lower() or "thielert" in seg_text.lower() or "tae 125" in seg_text.lower():
                for m in TECH_MODEL_RE.finditer(seg_text):
                    code = re.sub(r"\s+", " ", m.group(1).upper()).strip()
                    fam = f"Continental {code}"
                    if fam not in models_seen:
                        models_seen.append(fam)

            if seg_mfr in ("Lycoming", "Continental"):
                model_re = LYC_MODEL_RE if seg_mfr == "Lycoming" else CONT_MODEL_RE
                for m in model_re.finditer(seg_text):
                    code = m.group(1)
                    if not _is_compatible_model(seg_mfr, code):
                        continue
                    fam = _norm_family(seg_mfr, code)
                    if fam not in models_seen:
                        models_seen.append(fam)

    for m in PIPER_PISTON_AIRFRAME_RE.finditer(cleaned):
        air = f"Piper {m.group(1).upper()}"
        if air not in models_seen:
            models_seen.append(air)

    if not models_seen:
        models_seen.append(f"{manufacturer} General")
    return models_seen


def _extract_service_bulletins(full_text: str, manufacturer: str, source_url: str) -> list[ServiceBulletinRef]:
    sb_refs: list[ServiceBulletinRef] = []
    sb_seen: set[str] = set()
    for sent in _split_sentences(full_text):
        for m in SB_RE.finditer(sent):
            iss_low = m.group(1).lower()
            if "continental" in iss_low:
                issuer = "Continental"
            elif "rotax" in iss_low:
                issuer = "Rotax"
            elif "technify" in iss_low:
                issuer = "Continental"
            elif "austro" in iss_low:
                issuer = "Austro Engine"
            elif "hartzell" in iss_low:
                issuer = "Hartzell"
            elif "mccauley" in iss_low:
                issuer = "McCauley"
            elif "sensenich" in iss_low:
                issuer = "Sensenich"
            elif "mt-propeller" in iss_low:
                issuer = "MT-Propeller"
            elif "kelly" in iss_low:
                issuer = "Kelly Aerospace"
            elif "precision airmotive" in iss_low:
                issuer = "Precision Airmotive"
            elif "bendix" in iss_low:
                issuer = "Bendix"
            elif "aerospace welding" in iss_low or iss_low == "awi":
                issuer = "AWI"
            else:
                issuer = "Lycoming"
            kind_raw = m.group(2).upper()
            if "ALERT" in kind_raw or kind_raw == "ASB":
                kind = "ASB"
            elif "MANDATORY" in kind_raw or kind_raw == "MSB":
                kind = "MSB"
            elif "INSTRUCTION" in kind_raw or kind_raw == "SI":
                kind = "SI"
            elif "LETTER" in kind_raw or kind_raw == "SIL":
                kind = "SIL"
            else:
                kind = "SB"
            num = re.sub(r"^(?:ASB|MSB|SB|SIL|SI)-?(?=\d)", "", m.group(3).upper())
            sb_id = f"{issuer} {kind} {num}"
            if sb_id not in sb_seen:
                sb_seen.add(sb_id)
                sb_refs.append(
                    ServiceBulletinRef(
                        sb_id=sb_id,
                        issuer=issuer,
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


def _extract_tables_common(
    tables: list[tuple[list[str], list[list[str]]]],
    manufacturer: str,
    primary_sb: str,
    source_url: str,
) -> tuple[list[PartCondition], list[str]]:
    """Extract multi-window part rows and engine series models from parsed XML GPOTABLE or HTML tables."""
    table_parts: list[PartCondition] = []
    table_models: list[str] = []
    seen_row_keys: set[tuple[str, str | None, str | None, str | None]] = set()

    for heads, rows in tables:
        head_joined = " | ".join(h.lower() for h in heads)
        if any(k in head_joined for k in ("labor cost", "parts cost", "cost per product", "work-hour")):
            continue

        if "engine series" in head_joined or "engine model" in head_joined:
            for cells in rows:
                if not cells:
                    continue
                target_mfrs = [manufacturer] if manufacturer in ("Lycoming", "Continental") else ["Lycoming", "Continental"]
                for tm in target_mfrs:
                    mre = LYC_MODEL_RE if tm == "Lycoming" else CONT_MODEL_RE
                    for m in mre.finditer(cells[0]):
                        if _is_compatible_model(tm, m.group(1)):
                            fam = _norm_family(tm, m.group(1))
                            if fam not in table_models:
                                table_models.append(fam)
            continue

        is_pn_table = any(k in head_joined for k in ("p/n", "part no", "part number", "ship date", "serial"))
        if not is_pn_table:
            continue

        pn_col_idx = next((idx for idx, h in enumerate(heads) if any(k in h.lower() for k in ("p/n", "part no", "part number"))), 0)
        sn_col_idx = next((idx for idx, h in enumerate(heads) if any(k in h.lower() for k in ("serial", "s/n", " sn"))), None)

        for cells in rows:
            if not cells:
                continue
            row_text = " | ".join(cells)
            date_rng = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})", row_text)
            non_air_text = " | ".join(
                c
                for i, c in enumerate(cells)
                if i >= len(heads)
                or not (
                    any(ak in heads[i].lower() for ak in ("airplane", "aircraft"))
                    and not any(sk in heads[i].lower() for sk in ("serial", "s/n", "muffler", "part", "hub", "propeller"))
                )
            )
            sn_matches = [m.group(1).strip() for m in SN_RANGE_RE.finditer(non_air_text)]
            sn_col_val = cells[sn_col_idx] if sn_col_idx is not None and sn_col_idx < len(cells) else None
            sn_rng = _clean_sn_range("; ".join(sn_matches) if sn_matches else sn_col_val)

            target_cells = [cells[pn_col_idx]] if pn_col_idx < len(cells) else []
            cand_pns: list[str] = []
            for src_cell in target_cells + [c for i, c in enumerate(cells) if i != pn_col_idx and "serial" not in (heads[i].lower() if i < len(heads) else "")]:
                for tok in _extract_pns_from_clause(src_cell):
                    if tok not in cand_pns:
                        cand_pns.append(tok)
                if cand_pns:
                    break
            if not cand_pns:
                continue

            desc_cell = next((cells[i] for i in range(len(cells)) if i != pn_col_idx and "serial" not in (heads[i].lower() if i < len(heads) else "")), "Affected AD Part")
            desc = (desc_cell[:80] or "Affected AD Part")
            d_start_iso = _parse_mmddyyyy(date_rng.group(1)) if date_rng else None
            d_end_iso = _parse_mmddyyyy(date_rng.group(2)) if date_rng else None

            for pn in cand_pns:
                rkey = (pn, d_start_iso, d_end_iso, sn_rng)
                if rkey in seen_row_keys:
                    continue
                seen_row_keys.add(rkey)
                if d_start_iso and d_end_iso:
                    table_parts.append(
                        PartCondition(
                            pn=pn,
                            description=desc,
                            sb_id=primary_sb,
                            pn_role="affected_part",
                            condition_field="shipped_at",
                            cutoff_date=d_end_iso,
                            comparator="between_ship_dates",
                            ship_date_start=d_start_iso,
                            ship_date_end=d_end_iso,
                            source_url=source_url,
                            serial_range=sn_rng,
                            evidence_clause=row_text[:280],
                        )
                    )
                else:
                    table_parts.append(
                        PartCondition(
                            pn=pn,
                            description=desc,
                            sb_id=primary_sb,
                            pn_role="affected_part",
                            condition_field="serial_number" if sn_rng else None,
                            comparator="in_range" if sn_rng else None,
                            source_url=source_url,
                            serial_range=sn_rng,
                            evidence_clause=row_text[:280],
                        )
                    )

    conditional_pns = {p.pn for p in table_parts if p.condition_field is not None}
    if conditional_pns:
        table_parts = [p for p in table_parts if not (p.pn in conditional_pns and p.condition_field is None)]
    return table_parts, table_models


def _extract_gpotable_data(
    root: ET.Element,
    manufacturer: str,
    primary_sb: str,
    source_url: str,
) -> tuple[list[PartCondition], list[str]]:
    """Extract structured part rows and engine series models from Federal Register GPOTABLE XML."""
    tables: list[tuple[list[str], list[list[str]]]] = []
    for tbl in root.findall(".//GPOTABLE"):
        heads = [" ".join("".join(c.itertext()).split()) for c in tbl.findall(".//CHED")]
        rows = [[" ".join("".join(e.itertext()).split()) for e in r.findall("./ENT")] for r in tbl.findall(".//ROW")]
        tables.append((heads, rows))
    return _extract_tables_common(tables, manufacturer, primary_sb, source_url)


def _extract_part_conditions(
    full_reg: str,
    full_text: str,
    primary_sb: str,
    source_url: str,
    table_parts: list[PartCondition] | None = None,
) -> list[PartCondition]:
    parts: list[PartCondition] = list(table_parts or [])
    parts_by_pn: dict[str, int] = {p.pn: i for i, p in enumerate(parts)}
    part_pn_set: set[str] = {p.pn for p in parts}

    for m in PN_ROW_RE.finditer(full_reg):
        pn, desc, d_start, d_end = m.group(1).upper(), m.group(2).strip(), m.group(3), m.group(4)
        if not _is_valid_pn_token(pn):
            continue
        d_start_iso = _parse_mmddyyyy(d_start)
        d_end_iso = _parse_mmddyyyy(d_end)
        if not d_start_iso or not d_end_iso:
            continue
        new_row = PartCondition(
            pn=pn,
            description=desc,
            sb_id=primary_sb,
            pn_role="affected_part",
            condition_field="shipped_at",
            cutoff_date=d_end_iso,
            comparator="between_ship_dates",
            ship_date_start=d_start_iso,
            ship_date_end=d_end_iso,
            source_url=source_url,
            evidence_clause=m.group(0)[:280],
        )
        if pn not in parts_by_pn:
            parts_by_pn[pn] = len(parts)
            parts.append(new_row)
            part_pn_set.add(pn)

    for sent in _split_sentences(full_text):
        s_low = sent.lower()
        cutoff = None
        cond_field = None
        comp = None
        sn_matches = [m.group(1).strip() for m in SN_RANGE_RE.finditer(sent)]
        sn_rng = _clean_sn_range("; ".join(sn_matches) if sn_matches else None)

        if "installed" in s_low and any(k in s_low for k in ("before", "after", "prior to", "on or after")):
            # Locate a date explicitly tied to installation rather than manufacture or SB revision dates
            inst_m = re.search(
                r"(?:installed\b[^.;]{0,60}?\b(?:on\s+or\s+)?(before|after|prior\s+to)\s+|"
                r"(on\s+or\s+after|after|before|prior\s+to)\s+)"
                r"((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}|\d{2}/\d{2}/\d{4})",
                sent,
                re.IGNORECASE,
            )
            if inst_m:
                prefix_ctx = sent[max(0, inst_m.start() - 28) : inst_m.start()].lower()
                if not re.search(r"\b(?:manufactured|produced|shipped|dated|revision\s+\d+|effective)\b", prefix_ctx):
                    parsed_cutoff = _parse_human_date(inst_m.group(3))
                    prep = (inst_m.group(1) or inst_m.group(2) or "").lower()
                    if parsed_cutoff is not None:
                        cutoff = parsed_cutoff
                        cond_field = "installed_at"
                        base_comp = ">=" if ("on or after" in prep or "after" in prep) else "<"
                        if any(neg in s_low for neg in ("not applicable", "does not apply", "exempt")):
                            comp = "<" if base_comp == ">=" else ">="
                        else:
                            comp = base_comp
        if cond_field is None and (sn_rng or "serial number" in s_low or "s/n" in s_low):
            cond_field = "serial_number"
            comp = "in_range"

        for clause_m in PN_CLAUSE_RE.finditer(sent):
            for pn in _extract_pns_from_clause(clause_m.group(1)):
                sn_final = None if (sn_rng and pn == sn_rng.upper()) else sn_rng
                new_cond = PartCondition(
                    pn=pn,
                    description="Affected AD Part",
                    sb_id=primary_sb,
                    pn_role="affected_part",
                    condition_field=cond_field,
                    cutoff_date=cutoff,
                    comparator=comp,
                    source_url=source_url,
                    serial_range=sn_final,
                    evidence_clause=sent[:280],
                )
                if pn not in parts_by_pn:
                    parts_by_pn[pn] = len(parts)
                    parts.append(new_cond)
                    part_pn_set.add(pn)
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


def _extract_compliance_meta(full_text: str) -> tuple[str | None, bool]:
    interval = None
    m = TIS_INTERVAL_RE.search(full_text)
    if m:
        interval = re.sub(r"\s+", " ", m.group(1)).strip()
    terminating = "terminating action" in full_text.lower()
    return interval, terminating


def classify_urgency_tier(full_text: str, comp_interval: str | None = None) -> str:
    """Classify AD operational urgency tier from Federal Register compliance language."""
    hay = f"{comp_interval or ''} {full_text}".lower()
    if re.search(r"\bbefore\s+further\s+flight\b|\bimmediately\s+before\s+(?:the\s+next|each)\s+flight\b", hay):
        return "BEFORE_FURTHER_FLIGHT"
    if re.search(
        r"\bwithin\s+(?:the\s+next\s+)?(?:[1-9]|[1-4]\d|50)\s+hours?\s+(?:time-in-service|tis)\b|\bwithin\s+(?:[1-9]|[12]\d|30)\s+days?\b|\bupon\s+receipt\b",
        hay,
    ):
        return "URGENT_TIS"
    if re.search(r"\brepetitive\b|\bevery\s+\d+(?:,\d{3})?\s+hours?\b|\bat\s+intervals?\s+not\s+to\s+exceed\b", hay):
        return "RECURRING"
    return "STANDARD"


class _FRHtmlExtractor(HTMLParser):
    """Extract headings, paragraphs, and tables from Federal Register body HTML documents."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self.headings: list[str] = []
        self.tables: list[tuple[list[str], list[list[str]]]] = []
        self._buf: list[str] = []
        self._block_depth = 0
        self._pre_depth = 0
        self._head_depth = 0
        self._in_table = False
        self._in_th = False
        self._cur_heads: list[str] = []
        self._cur_rows: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cell_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("h1", "h2", "h3"):
            if self._head_depth == 0:
                self._buf = []
            self._head_depth += 1
        elif t == "pre":
            if self._pre_depth == 0 and self._block_depth == 0:
                self._buf = []
            self._pre_depth += 1
        elif t in ("p", "li"):
            if self._block_depth == 0 and self._pre_depth == 0:
                self._buf = []
            self._block_depth += 1
        elif t == "table":
            self._in_table = True
            self._cur_heads = []
            self._cur_rows = []
        elif self._in_table and t == "tr":
            self._cur_row = []
        elif self._in_table and t in ("th", "td"):
            self._in_th = t == "th"
            self._cell_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("h1", "h2", "h3") and self._head_depth > 0:
            self._head_depth -= 1
            if self._head_depth == 0:
                txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
                if txt:
                    self.headings.append(txt)
                    self.blocks.append(txt)
        elif t == "pre" and self._pre_depth > 0:
            self._pre_depth -= 1
            if self._pre_depth == 0 and self._block_depth == 0:
                raw_pre = "".join(self._buf)
                for para in re.split(r"\r?\n\s*\r?\n", raw_pre):
                    txt = re.sub(r"\s+", " ", para).strip()
                    if txt:
                        self.blocks.append(txt)
        elif t in ("p", "li") and self._block_depth > 0:
            self._block_depth -= 1
            if self._block_depth == 0 and self._pre_depth == 0:
                txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
                if txt:
                    self.blocks.append(txt)
        elif self._in_table and t in ("th", "td"):
            cell = re.sub(r"\s+", " ", "".join(self._cell_buf)).strip()
            if self._in_th and not self._cur_rows:
                self._cur_heads.append(cell)
            else:
                self._cur_row.append(cell)
        elif self._in_table and t == "tr":
            if self._cur_row:
                self._cur_rows.append(self._cur_row)
        elif self._in_table and t == "table":
            self.tables.append((self._cur_heads, self._cur_rows))
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._in_table:
            self._cell_buf.append(data)
        if self._head_depth > 0 or self._block_depth > 0 or self._pre_depth > 0:
            self._buf.append(data)


def _extract_document_parts(raw_text: str, meta: dict[str, Any]) -> tuple[str, str, str, str, str, list[tuple[list[str], list[list[str]]]]]:
    """Return (depdoc, subject, eff_block, summary, full_reg, tables) from XML or Federal Register HTML."""
    trimmed = raw_text.lstrip()
    looks_html = trimmed.lower().startswith(("<!doctype", "<html", "<div"))
    if not looks_html:
        try:
            root = ET.fromstring(raw_text)
            depdoc = _clean_text(root.find(".//DEPDOC"))
            subject = _clean_text(root.find(".//SUBJECT")) or str(meta.get("title", ""))
            eff_block = _clean_text(root.find(".//EFFDATE"))
            summary_text = _clean_text(root.find(".//SUM"))
            full_reg = " ".join(_clean_text(el) for el in root.findall(".//REGTEXT"))
            tables: list[tuple[list[str], list[list[str]]]] = []
            for tbl in root.findall(".//GPOTABLE"):
                heads = [" ".join("".join(c.itertext()).split()) for c in tbl.findall(".//CHED")]
                rows = [[" ".join("".join(e.itertext()).split()) for e in r.findall("./ENT")] for r in tbl.findall(".//ROW")]
                tables.append((heads, rows))
            return depdoc, subject, eff_block, summary_text, full_reg, tables
        except ET.ParseError:
            pass

    extractor = _FRHtmlExtractor()
    extractor.feed(raw_text)
    subject = str(meta.get("title", "")) or (extractor.headings[0] if extractor.headings else "")
    eff_block = next((b for b in extractor.blocks if b.lower().startswith(("dates:", "effective"))), "")
    summary_text = next((b for b in extractor.blocks if b.lower().startswith("summary:")), " ".join(extractor.blocks[:3]))
    full_reg = " ".join(extractor.blocks)
    return "", subject, eff_block, summary_text, full_reg, extractor.tables


def parse_ad_xml(xml_text: str, meta: dict[str, Any], *, ad_number_hint: str | None = None) -> ADRecord | None:
    """Parse one Federal Register AD XML or HTML document into a provenance-rich ADRecord."""
    depdoc, subject, eff_block, summary_text, full_reg, raw_tables = _extract_document_parts(xml_text, meta)
    full_text = " ".join(p for p in (subject, summary_text, full_reg) if p)

    ad_match = AD_NUM_RE.search(depdoc) or AD_NUM_RE.search(full_reg) or AD_NUM_RE.search(subject)
    if ad_match:
        ad_number = normalize_ad_number(ad_match.group(1))
    elif ad_number_hint:
        ad_number = normalize_ad_number(ad_number_hint)
    else:
        return None

    if not is_piston_engine_ad(subject, summary_text, full_reg):
        return None

    manufacturer = _detect_manufacturer(full_text, meta)
    publication_date = str(meta.get("publication_date", ""))
    effective_date = _extract_effective_date(eff_block, full_reg, publication_date)
    source_url = str(meta.get("html_url", ""))

    sup_refs = _extract_supersessions(f"{summary_text} {full_reg}".strip(), ad_number, source_url)
    sb_refs = _extract_service_bulletins(full_text, manufacturer, source_url)
    primary_sb = sb_refs[0].sb_id if sb_refs else f"{manufacturer} AD {ad_number} Direct"

    table_parts, table_models = _extract_tables_common(raw_tables, manufacturer, primary_sb, source_url)
    models_seen = _extract_models(full_text, manufacturer)
    for tm in table_models:
        if tm not in models_seen:
            models_seen.append(tm)
    if len(models_seen) > 1 and f"{manufacturer} General" in models_seen:
        models_seen = [m for m in models_seen if m != f"{manufacturer} General"]

    parts = _extract_part_conditions(full_reg, full_text, primary_sb, source_url, table_parts=table_parts)
    amocs = _extract_amocs(full_reg, ad_number, source_url)
    missing_hint = next((p.condition_field for p in parts if p.condition_field), None)
    comp_interval, term_action = _extract_compliance_meta(full_text)
    urgency_tier = classify_urgency_tier(full_text, comp_interval)
    raw_ad_head = (ad_match.group(1) if ad_match else (ad_number_hint or "")).split("-", 1)[0]

    return ADRecord(
        number=ad_number,
        fr_doc_num=str(meta.get("document_number", "")),
        effective_date=effective_date,
        publication_date=publication_date,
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
        compliance_interval=comp_interval,
        terminating_action=term_action,
        urgency_tier=urgency_tier,
        date_estimated=(len(raw_ad_head) == 2 and raw_ad_head.isdigit()),
    )


def _is_correction_notice(rec: ADRecord) -> bool:
    t_low = rec.title.lower()
    s_low = rec.summary.lower()
    return (
        rec.fr_doc_num.startswith(("C1-", "C2-", "C3-"))
        or "; correction" in t_low
        or "correcting an airworthiness directive" in s_low
        or "makes a correction" in s_low
        or "makes corrections" in s_low
    )


def parse_manifest_corpus(raw_dir: Path) -> list[ADRecord]:
    """Load manifest.json from raw_dir and parse every cached XML file deterministically."""
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    by_number: dict[str, ADRecord] = {}
    for meta in manifest.get("documents", []):
        xml_path = raw_dir / meta["xml_relpath"]
        try:
            raw_doc = xml_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raw_doc = xml_path.read_text(encoding="latin-1", errors="replace")
        rec = parse_ad_xml(raw_doc, meta)
        if rec is None:
            continue
        prev = by_number.get(rec.number)
        if prev is None:
            by_number[rec.number] = rec
            continue
        # Prefer full AD over brief FR errata/correction notices; otherwise keep latest publication
        rec_corr = _is_correction_notice(rec)
        prev_corr = _is_correction_notice(prev)
        if (not rec_corr and prev_corr) or (rec_corr == prev_corr and rec.publication_date > prev.publication_date):
            by_number[rec.number] = rec
    return sorted(by_number.values(), key=lambda r: (r.effective_date, r.number), reverse=True)
