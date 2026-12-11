from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.compliance_ops import (
    batch_audit_fleet,
    get_pre_ad_signal_radar,
    search_directives_hybrid,
)
from still_in_force.engine import (
    check_compliance,
    cross_authority_easa,
    get_field_telemetry,
    search_directives_fulltext,
    trace_ad,
)
from still_in_force.ingest.logbook_parser import parse_fleet_csv, parse_maintenance_logbook_text
from still_in_force.ingest.parser import normalize_ad_number
from still_in_force.relate_client import RelateClient

_TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_airworthiness",
        "description": (
            "Deterministically evaluate FAA AD compliance on the Relate property graph with "
            "epistemic safety refusals (ACTIVE, SUPERSEDED, EXEMPT, INCOMPLETE, UNKNOWN), "
            "EASA cross-authority directives, and FAA SDR / CADORS field counts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Piston engine or propeller model, e.g. 'Lycoming O-360'"},
                "part": {"type": "string", "description": "Component part number, e.g. 'LW-13923'"},
                "ad_number": {"type": "string", "description": "Specific FAA AD number, e.g. '2024-21-02'"},
                "aircraft": {"type": "string", "description": "Aircraft type, e.g. 'Diamond DA42' or 'Cessna 172S'"},
                "installed_at": {"type": "string", "description": "ISO YYYY-MM-DD installation date"},
                "shipped_at": {"type": "string", "description": "ISO YYYY-MM-DD manufacture/ship date"},
                "serial_number": {"type": "string", "description": "Component or engine serial number"},
                "as_of": {"type": "string", "default": "2026-11-28", "description": "Point-in-time evaluation date"},
                "generate_receipt": {"type": "boolean", "default": False, "description": "Include deterministic SHA-256 W3C PROV-O proof receipt"},
            },
        },
    },
    {
        "name": "trace_supersession_chain",
        "description": "Trace full multi-hop supersession ancestry, replacement chains, Service Bulletins, Parts, and AMOCs for an FAA AD.",
        "inputSchema": {
            "type": "object",
            "properties": {"ad_number": {"type": "string", "description": "FAA AD number, e.g. '2026-04-11'"}},
            "required": ["ad_number"],
        },
    },
    {
        "name": "search_directives_fulltext",
        "description": "Search Relate native fulltext index (ad_text_ft + easa_text_ft) or hybrid VECTOR+BM25 RRF and filter out superseded AD traps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text keyword/symptom query, e.g. 'connecting rod bushing'"},
                "as_of": {"type": "string", "default": "2026-11-28"},
                "hybrid": {"type": "boolean", "default": True, "description": "Fuse Relate VECTOR INDEX + FULLTEXT via RRF"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "cross_check_easa",
        "description": "Retrieve parallel European EASA and Australian CASA Airworthiness Directives and SIBs for a model or FAA AD.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "ad_number": {"type": "string"},
            },
        },
    },
    {
        "name": "get_field_failure_signals",
        "description": "Query aggregated FAA SDR (1.78M rows), CADORS accidents/fatalities, and flight-hour rates linked in Relate.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "part": {"type": "string"},
                "ad_number": {"type": "string"},
            },
        },
    },
    {
        "name": "batch_audit_fleet",
        "description": "Evaluate an entire fleet roster (JSON list or CSV text) offline in one pass with aggregate grounding summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fleet": {"type": "array", "items": {"type": "object"}},
                "fleet_csv": {"type": "string", "description": "Optional CSV or multiline logbook entries"},
                "as_of": {"type": "string", "default": "2026-11-28"},
            },
        },
    },
    {
        "name": "parse_logbook_entry",
        "description": "Deterministically parse messy A&P maintenance logbook strings into structured airframe/engine/P-N/S-N/date fields.",
        "inputSchema": {
            "type": "object",
            "properties": {"raw_text": {"type": "string"}},
            "required": ["raw_text"],
        },
    },
    {
        "name": "get_pre_ad_signal_radar",
        "description": "Return exposure-normalized defect risk clusters combining FAA SDR, CADORS fatalities, 2025 GA Survey hours, and UK AAIB reports.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 12}},
        },
    },
]


def _serialize_report(rep: Any) -> dict[str, Any]:
    payload = asdict(rep)
    payload["overall_verdict"] = rep.overall_verdict.value
    payload["disclaimer"] = SAFETY_DISCLAIMER
    for f in payload["findings"]:
        f["verdict"] = f["verdict"].value if hasattr(f["verdict"], "value") else f["verdict"]
    return payload


def _opt_str(val: Any) -> str | None:
    """Coerce scalar tool argument values (e.g. numeric part or serial) to string or None."""
    if val is None:
        return None
    if isinstance(val, bool):
        return str(val)
    return str(val)


def handle_mcp_request(req: Any, client: RelateClient) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message deterministically against a Relate store."""
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}}
    method = req.get("method")
    req_id = req.get("id")
    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected JSON object"}}
    params = raw_params or {}

    if method == "notifications/initialized" or req_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "still-in-force-mcp", "version": "0.2.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: arguments must be a JSON object"}}
        args = raw_args or {}
        as_of_val = _opt_str(args.get("as_of"))
        as_of = as_of_val.strip() if as_of_val and as_of_val.strip() else "2026-11-28"
        try:
            if name == "check_airworthiness":
                out = _serialize_report(
                    check_compliance(
                        client,
                        model=_opt_str(args.get("model")),
                        part=_opt_str(args.get("part")),
                        ad_number=_opt_str(args.get("ad_number")),
                        aircraft=_opt_str(args.get("aircraft")),
                        installed_at=_opt_str(args.get("installed_at")),
                        shipped_at=_opt_str(args.get("shipped_at")),
                        serial_number=_opt_str(args.get("serial_number")),
                        as_of=as_of,
                        generate_receipt=bool(args.get("generate_receipt", False)),
                    )
                )
            elif name == "trace_supersession_chain":
                out = {**trace_ad(client, _opt_str(args.get("ad_number")) or ""), "disclaimer": SAFETY_DISCLAIMER}
            elif name == "search_directives_fulltext":
                use_hybrid = bool(args.get("hybrid", False))
                search_fn = search_directives_hybrid if use_hybrid else search_directives_fulltext
                out = {
                    **search_fn(client, _opt_str(args.get("query")) or "", as_of=as_of),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "cross_check_easa":
                raw_ad = _opt_str(args.get("ad_number"))
                ads = [normalize_ad_number(raw_ad)] if raw_ad and raw_ad.strip() else None
                out = {
                    "easa_directives": cross_authority_easa(client, model=_opt_str(args.get("model")), ad_numbers=ads),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "get_field_failure_signals":
                raw_ad = _opt_str(args.get("ad_number"))
                ads = [normalize_ad_number(raw_ad)] if raw_ad and raw_ad.strip() else None
                out = {
                    "telemetry": get_field_telemetry(
                        client,
                        model=_opt_str(args.get("model")),
                        part=_opt_str(args.get("part")),
                        ad_numbers=ads,
                    ),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "batch_audit_fleet":
                fleet_rows = args.get("fleet") if isinstance(args.get("fleet"), list) else parse_fleet_csv(_opt_str(args.get("fleet_csv")) or "")
                out = {
                    **batch_audit_fleet(client, fleet_rows, as_of=as_of, evaluator=check_compliance),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "parse_logbook_entry":
                out = {
                    "parsed": parse_maintenance_logbook_text(_opt_str(args.get("raw_text")) or ""),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "get_pre_ad_signal_radar":
                lim = int(args.get("limit") or 12)
                out = {**get_pre_ad_signal_radar(client, limit=lim), "disclaimer": SAFETY_DISCLAIMER}
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                },
            }

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}}


def main() -> None:
    """Run the stdio MCP server backed by the offline Relate `.rl` store."""
    ap = argparse.ArgumentParser(description="STILL-IN-FORCE stdio MCP server on Relate")
    ap.add_argument("--db", type=Path, default=Path("data/still_in_force.rl"))
    args = ap.parse_args()
    client = RelateClient(args.db)

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_request(req, client)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
