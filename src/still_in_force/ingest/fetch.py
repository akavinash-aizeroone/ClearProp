from __future__ import annotations

import argparse
import hashlib
import json
import logging
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FR_API_BASE = "https://www.federalregister.gov/api/v1/documents.json"
DEFAULT_TERMS = [
    "Lycoming",
    "Continental",
    '"Textron Lycoming"',
    '"Teledyne Continental"',
    '"Avco Lycoming"',
    '"Superior Air Parts"',
    '"Engine Components"',
    '"Kelly Aerospace"',
    '"Precision Airmotive"',
    "Rotax",
    "Hartzell",
    "McCauley",
    "Sensenich",
    '"Austro Engine"',
    "Bendix",
    "Reciprocating",
]
USER_AGENT = "STILL-IN-FORCE/0.2 (Relate hackathon research; polite-cached)"

logger = logging.getLogger(__name__)


def default_http_get(url: str, max_retries: int = 4) -> bytes:
    """Fetch bytes over HTTPS with backoff on 429/5xx and transient URLError."""
    delay = 1.5
    for attempt in range(max_retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries - 1:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait_s = delay + random.uniform(0.2, 0.8)
                if retry_after and retry_after.strip().isdigit():
                    wait_s = min(30.0, float(retry_after.strip()))
                time.sleep(wait_s)
                delay *= 2
                continue
            raise
        except urllib.error.URLError:
            if attempt < max_retries - 1:
                time.sleep(delay + random.uniform(0.2, 0.8))
                delay *= 2
                continue
            raise
    raise RuntimeError(f"Exhausted retries fetching {url}")


def build_xml_url(doc: dict[str, Any]) -> str:
    """Return explicit full_text_xml_url or derive canonical Federal Register XML URL."""
    if doc.get("full_text_xml_url"):
        return str(doc["full_text_xml_url"])
    pub = str(doc["publication_date"]).replace("-", "/")
    return f"https://www.federalregister.gov/documents/full_text/xml/{pub}/{doc['document_number']}.xml"


_NON_PISTON_TITLE_TOKENS = (
    "boeing",
    "airbus",
    "mcdonnell douglas",
    "honeywell",
    "alliedsignal",
    "koito",
    "goodrich",
    "b/e aerospace",
    "rolls-royce plc",
    "bell helicopter",
    "turboshaft",
    "turboprop",
    "turbofan",
)


def _is_airworthiness_directive(doc: dict[str, Any]) -> bool:
    title = str(doc.get("title", "")).lower()
    if "airworthiness directive" not in title:
        return False
    return not any(tok in title for tok in _NON_PISTON_TITLE_TOKENS)


def fetch_ad_index(
    search_terms: list[str] | None = None,
    *,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    per_page: int = 100,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> list[dict[str, Any]]:
    """Query Federal Register RULE documents for each manufacturer and deduplicate by document_number."""
    terms = list(DEFAULT_TERMS) if search_terms is None else list(search_terms)
    seen: dict[str, dict[str, Any]] = {}

    for idx, term in enumerate(terms):
        page = 1
        while True:
            params = [
                ("conditions[agencies][]", "federal-aviation-administration"),
                ("conditions[type][]", "RULE"),
                ("conditions[term]", f'"Airworthiness Directives" {term}'),
                ("per_page", str(per_page)),
                ("page", str(page)),
                ("order", "newest"),
            ]
            for field in (
                "document_number",
                "publication_date",
                "title",
                "html_url",
                "full_text_xml_url",
                "body_html_url",
            ):
                params.append(("fields[]", field))
            url = f"{FR_API_BASE}?{urllib.parse.urlencode(params)}"
            payload = json.loads(http_get(url).decode("utf-8"))

            for item in payload.get("results", []):
                doc_num = item.get("document_number")
                if not doc_num or not _is_airworthiness_directive(item):
                    continue
                if doc_num not in seen:
                    item_copy = dict(item)
                    item_copy["query_term"] = term
                    if "full_text_xml_url" in item_copy and not item_copy["full_text_xml_url"]:
                        item_copy["xml_url"] = None
                    else:
                        item_copy["xml_url"] = build_xml_url(item_copy)
                    seen[doc_num] = item_copy

            total_pages = int(payload.get("total_pages") or 1)
            if page >= total_pages:
                break
            page += 1
            sleep_fn(random.uniform(*delay_range))

        if idx < len(terms) - 1:
            sleep_fn(random.uniform(*delay_range))

    return list(seen.values())


def _extract_referenced_ad_numbers(raw_texts: list[str]) -> list[str]:
    """Find referenced AD numbers (>= 1994) mentioned alongside supersession triggers."""
    import re
    sup_re = re.compile(
        r"\b(?:supersed|replac|revis|remov|amend|rescind|withdraw)\w*[^.;\n]{0,160}?"
        r"\b((?:199[4-9]|20\d{2}|9[4-9]|0\d|1\d|2\d)-\d{2}-\d{2}(?:\s*R\d+)?)\b",
        re.IGNORECASE,
    )
    found: set[str] = set()
    for text in raw_texts:
        for m in sup_re.finditer(text):
            raw = re.sub(r"\s+", "", m.group(1).upper())
            head, rest = raw.split("-", 1)
            if len(head) == 2:
                head = ("19" if int(head) >= 30 else "20") + head
            norm = f"{head}-{rest}"
            if int(norm[:4]) >= 1994:
                found.add(norm)
    return sorted(found)


def _fetch_missing_referenced_ads(
    target_ads: list[str],
    seen_doc_nums: set[str],
    known_ad_nums: set[str],
    *,
    http_get: Callable[[str], bytes],
    sleep_fn: Callable[[float], None],
    delay_range: tuple[float, float],
) -> list[dict[str, Any]]:
    """Query Federal Register API for any referenced legacy AD (>= 1994) absent from known_ad_nums."""
    extra_docs: list[dict[str, Any]] = []
    for ad_num in target_ads:
        if ad_num in known_ad_nums:
            continue
        params = [
            ("conditions[agencies][]", "federal-aviation-administration"),
            ("conditions[type][]", "RULE"),
            ("conditions[term]", f'"Airworthiness Directives" "{ad_num}"'),
            ("per_page", "5"),
            ("order", "newest"),
        ]
        for field in (
            "document_number",
            "publication_date",
            "title",
            "html_url",
            "full_text_xml_url",
            "body_html_url",
        ):
            params.append(("fields[]", field))
        url = f"{FR_API_BASE}?{urllib.parse.urlencode(params)}"
        try:
            payload = json.loads(http_get(url).decode("utf-8"))
        except Exception as exc:
            logger.warning("Reference lookup failed for AD %s: %s", ad_num, exc)
            continue
        for item in payload.get("results", []):
            doc_num = item.get("document_number")
            if not doc_num or doc_num in seen_doc_nums or not _is_airworthiness_directive(item):
                continue
            item_copy = dict(item)
            item_copy["query_term"] = f"ref:{ad_num}"
            if "full_text_xml_url" in item_copy and not item_copy["full_text_xml_url"]:
                item_copy["xml_url"] = None
            else:
                item_copy["xml_url"] = build_xml_url(item_copy)
            seen_doc_nums.add(doc_num)
            extra_docs.append(item_copy)
        sleep_fn(random.uniform(*delay_range))
    return extra_docs


def sync_raw_corpus(
    out_dir: Path,
    *,
    search_terms: list[str] | None = None,
    max_docs: int | None = None,
    resolve_references: bool = False,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> Path:
    """Download uncached Federal Register AD XML/HTML documents and save deterministic manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    xml_dir = out_dir / "xml"
    html_dir = out_dir / "html"
    xml_dir.mkdir(parents=True, exist_ok=True)
    html_dir.mkdir(parents=True, exist_ok=True)

    terms = list(DEFAULT_TERMS) if search_terms is None else list(search_terms)
    docs = fetch_ad_index(terms, http_get=http_get, sleep_fn=sleep_fn, delay_range=delay_range)
    docs.sort(key=lambda d: (d.get("publication_date", ""), d.get("document_number", "")), reverse=True)
    if max_docs is not None:
        docs = docs[:max_docs]

    manifest_docs: list[dict[str, Any]] = []
    skipped_no_xml = 0
    skipped_404 = 0
    raw_texts_for_refs: list[str] = []
    seen_doc_nums = {d["document_number"] for d in docs if d.get("document_number")}

    def _download_one(doc: dict[str, Any]) -> None:
        nonlocal skipped_no_xml, skipped_404
        raw_doc_num = str(doc["document_number"])
        doc_num = re.sub(r"[^A-Za-z0-9._-]", "_", Path(raw_doc_num).name)
        xml_url = doc.get("xml_url")
        body_html_url = doc.get("body_html_url")

        raw_bytes: bytes | None = None
        relpath: str | None = None
        doc_format = "xml"

        if xml_url:
            xml_path = xml_dir / f"{doc_num}.xml"
            if xml_path.exists():
                raw_bytes = xml_path.read_bytes()
                relpath = f"xml/{doc_num}.xml"
            else:
                try:
                    raw_bytes = http_get(xml_url)
                    xml_path.write_bytes(raw_bytes)
                    relpath = f"xml/{doc_num}.xml"
                    sleep_fn(random.uniform(*delay_range))
                except urllib.error.HTTPError as exc:
                    if exc.code != 404:
                        raise
                    logger.warning("XML HTTP 404 for %s (%s)", doc_num, xml_url)

        if raw_bytes is None and body_html_url:
            doc_format = "html"
            html_path = html_dir / f"{doc_num}.html"
            if html_path.exists():
                raw_bytes = html_path.read_bytes()
                relpath = f"html/{doc_num}.html"
            else:
                try:
                    raw_bytes = http_get(str(body_html_url))
                    html_path.write_bytes(raw_bytes)
                    relpath = f"html/{doc_num}.html"
                    sleep_fn(random.uniform(*delay_range))
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:
                        skipped_404 += 1
                        logger.warning("Skipping AD %s: HTML returned HTTP 404 (%s)", doc_num, body_html_url)
                        return
                    raise

        if raw_bytes is None or relpath is None:
            if not xml_url and not body_html_url:
                skipped_no_xml += 1
                logger.info("Skipping AD %s: no XML or body HTML URL available", doc_num)
            else:
                skipped_404 += 1
            return

        if resolve_references:
            raw_texts_for_refs.append(raw_bytes.decode("utf-8", errors="ignore"))

        entry: dict[str, Any] = {
            "document_number": doc_num,
            "publication_date": doc["publication_date"],
            "title": doc["title"],
            "html_url": doc["html_url"],
            "xml_url": xml_url,
            "body_html_url": body_html_url,
            "format": doc_format,
            "query_term": doc.get("query_term", ""),
            "xml_relpath": relpath,
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        }
        manifest_docs.append(entry)

    for doc in docs:
        _download_one(doc)

    if resolve_references and raw_texts_for_refs:
        ad_hdr_re = re.compile(r"\b((?:19|20)\d{2}-\d{2}-\d{2}(?:\s*R\d+)?)\b")
        known_ads = set()
        for txt in raw_texts_for_refs:
            m = ad_hdr_re.search(txt[:2500])
            if m:
                known_ads.add(re.sub(r"\s+", "", m.group(1).upper()))
        ref_ads = _extract_referenced_ad_numbers(raw_texts_for_refs)
        extra_docs = _fetch_missing_referenced_ads(
            ref_ads,
            seen_doc_nums,
            known_ads,
            http_get=http_get,
            sleep_fn=sleep_fn,
            delay_range=delay_range,
        )
        for edoc in extra_docs:
            _download_one(edoc)

    manifest_path = out_dir / "manifest.json"
    manifest = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": FR_API_BASE,
        "terms": terms,
        "count": len(manifest_docs),
        "skipped_no_xml": skipped_no_xml,
        "skipped_404": skipped_404,
        "documents": sorted(manifest_docs, key=lambda d: (d["publication_date"], d["document_number"]), reverse=True),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def main() -> None:
    """CLI entry point for syncing the Federal Register AD XML/HTML corpus."""
    ap = argparse.ArgumentParser(description="Fetch pinned FAA piston-engine & PMA AD corpus from Federal Register")
    ap.add_argument("--out-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--max-docs", type=int, default=None)
    ap.add_argument("--resolve-refs", action="store_true", help="Also fetch referenced superseded AD filings (>=1994)")
    args = ap.parse_args()
    path = sync_raw_corpus(args.out_dir, max_docs=args.max_docs, resolve_references=args.resolve_refs)
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"Pinned {data['count']} Federal Register AD documents -> {path}")


if __name__ == "__main__":
    main()
