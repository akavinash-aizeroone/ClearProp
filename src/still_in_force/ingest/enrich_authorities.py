from __future__ import annotations

import csv
import json
import math
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from still_in_force.ingest.parser import _TURBINE_MODEL_RE, parse_manifest_corpus

DEFAULT_AUTH_DATA = Path(
    os.environ.get("STILL_IN_FORCE_AUTH_DATA", "")
    or (Path(__file__).resolve().parents[4] / "authoritative_data")
)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,}")

_CASA_PISTON_SUBSTRS = (
    "lycoming",
    "continental",
    "rotax",
    "franklin",
    "thielert",
    "porsche",
    "wright piston",
    "warner piston",
    "pratt and whitney piston",
    "de havilland piston",
    "omnipol piston",
    "volkswagen derivative",
    "propeller",
    "hartzell",
    "mccauley",
    "sensenich",
    "cessna 150",
    "piper pa-",
    "mooney m20",
    "beech 35",
    "beech 36",
    "beech 55",
)

_AAIB_TURBINE_EXCLUDE = re.compile(
    r"\b(?:airbus|boeing|embraer|bombardier|atr\s*\d|q400|a3\d{2}|b7\d{2}|737|747|777|787|erj|crj|dash\s*8|ec135|aw139|s-76|as332|puma|chinook|bell\s*206|bell\s*407|pt6|turbojet|turbofan|turboprop|jet)\b",
    re.I,
)
_AAIB_PISTON_INCLUDE = re.compile(
    r"\b(?:lycoming|continental|rotax|o-320|o-360|io-360|io-540|o-200|o-235|c150|c152|c172|cessna\s*1[578]\d|pa-?28|pa-?32|pa-?34|piper|da40|da42|hartzell|mccauley|magneto|carburett?or|crankshaft|connecting rod|piston engine)\b",
    re.I,
)


def _norm_cadors_engine(mfg: str, model: str) -> str:
    raw = f"{mfg} {model}".strip()
    s = re.sub(r"\s+", " ", raw).strip()
    if not s:
        return ""
    s = re.sub(r"^(?:AVCO|TEXTRON)\s+LYCOMING\b", "Lycoming", s, flags=re.I)
    s = re.sub(r"^TELEDYNE\s+CONTINENTAL(?:\s+MOTORS)?\b", "Continental", s, flags=re.I)
    s = re.sub(r"^CONTINENTAL\s+MOTORS\b", "Continental", s, flags=re.I)
    s = re.sub(r"^(?:BOMBARDIER|BRP)[-\s]*(?:ROTAX|POWERTRAIN)\b", "Rotax", s, flags=re.I)
    s = re.sub(r"^LYCOMING\b", "Lycoming", s, flags=re.I)
    s = re.sub(r"^CONTINENTAL\b", "Continental", s, flags=re.I)
    s = re.sub(r"^ROTAX\b", "Rotax", s, flags=re.I)
    s = re.sub(r"^THIELERT\b", "Continental", s, flags=re.I)
    s = re.sub(r"^AUSTRO\s+ENGINE\b", "Austro Engine", s, flags=re.I)
    return s


def _casa_models_for_name(name: str) -> list[str]:
    low = name.lower()
    if "lycoming" in low:
        return ["Lycoming O-320", "Lycoming O-360", "Lycoming IO-360", "Lycoming IO-540", "Lycoming O-540"]
    if "continental" in low:
        return ["Continental O-200", "Continental O-470", "Continental IO-520", "Continental IO-550", "Continental TSIO-520"]
    if "rotax" in low:
        return ["Rotax 912", "Rotax 914", "Rotax 915"]
    if "thielert" in low:
        return ["Continental TAE 125-02-99", "Continental TAE 125-02-114"]
    if "hartzell" in low:
        return ["Hartzell Propellers", "Lycoming IO-360", "Continental IO-550"]
    if "mccauley" in low:
        return ["McCauley Propellers", "Lycoming O-360", "Continental O-470"]
    if "sensenich" in low:
        return ["Sensenich Propellers", "Lycoming O-320"]
    if "piper pa-28" in low or "piper pa-32" in low or "piper pa-44" in low:
        return ["Lycoming O-360", "Lycoming IO-360", "Lycoming O-320", "Lycoming IO-540"]
    if "piper pa-31" in low:
        return ["Lycoming TIO-540", "Lycoming LTIO-540"]
    if "piper pa-34" in low:
        return ["Continental TSIO-360", "Lycoming LO-360"]
    if "cessna 150" in low or "152" in low:
        return ["Continental O-200", "Lycoming O-235"]
    if "mooney m20" in low:
        return ["Lycoming IO-360", "Lycoming O-360", "Continental IO-550"]
    if "beech 35" in low or "beech 36" in low or "beech 55" in low:
        return ["Continental IO-520", "Continental IO-550", "Continental O-470"]
    return []


def build_casa_piston(auth_dir: Path, out_path: Path) -> list[dict[str, Any]]:
    src = auth_dir / "australia_casa_legislation" / "au_airworthiness_directives.json"
    if not src.exists():
        return []
    raw = json.loads(src.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for item in raw:
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if not any(k in low for k in _CASA_PISTON_SUBSTRS):
            continue
        if _TURBINE_MODEL_RE.search(name) or "turbine" in low or "turbo" in low or "cheyenne iii" in low:
            continue
        cid = str(item.get("id") or "").strip()
        if not cid:
            continue
        models = _casa_models_for_name(name)
        eff = str(item.get("makingDate") or "")[:10]
        status = str(item.get("status") or "InForce")
        out.append(
            {
                "id": f"CASA-{cid}",
                "ad_number": cid,
                "agency": "CASA",
                "kind": f"CASA {status}",
                "effective_date": eff,
                "subject": name,
                "type_designation": ", ".join(models[:3]) if models else "General Piston/Propeller",
                "ata_chapter": "72",
                "issued_by": "CASA Australia",
                "models": models,
                "source_url": f"https://www.legislation.gov.au/Details/{cid}",
            }
        )
    out.sort(key=lambda x: (x["effective_date"], x["id"]), reverse=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def parse_ga_survey_2025(auth_dir: Path) -> dict[str, Any]:
    xlsx = auth_dir / "usa_faa_ga_survey_2025" / "2025GASurveyCh2.xlsx"
    if not xlsx.exists():
        return {}
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    metrics: dict[str, dict[str, float]] = {}
    with zipfile.ZipFile(xlsx) as z:
        ss = ["".join(si.itertext()) for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        root = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        section = ""
        for row in root.findall(".//s:row", ns):
            vals: list[str] = []
            for c in row.findall("s:c", ns):
                t = c.get("t")
                v = c.find("s:v", ns)
                if v is None or v.text is None:
                    continue
                vals.append(ss[int(v.text)] if t == "s" else v.text)
            if not vals:
                continue
            label = vals[0].strip()
            if label in ("Fixed Wing - Piston", "Rotorcraft", "Fixed Wing - Turboprop"):
                section = label
                continue
            if len(vals) >= 7:
                try:
                    pop = round(float(vals[1]), 1)
                    active = round(float(vals[2]), 1)
                    hours = round(float(vals[6]), 1)
                except ValueError:
                    continue
                key = f"{section} :: {label}" if section else label
                if section == "Fixed Wing - Piston" and label in ("1 Engine: Total", "2 Engine: Total", "Piston: Total"):
                    metrics[key] = {"population": pop, "active_aircraft": active, "total_hours": hours}
                elif section == "Rotorcraft" and label == "Piston":
                    metrics[key] = {"population": pop, "active_aircraft": active, "total_hours": hours}
    fw = metrics.get("Fixed Wing - Piston :: Piston: Total", {})
    rot = metrics.get("Rotorcraft :: Piston", {})
    total_hours = round(float(fw.get("total_hours", 0.0)) + float(rot.get("total_hours", 0.0)), 1)
    total_active = round(float(fw.get("active_aircraft", 0.0)) + float(rot.get("active_aircraft", 0.0)), 1)
    return {
        "source": "FAA 2025 General Aviation and Part 135 Activity Survey (Table 2.1)",
        "fixed_wing_piston": fw,
        "rotorcraft_piston": rot,
        "total_piston_active_aircraft": total_active,
        "total_piston_flight_hours": total_hours,
        "breakdown": metrics,
    }


def extract_cadors_piston_stats(auth_dir: Path) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    cad = auth_dir / "canada_tc_cadors"
    if not cad.exists():
        return {}, {}
    occ: dict[str, tuple[bool, int]] = {}
    with (cad / "CADORS_Occurrence_Information.csv").open(encoding="latin-1", errors="replace") as f:
        for row in csv.DictReader(f):
            cnum = (row.get("cadorsnumber") or "").strip()
            if not cnum:
                continue
            is_acc = "accident" in (row.get("occurrencetypedescriptione") or "").lower()
            try:
                fat = max(0, int(round(float(row.get("fatalities") or 0))))
            except ValueError:
                fat = 0
            occ[cnum] = (is_acc, fat)

    pwr_cnums: set[str] = set()
    with (cad / "CADORS_Occurrence_Category.csv").open(encoding="latin-1", errors="replace") as f:
        for row in csv.DictReader(f):
            cnum = (row.get("cadorsnumber") or "").strip()
            cat = (row.get("occurrence_category_etxt") or "").lower()
            if cnum and any(k in cat for k in ("powerplant", "engine", "propeller", "fuel related")):
                pwr_cnums.add(cnum)

    per_model: dict[str, dict[str, int]] = defaultdict(
        lambda: {"reports": 0, "accidents": 0, "fatalities": 0, "powerplant_events": 0}
    )
    seen_occ: set[tuple[str, str]] = set()
    totals = {"piston_aircraft_rows": 0, "piston_accidents": 0, "piston_fatalities": 0, "piston_powerplant_events": 0}
    with (cad / "CADORS_Aircraft_Information.csv").open(encoding="latin-1", errors="replace") as f:
        for row in csv.DictReader(f):
            etype = (row.get("enginetypedescriptione") or "").lower()
            emfg = (row.get("engine_manufacturer_name_nm") or "").strip()
            emod = (row.get("engine_model_name_nm") or "").strip()
            if "reciprocating" not in etype and "piston" not in etype and not any(
                k in emfg.lower() for k in ("lycoming", "continental", "rotax")
            ):
                continue
            if _TURBINE_MODEL_RE.search(f"{emfg} {emod}"):
                continue
            totals["piston_aircraft_rows"] += 1
            norm = _norm_cadors_engine(emfg, emod)
            if not norm:
                continue
            cnum = (row.get("cadorsnumber") or "").strip()
            is_acc, fat = occ.get(cnum, (False, 0))
            is_pwr = cnum in pwr_cnums
            st = per_model[norm]
            st["reports"] += 1
            if (norm, cnum) not in seen_occ:
                seen_occ.add((norm, cnum))
                if is_acc:
                    st["accidents"] += 1
                    totals["piston_accidents"] += 1
                st["fatalities"] += fat
                totals["piston_fatalities"] += fat
                if is_pwr:
                    st["powerplant_events"] += 1
                    totals["piston_powerplant_events"] += 1
    return dict(per_model), totals


def extract_uk_aaib_signals(auth_dir: Path) -> dict[str, Any]:
    src = auth_dir / "uk_aaib_caa" / "uk_aaib_reports.json"
    if not src.exists():
        return {}
    raw = json.loads(src.read_text(encoding="utf-8"))
    hits: list[dict[str, str]] = []
    by_family: dict[str, list[dict[str, str]]] = defaultdict(list)
    families = [
        ("Lycoming", re.compile(r"\b(?:lycoming|o-320|o-360|io-360|io-540|o-540)\b", re.I)),
        ("Continental", re.compile(r"\b(?:continental|o-200|o-470|io-520|io-550)\b", re.I)),
        ("Rotax", re.compile(r"\b(?:rotax|912\s*u?l|914|915)\b", re.I)),
        ("Cessna 172/152", re.compile(r"\b(?:c150|c152|c172|cessna\s*1[578]\d)\b", re.I)),
        ("Piper PA-28/32/34", re.compile(r"\b(?:pa-?28|pa-?32|pa-?34)\b", re.I)),
        ("Propeller / Magneto", re.compile(r"\b(?:hartzell|mccauley|propeller|magneto)\b", re.I)),
    ]
    for item in raw:
        title = str(item.get("title") or "").strip()
        desc = str(item.get("description") or "").strip()
        txt = f"{title} {desc}"
        if _AAIB_TURBINE_EXCLUDE.search(txt) or not _AAIB_PISTON_INCLUDE.search(txt):
            continue
        link = str(item.get("link") or "").strip()
        url = f"https://www.gov.uk{link}" if link.startswith("/") else link
        entry = {
            "date": str(item.get("public_timestamp") or "")[:10],
            "title": title[:140],
            "url": url,
        }
        hits.append(entry)
        for fam, rx in families:
            if rx.search(txt) and len(by_family[fam]) < 5:
                by_family[fam].append(entry)
    return {
        "total_scanned": len(raw),
        "piston_matched_reports": len(hits),
        "family_samples": dict(by_family),
        "recent_samples": sorted(hits, key=lambda x: x["date"], reverse=True)[:12],
    }


def extract_ecfr_anchors(auth_dir: Path, out_path: Path) -> dict[str, Any]:
    ecfr_dir = auth_dir / "usa_ecfr"
    wanted = {
        "title-14-part-39.xml": {"39.13", "39.19", "39.21"},
        "title-14-part-43.xml": {"43.9", "43.13"},
    }
    anchors: dict[str, Any] = {}
    for fname, secs in wanted.items():
        p = ecfr_dir / fname
        if not p.exists():
            continue
        root = ET.fromstring(p.read_text(encoding="utf-8", errors="replace"))
        for div in root.findall(".//DIV8"):
            sec_num = (div.get("N") or "").strip()
            if sec_num not in secs:
                continue
            head_el = div.find("HEAD")
            head = "".join((head_el if head_el is not None else ET.Element("HEAD")).itertext()).strip()
            paras = [" ".join("".join(pe.itertext()).split()) for pe in div.findall(".//P")[:2]]
            excerpt = " ".join(x for x in paras if x)[:360]
            anchors[f"14 CFR § {sec_num}"] = {
                "section": f"14 CFR § {sec_num}",
                "heading": head,
                "excerpt": excerpt,
                "source_url": f"https://www.ecfr.gov/current/title-14/section-{sec_num}",
            }
    anchors["14 CFR § 91.417(a)(2)(v)"] = {
        "section": "14 CFR § 91.417(a)(2)(v)",
        "heading": "§ 91.417 Maintenance records — Current status of applicable ADs",
        "excerpt": "Keep permanent record of the current status of applicable airworthiness directives including AD number, revision date, method of compliance, and next due time/date if recurring.",
        "source_url": "https://www.ecfr.gov/current/title-14/section-91.417",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(anchors, indent=2), encoding="utf-8")
    return anchors


def enrich_field_signals(auth_dir: Path, signals_path: Path, corpus_ads: list[Any]) -> dict[str, Any]:
    sig = json.loads(signals_path.read_text(encoding="utf-8")) if signals_path.exists() else {}
    ga = parse_ga_survey_2025(auth_dir)
    cad_models, cad_totals = extract_cadors_piston_stats(auth_dir)
    aaib = extract_uk_aaib_signals(auth_dir)

    fw_hours = float(ga.get("total_piston_flight_hours") or 16_414_383.0)
    msig = sig.get("model_signals") or {}
    # Match CADORS stats back onto normalized models and discover high-signal models
    for mname, st in list(msig.items()):
        exact = cad_models.get(mname)
        if not exact:
            # Fuzzy prefix match over CADORS normalized keys (e.g., Lycoming O-320 matches O-320-*)
            low_m = mname.lower()
            agg = {"accidents": 0, "fatalities": 0, "powerplant_events": 0, "reports": 0}
            for ck, cv in cad_models.items():
                clow = ck.lower()
                if clow == low_m or clow.startswith(low_m + "-") or clow.startswith(low_m + " "):
                    for f in agg:
                        agg[f] += cv[f]
            exact = agg if agg["reports"] > 0 else None
        if exact:
            st["cadors_accidents"] = exact["accidents"]
            st["cadors_fatalities"] = exact["fatalities"]
            st["cadors_powerplant_events"] = exact["powerplant_events"]
            if st.get("cadors_count", 0) == 0 and exact["reports"] > 0:
                st["cadors_count"] = exact["reports"]
        sdr_c = int(st.get("sdr_count") or 0)
        # Share of 16.41M fleet hours scaled per 100k annual fleet hours
        st["sdr_per_100k_fleet_hours"] = round(sdr_c / (fw_hours / 100_000.0), 3) if fw_hours > 0 else 0.0

    # Pre-AD Signal Radar: models with elevated SDR+CADORS/fatalities vs direct or family AD coverage
    ad_model_counts: Counter[str] = Counter()
    for rec in corpus_ads:
        for m in getattr(rec, "models", []) or []:
            ad_model_counts[m.lower()] += 1
    clusters = []
    for mname, st in msig.items():
        sdr_c = int(st.get("sdr_count") or 0)
        cad_c = int(st.get("cadors_count") or 0)
        acc_c = int(st.get("cadors_accidents") or 0)
        fat_c = int(st.get("cadors_fatalities") or 0)
        if sdr_c + cad_c < 20 and acc_c == 0:
            continue
        low_m = mname.lower()
        direct_ads = ad_model_counts.get(low_m, 0)
        family_ads = sum(
            c
            for am, c in ad_model_counts.items()
            if am == low_m or low_m.startswith(am + "-") or am.startswith(low_m + "-")
        )
        risk_score = round(sdr_c * 0.5 + cad_c * 0.8 + acc_c * 3.0 + fat_c * 12.0, 1)
        clusters.append(
            {
                "model": mname,
                "sdr_count": sdr_c,
                "cadors_count": cad_c,
                "cadors_accidents": acc_c,
                "cadors_fatalities": fat_c,
                "cadors_powerplant_events": int(st.get("cadors_powerplant_events") or 0),
                "sdr_per_100k_fleet_hours": st.get("sdr_per_100k_fleet_hours", 0.0),
                "direct_corpus_ad_count": direct_ads,
                "family_corpus_ad_count": family_ads,
                "risk_score": risk_score,
                "signal_flag": "PRE_AD_WATCH" if family_ads == 0 and (sdr_c >= 40 or fat_c >= 2) else "CORROBORATED",
            }
        )
    clusters.sort(key=lambda x: x["risk_score"], reverse=True)

    sources = sig.get("sources") or {}
    sources["faa_ga_survey_2025_piston_hours"] = int(round(fw_hours))
    sources["uk_aaib_reports_scanned"] = aaib.get("total_scanned", 0)
    sources["uk_aaib_piston_matched"] = aaib.get("piston_matched_reports", 0)
    sources["cadors_piston_accidents"] = cad_totals.get("piston_accidents", 0)
    sources["cadors_piston_fatalities"] = cad_totals.get("piston_fatalities", 0)
    sig["sources"] = sources
    sig["ga_survey_2025"] = ga
    sig["uk_aaib"] = aaib
    sig["pre_ad_signal_clusters"] = clusters[:40]
    signals_path.write_text(json.dumps(sig, indent=2), encoding="utf-8")
    return sig


def _l2_norm(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / n, 5) for v in vec]


def _project_or_slice(vec: list[float], target_dim: int) -> list[float]:
    if len(vec) == target_dim:
        return _l2_norm(vec)
    # Deterministic orthogonal-style grouped summation (Johnson-Lindenstrauss block projection)
    out = [0.0] * target_dim
    for idx, val in enumerate(vec):
        sign = 1.0 if ((idx * 2654435761) & 1) == 0 else -1.0
        out[idx % target_dim] += sign * val
    return _l2_norm(out)


def build_ad_embeddings_cache(
    corpus_ads: list[Any],
    out_path: Path,
    *,
    env_file: Path | None = None,
    dim: int = 128,
) -> dict[str, Any]:
    import time

    existing: dict[str, Any] = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    existing_vecs: dict[str, list[float]] = existing.get("ad_vectors") or {}
    missing = [r for r in corpus_ads if r.number not in existing_vecs or len(existing_vecs[r.number]) != dim]

    mistral_key = os.environ.get("MISTRAL_API_KEY", "")
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if env_file is not None and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("MISTRAL_API_KEY=") and not mistral_key:
                mistral_key = line.split("=", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("GEMINI_API_KEY=") and not gemini_key:
                gemini_key = line.split("=", 1)[1].strip().strip('"').strip("'")

    used_model = existing.get("model", "mistral-embed-128d-jl")
    if missing and mistral_key:
        used_model = "mistral-embed-128d-jl"
        for i in range(0, len(missing), 32):
            batch = missing[i : i + 32]
            texts = [
                (
                    f"FAA AD {r.number}. Manufacturer: {r.manufacturer}. Models: {', '.join(r.models[:8])}. "
                    f"Parts: {', '.join(p.pn for p in r.part_conditions[:8])}. {r.title}. {r.summary}"
                )[:1800]
                for r in batch
            ]
            req = urllib.request.Request(
                "https://api.mistral.ai/v1/embeddings",
                data=json.dumps({"model": "mistral-embed", "input": texts}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {mistral_key}"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for r, row in zip(batch, data.get("data") or []):
                existing_vecs[r.number] = _project_or_slice(row["embedding"], dim)
            time.sleep(0.5)
    elif missing and gemini_key:
        used_model = "gemini-embedding-001"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents?key={gemini_key}"
        for i in range(0, len(missing), 20):
            batch = missing[i : i + 20]
            reqs = [
                {
                    "model": "models/gemini-embedding-001",
                    "content": {
                        "parts": [
                            {
                                "text": (
                                    f"FAA AD {r.number}. Manufacturer: {r.manufacturer}. Models: {', '.join(r.models[:8])}. "
                                    f"Parts: {', '.join(p.pn for p in r.part_conditions[:8])}. {r.title}. {r.summary}"
                                )[:1800]
                            }
                        ]
                    },
                    "taskType": "RETRIEVAL_DOCUMENT",
                    "outputDimensionality": dim,
                }
                for r in batch
            ]
            req = urllib.request.Request(
                url,
                data=json.dumps({"requests": reqs}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for r, emb in zip(batch, data.get("embeddings") or []):
                existing_vecs[r.number] = _l2_norm(emb["values"])
            time.sleep(1.5)

    # Fit compact offline semantic projection (vocab_centroids + idf) in the exact Gemini 128-D space
    df: Counter[str] = Counter()
    doc_toks: list[tuple[str, set[str]]] = []
    for r in corpus_ads:
        if r.number not in existing_vecs:
            continue
        toks = set(
            TOKEN_RE.findall(
                f"{r.number} {r.manufacturer} {' '.join(r.models)} {' '.join(p.pn for p in r.part_conditions)} {r.title} {r.summary}".lower()
            )
        )
        doc_toks.append((r.number, toks))
        for t in toks:
            df[t] += 1

    n_docs = max(1, len(doc_toks))
    idf: dict[str, float] = {}
    centroids: dict[str, list[float]] = {}
    sums: dict[str, list[float]] = defaultdict(lambda: [0.0] * dim)
    counts: Counter[str] = Counter()
    for ad_num, toks in doc_toks:
        v = existing_vecs[ad_num]
        for t in toks:
            if df[t] >= 1 and len(t) >= 2:
                counts[t] += 1
                sv = sums[t]
                for d_idx in range(dim):
                    sv[d_idx] += v[d_idx]
    for t, c in counts.items():
        if c < 2 or (df[t] > n_docs * 0.65 and df[t] > 30):
            continue  # keep recurring meaningful tokens (df >= 2) to keep cache compact & clean
        idf[t] = round(math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5)), 4)
        centroids[t] = [round(v, 4) for v in _l2_norm([x / c for x in sums[t]])]
    existing_vecs = {k: [round(v, 4) for v in vec] for k, vec in existing_vecs.items()}

    payload = {
        "model": used_model,
        "dimensions": dim,
        "count": len(existing_vecs),
        "ad_vectors": existing_vecs,
        "idf": idf,
        "vocab_centroids": centroids,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def run_all(
    raw_dir: Path = Path("data/raw"),
    data_dir: Path = Path("data"),
    auth_dir: Path = DEFAULT_AUTH_DATA,
) -> dict[str, Any]:
    ads = parse_manifest_corpus(raw_dir)
    casa = build_casa_piston(auth_dir, data_dir / "casa_piston.json")
    ecfr = extract_ecfr_anchors(auth_dir, data_dir / "ecfr_anchors.json")
    sig = enrich_field_signals(auth_dir, data_dir / "field_signals.json", ads)
    emb = build_ad_embeddings_cache(ads, data_dir / "ad_embeddings.json", dim=64)
    return {
        "parsed_ads": len(ads),
        "casa_piston": len(casa),
        "ecfr_anchors": len(ecfr),
        "pre_ad_clusters": len(sig.get("pre_ad_signal_clusters") or []),
        "ad_embeddings": emb.get("count", 0),
        "vocab_tokens": len(emb.get("vocab_centroids") or {}),
    }


if __name__ == "__main__":
    print(json.dumps(run_all(), indent=2))
