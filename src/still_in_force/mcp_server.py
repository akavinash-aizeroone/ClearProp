from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from still_in_force import SAFETY_DISCLAIMER
from still_in_force.engine import (
    check_compliance,
    cross_authority_easa,
    get_field_telemetry,
    search_directives_fulltext,
    trace_ad,
)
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
        "description": "Search Relate native fulltext index (ad_text_ft + easa_text_ft) and deterministically filter out superseded AD traps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free-text keyword/symptom query, e.g. 'connecting rod bushing'"},
                "as_of": {"type": "string", "default": "2026-11-28"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "cross_check_easa",
        "description": "Retrieve parallel European EASA Airworthiness Directives and Safety Information Bulletins (SIBs) for a model or FAA AD.",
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
        "description": "Query aggregated FAA Service Difficulty Reports (1.78M rows) and Transport Canada CADORS counts linked in the Relate graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "part": {"type": "string"},
                "ad_number": {"type": "string"},
            },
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


def handle_mcp_request(req: dict[str, Any], client: RelateClient) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message deterministically against a Relate store."""
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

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
        args = params.get("arguments") or {}
        try:
            if name == "check_airworthiness":
                out = _serialize_report(
                    check_compliance(
                        client,
                        model=args.get("model"),
                        part=args.get("part"),
                        ad_number=args.get("ad_number"),
                        aircraft=args.get("aircraft"),
                        installed_at=args.get("installed_at"),
                        shipped_at=args.get("shipped_at"),
                        serial_number=args.get("serial_number"),
                        as_of=args.get("as_of", "2026-11-28"),
                    )
                )
            elif name == "trace_supersession_chain":
                out = {**trace_ad(client, str(args.get("ad_number", ""))), "disclaimer": SAFETY_DISCLAIMER}
            elif name == "search_directives_fulltext":
                out = {
                    **search_directives_fulltext(client, str(args.get("query", "")), as_of=args.get("as_of", "2026-11-28")),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "cross_check_easa":
                ads = [str(args["ad_number"]).strip().upper()] if args.get("ad_number") else None
                out = {
                    "easa_directives": cross_authority_easa(client, model=args.get("model"), ad_numbers=ads),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
            elif name == "get_field_failure_signals":
                ads = [str(args["ad_number"]).strip().upper()] if args.get("ad_number") else None
                out = {
                    "telemetry": get_field_telemetry(client, model=args.get("model"), part=args.get("part"), ad_numbers=ads),
                    "disclaimer": SAFETY_DISCLAIMER,
                }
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
