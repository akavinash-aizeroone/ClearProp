from __future__ import annotations

import json
from pathlib import Path

from still_in_force.ingest.audit_g1 import build_g1_audit_sample
from still_in_force.ingest.parser import (
    normalize_ad_number,
    parse_ad_xml,
    parse_manifest_corpus,
)


def test_normalize_ad_number():
    assert normalize_ad_number("AD 2026-04-11") == "2026-04-11"
    assert normalize_ad_number("2024-21-02R1") == "2024-21-02R1"
    assert normalize_ad_number("AD 98-02-08") == "1998-02-08"
    assert normalize_ad_number("AD 05-12-03") == "2005-12-03"


def test_parse_real_ad_2026_04_11_extracts_supersedes_parts_and_cutoff():
    xml_path = Path(__file__).parent / "fixtures" / "ad_2026_04_11.xml"
    meta = {
        "document_number": "2026-04281",
        "publication_date": "2026-03-04",
        "html_url": "https://www.federalregister.gov/documents/2026/03/04/2026-04281/airworthiness-directives-lycoming-engines",
        "query_term": "Lycoming",
    }
    rec = parse_ad_xml(xml_path.read_text(encoding="utf-8"), meta)
    assert rec is not None
    assert rec.number == "2026-04-11"
    assert rec.effective_date == "2026-04-08"
    assert rec.manufacturer == "Lycoming"
    assert any(
        ref.target_ad == "2024-21-02"
        and ref.relation_type == "SUPERSEDES"
        and ref.evidence_clause
        and ref.source_url == meta["html_url"]
        for ref in rec.supersession_refs
    )
    assert all(ref.relation_type == "SUPERSEDES" for ref in rec.supersession_refs)
    sbs = {sb.sb_id for sb in rec.service_bulletins}
    assert {"Lycoming MSB 480F", "Lycoming MSB 630B", "Lycoming MSB 632B"}.issubset(sbs)
    pns = {p.pn for p in rec.part_conditions}
    assert "LW-13923" in pns
    assert "LW-11750" in pns
    assert rec.missing_field_hint is not None
    for part in rec.part_conditions:
        assert part.source_url == meta["html_url"]
    for sb in rec.service_bulletins:
        assert sb.source_url == meta["html_url"]
        assert sb.evidence_clause
    for amoc in rec.amoc_refs:
        assert amoc.source_url == meta["html_url"]
        assert amoc.evidence_clause


def test_parse_synthetic_sb_amoc_and_audit_sampler():
    xml = """<RULE><PREAMB>
      <DEPDOC>[Docket No. FAA-2026-0001; Amendment 39-23999; AD 2026-22-13]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>This AD is effective November 9, 2026.</P></EFFDATE>
      <SUM><P>The FAA is superseding AD 2015-19-07 for Lycoming O-360 and IO-360 series engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>2026-22-13 Lycoming Engines: Amendment 39-23999.</P>
      <P>(a) Effective Date: This AD is effective November 9, 2026.</P>
      <P>(b) Affected ADs: This AD replaces AD 2015-19-07 (Amendment 39-18274).</P>
      <P>(c) Applicability: Applies to Lycoming O-360-A1A and IO-360-B1E engines with piston pin P/N LW-13445 installed on or after January 7, 2021.</P>
      <P>(g) Required Actions: Inspect per Lycoming Mandatory Service Bulletin (MSB) No. 667A.</P>
      <P>(i) Alternative Methods of Compliance (AMOCs): The Manager, East Certification Branch, FAA, has the authority to approve AMOCs for this AD.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {
            "document_number": "2026-22785",
            "publication_date": "2026-11-09",
            "html_url": "https://fr.example/22785",
            "query_term": "Lycoming",
        },
    )
    assert rec is not None
    assert rec.number == "2026-22-13"
    assert rec.effective_date == "2026-11-09"
    assert "Lycoming O-360" in rec.models
    assert "Lycoming IO-360" in rec.models
    assert any(sb.sb_id == "Lycoming MSB 667A" for sb in rec.service_bulletins)
    assert any(
        p.pn == "LW-13445" and p.cutoff_date == "2021-01-07" and p.condition_field == "installed_at"
        for p in rec.part_conditions
    )
    assert any("East Certification Branch" in a.approving_office for a in rec.amoc_refs)

    sample = build_g1_audit_sample([rec], sample_size=1)
    assert len(sample) == 1 and sample[0]["ad_number"] == "2026-22-13"


def test_parse_amends_rescinds_and_continental_models():
    xml = """<RULE><PREAMB>
      <DEPDOC>[Docket No. FAA-2025-0010; Amendment 39-23001; AD 2025-10-05]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Continental Aerospace Technologies, Inc. Engines</SUBJECT>
      <EFFDATE><P>This AD is effective 06/15/2025.</P></EFFDATE>
      <SUM><P>This AD amends AD 2023-08-02 and rescinds AD 2021-04-09 for Continental IO-550-N and TSIO-520-BE engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>Applies to Continental IO-550-N and TSIO-520-BE engines per Continental Service Bulletin SB23-01.</P>
    </REGTEXT></SUPLINF></RULE>"""
    meta = {
        "document_number": "2025-10001",
        "publication_date": "2025-05-01",
        "html_url": "https://fr.example/2025-10001",
        "query_term": "Continental",
    }
    rec = parse_ad_xml(xml, meta)
    assert rec is not None
    assert rec.manufacturer == "Continental"
    assert rec.effective_date == "2025-06-15"
    assert "Continental IO-550" in rec.models
    assert "Continental TSIO-520" in rec.models
    rels = {(r.relation_type, r.target_ad) for r in rec.supersession_refs}
    assert ("AMENDS", "2023-08-02") in rels
    assert ("RESCINDS", "2021-04-09") in rels
    assert all(r.source_url == meta["html_url"] and r.evidence_clause for r in rec.supersession_refs)
    assert any(sb.sb_id == "Continental SB 23-01" for sb in rec.service_bulletins)


def test_parse_manifest_corpus_deduplicates_and_stratifies_sample(tmp_path: Path):
    xml_dir = tmp_path / "xml"
    xml_dir.mkdir(parents=True)
    xml_v1 = """<RULE><PREAMB>
      <DEPDOC>[AD 2026-01-01]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>Effective January 10, 2026.</P></EFFDATE>
      <SUM><P>Applies to Lycoming O-320 engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Original.</P></REGTEXT></SUPLINF></RULE>"""
    xml_v2 = """<RULE><PREAMB>
      <DEPDOC>[AD 2026-01-01]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>Effective January 10, 2026.</P></EFFDATE>
      <SUM><P>Corrected notice. Supersedes AD 2020-01-02 for Lycoming O-320 engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Correction.</P></REGTEXT></SUPLINF></RULE>"""
    xml_other = """<RULE><PREAMB>
      <DEPDOC>[AD 2026-02-02]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Continental Engines</SUBJECT>
      <EFFDATE><P>Effective February 15, 2026.</P></EFFDATE>
      <SUM><P>Applies to Continental O-470 engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Inspection required.</P></REGTEXT></SUPLINF></RULE>"""
    xml_non_ad = """<RULE><PREAMB><SUBJECT>Not an AD</SUBJECT></PREAMB></RULE>"""

    (xml_dir / "v1.xml").write_text(xml_v1, encoding="utf-8")
    (xml_dir / "v2.xml").write_text(xml_v2, encoding="utf-8")
    (xml_dir / "other.xml").write_text(xml_other, encoding="utf-8")
    (xml_dir / "non_ad.xml").write_text(xml_non_ad, encoding="utf-8")

    manifest = {
        "documents": [
            {
                "document_number": "2026-0001",
                "publication_date": "2026-01-02",
                "html_url": "https://fr.example/v1",
                "query_term": "Lycoming",
                "xml_relpath": "xml/v1.xml",
            },
            {
                "document_number": "2026-0002",
                "publication_date": "2026-01-20",
                "html_url": "https://fr.example/v2",
                "query_term": "Lycoming",
                "xml_relpath": "xml/v2.xml",
            },
            {
                "document_number": "2026-0003",
                "publication_date": "2026-02-01",
                "html_url": "https://fr.example/other",
                "query_term": "Continental",
                "xml_relpath": "xml/other.xml",
            },
            {
                "document_number": "2026-0004",
                "publication_date": "2026-02-02",
                "html_url": "https://fr.example/non_ad",
                "query_term": "Lycoming",
                "xml_relpath": "xml/non_ad.xml",
            },
        ]
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    recs = parse_manifest_corpus(tmp_path)
    assert [r.number for r in recs] == ["2026-02-02", "2026-01-01"]
    assert recs[1].source_url == "https://fr.example/v2"
    assert len(recs[1].supersession_refs) == 1

    sample = build_g1_audit_sample(recs, sample_size=2, seed=42)
    assert len(sample) == 2
    assert {item["ad_number"] for item in sample} == {"2026-01-01", "2026-02-02"}


def test_ad_num_re_rejects_three_digit_typo_and_accepts_valid_years():
    from still_in_force.ingest.parser import AD_NUM_RE

    assert AD_NUM_RE.search("012-03-06") is None
    assert AD_NUM_RE.search("AD 012-03-06") is None
    assert AD_NUM_RE.search("AD 2012-03-06").group(1) == "2012-03-06"
    assert AD_NUM_RE.search("AD 98-02-08").group(1) == "98-02-08"

    xml_typo = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-16947; AD 2012-03-06]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>This AD is effective February 24, 2012.</P></EFFDATE>
    </PREAMB><SUPLINF><REGTEXT>
      <P>The FAA amends § 39.13 by removing airworthiness directive (AD) 2011-15-10 and adding the following new AD: 012-03-06 Lycoming Engines.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml_typo,
        {"document_number": "2012-2896", "publication_date": "2012-02-09", "html_url": "https://fr.example/2012-2896", "query_term": "Lycoming"},
    )
    assert rec is not None
    assert rec.number == "2012-03-06"
    targets = {r.target_ad for r in rec.supersession_refs}
    assert "2011-15-10" in targets
    assert "012-03-06" not in targets


def test_installed_prior_to_not_applicable_upgrades_undated_rule_to_ge():
    xml = """<RULE><PREAMB>
      <DEPDOC>[AD 2026-22-13]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>This AD is effective November 24, 2026.</P></EFFDATE>
      <SUM><P>Supersedes AD 2026-17-10 for Lycoming O-320 engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>This AD applies to Lycoming O-320 engines with an installed piston pin having part number (P/N) LW-13445 manufactured between January 7, 2021 to December 15, 2025. If the current piston pins (P/N LW-13445) were installed prior to January 7, 2021, this AD is not applicable.</P>
      <P>Guidance in Lycoming Mandatory Service Bulletin No. (MSB) 480F.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2026-22785", "publication_date": "2026-11-09", "html_url": "https://fr.example/2026-22785", "query_term": "Lycoming"},
    )
    assert rec is not None
    lw_rules = [p for p in rec.part_conditions if p.pn == "LW-13445"]
    assert len(lw_rules) == 1
    assert lw_rules[0].condition_field == "installed_at"
    assert lw_rules[0].cutoff_date == "2021-01-07"
    assert lw_rules[0].comparator == ">="
    assert rec.missing_field_hint == "installed_at"


def test_installed_prior_to_without_negation_stays_lt_and_table_ship_date_is_authoritative():
    xml = """<RULE><PREAMB>
      <DEPDOC>[AD 2026-50-01]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>This AD is effective May 1, 2026.</P></EFFDATE>
    </PREAMB><SUPLINF><REGTEXT>
      <P>Applies to Lycoming O-360 engines.</P>
      <P>LW-13923 Connecting Rod Assembly 01/30/2009-09/09/2021</P>
      <P>For P/N LW-13923 installed prior to June 1, 2015, inspect immediately.</P>
      <P>For P/N LW-99001 installed prior to March 10, 2018, replace bushing.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2026-50001", "publication_date": "2026-04-01", "html_url": "https://fr.example/50001", "query_term": "Lycoming"},
    )
    assert rec is not None
    by_pn = {p.pn: p for p in rec.part_conditions}
    assert by_pn["LW-13923"].condition_field == "shipped_at"
    assert by_pn["LW-13923"].ship_date_end == "2021-09-09"
    assert by_pn["LW-99001"].condition_field == "installed_at"
    assert by_pn["LW-99001"].cutoff_date == "2018-03-10"
    assert by_pn["LW-99001"].comparator == "<"


def test_is_piston_engine_ad_filters_airframe_turbine_and_keeps_piston():
    from still_in_force.ingest.parser import is_piston_engine_ad

    assert not is_piston_engine_ad(
        "Airworthiness Directives; The Boeing Company Model 737-600 Series Airplanes",
        "Applies to Boeing 737 airplanes operated within the Continental United States.",
        "Continental Airlines comments noted.",
    )
    assert not is_piston_engine_ad(
        "Airworthiness Directives; Airbus Helicopters",
        "Applies to Model AS350B helicopters.",
        "except helicopters equipped with a Lycoming engine.",
    )
    assert not is_piston_engine_ad(
        "Airworthiness Directives; Honeywell International Inc. ALF502R and LF507 Series Turbofan Engines",
        "Applies to ALF502R turbofan engines (formerly Textron Lycoming).",
        "Applies to Honeywell LTS101 and LTP101 turboshaft engines.",
    )
    assert not is_piston_engine_ad(
        "Airworthiness Directives; Bell Helicopter Textron Model OH-13H",
        "Applies to Continental Copters, Inc. helicopters.",
        "Rotor blade inspection.",
    )
    assert is_piston_engine_ad(
        "Airworthiness Directives; Continental Aerospace Technologies GmbH Reciprocating Engines",
        "Applies to TAE 125 reciprocating engines.",
        "(d) Subject Joint Aircraft System Component (JASC) Code 7200, Engine (Turbine/Turboprop).",
    )
    assert is_piston_engine_ad(
        "Airworthiness Directives; Superior Air Parts, Inc. Cylinder Assemblies",
        "Applies to SAP cylinders installed in Teledyne Continental Motors 520 and Lycoming O-360 reciprocating engines.",
        "Remove affected cylinders.",
    )


def test_dual_manufacturer_ad_attributes_models_accurately():
    xml = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-22132; AD 2022-16-03]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Continental Aerospace Technologies, Inc., Lycoming Engines, and Textron Lycoming Reciprocating Engines</SUBJECT>
      <EFFDATE><P>DATES: This AD is effective August 15, 2022.</P></EFFDATE>
      <SUM><P>Applies to Continental IO-550, O-470, TSIO-520, and Lycoming O-360 and IO-540 series reciprocating engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>(c) Applicability: (1) Continental Aerospace Technologies, Inc. IO-550-N, O-470-R, TSIO-520-BE installed on C-172 and C-182 airplanes. (2) Lycoming Engines O-360-A1A and IO-540-K1A5.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2022-16371", "publication_date": "2022-07-29", "html_url": "https://fr.example/2022-16371", "query_term": "Lycoming"},
    )
    assert rec is not None
    assert "Continental IO-550" in rec.models
    assert "Continental O-470" in rec.models
    assert "Continental TSIO-520" in rec.models
    assert "Lycoming O-360" in rec.models
    assert "Lycoming IO-540" in rec.models
    assert "Lycoming IO-550" not in rec.models
    assert "Lycoming O-470" not in rec.models
    assert "Continental O-360" not in rec.models
    assert "Continental C-172" not in rec.models
    assert "Continental C-182" not in rec.models


def test_effective_date_ignores_prior_fr_citation_and_handles_missing_effdate():
    xml = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-18019; AD 2014-23-03]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Piper Aircraft, Inc.</SUBJECT>
    </PREAMB><SUPLINF><REGTEXT>
      <P>The FAA amends § 39.13 by removing Airworthiness Directive (AD) 76-06-09, Amendment 39-3325 (43 FR 50417, October 30, 1978), and adding the following new AD: 2014-23-03 Piper Aircraft, Inc.: (a) Effective Date This AD is effective December 18, 2014. (c) Applies to airplanes equipped with Lycoming TIGO-541 reciprocating engines.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2014-26706", "publication_date": "2014-11-13", "html_url": "https://fr.example/2014-26706", "query_term": "Lycoming"},
    )
    assert rec is not None
    assert rec.effective_date == "2014-12-18"

    xml_bad_num_date = """<RULE><PREAMB>
      <DEPDOC>[AD 2025-11-01]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>Effective 99/99/2025.</P></EFFDATE>
      <SUM><P>Applies to Lycoming O-360 reciprocating engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Inspect.</P></REGTEXT></SUPLINF></RULE>"""
    rec2 = parse_ad_xml(
        xml_bad_num_date,
        {"document_number": "2025-11001", "publication_date": "2025-05-10", "html_url": "https://fr.example/bad", "query_term": "Lycoming"},
    )
    assert rec2 is not None
    assert rec2.effective_date == "2025-05-10"


def test_revises_and_space_separated_r1_create_supersedes_and_clean_sb_and_cutoff():
    assert normalize_ad_number("AD 2007-04-19 R1") == "2007-04-19R1"
    assert normalize_ad_number("INVALID") == "INVALID"

    xml = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-15005; AD 2007-04-19 R1]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Superior Air Parts, Inc. Cylinder Assemblies</SUBJECT>
      <EFFDATE><P>DATES: Effective May 7, 2007.</P></EFFDATE>
      <SUM><P>The FAA is revising an existing AD for SAP cylinder assemblies in Continental 520 and Lycoming 360 reciprocating engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>(b) Affected ADs: This AD revises AD 2007-04-19. Removing Amendment 39-14951.</P>
      <P>(c) Applies to Teledyne Continental Motors IO-520 and Lycoming O-360 engines with P/N 537721 installed before overhaul.</P>
      <P>Follow Lycoming Mandatory Service Bulletin MSB645 and Continental Service Bulletin SB23-01.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "E7-5915", "publication_date": "2007-04-02", "html_url": "https://fr.example/E7-5915", "query_term": "Lycoming"},
    )
    assert rec is not None
    assert rec.number == "2007-04-19R1"
    assert ("SUPERSEDES", "2007-04-19") in {(r.relation_type, r.target_ad) for r in rec.supersession_refs}
    sbs = {sb.sb_id for sb in rec.service_bulletins}
    assert "Lycoming MSB 645" in sbs
    assert "Continental SB 23-01" in sbs
    p537 = [p for p in rec.part_conditions if p.pn == "537721"]
    assert p537 and p537[0].condition_field is None


def test_gpotable_multipart_pma_rotax_and_c1_correction_handling(tmp_path: Path):
    xml = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-23515; AD 2026-22-13]</DEPDOC>
      <SUBJECT>Airworthiness Directives; Lycoming Engines</SUBJECT>
      <EFFDATE><P>Effective November 24, 2026.</P></EFFDATE>
      <SUM><P>Supersedes AD 2026-17-10 for Lycoming piston engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT>
      <P>Applies to Continental IO-550 with Superior Air Parts P/Ns SA52000-A1, SA52000-A20P, or SA55000-A20P installed.</P>
      <GPOTABLE><BOXHD><CHED>Engine series</CHED><CHED>Engine model</CHED></BOXHD>
        <ROW><ENT>TVO-435</ENT><ENT>-A1A, -B1A.</ENT></ROW>
      </GPOTABLE>
      <GPOTABLE><BOXHD><CHED>Muffler part No.</CHED><CHED>Muffler serial Nos.</CHED></BOXHD>
        <ROW><ENT>A1754001-23</ENT><ENT>33553 through 33557.</ENT></ROW>
      </GPOTABLE>
      <P>Replace within the next 25 hours time-in-service (TIS) as terminating action.</P>
    </REGTEXT></SUPLINF></RULE>"""
    rec = parse_ad_xml(
        xml,
        {"document_number": "2026-22785", "publication_date": "2026-11-09", "html_url": "https://fr.example/22785", "query_term": "Lycoming"},
    )
    assert rec is not None
    pns = {p.pn for p in rec.part_conditions}
    assert {"SA52000-A1", "SA52000-A20P", "SA55000-A20P", "A1754001-23"}.issubset(pns)
    assert "Lycoming TVO-435" in rec.models
    assert rec.compliance_interval is not None and "25 hours" in rec.compliance_interval
    assert rec.terminating_action is True
    muffler = [p for p in rec.part_conditions if p.pn == "A1754001-23"][0]
    assert muffler.condition_field == "serial_number" and "33553" in (muffler.serial_range or "")

    # Rotax 916 full rule vs C1- correction notice deduplication
    rotax_full = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-23505; AD 2026-22-03]</DEPDOC>
      <SUBJECT>Airworthiness Directives; BRP-Rotax GmbH &amp; Co KG Engines</SUBJECT>
      <EFFDATE><P>Effective November 4, 2026.</P></EFFDATE>
      <SUM><P>Applies to BRP-Rotax Model 915 iSc2 C24 and 916 iSc3 A reciprocating engines.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Replace valve housing.</P></REGTEXT></SUPLINF></RULE>"""
    rotax_c1 = """<RULE><PREAMB>
      <DEPDOC>[Amendment 39-23505; AD 2026-22-03]</DEPDOC>
      <SUBJECT>Airworthiness Directives; BRP-Rotax GmbH &amp; Co KG Engines</SUBJECT>
      <EFFDATE><P>Effective November 4, 2026.</P></EFFDATE>
      <SUM><P>Correcting a Federal Register footnote.</P></SUM>
    </PREAMB><SUPLINF><REGTEXT><P>Correct page 12.</P></REGTEXT></SUPLINF></RULE>"""
    (tmp_path / "xml").mkdir(parents=True)
    (tmp_path / "xml" / "2026-22307.xml").write_text(rotax_full, encoding="utf-8")
    (tmp_path / "xml" / "C1-2026-22307.xml").write_text(rotax_c1, encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"documents": [
        {"document_number": "C1-2026-22307", "publication_date": "2026-11-18", "title": "Airworthiness Directives; BRP-Rotax", "html_url": "https://fr.example/c1", "xml_relpath": "xml/C1-2026-22307.xml", "query_term": "Rotax"},
        {"document_number": "2026-22307", "publication_date": "2026-11-02", "title": "Airworthiness Directives; BRP-Rotax", "html_url": "https://fr.example/full", "xml_relpath": "xml/2026-22307.xml", "query_term": "Rotax"},
    ]}), encoding="utf-8")
    parsed = parse_manifest_corpus(tmp_path)
    assert len(parsed) == 1
    assert parsed[0].manufacturer == "Rotax"
    assert {"Rotax 915", "Rotax 916"}.issubset(set(parsed[0].models))
