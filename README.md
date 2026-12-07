# patent-fda-breakout-oracle

[![CI](https://github.com/pjrpjr/patent-fda-breakout-oracle/actions/workflows/ci.yml/badge.svg)](https://github.com/pjrpjr/patent-fda-breakout-oracle/actions/workflows/ci.yml)
[![Glama MCP](https://glama.ai/mcp/servers/pjrpjr/patent-fda-breakout-oracle/badges/score.svg)](https://glama.ai/mcp/servers/pjrpjr/patent-fda-breakout-oracle)

Zero-dependency pure Python 3 standard-library engine and Model Context Protocol (MCP) server that fuses:

1. **Live USPTO & EPO Patent Claim Parsing + Global Family & Citation Graph**: Dependent-claim DAGs, `"comprising"` vs `"consisting of"` transitional rules, Markush/EPO `"characterized in that"` claims, global patent family (`US`/`EP`/`WO`/`DE`/`JP`/`CN`/`KR`), forward/backward citations, legal events, and litigation signals.
2. **Exact-`Fraction` All-Elements Minimal Hitting-Set Design-Around Synthesis**: Synthesizes `>=25%` Doctrine-of-Equivalents safety corridors with mandatory positive-control infringement verification and monotonicity proofs.
3. **Live FDA Orange Book 3-Table Join + openFDA Competition Gap Detection**: Joins `products.txt`, `patent.txt`, and `exclusivity.txt` (`2,417` active Rx NDAs, `809` sole-source NDAs, `144` upcoming patent cliffs), decoding `NCE` / `ODE` / `PED` / `GAIN` / `CGT` statutory exclusivity guards to separate open 505(b)(2)/ANDA targets (`ADASUVE`, `VEREGEN`, `OMEGAVEN`, `SIGNIFOR`, `VIBATIV`) from exclusivity-gated targets (`DOPTELET` `ODE-548`).

- **Live Portal**: https://pjrpjr.github.io/patent-fda-breakout-oracle/
- **Tier-1 Live x402 API ($0.15/probe)**: https://store-v2.206.189.67.53.sslip.io/card/patent_fda_breakout_oracle_live
- **Tier-2 Complete 505(b)(2) Sealed Dossier ($2.50/dossier)**: https://store-v2.206.189.67.53.sslip.io/card/patent_fda_505b2_breakout_dossier_live
- **Enterprise Custom Watchlists ($1,500-$5,000)**: [Open Enterprise Watchlist Inquiry](https://github.com/pjrpjr/patent-fda-breakout-oracle/issues/new?template=enterprise-watchlist.yml) or email `w5gbs570gu+patentfda@agentmail.to`

## Install & MCP Quickstart

```bash
# Run zero-dependency MCP server directly via uvx
uvx --from git+https://github.com/pjrpjr/patent-fda-breakout-oracle patent-fda-mcp

# Or install CLI + MCP server
pip install git+https://github.com/pjrpjr/patent-fda-breakout-oracle.git@v1.1.1
```

### Claude Desktop / Cursor / Codex (`mcpServers`)

```json
{
  "mcpServers": {
    "patent-fda-breakout": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/pjrpjr/patent-fda-breakout-oracle",
        "patent-fda-mcp"
      ]
    }
  }
}
```

### Exposed MCP Tools (`patent-fda-mcp`)

| Tool | Description |
| :--- | :--- |
| `analyze_patent_design_around` | Live USPTO/EPO claim DAG + exact-`Fraction` minimal hitting-set design-around + global family/citations |
| `scan_fda_orange_book_cliffs` | Live FDA Orange Book 3-table join + openFDA sole-source gap + statutory exclusivity decoder |
| `verify_custom_embodiment_fto` | All-Elements Rule formal verification of custom formulation/device specs (live or air-gapped HTML) |
| `generate_505b2_breakout_dossier` | Combined 505(b)(2) / Paragraph IV executive brief + x402 Ed25519/RFC-3161/Merkle upgrade spec |

### Glama MCP Server Listing & Online Inspector

Inspect tools, quality metrics, and run interactive browser tests via [Glama MCP Server Directory (`pjrpjr/patent-fda-breakout-oracle`)](https://glama.ai/mcp/servers/pjrpjr/patent-fda-breakout-oracle) or Official MCP Registry (`io.github.pjrpjr/patent-fda-breakout-oracle`):

- Browse all 4 MCP tool schemas and license/quality score directly on [Glama](https://glama.ai/mcp/servers/pjrpjr/patent-fda-breakout-oracle)
- Test tools interactively in the browser with [Glama MCP Inspector](https://glama.ai/mcp/inspector) before local installation

## CLI Usage

```bash
# Single patent design-around + global family & citations
patent-fda-oracle patent --patent-id US8387612B2 --doe-margin 0.25

# Live FDA Orange Book sole-source cliff breakout scan
patent-fda-oracle breakout --max-targets 5 --horizon-days 1095 --doe-margin 0.25

# Streamable HTTP MCP endpoint
patent-fda-oracle mcp --http 8080
```

## Live Base Mainnet USDC x402 API (Ed25519 + RFC-3161 Sealed)

```bash
curl -sS -X POST https://store-v2.206.189.67.53.sslip.io/use/patent_fda_breakout_oracle_live \
  -H "Content-Type: application/json" \
  -d '{"inputs":{"mode":"patent_design_around","patent_id":"US8387612B2","doe_margin":0.25,"include_tsa":true}}'
```

## Legal Disclaimer

Automated computational regulatory and claim-element mapping toolkit only. Does **NOT** constitute legal advice or a formal Freedom-to-Operate (FTO) opinion. Always consult registered patent counsel and FDA regulatory specialists prior to any Paragraph IV, 505(b)(2), or ANDA 505(j) filing.
