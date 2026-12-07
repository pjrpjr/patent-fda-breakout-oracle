"""Permanent CI visual & editorial taste guard (TG-008) for docs/index.html."""

from __future__ import annotations

import html.parser
from pathlib import Path
import re
import shutil
import subprocess
import unittest

PORTAL_PATH = Path(__file__).resolve().parents[1] / "docs" / "index.html"
FORBIDDEN_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
ZH_RE = re.compile(r"[\u4e00-\u9fff]+")
FORBIDDEN_JARGON_RE = re.compile(r"\b(?:ambition|wish90|foreman|mother_hatchery|card_f08)\b", re.I)


class _TagBalanceParser(html.parser.HTMLParser):
    VOID = {"meta", "link", "input", "br", "hr", "img", "path", "rect", "circle", "line"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tl = tag.lower()
        if tl not in self.VOID:
            self.stack.append(tl)

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        if tl in self.VOID:
            return
        if not self.stack or self.stack[-1] != tl:
            self.errors.append(f"mismatch:{tl}:stack={self.stack[-4:]}")
        else:
            self.stack.pop()


class TestPortalVisualTG008(unittest.TestCase):
    def test_portal_tokens_size_js_and_clean_english(self) -> None:
        raw = PORTAL_PATH.read_bytes()
        self.assertLess(len(raw), 50_000, f"docs/index.html ({len(raw)} bytes) must stay < 50 KB")
        doc = raw.decode("utf-8")

        for tok in ("#FBFBF8", "#F3F3EF", "#10110F", "#118453"):
            self.assertIn(tok, doc, f"Missing TG-008 palette token {tok}")

        self.assertEqual(FORBIDDEN_EMOJI_RE.findall(doc), [], "Forbidden raw UI emojis found")
        self.assertEqual(ZH_RE.findall(doc), [], "Chinese character leak in English-default portal")
        self.assertEqual(FORBIDDEN_JARGON_RE.findall(doc), [], "Internal fleet jargon leaked to public portal")

        low = doc.lower()
        self.assertNotIn("<script src=", low)
        self.assertNotIn('rel="stylesheet"', low)
        self.assertNotIn("@import", low)
        for cdn in ("fonts.googleapis.com", "cdn.jsdelivr.net", "unpkg.com"):
            self.assertNotIn(cdn, low)

        parser = _TagBalanceParser()
        parser.feed(doc)
        self.assertEqual(parser.errors, [], f"Unbalanced HTML tags: {parser.errors}")

        self.assertIn("constitute legal advice", doc)
        self.assertIn("enterprise-watchlist.yml", doc)

        node = shutil.which("node")
        if node:
            scripts = re.findall(r"<script>(.*?)</script>", doc, flags=re.S)
            self.assertGreaterEqual(len(scripts), 1)
            for idx, sc in enumerate(scripts):
                proc = subprocess.run([node, "--check", "-"], input=sc, text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, f"Script {idx} syntax error: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
