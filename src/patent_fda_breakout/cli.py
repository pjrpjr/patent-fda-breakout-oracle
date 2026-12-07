"""CLI entrypoint for patent-fda-breakout-oracle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional, Sequence

from patent_fda_breakout.breakout_engine import run_f08_breakout_engine
from patent_fda_breakout.mcp_server import main as mcp_main
from patent_fda_breakout.patent_design_around import analyze_patent_live


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="patent-fda-oracle",
        description="USPTO/EPO Formal Claim Design-Around & FDA Orange Book Sole-Source Breakout CLI",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pat = sub.add_parser("patent", help="Analyze a live USPTO/EPO patent and synthesize DOE design-arounds")
    p_pat.add_argument("--patent-id", default="US8387612B2", help="Patent publication ID (e.g. US8387612B2, EP1000000B1)")
    p_pat.add_argument("--doe-margin", type=float, default=0.25, help="Doctrine-of-Equivalents safety buffer (default 0.25)")
    p_pat.add_argument("--out-json", default="", help="Optional output JSON path")

    p_brk = sub.add_parser("breakout", help="Run live FDA Orange Book sole-source cliff + USPTO claim breakout engine")
    p_brk.add_argument("--max-targets", type=int, default=5)
    p_brk.add_argument("--horizon-days", type=int, default=1095)
    p_brk.add_argument("--doe-margin", type=float, default=0.25)
    p_brk.add_argument("--openfda-limit", type=int, default=100)
    p_brk.add_argument("--out-json", default="", help="Optional output JSON path")

    p_mcp = sub.add_parser("mcp", help="Run Model Context Protocol (MCP) server over stdio or Streamable HTTP")
    p_mcp.add_argument("--http", metavar="PORT", type=int, default=None, help="Serve Streamable HTTP MCP on host:PORT")
    p_mcp.add_argument("--host", default="127.0.0.1", help="Bind host for --http mode")
    p_mcp.add_argument("--list-tools", action="store_true", help="Print MCP tool schemas as JSON and exit")

    args = parser.parse_args(argv)
    if args.cmd == "mcp":
        mcp_argv: list[str] = []
        if args.list_tools:
            mcp_argv.append("--list-tools")
        if args.http is not None:
            mcp_argv.extend(["--http", str(args.http), "--host", args.host])
        return mcp_main(mcp_argv)

    if args.cmd == "patent":
        res = analyze_patent_live(args.patent_id, doe_margin=args.doe_margin)
    else:
        res = run_f08_breakout_engine(
            max_targets=args.max_targets,
            horizon_days=args.horizon_days,
            doe_margin=args.doe_margin,
            openfda_limit=args.openfda_limit,
        )

    raw = json.dumps(res, indent=2, ensure_ascii=False, default=str)
    if args.out_json:
        Path(args.out_json).write_text(raw + "\n", encoding="utf-8")
    else:
        print(raw)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
