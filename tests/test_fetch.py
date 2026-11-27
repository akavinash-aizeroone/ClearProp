import hashlib
import json
from pathlib import Path
from still_in_force.ingest.fetch import build_xml_url, fetch_ad_index, sync_raw_corpus


def test_build_xml_url_derives_from_pub_date_and_doc_num():
    item = {"document_number": "2026-04281", "publication_date": "2026-03-04"}
    assert build_xml_url(item) == "https://www.federalregister.gov/documents/full_text/xml/2026/03/04/2026-04281.xml"


def test_build_xml_url_prefers_full_text_xml_url():
    item = {
        "document_number": "2026-04281",
        "publication_date": "2026-03-04",
        "full_text_xml_url": "https://example.test/custom.xml",
    }
    assert build_xml_url(item) == "https://example.test/custom.xml"


def test_fetch_ad_index_deduplicates_across_terms_and_filters_ad_titles():
    pages = {
        "term=Lycoming": {
            "count": 2,
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2026-04281",
                    "publication_date": "2026-03-04",
                    "title": "Airworthiness Directives; Lycoming Engines",
                    "html_url": "https://federalregister.gov/d/2026-04281",
                },
                {
                    "document_number": "2026-99999",
                    "publication_date": "2026-03-05",
                    "title": "Class E Airspace; Lycoming Airport",
                    "html_url": "https://federalregister.gov/d/2026-99999",
                },
            ],
        },
        "term=Continental": {
            "count": 2,
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2026-04281",
                    "publication_date": "2026-03-04",
                    "title": "Airworthiness Directives; Lycoming and Continental Engines",
                    "html_url": "https://federalregister.gov/d/2026-04281",
                },
                {
                    "document_number": "2023-20445",
                    "publication_date": "2023-09-21",
                    "title": "Airworthiness Directives; Continental Aerospace Technologies, Inc. Engines",
                    "html_url": "https://federalregister.gov/d/2023-20445",
                },
            ],
        },
    }

    def fake_get(url: str) -> bytes:
        key = "term=Lycoming" if "Lycoming" in url else "term=Continental"
        return json.dumps(pages[key]).encode("utf-8")

    records = fetch_ad_index(["Lycoming", "Continental"], http_get=fake_get, sleep_fn=lambda _: None)
    doc_nums = [r["document_number"] for r in records]
    assert doc_nums == ["2026-04281", "2023-20445"]


def test_fetch_ad_index_paginates_across_pages():
    pages = {
        1: {
            "total_pages": 2,
            "results": [
                {
                    "document_number": "2026-04281",
                    "publication_date": "2026-03-04",
                    "title": "Airworthiness Directives; Lycoming Engines",
                    "html_url": "https://federalregister.gov/d/2026-04281",
                },
            ],
        },
        2: {
            "total_pages": 2,
            "results": [
                {
                    "document_number": "2025-01010",
                    "publication_date": "2025-01-10",
                    "title": "Airworthiness Directives; Lycoming Engines",
                    "html_url": "https://federalregister.gov/d/2025-01010",
                },
            ],
        },
    }
    sleeps: list[float] = []

    def fake_get(url: str) -> bytes:
        page_num = 2 if "page=2" in url else 1
        return json.dumps(pages[page_num]).encode("utf-8")

    records = fetch_ad_index(["Lycoming"], http_get=fake_get, sleep_fn=sleeps.append)
    assert [r["document_number"] for r in records] == ["2026-04281", "2025-01010"]
    assert len(sleeps) == 1


def test_sync_raw_corpus_writes_xml_files_and_manifest(tmp_path: Path):
    index_json = json.dumps({
        "total_pages": 1,
        "results": [{
            "document_number": "2026-04281",
            "publication_date": "2026-03-04",
            "title": "Airworthiness Directives; Lycoming Engines",
            "html_url": "https://www.federalregister.gov/documents/2026/03/04/2026-04281/airworthiness-directives-lycoming-engines",
        }],
    }).encode("utf-8")
    xml_bytes = b"<RULE><PREAMB><SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT></PREAMB></RULE>"

    def fake_get(url: str) -> bytes:
        return xml_bytes if url.endswith(".xml") else index_json

    manifest_path = sync_raw_corpus(
        tmp_path,
        search_terms=["Lycoming"],
        http_get=fake_get,
        sleep_fn=lambda _: None,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["count"] == 1
    assert (tmp_path / "xml" / "2026-04281.xml").read_bytes() == xml_bytes
    assert manifest["documents"][0]["sha256"] == hashlib.sha256(xml_bytes).hexdigest()


def test_sync_raw_corpus_uses_cached_xml_and_max_docs(tmp_path: Path):
    xml_dir = tmp_path / "xml"
    xml_dir.mkdir(parents=True)
    cached_bytes = b"<RULE>cached</RULE>"
    (xml_dir / "2026-04281.xml").write_bytes(cached_bytes)

    index_json = json.dumps({
        "total_pages": 1,
        "results": [
            {
                "document_number": "2026-04281",
                "publication_date": "2026-03-04",
                "title": "Airworthiness Directives; Lycoming Engines",
                "html_url": "https://federalregister.gov/d/2026-04281",
            },
            {
                "document_number": "2025-00001",
                "publication_date": "2025-01-01",
                "title": "Airworthiness Directives; Lycoming Engines",
                "html_url": "https://federalregister.gov/d/2025-00001",
            },
        ],
    }).encode("utf-8")

    requested_urls: list[str] = []

    def fake_get(url: str) -> bytes:
        requested_urls.append(url)
        return index_json

    manifest_path = sync_raw_corpus(
        tmp_path,
        search_terms=["Lycoming"],
        max_docs=1,
        http_get=fake_get,
        sleep_fn=lambda _: None,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["count"] == 1
    assert len(requested_urls) == 1
    assert manifest["documents"][0]["sha256"] == hashlib.sha256(cached_bytes).hexdigest()
