# Changelog

## v1.1.0 - 2026-12-07
- Added zero-dependency Model Context Protocol server (`patent-fda-mcp` / `patent-fda-oracle mcp`) supporting JSON-RPC 2.0 `stdio` (newline & `Content-Length`) and Streamable HTTP (`--http`).
- Added live Google Patents microdata extractor (`patent_intel.py`): global patent family (`US`/`EP`/`WO`/`DE`/`JP`/`CN`/`KR`), forward & backward citations, non-patent literature count, CPC codes, adjusted expiration dates, legal events, and litigation flags.
- Added FDA Orange Book statutory exclusivity code decoder (`NCE`, `ODE-*`, `PED`, `GAIN`, `CGT`, `NP`, `NS`, `I-*`).
- Upgraded `docs/index.html` to a `<50 KB` light-editorial (`#FBFBF8` / `#118453`) portal with live 2026-2028 Orange Book sole-source cliffs, interactive DOE margin calculator, 4-client MCP quickstart, Base Mainnet USDC x402 Tier-1 (`$0.15`) & Tier-2 (`$2.50`) endpoints, and Enterprise `$1,500-$5,000` watchlist intake.
- Added Official MCP Registry (`server.json` + OIDC workflow), Glama (`glama.json`), Smithery (`smithery.yaml`), GHCR multi-arch `Dockerfile`, and permanent TG-008 visual regression tests.

## v1.0.0 - 2026-12-07
- Initial MIT open-source release of `patent-fda-breakout-oracle`.
