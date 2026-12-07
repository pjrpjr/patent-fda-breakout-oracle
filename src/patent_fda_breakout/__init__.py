"""Zero-dependency USPTO/EPO Patent Claim Design-Around & FDA Orange Book Monopoly Breakout Engine."""

from __future__ import annotations

from patent_fda_breakout.breakout_engine import (
    LEGAL_DISCLAIMER,
    run_f08_breakout_engine,
)
from patent_fda_breakout.fda_orange_book import scan_orange_book_live
from patent_fda_breakout.patent_design_around import (
    analyze_patent_live,
    normalize_patent_id,
    parse_google_patents_html,
    synthesize_design_arounds,
    verify_non_infringement,
)
from patent_fda_breakout.patent_intel import (
    decode_fda_exclusivity_code,
    extract_patent_intelligence,
)

__version__ = "1.1.0"

__all__ = [
    "__version__",
    "LEGAL_DISCLAIMER",
    "analyze_patent_live",
    "decode_fda_exclusivity_code",
    "extract_patent_intelligence",
    "normalize_patent_id",
    "parse_google_patents_html",
    "run_f08_breakout_engine",
    "scan_orange_book_live",
    "synthesize_design_arounds",
    "verify_non_infringement",
]
