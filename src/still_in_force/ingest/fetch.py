from __future__ import annotations

import argparse
import hashlib
import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FR_API_BASE = "https://www.federalregister.gov/api/v1/documents.json"
DEFAULT_TERMS = ["Lycoming", "Continental"]
USER_AGENT = "STILL-IN-FORCE/0.1 (Relate hackathon research; polite-cached)"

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
                time.sleep(delay + random.uniform(0.2, 0.8))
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
    "diamond aircraft",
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
            for field in ("document_number", "publication_date", "title", "html_url", "full_text_xml_url"):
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


def sync_raw_corpus(
    out_dir: Path,
    *,
    search_terms: list[str] | None = None,
    max_docs: int | None = None,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> Path:
    """Download uncached Federal Register AD XML documents and save deterministic manifest.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    xml_dir = out_dir / "xml"
    xml_dir.mkdir(parents=True, exist_ok=True)

    terms = list(DEFAULT_TERMS) if search_terms is None else list(search_terms)
    docs = fetch_ad_index(terms, http_get=http_get, sleep_fn=sleep_fn, delay_range=delay_range)
    docs.sort(key=lambda d: (d.get("publication_date", ""), d.get("document_number", "")), reverse=True)
    if max_docs is not None:
        docs = docs[:max_docs]

    manifest_docs: list[dict[str, Any]] = []
    skipped_no_xml = 0
    skipped_404 = 0

    for doc in docs:
        doc_num = doc["document_number"]
        xml_url = doc.get("xml_url")
        if not xml_url:
            skipped_no_xml += 1
            logger.info("Skipping AD %s: no full_text_xml_url available", doc_num)
            continue

        xml_path = xml_dir / f"{doc_num}.xml"
        if not xml_path.exists():
            try:
                xml_bytes = http_get(xml_url)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    skipped_404 += 1
                    logger.warning("Skipping AD %s: XML returned HTTP 404 (%s)", doc_num, xml_url)
                    continue
                raise
            xml_path.write_bytes(xml_bytes)
            sleep_fn(random.uniform(*delay_range))
        else:
            xml_bytes = xml_path.read_bytes()

        manifest_docs.append({
            "document_number": doc_num,
            "publication_date": doc["publication_date"],
            "title": doc["title"],
            "html_url": doc["html_url"],
            "xml_url": xml_url,
            "query_term": doc.get("query_term", ""),
            "xml_relpath": f"xml/{doc_num}.xml",
            "sha256": hashlib.sha256(xml_bytes).hexdigest(),
        })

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
    """CLI entry point for syncing the Federal Register AD XML corpus."""
    ap = argparse.ArgumentParser(description="Fetch pinned FAA Lycoming/Continental AD XML corpus")
    ap.add_argument("--out-dir", type=Path, default=Path("data/raw"))
    ap.add_argument("--max-docs", type=int, default=None)
    args = ap.parse_args()
    path = sync_raw_corpus(args.out_dir, max_docs=args.max_docs)
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"Pinned {data['count']} Federal Register AD documents -> {path}")


if __name__ == "__main__":
    main()
