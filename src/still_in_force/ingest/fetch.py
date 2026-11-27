from __future__ import annotations

import argparse
import hashlib
import json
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


def default_http_get(url: str, max_retries: int = 4) -> bytes:
    """Fetch bytes over HTTPS with backoff on 429/503."""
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
    raise RuntimeError(f"Exhausted retries fetching {url}")


def build_xml_url(doc: dict[str, Any]) -> str:
    """Return explicit full_text_xml_url or derive canonical Federal Register XML URL."""
    if doc.get("full_text_xml_url"):
        return str(doc["full_text_xml_url"])
    pub = str(doc["publication_date"]).replace("-", "/")
    return f"https://www.federalregister.gov/documents/full_text/xml/{pub}/{doc['document_number']}.xml"


def _is_airworthiness_directive(doc: dict[str, Any]) -> bool:
    title = str(doc.get("title", ""))
    return "airworthiness directive" in title.lower()


def fetch_ad_index(
    search_terms: list[str] | None = None,
    *,
    http_get: Callable[[str], bytes] = default_http_get,
    sleep_fn: Callable[[float], None] = time.sleep,
    per_page: int = 100,
    delay_range: tuple[float, float] = (0.35, 0.75),
) -> list[dict[str, Any]]:
    """Query Federal Register RULE documents for each manufacturer and deduplicate by document_number."""
    terms = search_terms or DEFAULT_TERMS
    seen: dict[str, dict[str, Any]] = {}

    for term in terms:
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
                    item_copy["xml_url"] = build_xml_url(item_copy)
                    seen[doc_num] = item_copy

            total_pages = int(payload.get("total_pages") or 1)
            if page >= total_pages:
                break
            page += 1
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

    docs = fetch_ad_index(search_terms, http_get=http_get, sleep_fn=sleep_fn, delay_range=delay_range)
    if max_docs is not None:
        docs = docs[:max_docs]

    manifest_docs: list[dict[str, Any]] = []
    for doc in docs:
        doc_num = doc["document_number"]
        xml_path = xml_dir / f"{doc_num}.xml"
        if not xml_path.exists():
            xml_bytes = http_get(doc["xml_url"])
            xml_path.write_bytes(xml_bytes)
            sleep_fn(random.uniform(*delay_range))
        else:
            xml_bytes = xml_path.read_bytes()

        manifest_docs.append({
            "document_number": doc_num,
            "publication_date": doc["publication_date"],
            "title": doc["title"],
            "html_url": doc["html_url"],
            "xml_url": doc["xml_url"],
            "query_term": doc.get("query_term", ""),
            "xml_relpath": f"xml/{doc_num}.xml",
            "sha256": hashlib.sha256(xml_bytes).hexdigest(),
        })

    manifest_path = out_dir / "manifest.json"
    manifest = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": FR_API_BASE,
        "terms": search_terms or DEFAULT_TERMS,
        "count": len(manifest_docs),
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
