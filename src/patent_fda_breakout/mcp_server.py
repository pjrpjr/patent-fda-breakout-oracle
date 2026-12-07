"""Zero-dependency pure Python 3 stdlib MCP server for patent-fda-breakout-oracle.

Exposes 4 live & offline patent claim FTO / FDA Orange Book 505(b)(2) tools over
JSON-RPC 2.0 stdio (newline-delimited and Content-Length framing) and Streamable HTTP (`--http`):
  1. analyze_patent_design_around
  2. scan_fda_orange_book_cliffs
  3. verify_custom_embodiment_fto
  4. generate_505b2_breakout_dossier
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import json
import sys
from typing import Any, BinaryIO, Dict, List, Mapping, Optional, Sequence

from patent_fda_breakout.breakout_engine import LEGAL_DISCLAIMER, run_f08_breakout_engine
from patent_fda_breakout.patent_design_around import (
    analyze_patent_live,
    normalize_patent_id,
    parse_google_patents_html,
    serialize_for_json,
    synthesize_design_arounds,
    verify_non_infringement,
)
from patent_fda_breakout.patent_intel import decode_fda_exclusivity_code, extract_patent_intelligence

SERVER_NAME = "patent-fda-breakout-oracle"
SERVER_VERSION = "1.1.1"
MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")

X402_ENDPOINT_TIER1 = "https://store-v2.206.189.67.53.sslip.io/use/patent_fda_breakout_oracle_live"
X402_ENDPOINT_TIER2 = "https://store-v2.206.189.67.53.sslip.io/use/patent_fda_505b2_breakout_dossier_live"
ENTERPRISE_INTAKE_URL = "https://github.com/pjrpjr/patent-fda-breakout-oracle/issues/new?template=enterprise-watchlist.yml"

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "analyze_patent_design_around",
        "description": (
            "Parse live USPTO or EPO patent claims, synthesize exact-Fraction minimal hitting-set "
            "design-around corridors with configurable Doctrine-of-Equivalents safety margin, verify "
            "0 infringed claims + positive-control infringement, and extract global patent family, "
            "forward/backward citations, legal status, and family litigation signals."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "patent_id": {
                    "type": "string",
                    "description": "USPTO or EPO publication ID, e.g. US8387612B2, US7858662B2, EP1000000B1.",
                    "default": "US8387612B2",
                },
                "doe_margin": {
                    "type": "number",
                    "description": "Doctrine-of-Equivalents fractional buffer (0.05..0.90, default 0.25).",
                    "default": 0.25,
                },
            },
            "required": ["patent_id"],
        },
    },
    {
        "name": "scan_fda_orange_book_cliffs",
        "description": (
            "Join all 3 live FDA Orange Book tables (products, patent, exclusivity) with openFDA "
            "Drugs@FDA competition data to rank sole-source Rx NDAs, upcoming patent cliffs, "
            "expired golden windows, statutory exclusivity guards, and 505(b)(2)/Paragraph IV pathways."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_targets": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                "horizon_days": {"type": "integer", "minimum": 30, "maximum": 3650, "default": 1095},
                "doe_margin": {"type": "number", "minimum": 0.05, "maximum": 0.90, "default": 0.25},
                "openfda_limit": {"type": "integer", "minimum": 10, "maximum": 100, "default": 50},
            },
        },
    },
    {
        "name": "verify_custom_embodiment_fto",
        "description": (
            "Independently verify a candidate formulation or device embodiment specification against "
            "all independent and dependent claims under the All-Elements Rule (supports either live "
            "patent_id lookup or offline Google Patents HTML claims_html for air-gapped CI/audit)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "patent_id": {"type": "string", "default": "US9999999B2"},
                "claims_html": {
                    "type": "string",
                    "description": "Optional offline patent HTML for deterministic air-gapped verification.",
                },
                "params": {
                    "type": "object",
                    "description": "Mapping of numeric parameter keys to proposed numbers or rationals.",
                    "additionalProperties": True,
                },
                "elements": {
                    "type": "object",
                    "description": "Mapping of structural_element keys to booleans.",
                    "additionalProperties": {"type": "boolean"},
                },
                "added_material_elements": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                },
            },
        },
    },
    {
        "name": "generate_505b2_breakout_dossier",
        "description": (
            "Synthesize an executive 505(b)(2) / Paragraph IV breakout brief combining claim-element "
            "corridors, global family/citation/litigation signals, FDA statutory exclusivity decoding, "
            "plus sealed Base Mainnet USDC x402 API ($0.15 Tier-1 / $2.50 Tier-2 Ed25519+RFC-3161+Merkle) "
            "and enterprise custom portfolio monitoring procurement paths."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "patent_id": {"type": "string", "default": "US7858662B2"},
                "doe_margin": {"type": "number", "default": 0.25},
                "exclusivity_code": {"type": "string", "description": "Optional Orange Book exclusivity code e.g. ODE-548, NCE, PED."},
                "offline_claims_html": {"type": "string", "description": "Optional offline patent HTML to run without outbound fetch."},
            },
            "required": ["patent_id"],
        },
    },
]


def _dispatch_tool(name: str, args: Mapping[str, Any]) -> Dict[str, Any]:
    if name == "analyze_patent_design_around":
        patent_id = normalize_patent_id(str(args.get("patent_id") or "US8387612B2"))
        doe = max(0.05, min(0.90, float(args.get("doe_margin", 0.25))))
        res = serialize_for_json(analyze_patent_live(patent_id, doe_margin=doe))
        res["legal_disclaimer"] = LEGAL_DISCLAIMER
        return res

    if name == "scan_fda_orange_book_cliffs":
        max_targets = max(1, min(10, int(args.get("max_targets", 5))))
        horizon_days = max(30, min(3650, int(args.get("horizon_days", 1095))))
        doe = max(0.05, min(0.90, float(args.get("doe_margin", 0.25))))
        openfda_limit = max(10, min(100, int(args.get("openfda_limit", 50))))
        return serialize_for_json(
            run_f08_breakout_engine(
                max_targets=max_targets,
                horizon_days=horizon_days,
                doe_margin=doe,
                openfda_limit=openfda_limit,
            )
        )

    if name == "verify_custom_embodiment_fto":
        patent_id = normalize_patent_id(str(args.get("patent_id") or "US9999999B2"))
        claims_html = args.get("claims_html")
        if isinstance(claims_html, str) and claims_html.strip():
            parsed = parse_google_patents_html(claims_html, patent_id)
        else:
            from patent_fda_breakout.patent_design_around import fetch_patent_html

            html_text = fetch_patent_html(patent_id)
            parsed = parse_google_patents_html(html_text, patent_id)
        synth = synthesize_design_arounds(parsed, doe_margin=Fraction(1, 4), max_alternatives=1)
        candidate = {
            "label": "custom_candidate_embodiment",
            "params": dict(args.get("params") or {}),
            "elements": dict(args.get("elements") or {}),
            "added_material_elements": list(args.get("added_material_elements") or []),
        }
        verif = verify_non_infringement(
            parsed,
            candidate,
            positive_control_spec=synth.get("positive_control_infringing_spec"),
        )
        return serialize_for_json(
            {
                "ok": True,
                "patent_id": parsed["patent_id"],
                "verification": verif,
                "legal_disclaimer": LEGAL_DISCLAIMER,
            }
        )

    if name == "generate_505b2_breakout_dossier":
        patent_id = normalize_patent_id(str(args.get("patent_id") or "US7858662B2"))
        doe = max(0.05, min(0.90, float(args.get("doe_margin", 0.25))))
        offline_html = args.get("offline_claims_html")
        if isinstance(offline_html, str) and offline_html.strip():
            parsed = parse_google_patents_html(offline_html, patent_id)
            synth = synthesize_design_arounds(parsed, doe_margin=Fraction(str(doe)), max_alternatives=3)
            alt0 = synth["alternatives"][0]
            verif = verify_non_infringement(
                parsed, alt0["embodiment_spec"], positive_control_spec=synth.get("positive_control_infringing_spec")
            )
            core = serialize_for_json(
                {
                    "ok": bool(verif["non_infringing"] and verif["positive_control_caught"]),
                    "patent_id": parsed["patent_id"],
                    "title": parsed["title"],
                    "assignee": parsed["assignee"],
                    "claims_parsed": len(parsed["claims"]),
                    "design_around_alternatives": synth["alternatives"],
                    "primary_verification": verif,
                    "patent_intelligence": extract_patent_intelligence(offline_html, parsed["patent_id"]),
                }
            )
        else:
            core = serialize_for_json(analyze_patent_live(patent_id, doe_margin=doe))

        excl_code = args.get("exclusivity_code")
        return {
            "ok": bool(core.get("ok")),
            "dossier": core,
            "exclusivity_decoded": decode_fda_exclusivity_code(str(excl_code) if excl_code else None),
            "commercial_rails": {
                "tier1_x402_probe_usd": 0.15,
                "tier1_endpoint": X402_ENDPOINT_TIER1,
                "tier2_505b2_sealed_dossier_usd": 2.50,
                "tier2_endpoint": X402_ENDPOINT_TIER2,
                "tier2_attestation": "Ed25519 + DigiCert/FreeTSA RFC-3161 + Lean-Verified Conservation Merkle Root",
                "tier3_enterprise_watchlist_usd": "1500-5000",
                "enterprise_intake_url": ENTERPRISE_INTAKE_URL,
            },
            "legal_disclaimer": LEGAL_DISCLAIMER,
        }

    raise KeyError(name)


def _rpc_result(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_jsonrpc_message(msg: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(msg, Mapping):
        return _rpc_error(None, -32600, "Invalid Request: expected JSON object.")
    if msg.get("jsonrpc") != "2.0":
        return _rpc_error(msg.get("id"), -32600, "Invalid Request: 'jsonrpc' must be '2.0'.")
    method = msg.get("method")
    if not isinstance(method, str) or not method:
        return _rpc_error(msg.get("id"), -32600, "Invalid Request: missing 'method'.")

    has_id = "id" in msg
    req_id = msg.get("id")
    params = msg.get("params") if msg.get("params") is not None else {}
    if not has_id or method.startswith("notifications/"):
        return None

    if method == "initialize":
        req_ver = params.get("protocolVersion") if isinstance(params, Mapping) else None
        ver = req_ver if isinstance(req_ver, str) and req_ver in SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return _rpc_result(
            req_id,
            {
                "protocolVersion": ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Patent & FDA Orange Book Breakout Oracle MCP server. Computational FTO claim mapping "
                    "and regulatory cliff analytics only; not formal legal advice."
                ),
            },
        )
    if method == "ping":
        return _rpc_result(req_id, {})
    if method == "prompts/list":
        return _rpc_result(req_id, {"prompts": []})
    if method == "resources/list":
        return _rpc_result(req_id, {"resources": []})
    if method == "resources/templates/list":
        return _rpc_result(req_id, {"resourceTemplates": []})
    if method == "tools/list":
        return _rpc_result(req_id, {"tools": TOOL_DEFINITIONS})
    if method == "tools/call":
        if not isinstance(params, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: expected object.")
        tname = params.get("name")
        if not isinstance(tname, str) or not tname:
            return _rpc_error(req_id, -32602, "Invalid params: missing tool 'name'.")
        targs = params.get("arguments") if params.get("arguments") is not None else {}
        if not isinstance(targs, Mapping):
            return _rpc_error(req_id, -32602, "Invalid params: 'arguments' must be an object.")
        try:
            payload = _dispatch_tool(tname, targs)
        except KeyError:
            return _rpc_error(req_id, -32602, f"Unknown tool: '{tname}'.")
        except Exception as exc:
            return _rpc_result(
                req_id,
                {"content": [{"type": "text", "text": json.dumps({"error": str(exc), "tool": tname})}], "isError": True},
            )
        return _rpc_result(
            req_id,
            {"content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}], "isError": False},
        )
    return _rpc_error(req_id, -32601, f"Method not found: '{method}'.")


def _write_message(out: BinaryIO, payload: Mapping[str, Any], *, framed: bool) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framed:
        out.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    else:
        out.write(body + b"\n")
    out.flush()


def serve_stdio(stdin: Optional[BinaryIO] = None, stdout: Optional[BinaryIO] = None) -> int:
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    while True:
        line = in_stream.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        framed = False
        if stripped.lower().startswith(b"content-length:"):
            framed = True
            try:
                content_len = int(stripped.split(b":", 1)[1].strip())
            except ValueError:
                _write_message(out_stream, _rpc_error(None, -32700, "Invalid Content-Length."), framed=False)
                continue
            while True:
                hdr = in_stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            raw_body = in_stream.read(content_len)
            if not raw_body:
                break
        else:
            raw_body = stripped
        try:
            msg = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            _write_message(out_stream, _rpc_error(None, -32700, f"Parse error: {exc}"), framed=framed)
            continue
        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            _write_message(out_stream, resp, framed=framed)
    return 0


def serve_http(host: str = "127.0.0.1", port: int = 8080) -> int:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class _Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._send(204, b"")

        def do_GET(self) -> None:  # noqa: N802
            info = {
                "name": SERVER_NAME,
                "registry_name": "io.github.pjrpjr/patent-fda-breakout-oracle",
                "version": SERVER_VERSION,
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "tools": [t["name"] for t in TOOL_DEFINITIONS],
                "portal": "https://pjrpjr.github.io/patent-fda-breakout-oracle/",
                "x402_tier1": X402_ENDPOINT_TIER1,
                "x402_tier2": X402_ENDPOINT_TIER2,
            }
            self._send(200, json.dumps(info, indent=2).encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(min(max(length, 0), 2 * 1024 * 1024)) if length > 0 else b""
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send(400, json.dumps(_rpc_error(None, -32700, f"Parse error: {exc}")).encode("utf-8"))
                return
            resp = handle_jsonrpc_message(parsed)
            if resp is None:
                self._send(202, b"")
                return
            self._send(200, json.dumps(resp, ensure_ascii=False).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:
            return

    httpd = ThreadingHTTPServer((host, port), _Handler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, description="Patent & FDA Orange Book Breakout Oracle MCP Server")
    parser.add_argument("--version", action="version", version=f"%(prog)s {SERVER_VERSION}")
    parser.add_argument("--list-tools", action="store_true", help="Print exposed MCP tool definitions as JSON and exit.")
    parser.add_argument("--http", metavar="PORT", type=int, default=None, help="Serve Streamable HTTP MCP on host:PORT.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for --http mode.")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.list_tools:
        sys.stdout.write(json.dumps({"server": SERVER_NAME, "version": SERVER_VERSION, "tools": TOOL_DEFINITIONS}, indent=2) + "\n")
        return 0
    if args.http is not None:
        return serve_http(host=args.host, port=args.http)
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
