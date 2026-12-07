# patent-fda-breakout-oracle

Zero-dependency Python 3 standard-library engine that fuses:
1. **Live USPTO & EPO Patent Claim Parsing** (including nested dependent-claim DAGs, `"comprising"` vs `"consisting of"` transitional phrases, Markush groups, and EPO two-part `"characterized in that"` claims),
2. **Exact-`Fraction` All-Elements Minimal Hitting-Set Design-Around Synthesis** (with configurable Doctrine-of-Equivalents safety buffers, default `>=25%`, plus mandatory positive-control infringement verification & monotonicity checks), and
3. **Live FDA Orange Book 3-Table Join + openFDA Drugs@FDA Competition Gap Detection** (`2,417` active Rx NDAs, `809` sole-source NDAs, `144` patent cliffs, statutory exclusivity guards).

- **Live Zero-Backend Interactive Explorer**: https://pjrpjr.github.io/patent-fda-breakout-oracle/
- **Live 24×7 Base Mainnet USDC x402 API (`$0.15 / sealed dossier`)**: https://store-v2.206.189.67.53.sslip.io/card/patent_fda_breakout_oracle_live

## Install

```bash
pip install git+https://github.com/pjrpjr/patent-fda-breakout-oracle.git@v1.0.0
```

## CLI Quickstart

```bash
# 1. Analyze a live USPTO or EPO patent and synthesize >=25% DOE non-infringing design-arounds
patent-fda-oracle patent --patent-id US8387612B2 --doe-margin 0.25

# 2. Run the live FDA Orange Book sole-source cliff + USPTO claim design-around breakout engine
patent-fda-oracle breakout --max-targets 5 --horizon-days 1095 --doe-margin 0.25
```

## Live Base Mainnet USDC x402 API (Ed25519 + FreeTSA RFC 3161 Sealed)

```bash
curl -sS -X POST https://store-v2.206.189.67.53.sslip.io/use/patent_fda_breakout_oracle_live \
  -H "Content-Type: application/json" \
  -d '{"inputs":{"mode":"patent_design_around","patent_id":"US8387612B2","doe_margin":0.25,"include_tsa":true}}'
```

## Legal Disclaimer

Automated computational regulatory and claim-element mapping toolkit only. Does **NOT** constitute legal advice or a formal Freedom-to-Operate (FTO) opinion. Always consult registered patent counsel and FDA regulatory specialists prior to any Paragraph IV, 505(b)(2), or ANDA 505(j) filing.
