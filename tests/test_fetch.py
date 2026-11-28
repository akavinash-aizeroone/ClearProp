import hashlib
import io
import json
import urllib.error
from pathlib import Path
from still_in_force.ingest.fetch import build_xml_url, default_http_get, fetch_ad_index, sync_raw_corpus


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


def test_sync_raw_corpus_skips_null_xml_url_and_404_and_sorts_before_max_docs(tmp_path: Path):
    pages = {
        "Lycoming": {
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2005-00001",
                    "publication_date": "2005-01-01",
                    "title": "Airworthiness Directives; Lycoming Engines (Pre-2009)",
                    "html_url": "https://federalregister.gov/d/2005-00001",
                    "full_text_xml_url": None,
                },
                {
                    "document_number": "2020-00001",
                    "publication_date": "2020-01-01",
                    "title": "Airworthiness Directives; Lycoming Engines (404 XML)",
                    "html_url": "https://federalregister.gov/d/2020-00001",
                    "full_text_xml_url": "https://example.test/missing-2020-00001.xml",
                },
            ],
        },
        "Continental": {
            "total_pages": 1,
            "results": [
                {
                    "document_number": "2026-01000",
                    "publication_date": "2026-02-01",
                    "title": "Airworthiness Directives; Continental Engines",
                    "html_url": "https://federalregister.gov/d/2026-01000",
                    "full_text_xml_url": "https://example.test/2026-01000.xml",
                },
            ],
        },
    }
    requested_urls: list[str] = []
    sleeps: list[float] = []

    def fake_get(url: str) -> bytes:
        requested_urls.append(url)
        if "missing-2020-00001.xml" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        if url.endswith("2026-01000.xml"):
            return b"<RULE>2026-01000</RULE>"
        term = "Lycoming" if "Lycoming" in url else "Continental"
        return json.dumps(pages[term]).encode("utf-8")

    # Sorted descending: 2026-01000, 2020-00001, 2005-00001 -> max_docs=3 includes all
    manifest_path = sync_raw_corpus(
        tmp_path,
        search_terms=["Lycoming", "Continental"],
        max_docs=3,
        http_get=fake_get,
        sleep_fn=sleeps.append,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["count"] == 1
    assert manifest["skipped_no_xml"] == 1
    assert manifest["skipped_404"] == 1
    assert [d["document_number"] for d in manifest["documents"]] == ["2026-01000"]
    assert not any("2005-00001" in u for u in requested_urls)
    # Sleeps once between search terms + once after downloading 2026-01000.xml
    assert len(sleeps) >= 2

    # Also verify sorting by (publication_date, document_number) descending BEFORE max_docs=1
    out2 = tmp_path / "max1"
    manifest2_path = sync_raw_corpus(
        out2,
        search_terms=["Lycoming", "Continental"],
        max_docs=1,
        http_get=fake_get,
        sleep_fn=lambda _: None,
    )
    manifest2 = json.loads(manifest2_path.read_text(encoding="utf-8"))
    assert [d["document_number"] for d in manifest2["documents"]] == ["2026-01000"]


def test_fetch_ad_index_empty_search_terms_does_not_fallback_to_default():
    called = False

    def fake_get(url: str) -> bytes:
        nonlocal called
        called = True
        return b"{}"

    assert fetch_ad_index([], http_get=fake_get, sleep_fn=lambda _: None) == []
    assert not called


def test_default_http_get_retries_urlerror(monkeypatch):
    attempts = 0

    class DummyResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return b"ok"

    def fake_urlopen(req, timeout=30):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise urllib.error.URLError("temporary dns failure")
        return DummyResp()

    monkeypatch.setattr("still_in_force.ingest.fetch.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("still_in_force.ingest.fetch.time.sleep", lambda _: None)
    assert default_http_get("https://example.test/api") == b"ok"
    assert attempts == 2
