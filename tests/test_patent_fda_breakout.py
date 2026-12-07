"""Deterministic & offline formal verification tests for patent-fda-breakout-oracle."""

from __future__ import annotations

from fractions import Fraction
import unittest

from patent_fda_breakout import (
    LEGAL_DISCLAIMER,
    __version__,
    normalize_patent_id,
    parse_google_patents_html,
    synthesize_design_arounds,
    verify_non_infringement,
)

_SAMPLE_PATENT_HTML = """
<html><head><title>US9999999B2 - Controlled Release Composition</title></head><body>
<section itemprop="claims">
  <div class="claim" num="1">
    <div class="claim-text">1. A pharmaceutical composition comprising:
      (a) an active compound at a concentration from 2% to 10% (w/w);
      (b) a lipophilic carrier matrix; and
      (c) a thermal stabilizer at a concentration of at least 5% (w/w).
    </div>
  </div>
  <div class="claim" num="2">
    <div class="claim-text">2. The pharmaceutical composition of claim 1, further comprising a permeation enhancer.</div>
  </div>
</section>
</body></html>
"""


class TestPatentFdaBreakoutOracle(unittest.TestCase):
    def test_version_and_legal_disclaimer(self) -> None:
        self.assertEqual(__version__, "1.1.0")
        self.assertTrue(LEGAL_DISCLAIMER["not_legal_advice"])
        self.assertTrue(LEGAL_DISCLAIMER["requires_patent_counsel_fto"])

    def test_normalize_patent_id(self) -> None:
        self.assertEqual(normalize_patent_id("us 8387612 b2"), "US8387612B2")
        self.assertEqual(normalize_patent_id("EP-1000000-B1"), "EP1000000B1")

    def test_exact_fraction_hitting_set_and_positive_control(self) -> None:
        parsed = parse_google_patents_html(_SAMPLE_PATENT_HTML, "US9999999B2")
        self.assertGreaterEqual(len(parsed["claims"]), 2)
        synth = synthesize_design_arounds(parsed, doe_margin=Fraction(1, 4), max_alternatives=3)
        self.assertGreaterEqual(len(synth["alternatives"]), 1)
        alt = synth["alternatives"][0]
        ver = verify_non_infringement(
            parsed,
            alt["embodiment_spec"],
            synth.get("positive_control_infringing_spec"),
        )
        self.assertTrue(ver["non_infringing"])
        self.assertEqual(ver["infringed_claims"], [])
        self.assertTrue(ver["monotonicity_verified"])
        if synth.get("positive_control_infringing_spec") is not None:
            self.assertTrue(ver["positive_control_caught"])


if __name__ == "__main__":
    unittest.main()
