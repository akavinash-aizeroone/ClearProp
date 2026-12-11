from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class Verdict(str, Enum):
    """Five-value compliance verdict for an Airworthiness Directive evaluation."""

    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    EXEMPT = "EXEMPT"
    INCOMPLETE = "INCOMPLETE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SupersessionRef:
    """Reference to an AD supersession, amendment, or rescission relationship."""

    relation_type: str  # SUPERSEDES | AMENDS | RESCINDS
    target_ad: str
    evidence_clause: str
    source_url: str


@dataclass(frozen=True)
class ServiceBulletinRef:
    """Reference to an incorporated or cited manufacturer Service Bulletin."""

    sb_id: str
    issuer: str
    number: str
    revision: str
    title: str
    action_kind: str
    interval_spec: str
    evidence_clause: str
    source_url: str


@dataclass(frozen=True)
class PartCondition:
    """Part-number applicability and conditional cutoff/date metadata."""

    pn: str
    description: str
    sb_id: str
    pn_role: str
    condition_field: Optional[str] = None
    cutoff_date: Optional[str] = None
    comparator: Optional[str] = None
    ship_date_start: Optional[str] = None
    ship_date_end: Optional[str] = None
    source_url: str = ""
    serial_range: Optional[str] = None
    evidence_clause: str = ""


@dataclass(frozen=True)
class AmocRef:
    """Reference to an Alternative Method of Compliance (AMOC) approval."""

    ref: str
    approving_office: str
    evidence_clause: str
    source_url: str


@dataclass
class ADRecord:
    """Normalized Airworthiness Directive record parsed from FAA sources."""

    number: str
    fr_doc_num: str
    effective_date: str
    publication_date: str
    title: str
    summary: str
    body_snippet: str
    source_url: str
    manufacturer: str
    models: list[str] = field(default_factory=list)
    supersession_refs: list[SupersessionRef] = field(default_factory=list)
    service_bulletins: list[ServiceBulletinRef] = field(default_factory=list)
    part_conditions: list[PartCondition] = field(default_factory=list)
    amoc_refs: list[AmocRef] = field(default_factory=list)
    missing_field_hint: Optional[str] = None
    compliance_interval: Optional[str] = None
    terminating_action: bool = False
    urgency_tier: str = "STANDARD"  # BEFORE_FURTHER_FLIGHT | URGENT_TIS | RECURRING | STANDARD
    date_estimated: bool = False


@dataclass
class ComplianceFinding:
    """Compliance assessment finding for a single Airworthiness Directive."""

    verdict: Verdict
    ad_number: Optional[str]
    effective_date: Optional[str] = None
    superseded_by: list[str] = field(default_factory=list)
    amended_by: list[str] = field(default_factory=list)
    service_bulletins: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    missing_field: Optional[str] = None
    reason: str = ""
    source_url: Optional[str] = None
    urgency_tier: str = "STANDARD"
    compliance_interval: Optional[str] = None
    terminating_action: bool = False
    has_provenance_gap: bool = False
    has_supersession_cycle: bool = False
    exempt_proof: Optional[str] = None
    what_to_log: Optional[str] = None


@dataclass
class ComplianceReport:
    """Aggregated compliance report for an engine model / part / aircraft query."""

    query_model: Optional[str]
    query_part: Optional[str]
    as_of: str
    overall_verdict: Verdict
    findings: list[ComplianceFinding] = field(default_factory=list)
    disclaimer: str = ""
    query_aircraft: Optional[str] = None
    easa_cross_checks: list[dict[str, Any]] = field(default_factory=list)
    field_telemetry: dict[str, Any] = field(default_factory=dict)
    authority_directives: list[dict[str, Any]] = field(default_factory=list)
    coalesced_missing_fields: dict[str, list[str]] = field(default_factory=dict)
    coalesced_service_bulletins: list[dict[str, Any]] = field(default_factory=list)
    boundary_advisories: list[dict[str, Any]] = field(default_factory=list)
    summary_stats: dict[str, Any] = field(default_factory=dict)
    ecfr_anchors: list[dict[str, str]] = field(default_factory=list)
    receipt: Optional[dict[str, Any]] = None
