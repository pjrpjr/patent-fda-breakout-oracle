"""Offline verification tests for patent_intel and the zero-dep MCP server."""

from __future__ import annotations

import io
import json
import unittest

from patent_fda_breakout.mcp_server import handle_jsonrpc_message, serve_stdio
from patent_fda_breakout.patent_intel import decode_fda_exclusivity_code, extract_patent_intelligence

_SAMPLE_INTEL_HTML = """
<html><head><title>US7858662B2 - Medicament</title></head><body>
<time itemprop="priorityDate" datetime="2001-11-19">2001-11-19</time>
<time itemprop="filingDate" datetime="2002-11-18">2002-11-18</time>
<time itemprop="publicationDate" datetime="2010-12-28">2010-12-28</time>
<time itemprop="expiration" datetime="2026-10-02">2026-10-02</time>
<dt>Family has litigation <meta itemprop="hasLitigation" content="true" bool></dt>
<dd><a href="https://patents.darts-ip.com/?patent=US7858662" itemprop="litigationLink">lit</a></dd>
<ul itemprop="classifications">
  <li itemprop="classifications"><span itemprop="Code">A61K31/353</span><span itemprop="Description">Heterocyclic compounds</span></li>
</ul>
<section itemprop="family">
  <h2>ID=26010614</h2>
  <table><tbody>
    <tr itemprop="applications">
      <td><span itemprop="applicationNumber">US10/495,889</span><span itemprop="ifiStatus">Expired - Lifetime</span><a href="/patent/US7858662B2/en"><span itemprop="representativePublication">US7858662B2</span></a></td>
      <td itemprop="priorityDate">2001-11-19</td><td itemprop="filingDate">2002-11-18</td><td itemprop="title">Medicament</td>
    </tr>
    <tr itemprop="applications">
      <td><span itemprop="applicationNumber">EP02787481A</span><span itemprop="ifiStatus">Expired</span><a href="/patent/EP1446128B1/en"><span itemprop="representativePublication">EP1446128B1</span></a></td>
      <td itemprop="priorityDate">2001-11-19</td><td itemprop="filingDate">2002-11-18</td><td itemprop="title">Medicament</td>
    </tr>
  </tbody></table>
</section>
<table><tbody>
  <tr itemprop="forwardReferencesOrig">
    <td><span itemprop="publicationNumber">US8476319B2</span></td>
    <td itemprop="priorityDate">2005-03-10</td><td itemprop="publicationDate">2013-07-02</td>
    <td><span itemprop="assigneeOriginal">3M Innovative</span></td><td itemprop="title">Method</td>
  </tr>
  <tr itemprop="backwardReferencesOrig">
    <td><span itemprop="publicationNumber">US4002775A</span></td>
    <td itemprop="priorityDate">1973-07-09</td><td itemprop="publicationDate">1977-01-11</td>
    <td><span itemprop="assigneeOriginal">Kabara</span></td><td itemprop="title">Fatty acids</td>
  </tr>
  <tr itemprop="detailedNonPatentLiterature"><td>Ref 1</td></tr>
  <tr itemprop="legalEvents">
    <td><time itemprop="date" datetime="2026-10-02">2026-10-02</time></td>
    <td itemprop="code">EXP</td><td itemprop="title">Expected expiration</td>
  </tr>
</tbody></table>
<section itemprop="claims">
  <div class="claim" num="1">
    <div class="claim-text">1. A composition comprising: (a) epicatechol gallate at a concentration from 2% to 10% (w/w); and (b) a hydrophobic carrier.</div>
  </div>
</section>
</body></html>
"""


class TestPatentIntelAndMcp(unittest.TestCase):
    def test_extract_patent_intelligence_and_exclusivity_decoder(self) -> None:
        intel = extract_patent_intelligence(_SAMPLE_INTEL_HTML, "US7858662B2")
        self.assertEqual(intel["family_id"], "26010614")
        self.assertEqual(intel["adjusted_expiration_date"], "2026-10-02")
        self.assertTrue(intel["has_litigation"])
        self.assertEqual(intel["family_jurisdictions"], ["EP", "US"])
        self.assertEqual(intel["global_family_count"], 2)
        self.assertEqual(intel["forward_citations_count"], 1)
        self.assertEqual(intel["backward_citations_count"], 1)
        self.assertEqual(intel["non_patent_literature_count"], 1)
        self.assertEqual(intel["legal_events_count"], 1)
        self.assertEqual(intel["cpc_classifications"][0]["code"], "A61K31/353")

        ode = decode_fda_exclusivity_code("ODE-548")
        self.assertEqual(ode["category"], "ODE")
        nce = decode_fda_exclusivity_code("NCE")
        self.assertEqual(nce["category"], "NCE")

    def test_mcp_jsonrpc_and_offline_tools(self) -> None:
        init = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        assert init is not None
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")

        tools = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert tools is not None
        names = [t["name"] for t in tools["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "analyze_patent_design_around",
                "scan_fda_orange_book_cliffs",
                "verify_custom_embodiment_fto",
                "generate_505b2_breakout_dossier",
            ],
        )

        fto = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "verify_custom_embodiment_fto",
                    "arguments": {
                        "patent_id": "US7858662B2",
                        "claims_html": _SAMPLE_INTEL_HTML,
                        "params": {"epicatechol_gallate_pct_ww": 1.2},
                        "elements": {"hydrophobic_carrier": True},
                    },
                },
            }
        )
        assert fto is not None
        fto_body = json.loads(fto["result"]["content"][0]["text"])
        self.assertTrue(fto_body["verification"]["non_infringing"])
        self.assertTrue(fto_body["verification"]["positive_control_caught"])

        dossier = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "generate_505b2_breakout_dossier",
                    "arguments": {
                        "patent_id": "US7858662B2",
                        "exclusivity_code": "ODE-548",
                        "offline_claims_html": _SAMPLE_INTEL_HTML,
                    },
                },
            }
        )
        assert dossier is not None
        d_body = json.loads(dossier["result"]["content"][0]["text"])
        self.assertTrue(d_body["ok"])
        self.assertEqual(d_body["exclusivity_decoded"]["category"], "ODE")
        self.assertEqual(d_body["commercial_rails"]["tier2_505b2_sealed_dossier_usd"], 2.5)

    def test_stdio_content_length_and_newline_framing(self) -> None:
        req = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")
        framed_in = io.BytesIO(f"Content-Length: {len(req)}\r\n\r\n".encode("ascii") + req)
        framed_out = io.BytesIO()
        self.assertEqual(serve_stdio(framed_in, framed_out), 0)
        raw = framed_out.getvalue()
        self.assertIn(b"Content-Length:", raw)
        self.assertIn(b'"id":9', raw)


if __name__ == "__main__":
    unittest.main()
