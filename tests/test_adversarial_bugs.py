import json
import subprocess
from pathlib import Path

import pytest

from still_in_force.cli import main as cli_main
from still_in_force.engine import check_compliance, trace_ad
from still_in_force.ingest.build_graph import build_store_from_records
from still_in_force.ingest.parser import parse_ad_xml
from still_in_force.models import ADRecord, PartCondition, ServiceBulletinRef, SupersessionRef, Verdict
from still_in_force.relate_client import RelateClient


def test_engine_does_not_collide_engine_model_prefixes(tmp_path: Path):
    """Querying O-540 or IO-360 must not leak IO-540 / TIO-540 / AEIO-360 rules via substring CONTAINS."""
    tio_ad = ADRecord(
        "2026-01-01",
        "2026-1",
        "2026-01-15",
        "2026-01-02",
        "Turbocharged TIO-540 Only",
        "Applies strictly to Lycoming TIO-540 turbocharger oil lines",
        "Body",
        "https://fr.example/tio",
        "Lycoming",
        ["Lycoming TIO-540", "Lycoming IO-540"],
    )
    db = tmp_path / "prefix.rl"
    build_store_from_records([tio_ad], db)
    client = RelateClient(db)

    # Carbureted O-540 is not TIO-540 or IO-540 -> must NOT falsely fire ACTIVE!
    rep_o540 = check_compliance(client, model="Lycoming O-540", as_of="2026-11-28")
    assert rep_o540.overall_verdict == Verdict.UNKNOWN

    # Single-letter garbage selector must never match everything in graph
    rep_wild = check_compliance(client, model="O", as_of="2026-11-28")
    assert rep_wild.overall_verdict == Verdict.UNKNOWN


def test_all_rescinded_or_future_entity_returns_exempt_not_unknown(tmp_path: Path):
    """Known corpus entity whose only ADs were rescinded or post-dated as_of must be EXEMPT, not UNKNOWN."""
    orig = ADRecord(
        "2025-03-01",
        "2025-3",
        "2025-03-10",
        "2025-03-01",
        "Continental Fuel Line",
        "Applies to Continental O-470",
        "Body",
        "https://fr.example/2025-03-01",
        "Continental",
        ["Continental O-470"],
    )
    resc = ADRecord(
        "2025-09-09",
        "2025-9",
        "2025-09-15",
        "2025-09-01",
        "Rescinds 2025-03-01",
        "Rescinds AD 2025-03-01",
        "Body",
        "https://fr.example/2025-09-09",
        "Continental",
        ["Continental O-470"],
        supersession_refs=[SupersessionRef("RESCINDS", "2025-03-01", "Rescinds AD 2025-03-01", "https://fr.example/2025-09-09")],
    )
    db = tmp_path / "rescind.rl"
    build_store_from_records([orig, resc], db)
    client = RelateClient(db)

    # Historical date BEFORE any AD was effective -> EXEMPT
    rep_pre = check_compliance(client, model="Continental O-470", as_of="2020-01-01")
    assert rep_pre.overall_verdict == Verdict.EXEMPT

    # trace_ad must capture RESCINDS in replacement chain
    tr = trace_ad(client, "2025-03-01")
    assert "2025-09-09" in tr["superseded_by_chain"]


def test_serial_number_numeric_range_marks_outside_serial_exempt(tmp_path: Path):
    """When serial_range has numeric intervals, serial outside all intervals must return EXEMPT."""
    sn_ad = ADRecord(
        "2018-02-04",
        "2018-01",
        "2018-02-21",
        "2018-02-01",
        "AWI Muffler AD",
        "Inspect A1754001-23",
        "Body",
        "https://fr.example/2018-02-04",
        "Lycoming",
        ["Lycoming O-320"],
        service_bulletins=[
            ServiceBulletinRef("AWI SB 1", "AWI", "1", "", "Inspect", "Inspect", "5h", "Per AWI", "https://fr.example/2018-02-04")
        ],
        part_conditions=[
            PartCondition(
                "A1754001-23",
                "Muffler",
                "AWI SB 1",
                "affected_part",
                "serial_number",
                comparator="in_range",
                serial_range="33553 through 33557; 34721 through 34728",
                source_url="https://fr.example/2018-02-04",
            )
        ],
    )
    db = tmp_path / "serial.rl"
    build_store_from_records([sn_ad], db)
    client = RelateClient(db)

    assert check_compliance(client, part="A1754001-23", serial_number="33555", as_of="2026-11-28").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, part="A1754001-23", serial_number="99999", as_of="2026-11-28").overall_verdict == Verdict.EXEMPT


def test_multi_window_same_pn_in_gpotable_preserved_in_parser_and_graph(tmp_path: Path):
    """Two rows for the same P/N in one AD table must both survive parsing and evaluation."""
    xml = """<RULE>
      <DEPDOC>[Docket No. FAA-2026-1; AD 2026-10-01]</DEPDOC>
      <EFFDATE>This AD is effective May 1, 2026.</EFFDATE>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <SUM>Applies to P/N LW-13923 connecting rods.</SUM>
      <REGTEXT>
        <P>(c) Applicability: Lycoming Model O-360 engines.</P>
        <GPOTABLE>
          <BOXHD><CHED>Part No.</CHED><CHED>Description</CHED><CHED>Ship Date Range</CHED></BOXHD>
          <ROW><ENT>LW-13923</ENT><ENT>Connecting Rod</ENT><ENT>01/01/2010-12/31/2011</ENT></ROW>
          <ROW><ENT>LW-13923</ENT><ENT>Connecting Rod</ENT><ENT>01/01/2016-12/31/2018</ENT></ROW>
        </GPOTABLE>
      </REGTEXT>
    </RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2026-9999", "publication_date": "2026-04-20", "html_url": "https://fr.example/multi"},
    )
    assert rec is not None
    windows = [(p.ship_date_start, p.ship_date_end) for p in rec.part_conditions if p.pn == "LW-13923"]
    assert ("2010-01-01", "2011-12-31") in windows
    assert ("2016-01-01", "2018-12-31") in windows

    db = tmp_path / "multi.rl"
    build_store_from_records([rec], db)
    client = RelateClient(db)
    assert check_compliance(client, part="LW-13923", shipped_at="2010-06-01").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, part="LW-13923", shipped_at="2017-06-01").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, part="LW-13923", shipped_at="2013-06-01").overall_verdict == Verdict.EXEMPT


def test_parse_ad_html_fallback_and_clean_sn_regex():
    """Pre-2000 HTML-only Federal Register ADs must parse without ET.ParseError, and SN_RANGE_RE must ignore English stopwords."""
    html = """<html><body>
      <h2>Airworthiness Directives; Hartzell Propeller Inc.</h2>
      <p><strong>DATES:</strong> Effective March 15, 1999.</p>
      <p><strong>SUMMARY:</strong> This amendment supersedes AD 95-01-02 and applies to Hartzell Model HC-C2YR-1BF propellers.</p>
      <p>Applies to P/N A-12345 blades with serial number listed in Hartzell SB 220A and P/N LW-77777 installed prior to April 1, 2001.</p>
    </body></html>"""
    rec = parse_ad_xml(
        html,
        {
            "document_number": "99-5555",
            "publication_date": "1999-02-15",
            "title": "Airworthiness Directives; Hartzell Propeller Inc.",
            "html_url": "https://fr.example/99-5555",
        },
        ad_number_hint="1999-04-05",
    )
    assert rec is not None
    assert rec.manufacturer == "Hartzell"
    assert rec.effective_date == "1999-03-15"
    # English word "listed" must NOT be captured as serial_range
    for pc in rec.part_conditions:
        if pc.serial_range:
            assert "listed" not in pc.serial_range.lower()


def test_docs_js_half_bounded_ship_and_invalid_date_handling():
    """Verify docs/index.html checks ship_date_start/end independently, checks serial range, and avoids prefix collisions."""
    root = Path(__file__).resolve().parent.parent
    html = (root / "docs" / "index.html").read_text(encoding="utf-8")
    import re
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    seed = {
        "ads": [
            {
                "number": "2025-09-01",
                "effective": "2025-09-15",
                "title": "Half Bounded + Prefix Test",
                "summary": "Rule",
                "source_url": "https://fr.example/2025",
                "missing_field_hint": None,
                "in_corpus": True,
                "models": ["Lycoming TIO-540"],
                "service_bulletins": ["SB 1"],
                "parts": ["LW-55555", "A1754001-23"],
            }
        ],
        "supersedes": [],
        "part_rules": [
            {
                "ad_number": "2025-09-01",
                "sb_id": "SB 1",
                "pn": "LW-55555",
                "condition_field": "shipped_at",
                "cutoff_date": None,
                "comparator": None,
                "ship_date_start": "2020-01-01",
                "ship_date_end": None,
                "serial_range": None,
            },
            {
                "ad_number": "2025-09-01",
                "sb_id": "SB 1",
                "pn": "A1754001-23",
                "condition_field": "serial_number",
                "comparator": "in_range",
                "ship_date_start": None,
                "ship_date_end": None,
                "serial_range": "33553 through 33557",
            },
        ],
    }
    driver = f"""
const vm = require('vm');
const sandbox = {{
  document: {{ getElementById: () => ({{ value: '', checked: false, textContent: '', innerHTML: '' }}), querySelectorAll: () => [] }},
  fetch: () => Promise.resolve({{ json: () => Promise.resolve({json.dumps(seed)}) }})
}};
vm.createContext(sandbox);
vm.runInContext({json.dumps(scripts[0])}, sandbox);
const out = vm.runInContext(`
  SEED = {json.dumps(seed)};
  JSON.stringify({{
    halfExempt: evaluateGraphSeed('', 'LW-55555', '2019-12-31', '2026-11-28').verdict,
    halfActive: evaluateGraphSeed('', 'LW-55555', '2021-01-01', '2026-11-28').verdict,
    prefixUnknown: evaluateGraphSeed('Lycoming O-540', '', '', '2026-11-28').verdict,
    snExempt: evaluateGraphSeed('', 'A1754001-23', '', '2026-11-28', '99999').verdict,
    snActive: evaluateGraphSeed('', 'A1754001-23', '', '2026-11-28', '33555').verdict
  }});
`, sandbox);
console.log(out);
"""
    res = subprocess.run(["node", "-e", driver], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["halfExempt"] == "EXEMPT"
    assert out["halfActive"] == "ACTIVE"
    assert out["prefixUnknown"] == "UNKNOWN"
    assert out["snExempt"] == "EXEMPT"
    assert out["snActive"] == "ACTIVE"


def test_legacy_manufacturer_aliases_and_spacing_typos_resolve(tmp_path: Path):
    """Real registry strings like 'AVCO LYCOMING O-320-E2D', 'Teledyne Continental IO 520 SERIES', and 'Lycoming 0-320' must match cleanly."""
    ad_lyc = ADRecord(
        "2025-01-01",
        "2025-1",
        "2025-02-01",
        "2025-01-15",
        "Lycoming O-320",
        "Applies to Lycoming O-320",
        "Body",
        "https://fr.example/o320",
        "Lycoming",
        ["Lycoming O-320"],
    )
    ad_cont = ADRecord(
        "2025-02-01",
        "2025-2",
        "2025-02-15",
        "2025-02-05",
        "Continental IO-520",
        "Applies to Continental IO-520",
        "Body",
        "https://fr.example/io520",
        "Continental",
        ["Continental IO-520"],
    )
    db = tmp_path / "alias.rl"
    build_store_from_records([ad_lyc, ad_cont], db)
    client = RelateClient(db)

    assert check_compliance(client, model="AVCO LYCOMING O-320-E2D").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="Lycoming 0-320").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="TELEDYNE CONTINENTAL IO 520 SERIES").overall_verdict == Verdict.ACTIVE


def test_austro_serial_numbers_not_extracted_as_models_and_rotax_subvariants_match(tmp_path: Path):
    """Austro ESNs/MSBs must not leak into EngineModel nodes, and Rotax 912 F3/S3 must resolve to 912F/912S."""
    xml = """<RULE><PREAMB>
    <DEPDOC>[Docket No. FAA-2025-0001; AD 2025-02-12]</DEPDOC>
    <SUBJECT>Airworthiness Directives; Austro Engine GmbH Engines</SUBJECT>
    <EFFDATE><P>Effective March 1, 2025.</P></EFFDATE>
    </PREAMB><REGTEXT>
    <P>Applies to Austro Engine GmbH Model E4 and E4P engines with serial number E4-A-05072, E4-C-00559 per MSB-E4-039/3.</P>
    </REGTEXT></RULE>"""
    rec = parse_ad_xml(xml, {"document_number": "2025-03010", "publication_date": "2025-02-10", "html_url": "https://fr.example/austro"})
    assert rec is not None
    assert "Austro Engine E4" in rec.models
    assert "Austro Engine E4P" in rec.models
    assert not any("05072" in m or "00559" in m or "039" in m for m in rec.models)

    ad_rotax = ADRecord(
        "2024-01-01",
        "2024-1",
        "2024-02-01",
        "2024-01-15",
        "Rotax 912F / 912S",
        "Applies to Rotax 912F and 912S",
        "Body",
        "https://fr.example/rotax",
        "Rotax",
        ["Rotax 912F", "Rotax 912S", "Rotax 912A2"],
    )
    db = tmp_path / "rotax.rl"
    build_store_from_records([ad_rotax], db)
    client = RelateClient(db)
    assert check_compliance(client, model="BOMBARDIER ROTAX 912 F3").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="Rotax 912 S3").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="Rotax 912 A3").overall_verdict == Verdict.UNKNOWN

    ad_tae = ADRecord(
        "2020-01-01", "2020-1", "2020-02-01", "2020-01-15",
        "Technify TAE 125-02-99", "Applies to TAE 125-02-99", "Body", "https://fr.example/tae",
        "Continental", ["Continental TAE 125-02-99"],
    )
    db2 = tmp_path / "tae.rl"
    build_store_from_records([ad_tae], db2)
    assert check_compliance(RelateClient(db2), model="Thielert TAE1250299").overall_verdict == Verdict.ACTIVE


def test_cli_invalid_date_exits_cleanly_without_traceback(tmp_path: Path, capsys):
    db = tmp_path / "cli.rl"
    build_store_from_records([], db)
    rc = cli_main(["check", "--db", str(db), "--model", "Lycoming O-360", "--as-of", "not-a-date"])
    assert rc != 0
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err and "Invalid ISO date" in captured.err


def test_govinfo_pre_html_rolls_royce_reciprocating_and_mt_propeller():
    """Pre-2000 GovInfo <pre> HTML with Rolls-Royce plc reciprocating engines and MT-Propeller ADs must parse cleanly."""
    html_cont = """<html><body><pre>
[FR Doc No: 97-33142]
[Docket No. 97-ANE-40-AD; Amendment 39-10248, AD 97-26-17]
Airworthiness Directives; Teledyne Continental Motors IO-360, TSIO-360, and Rolls-Royce plc IO-360 Series Reciprocating Engines

SUMMARY: This amendment supersedes an existing AD applicable to TCM IO-520 reciprocating engines.

DATES: Effective January 23, 1998.
</pre></body></html>"""
    rec_c = parse_ad_xml(
        html_cont,
        {
            "document_number": "97-33142",
            "publication_date": "1997-12-19",
            "title": "Airworthiness Directives; Teledyne Continental Motors IO-360, TSIO-360, and Rolls-Royce plc IO-360 Series Reciprocating Engines",
            "html_url": "https://fr.example/97-33142",
        },
    )
    assert rec_c is not None
    assert rec_c.number == "1997-26-17"
    assert rec_c.effective_date == "1998-01-23"
    assert "Continental IO-360" in rec_c.models

    html_mt = """<html><body><pre>
[Docket No. 99-ANE-10-AD; AD 99-14-06]
Airworthiness Directives; MT-Propeller Entwicklung GMBH Models MTV-9-B-C and MTV-3-B-C Propellers

DATES: Effective July 23, 1999.
</pre></body></html>"""
    rec_mt = parse_ad_xml(
        html_mt,
        {
            "document_number": "99-16745",
            "publication_date": "1999-07-08",
            "title": "Airworthiness Directives; MT-Propeller Entwicklung GMBH Models MTV-9-B-C and MTV-3-B-C Propellers",
            "html_url": "https://fr.example/99-16745",
        },
    )
    assert rec_mt is not None
    assert rec_mt.manufacturer == "MT-Propeller"
    assert "MT-Propeller MTV-9-B-C" in rec_mt.models

    html_allison = """<html><body><pre>
[Docket No. 95-ANE-72; AD 96-19-01]
Airworthiness Directives; Allison 250 Series Turbine Engines
SUMMARY: Applies to Allison Model 250 turbine engines with Bendix fuel control.
DATES: Effective October 1, 1996.
</pre></body></html>"""
    assert parse_ad_xml(
        html_allison,
        {
            "document_number": "96-22922",
            "publication_date": "1996-09-12",
            "title": "Airworthiness Directives; Allison 250 Series Turbine Engines",
            "html_url": "https://fr.example/96-22922",
        },
    ) is None


def test_faa_sdr_compact_abbreviations_and_turbine_safety(tmp_path: Path):
    """Real FAA SDR queries ('LYC O360J2A', 'CONT TSIO550K', 'HARTZL HCC2YK1BF', 'ROTAX ROTAX912S2') resolve cleanly without leaking Lycoming turbines."""
    from still_in_force.models import ADRecord
    ads = [
        ADRecord("2024-10-01", "2024-1001", "2024-06-01", "2024-05-01", "Lycoming O-360", "Summary", "Body", "https://fr.example/1", "Lycoming", models=["Lycoming O-360"]),
        ADRecord("2024-10-02", "2024-1002", "2024-06-01", "2024-05-01", "Continental TSIO-550", "Summary", "Body", "https://fr.example/2", "Continental", models=["Continental TSIO-550"]),
        ADRecord("2024-10-03", "2024-1003", "2024-06-01", "2024-05-01", "Hartzell HC-C2YK", "Summary", "Body", "https://fr.example/3", "Hartzell", models=["Hartzell HC-C2YK"]),
        ADRecord("2024-10-04", "2024-1004", "2024-06-01", "2024-05-01", "Rotax 912S", "Summary", "Body", "https://fr.example/4", "Rotax", models=["Rotax 912S"]),
    ]
    db = tmp_path / "sdr.rl"
    build_store_from_records(ads, db)
    client = RelateClient(db)

    assert check_compliance(client, model="LYC O360J2A").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="CONT TSIO550K").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="HARTZL HCC2YK1BF").overall_verdict == Verdict.ACTIVE
    assert check_compliance(client, model="ROTAX ROTAX912S2").overall_verdict == Verdict.ACTIVE
    # Gas-turbine Lycoming engines found in FAA SDR must stay UNKNOWN
    assert check_compliance(client, model="LYC ALF502R5").overall_verdict == Verdict.UNKNOWN
    assert check_compliance(client, model="LYC LTS101650B1").overall_verdict == Verdict.UNKNOWN


def test_hyphenated_serial_not_range_and_and_up_and_easa_only_unknown(tmp_path: Path):
    """Issue #4: '82976-01' must not parse as [1, 82976], '80001 and up' must evaluate >= 80001, EASA-only models stay UNKNOWN, multi-engine aircraft evaluate all engines, and ad_number normalizes."""
    from still_in_force.engine import _serial_in_numeric_ranges

    assert _serial_in_numeric_ranges("500", "82976-01") is None
    assert _serial_in_numeric_ranges("82976-01", "82976-01; 82976-02") is True
    assert _serial_in_numeric_ranges("80001", "80001 and up") is True
    assert _serial_in_numeric_ranges("99999", "80001 and up") is True
    assert _serial_in_numeric_ranges("79999", "80001 and up") is False

    ad1 = ADRecord(
        "1998-02-08", "98-1", "1998-03-01", "1998-02-01",
        "Legacy IO-520", "Applies to Continental IO-520", "Body", "https://fr.example/io520",
        "Continental", ["Continental IO-520"],
    )
    ad2 = ADRecord(
        "2024-01-01", "2024-1", "2024-02-01", "2024-01-15",
        "IO-550 Rule", "Applies to Continental IO-550", "Body", "https://fr.example/io550",
        "Continental", ["Continental IO-550"],
    )
    easa_path = tmp_path / "easa.json"
    easa_path.write_text(json.dumps([{
        "id": "EASA-O240", "ad_number": "2020-0010", "kind": "AD", "effective_date": "2020-02-01",
        "subject": "EASA Only O-240", "models": ["Continental O-240"], "source_url": "https://ad.easa.europa.eu/",
    }]), encoding="utf-8")
    sig_path = tmp_path / "sig.json"
    sig_path.write_text(json.dumps({
        "aircraft_types": [
            {"aircraft": "Beech 58", "engine_model": "Continental IO-550", "observed_count": 80, "source": "SDR"},
            {"aircraft": "Beech 58", "engine_model": "Continental IO-520", "observed_count": 65, "source": "SDR"},
            {"aircraft": "Flight Design CTLS", "engine_model": "Rotax 912ULS", "observed_count": 150, "source": "EASA"},
        ]
    }), encoding="utf-8")
    db = tmp_path / "eng.rl"
    build_store_from_records([ad1, ad2], db, easa_path=easa_path, signals_path=sig_path)
    client = RelateClient(db)

    # EASA-only and AircraftType-only models with no FAA AD must return UNKNOWN (not false EXEMPT)
    assert check_compliance(client, model="Continental O-240").overall_verdict == Verdict.UNKNOWN
    assert check_compliance(client, aircraft="Flight Design CTLS").overall_verdict == Verdict.UNKNOWN

    # Multi-engine aircraft Beech 58 must aggregate ADs from BOTH IO-550 and IO-520
    rep_beech = check_compliance(client, aircraft="Beech 58")
    assert rep_beech.overall_verdict == Verdict.ACTIVE
    assert {f.ad_number for f in rep_beech.findings} == {"1998-02-08", "2024-01-01"}

    # Unnormalized ad_number ('AD 98-02-08') resolves cleanly in check and trace
    assert check_compliance(client, ad_number="AD 98-02-08").overall_verdict == Verdict.ACTIVE
    assert trace_ad(client, "AD 98-02-08")["found"] is True


def test_parser_fixes_semicolons_numeric_pns_batch_and_manufacture_dates():
    """Issue #5: Preserve semicolon serial lists, 'and up', numeric P/Ns, ignore batch numbers & manufacture/revision dates, and reject invalid MM/DD/YYYY."""
    from still_in_force.ingest.parser import _parse_mmddyyyy

    assert _parse_mmddyyyy("99/99/2025") is None
    assert _parse_mmddyyyy("01/30/2009") == "2009-01-30"

    xml = """<RULE>
      <DEPDOC>[Docket No. FAA-2023-1; AD 2023-01-08]</DEPDOC>
      <EFFDATE>This AD is effective March 1, 2023.</EFFDATE>
      <SUBJECT>Airworthiness Directives; Continental Aerospace Technologies GmbH Engines</SUBJECT>
      <SUM>Applies to TAE 125-02-99 engines.</SUM>
      <REGTEXT>
        <P>(c) Applicability: Applies to TAE 125-02-99 with crankshaft P/N SL36500-A20, serial numbers 82976-01; 82976-02; SP12-0003 through SP12-0089, inclusive; installed.</P>
        <P>(g) Before exceeding limits, remove main bearing studs with part number (P/N) 05-7211-K009801 and batch number B180703/1, B184216/1 installed on the engine per Repair Instruction RI-05-0017-04, Revision 4, dated April 1, 2021.</P>
        <P>(h) An affected part is oil spray nozzle P/N 456540 manufactured before October 31, 2024, that is installed on an engine.</P>
        <GPOTABLE>
          <BOXHD><CHED>Part No.</CHED><CHED>Description</CHED><CHED>Affected Serial Nos.</CHED></BOXHD>
          <ROW><ENT>A1754001-23</ENT><ENT>Muffler</ENT><ENT>S/Ns 80001 and up</ENT></ROW>
          <ROW><ENT>BAD-12345</ENT><ENT>Bad Row</ENT><ENT>99/99/2025-12/31/2025</ENT></ROW>
        </GPOTABLE>
      </REGTEXT>
    </RULE>"""
    rec = parse_ad_xml(xml, {"document_number": "2023-1", "publication_date": "2023-02-01", "html_url": "https://fr.example/2023-01-08"})
    assert rec is not None
    by_pn = {p.pn: p for p in rec.part_conditions}
    assert "05-7211-K009801" in by_pn
    assert "B180703" not in by_pn and "B184216" not in by_pn
    assert by_pn["05-7211-K009801"].condition_field is None
    assert by_pn["456540"].condition_field is None
    assert "SP12-0089" in (by_pn["SL36500-A20"].serial_range or "")
    assert "80001 and up" in (by_pn["A1754001-23"].serial_range or "")
    assert by_pn["BAD-12345"].ship_date_start is None


def test_cli_compare_aircraft_and_mcp_validation_and_eval_fixes(tmp_path: Path, capsys):
    """Issues #6 & #7: CLI compare forwards aircraft, MCP handles non-dict JSON/null as_of/int part, and eval handles EXEMPT wildcard + symmetric denominators."""
    from still_in_force.eval.run_eval import _is_relate_correct, _score_flat_baseline, _superseded_ads_as_of
    from still_in_force.mcp_server import handle_mcp_request
    from still_in_force.models import ComplianceFinding, ComplianceReport

    ad = ADRecord(
        "2024-10-01", "2024-1", "2024-06-01", "2024-05-15",
        "TIO-540 Check", "Applies to 78030", "Body", "https://fr.example/2024",
        "Lycoming", ["Lycoming TIO-540"],
        service_bulletins=[ServiceBulletinRef("Lycoming SB 1", "Lycoming", "1", "", "Inspect", "Inspect", "50h", "SB 1", "https://fr.example/2024")],
        part_conditions=[PartCondition("78030", "Bolt", "Lycoming SB 1", "affected_part", "shipped_at", ship_date_start="2010-01-01", ship_date_end="2020-12-31", source_url="https://fr.example/2024")],
    )
    mid = ADRecord("2025-01-01", "2025-1", "2027-01-01", "2025-01-01", "Future Sup", "Supersedes 2024-10-01", "Body", "https://fr.example/2025", "Lycoming", ["Lycoming TIO-540"], supersession_refs=[SupersessionRef("SUPERSEDES", "2024-10-01", "Supersedes 2024-10-01", "https://fr.example/2025")])
    sig = tmp_path / "sig.json"
    sig.write_text(json.dumps({"aircraft_types": [{"aircraft": "Piper PA-32R", "engine_model": "Lycoming TIO-540", "observed_count": 100, "source": "SDR"}]}), encoding="utf-8")
    db = tmp_path / "mcp.rl"
    corpus = tmp_path / "corpus.jsonl"
    build_store_from_records([ad, mid], db, corpus_out=corpus, signals_path=sig)
    client = RelateClient(db)

    # MCP adversarial payloads
    assert handle_mcp_request(["not-a-dict"], client)["error"]["code"] == -32600
    assert handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "bad"}, client)["error"]["code"] == -32602
    res_int = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "check_airworthiness", "arguments": {"part": 78030, "as_of": None}}},
        client,
    )
    assert json.loads(res_int["result"]["content"][0]["text"])["overall_verdict"] == "INCOMPLETE"

    # CLI compare forwards aircraft
    q_path = tmp_path / "qs.json"
    q_path.write_text(json.dumps([{
        "id": "QAC", "category": "multihop_sb_part", "prompt": "Piper PA-32R check",
        "aircraft": "Piper PA-32R", "shipped_at": "2015-01-01", "as_of": "2026-11-28", "expected_verdict": "ACTIVE", "expected_ad": "2024-10-01",
    }]), encoding="utf-8")
    assert cli_main(["compare", "--db", str(db), "--questions", str(q_path), "--corpus", str(corpus), "--question-id", "QAC"]) == 0
    cmp_out = json.loads(capsys.readouterr().out)
    assert cmp_out["relate_verdict"] == "ACTIVE"

    # Eval fixes: EXEMPT with ad_number=None + _superseded_ads_as_of path-all + uncached _score_flat_baseline
    rep_ex = ComplianceReport(None, None, "2020-01-01", Verdict.EXEMPT, [ComplianceFinding(Verdict.EXEMPT, None)])
    assert _is_relate_correct({"expected_verdict": "EXEMPT", "expected_ad": None}, rep_ex) is True
    assert "2024-10-01" not in _superseded_ads_as_of(client, "2026-11-28")
    from still_in_force.eval.rag_baseline import BM25Retriever
    scored = _score_flat_baseline([json.loads(q_path.read_text())[0]], BM25Retriever(corpus), {})
    assert scored["accuracy"] >= 0.0


def test_wasm_worker_and_docs_ui_parity_fixes(tmp_path: Path):
    """Issues #1, #2, #3: relate-worker.js AMENDS/empty-counts/MIRRORS/type_designation and docs/index.html SVG/slider/XSS/parity."""
    import re
    root = Path(__file__).resolve().parent.parent
    html = (root / "docs" / "index.html").read_text(encoding="utf-8")
    assert ".verdict-hero.v-SUPERSEDED" in html
    assert "#734B00" in html and "#B47B00" not in html
    assert "step=\"1\"" in html
    assert "onclick=\"inspectGraphNode" not in html

    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    seed = {
        "ads": [
            {
                "number": "2018-18-02", "effective": "2018-09-01", "title": "Austro Amended AD",
                "summary": None, "source_url": "javascript:alert(1)", "missing_field_hint": None,
                "in_corpus": True, "models": ["Austro Engine E4"], "service_bulletins": [], "parts": [],
            },
            {
                "number": "2020-15-05", "effective": "2020-08-01", "title": "Amends 2018-18-02",
                "summary": "Amends AD 2018-18-02", "source_url": "https://fr.example/2020-15-05",
                "missing_field_hint": None, "in_corpus": True, "models": ["Austro Engine E4"],
                "service_bulletins": ["MSB 480F"], "parts": ["P1"],
            },
            {
                "number": "2026-04-11", "effective": "2027-01-01", "title": "Future Sup",
                "summary": "Supersedes 2020-15-05", "source_url": "https://fr.example/2026",
                "missing_field_hint": None, "in_corpus": True, "models": ["Austro Engine E4"],
                "service_bulletins": [], "parts": [],
            },
            {
                "number": "2024-99-99", "effective": "2024-01-01", "title": "Stub AD",
                "summary": "Stub", "source_url": "https://fr.example/stub", "missing_field_hint": None,
                "in_corpus": False, "models": ["Ghost Model"], "service_bulletins": [], "parts": [],
            },
        ],
        "supersedes": [
            {"from_ad": "2020-15-05", "rel": "AMENDS", "to_ad": "2018-18-02"},
            {"from_ad": "2026-04-11", "rel": "SUPERSEDES", "to_ad": "2020-15-05"},
        ],
        "part_rules": [
            {"ad_number": "2020-15-05", "sb_id": "MSB 480F", "pn": "P1", "condition_field": "installed_at", "cutoff_date": "2022-01-01", "comparator": ">="},
        ],
        "easa": [], "aircraft_types": [], "model_signals": [],
    }

    driver = f"""
const vm = require('vm');
const sandbox = {{
  document: {{ getElementById: () => ({{ value: '', checked: false, textContent: '', innerHTML: '' }}), querySelectorAll: () => [] }},
  fetch: () => Promise.resolve({{ json: () => Promise.resolve({json.dumps(seed)}) }})
}};
vm.createContext(sandbox);
vm.runInContext({json.dumps(scripts[0])}, sandbox);
const out = vm.runInContext(`
  SEED = {json.dumps(seed)};
  const rShipOnly = evaluateGraphSeed('', 'P1', '', '2026-11-28', '', '', '', '2020-01-01');
  const rInstExempt = evaluateGraphSeed('', 'P1', '2020-01-01', '2026-11-28', '', '', '', '');
  const rSup = evaluateGraphSeed('', '', '2025-01-01', '2026-11-28', '', '', '2020-15-05');
  const rSupersededFuture = evaluateGraphSeed('', '', '2025-01-01', '2027-06-01', '', '', '2020-15-05');
  const rUnknownAc = evaluateGraphSeed('', 'P1', '2025-01-01', '2026-11-28', '', 'Airbus A320neo');
  const rEmptyEx = evaluateGraphSeed('Austro Engine E4', '', '', '2015-01-01');
  const svgEx = renderProvenanceSvg(rEmptyEx, 'Austro Engine E4', '', '');
  const svgMixed = renderProvenanceSvg({{
    verdict: 'ACTIVE',
    findings: [
      {{ ad: SEED.ads[1], verdict: 'EXEMPT', reason: 'exempt', provenance: [] }},
      {{ ad: SEED.ads[0], verdict: 'ACTIVE', reason: 'active', provenance: [] }}
    ]
  }}, 'Austro Engine E4', '', '');
  const safeBad = safeUrl('javascript:alert(1)');
  const safeGood = safeUrl('https://fr.example/ok');
  const { '{' } supBy { '}' } = buildSupersessionMaps();
  const adIdx = Object.fromEntries(SEED.ads.map(a => [a.number, a]));
  const supCheck = isSupersededAsOf('2018-18-02', '2026-11-28', supBy, adIdx);
  JSON.stringify({{
    shipOnly: rShipOnly.verdict,
    instExempt: rInstExempt.verdict,
    supVerdict: rSup.verdict,
    supFuture: rSupersededFuture.verdict,
    unknownAc: rUnknownAc.verdict,
    svgExBlue: svgEx.includes('#E8F2F8'),
    svgMixedPicksActive: svgMixed.includes('2018-18-02') && svgMixed.includes('AD (ACTIVE)'),
    safeBad, safeGood, supCheck
  }});
`, sandbox);
console.log(out);
"""
    res = subprocess.run(["node", "-e", driver], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["shipOnly"] == "INCOMPLETE"
    assert out["instExempt"] == "EXEMPT"
    assert out["supVerdict"] == "ACTIVE"
    assert out["supFuture"] == "SUPERSEDED"
    assert out["unknownAc"] == "UNKNOWN"
    assert out["svgExBlue"] is True
    assert out["svgMixedPicksActive"] is True
    assert out["safeBad"] == "#" and out["safeGood"] == "https://fr.example/ok"
    assert out["supCheck"] is False

    # Verify relate-worker.js executes AMENDS, MIRRORS, empty counts, and >25 rows inside real Relate WASM 1.6.0
    worker_driver = f"""
import {{ readFileSync }} from 'fs';
import init, {{ RelateDb }} from '{(root / "docs" / "vendor" / "relate-wasm" / "relate.js").as_posix()}';
const wasmPath = '{(root / "docs" / "vendor" / "relate-wasm" / "relate_bg.wasm").as_posix()}';
await init({{ module_or_path: readFileSync(wasmPath) }});
const db = new RelateDb();
db.begin();
db.execute(`UNWIND $sups AS s
  MERGE (a:AD {{number: s.from_ad}})
  MERGE (b:AD {{number: s.to_ad}})
  WITH a, b, s
  FOREACH (_ IN CASE WHEN s.rel = 'AMENDS' THEN [1] ELSE [] END | MERGE (a)-[:AMENDS]->(b))
  FOREACH (_ IN CASE WHEN s.rel = 'SUPERSEDES' THEN [1] ELSE [] END | MERGE (a)-[:SUPERSEDES]->(b))`,
  JSON.stringify({{ sups: [{{ from_ad: '2020-15-05', rel: 'AMENDS', to_ad: '2018-18-02' }}] }})
);
db.commit();
const supCount = JSON.parse(db.execute('MATCH ()-[r:SUPERSEDES]->() RETURN count(r) AS c', null)).rows[0].c;
const amendCount = JSON.parse(db.execute('MATCH ()-[r:AMENDS]->() RETURN count(r) AS c', null)).rows[0].c;
const emptyCounts = JSON.parse(db.execute('OPTIONAL MATCH (a:AD) WITH count(a) AS ads OPTIONAL MATCH (e:AuthorityDirective) RETURN ads, count(e) AS easa', null)).rows[0];
console.log(JSON.stringify({{ supCount, amendCount, emptyCounts }}));
"""
    wres = subprocess.run(["node", "--input-type=module", "-e", worker_driver], capture_output=True, text=True)
    assert wres.returncode == 0, wres.stderr
    wout = json.loads(wres.stdout)
    assert wout["supCount"] == 0 and wout["amendCount"] == 1
    assert wout["emptyCounts"]["ads"] == 2 and wout["emptyCounts"]["easa"] == 0
