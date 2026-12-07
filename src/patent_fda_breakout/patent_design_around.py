#!/usr/bin/env python3
"""
Card 07: Giant Patent Wall Legitimate Design-Around Corridor Excavator.

Pure Python 3 stdlib formal patent claim parser, design-around synthesizer,
and independent All-Elements Rule non-infringement verifier using live
USPTO & EPO public patent claims fetched via `foundry.net_utils.fetch_text`.

Core pipeline:
  1. Live USPTO/EPO claim ingestion from Google Patents (`load-source="patent-office"`),
     handling both USPTO nested `<div class="claim-text">` / `<div class="claim-dependent">`
     and EPO `<li class="claim">` / `<li class="claim-dependent">` DOM layouts.
  2. Conjunctive claim decomposition into `structural_element` boolean predicates
     and exact `fractions.Fraction` `numeric_range` predicates, plus claim transition
     openness (`comprising`, `characterized in that`, `consisting essentially of`,
     `consisting of`).
  3. Exact branch-and-bound minimum hitting-set solver over all independent claims,
     synthesizing formal design-around specifications with >= 25% DOE rational
     safety margins outside claimed numeric intervals, closed-transition material
     additions, or structural omissions/substitutions, alongside a positive-control
     infringing embodiment.
  4. Independent All-Elements Rule verifier checking every independent and dependent
     claim, enforcing dependent-claim monotonicity, proving non-vacuity via positive
     control, and emitting canonical SHA-256 receipts.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Mapping, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from patent_fda_breakout.net_utils import fetch_text
from patent_fda_breakout.patent_intel import extract_patent_intelligence

CARD_ID = "CARD_07_PATENT_DESIGN_AROUND"
DEFAULT_PATENT_IDS: tuple[str, ...] = ("US8387612B2", "US7858662B2", "EP1000000B1")
GOOGLE_PATENTS_URL_TEMPLATE = "https://patents.google.com/patent/{patent_id}/en"
DEFAULT_HEADERS: dict[str, str] = {"User-Agent": "Mozilla/5.0"}

_HTML_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_NUM_PATTERN = r"(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"

_UNIT_PATTERN = (
    r"(?:"
    r"%\s*\(\s*[wv]\s*/\s*[wv]\s*\)"
    r"|wt\s*%"
    r"|%"
    r"|percent(?:age)?"
    r"|°\s*[CFK]\.?"
    r"|degrees?\s*(?:C|F|K|Celsius|Fahrenheit)"
    r"|inches|inch|in\.?"
    r"|millimeters?|mm|centimeters?|cm|micrometers?|µm|um|nanometers?|nm|meters?|m\b"
    r"|milliseconds?|ms|seconds?|sec|s\b|minutes?|min|hours?|hrs?|h\b"
    r"|kilograms?|kg|milligrams?|mg|grams?|g\b|milliliters?|ml|liters?|l\b"
    r"|kpa|mpa|pa|psi|bar|atm"
    r"|ghz|mhz|khz|hz"
    r"|kv|mv|v\b|ma|a\b|kw|mw|w\b|ohms?"
    r"|by\s+weight|parts"
    r")"
)

_UNIT_NORM_MAP: dict[str, str] = {
    "inch": "inches",
    "inches": "inches",
    "in": "inches",
    "in.": "inches",
    "%": "pct",
    "percent": "pct",
    "percentage": "pct",
    "wt%": "pct_wt",
    "by weight": "pct_wt",
    "second": "seconds",
    "seconds": "seconds",
    "sec": "seconds",
    "s": "seconds",
    "millisecond": "ms",
    "milliseconds": "ms",
    "ms": "ms",
    "minute": "minutes",
    "minutes": "minutes",
    "min": "minutes",
    "hour": "hours",
    "hours": "hours",
    "hr": "hours",
    "hrs": "hours",
    "°c": "c",
    "° c": "c",
    "°c.": "c",
    "° c.": "c",
    "°f": "f",
    "° f": "f",
    "°f.": "f",
    "° f.": "f",
}

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "be",
        "been",
        "being",
        "has",
        "have",
        "having",
        "had",
        "wherein",
        "whereby",
        "thereof",
        "therein",
        "thereto",
        "said",
        "such",
        "least",
        "most",
        "more",
        "less",
        "no",
        "not",
        "than",
        "range",
        "within",
        "between",
        "greater",
        "about",
        "approximately",
        "one",
        "two",
        "comprises",
        "comprising",
        "includes",
        "including",
        "configured",
        "adapted",
        "capable",
        "amount",
        "value",
        "operating",
        "maintaining",
        "keeping",
        "holding",
        "setting",
        "reaching",
        "providing",
        "feeding",
        "supplying",
        "applying",
    }
)


def _canonical_json(obj: Any) -> str:
    return json.dumps(serialize_for_json(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def serialize_for_json(obj: Any) -> Any:
    """Recursively convert Fraction and other Python objects to deterministic JSON-safe types."""
    if isinstance(obj, Fraction):
        return {
            "rational": f"{obj.numerator}/{obj.denominator}" if obj.denominator != 1 else str(obj.numerator),
            "float": round(float(obj), 8),
        }
    if isinstance(obj, Mapping):
        return {str(k): serialize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [serialize_for_json(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(serialize_for_json(v) for v in obj)
    return obj


def _atomic_write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(serialize_for_json(payload), indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_card07_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _to_fraction(value: Any) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise ValueError(f"Boolean is not a numeric value: {value!r}")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(str(value))
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            raise ValueError("Empty numeric string")
        return Fraction(cleaned)
    if isinstance(value, Mapping) and "rational" in value:
        return Fraction(str(value["rational"]))
    raise ValueError(f"Unsupported numeric value: {value!r}")


def normalize_patent_id(raw_id: str) -> str:
    """Normalize USPTO/EPO patent identifier strings into canonical publication IDs."""
    if not isinstance(raw_id, str):
        raise ValueError(f"patent_id must be a string, got {type(raw_id).__name__}")
    cleaned = raw_id.strip()
    cleaned = re.sub(r"\*PED\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[\s\-*]+", "", cleaned).upper()
    if not cleaned:
        raise ValueError("Patent ID cannot be empty")
    if re.fullmatch(r"\d+", cleaned):
        cleaned = f"US{cleaned}"
    elif re.fullmatch(r"(?:RE|PP|D)\d+[A-Z0-9]*", cleaned):
        cleaned = f"US{cleaned}"
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]+", cleaned):
        raise ValueError(f"Malformed patent ID: {raw_id!r} -> {cleaned!r}")
    return cleaned


def _detect_office(patent_id: str) -> str:
    if patent_id.startswith("US"):
        return "USPTO"
    if patent_id.startswith("EP"):
        return "EPO"
    return "OTHER"


def fetch_patent_html(patent_id: str, timeout: int = 25) -> str:
    """Fetch live published patent HTML from Google Patents via foundry.net_utils."""
    norm_id = normalize_patent_id(patent_id)
    url = GOOGLE_PATENTS_URL_TEMPLATE.format(patent_id=norm_id)
    html_text = fetch_text(url, headers=DEFAULT_HEADERS, timeout=timeout)
    if not html_text or len(html_text) < 200:
        raise RuntimeError(f"Empty or truncated patent HTML received from {url}")
    return html_text


def _extract_claim_dependencies(
    text: str,
    claim_number: int,
    ref_ids: Sequence[str],
    in_dependent_wrapper: bool,
    has_claim_ref: bool,
) -> tuple[bool, list[int]]:
    deps: set[int] = set()
    for ref in ref_ids:
        m = re.search(r"(\d+)$", ref.strip())
        if m:
            num = int(m.group(1))
            if 1 <= num < claim_number:
                deps.add(num)

    # Match explicit claim references like "claim 1", "claim 1 or 2", "claims 1-3", "claim 4, 5, 6 or 7"
    for m in re.finditer(
        r"\bclaims?\s+(\d+(?:\s*(?:,|or|and|-|–|to|through)\s*\d+)*)",
        text,
        flags=re.IGNORECASE,
    ):
        expr = m.group(1)
        # Expand ranges like "1-3" or "1 to 3"
        for rm in re.finditer(r"(\d+)\s*(?:-|–|to|through)\s*(\d+)", expr, flags=re.IGNORECASE):
            start_n = int(rm.group(1))
            end_n = int(rm.group(2))
            if start_n <= end_n:
                for n in range(start_n, end_n + 1):
                    if 1 <= n < claim_number:
                        deps.add(n)
        for nm in re.finditer(r"\d+", expr):
            n = int(nm.group(0))
            if 1 <= n < claim_number:
                deps.add(n)

    if re.search(
        r"\b(?:any\s+(?:of\s+the\s+)?(?:foregoing|preceding|previous)\s+claims?|"
        r"any\s+one\s+of\s+the\s+(?:foregoing|preceding|previous)\s+claims?)\b",
        text,
        flags=re.IGNORECASE,
    ):
        for n in range(1, claim_number):
            deps.add(n)
    elif re.search(r"\bthe\s+(?:preceding|previous)\s+claim\b", text, flags=re.IGNORECASE) and claim_number > 1:
        deps.add(claim_number - 1)

    dep_regex_hit = bool(
        re.search(
            r"\bclaim(?:s)?\s+\d+|\baccording\s+to\b|\bas\s+claimed\s+in\b|\bthe\b[^.;]{1,60}\bof\s+claim\b",
            text,
            flags=re.IGNORECASE,
        )
    )
    is_dependent = bool(in_dependent_wrapper or has_claim_ref or deps or dep_regex_hit)
    return is_dependent, sorted(deps)


class _GooglePatentsHTMLParser(HTMLParser):
    """HTMLParser extracting Google Patents metadata and nested USPTO/EPO claims."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.dc_title: str = ""
        self.fallback_title: str = ""
        self.publication_number: str = ""
        self.assignees: list[str] = []
        self.contributors: list[str] = []
        self.claims: list[dict[str, Any]] = []

        self._stack: list[tuple[str, set[str], dict[str, str]]] = []
        self._claims_section_depth: int = 0
        self._current_claim: Optional[dict[str, Any]] = None
        self._capture_dd: Optional[str] = None
        self._dd_parts: list[str] = []
        self._dd_depth: int = 0
        self._in_title_tag: bool = False
        self._title_parts: list[str] = []
        self._claims_load_source: str = ""

    @property
    def title(self) -> str:
        return self.dc_title or self.fallback_title

    def _has_ancestor_class(self, class_name: str) -> bool:
        return any(class_name in classes for _, classes, _ in self._stack)

    def _inside_claims_section(self) -> bool:
        return self._claims_section_depth > 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())

        if tag_l == "meta":
            name = attr_map.get("name", "").lower()
            content = " ".join(attr_map.get("content", "").split())
            if name == "dc.title" and content and not self.dc_title:
                self.dc_title = content
            elif name == "dc.contributor" and content:
                scheme = attr_map.get("scheme", "").lower()
                if scheme == "assignee":
                    if content not in self.assignees:
                        self.assignees.append(content)
                elif content not in self.contributors:
                    self.contributors.append(content)
            return

        if tag_l in _HTML_VOID_TAGS:
            if tag_l == "br" and self._current_claim is not None:
                self._current_claim["text_parts"].append(" ")
            return

        # Track section itemprop="claims"
        if tag_l == "section":
            if attr_map.get("itemprop", "").lower() == "claims" or self._claims_section_depth > 0:
                self._claims_section_depth += 1

        if tag_l == "title" and not self.fallback_title:
            self._in_title_tag = True
            self._title_parts = []

        # Track <dd itemprop="publicationNumber"> and <dd itemprop="assigneeOriginal">
        if tag_l == "dd" and self._capture_dd is None:
            itemprop = attr_map.get("itemprop", "")
            if itemprop in ("publicationNumber", "assigneeOriginal"):
                self._capture_dd = itemprop
                self._dd_parts = []
                self._dd_depth = len(self._stack) + 1

        # Track load-source="patent-office" inside claims section
        if self._inside_claims_section() and attr_map.get("load-source"):
            self._claims_load_source = attr_map["load-source"]

        # Detect claim node inside <section itemprop="claims"> via `num` attribute
        num_attr = attr_map.get("num", "").strip()
        if (
            self._inside_claims_section()
            and self._current_claim is None
            and num_attr
            and num_attr.isdigit()
        ):
            claim_num = int(num_attr)
            in_dep = self._has_ancestor_class("claim-dependent") or ("claim-dependent" in classes)
            self._current_claim = {
                "claim_number": claim_num,
                "depth": len(self._stack) + 1,
                "in_dependent_wrapper": in_dep,
                "has_claim_ref": False,
                "ref_ids": [],
                "text_parts": [],
                "claim_text_depth": 0,
                "load_source": attr_map.get("load-source") or self._claims_load_source,
            }

        self._stack.append((tag_l, classes, attr_map))

        if self._current_claim is not None:
            if "claim-text" in classes:
                self._current_claim["claim_text_depth"] += 1
                self._current_claim["text_parts"].append(" ")
            if tag_l == "claim-ref":
                self._current_claim["has_claim_ref"] = True
                idref = attr_map.get("idref", "").strip()
                if idref:
                    self._current_claim["ref_ids"].append(idref)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in _HTML_VOID_TAGS:
            return

        if tag_l == "title" and self._in_title_tag:
            self._in_title_tag = False
            fallback_title = " ".join("".join(self._title_parts).split())
            if fallback_title and not self.fallback_title:
                self.fallback_title = fallback_title

        # Pop matching tag cleanly (handles mild HTML quirks safely)
        pop_idx = -1
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag_l:
                pop_idx = idx
                break
        if pop_idx == -1:
            return

        while len(self._stack) > pop_idx:
            popped_tag, popped_classes, _ = self._stack.pop()
            current_depth_after_pop = len(self._stack)

            if self._capture_dd is not None and current_depth_after_pop < self._dd_depth:
                val = " ".join("".join(self._dd_parts).split())
                if val:
                    if self._capture_dd == "publicationNumber" and not self.publication_number:
                        self.publication_number = val
                    elif self._capture_dd == "assigneeOriginal" and val not in self.assignees:
                        self.assignees.append(val)
                self._capture_dd = None
                self._dd_parts = []

            if self._current_claim is not None:
                if "claim-text" in popped_classes and self._current_claim["claim_text_depth"] > 0:
                    self._current_claim["claim_text_depth"] -= 1
                    self._current_claim["text_parts"].append(" ")
                if current_depth_after_pop < self._current_claim["depth"]:
                    self._finalize_current_claim()

            if popped_tag == "section" and self._claims_section_depth > 0:
                self._claims_section_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title_tag:
            self._title_parts.append(data)
        if self._capture_dd is not None:
            self._dd_parts.append(data)
        if self._current_claim is not None:
            # Avoid script/style noise if any
            if self._stack and self._stack[-1][0] in ("script", "style"):
                return
            self._current_claim["text_parts"].append(data)

    def _finalize_current_claim(self) -> None:
        c = self._current_claim
        self._current_claim = None
        if not c:
            return
        text = " ".join("".join(c["text_parts"]).split()).strip()
        if not text:
            return
        claim_num = int(c["claim_number"])
        is_dep, deps = _extract_claim_dependencies(
            text=text,
            claim_number=claim_num,
            ref_ids=c["ref_ids"],
            in_dependent_wrapper=bool(c["in_dependent_wrapper"]),
            has_claim_ref=bool(c["has_claim_ref"]),
        )
        self.claims.append(
            {
                "claim_number": claim_num,
                "text": text,
                "is_dependent": is_dep,
                "depends_on": deps,
                "load_source": c.get("load_source", ""),
            }
        )


def parse_google_patents_html(html_text: str, patent_id: str) -> dict[str, Any]:
    """Parse Google Patents HTML into structured metadata and USPTO/EPO claims."""
    if not isinstance(html_text, str) or not html_text.strip():
        raise ValueError("html_text must be a non-empty string")
    norm_id = normalize_patent_id(patent_id)
    parser = _GooglePatentsHTMLParser()
    parser.feed(html_text)
    parser.close()
    if parser._current_claim is not None:
        parser._finalize_current_claim()

    if not parser.claims:
        raise ValueError(f"No claims found in Google Patents HTML for {norm_id}")

    # Deduplicate by claim_number preserving order if duplicate blocks ever appear
    seen_nums: set[int] = set()
    claims: list[dict[str, Any]] = []
    for cl in parser.claims:
        num = cl["claim_number"]
        if num not in seen_nums:
            seen_nums.add(num)
            claims.append(cl)
    claims.sort(key=lambda c: c["claim_number"])

    assignee = "; ".join(parser.assignees) if parser.assignees else (
        parser.contributors[0] if parser.contributors else ""
    )
    pub_num = normalize_patent_id(parser.publication_number) if parser.publication_number else norm_id

    return {
        "patent_id": norm_id,
        "office": _detect_office(norm_id),
        "title": parser.title,
        "publication_number": pub_num,
        "assignee": assignee,
        "claims": claims,
    }


def _detect_transition(text: str) -> dict[str, Any]:
    lowered = text.lower()
    if re.search(r"(?<!group\s)\bconsisting\s+essentially\s+of\b", lowered):
        return {
            "transition": "consisting essentially of",
            "closed": False,
            "semi_closed": True,
            "open": False,
        }
    if re.search(r"(?<!group\s)\b(?:consisting|consists)\s+of\b", lowered):
        return {
            "transition": "consisting of",
            "closed": True,
            "semi_closed": False,
            "open": False,
        }
    if re.search(r"\bcharacteri[sz]ed\s+in\s+that\b", lowered):
        return {
            "transition": "characterized in that",
            "closed": False,
            "semi_closed": False,
            "open": True,
        }
    m = re.search(r"\b(comprising|comprises|including|includes)\b", lowered)
    if m:
        phrase = "comprising" if m.group(1).startswith("compris") else "including"
        return {
            "transition": phrase,
            "closed": False,
            "semi_closed": False,
            "open": True,
        }
    return {
        "transition": "unspecified",
        "closed": False,
        "semi_closed": False,
        "open": True,
    }


def _normalize_unit(raw_unit: str) -> str:
    u = " ".join(raw_unit.strip().lower().split())
    u = u.rstrip(".")
    if re.search(r"%\s*\(\s*w\s*/\s*w\s*\)", u):
        return "% (w/w)"
    if re.search(r"%\s*\(\s*v\s*/\s*v\s*\)", u):
        return "% (v/v)"
    return _UNIT_NORM_MAP.get(u, u)


def _unit_slug(unit: str) -> str:
    u = unit.lower().strip()
    if u == "% (w/w)":
        return "pct_ww"
    if u == "% (v/v)":
        return "pct_vv"
    if u in ("%", "pct"):
        return "pct"
    slug = re.sub(r"[^a-z0-9]+", "_", u).strip("_")
    return slug or "unit"


def _slugify(text: str, max_words: int = 5) -> str:
    cleaned = re.sub(r"[−–—]", "-", text.lower())
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    words = [w for w in cleaned.split() if w and w not in _STOPWORDS]
    if not words:
        words = [w for w in cleaned.split() if w]
    return "_".join(words[:max_words]) or "feature"


def _derive_param_key(element_text: str, start: int, end: int, unit: str) -> str:
    suffix = element_text[end:]
    m_suf = re.match(
        r"\s*(?:of\s+(?:said\s+)?(?:the\s+)?|by\s+weight\s+of\s+)([A-Za-z0-9()−\-+,.\s]{2,50})",
        suffix,
        flags=re.IGNORECASE,
    )
    noun_slug = ""
    if m_suf:
        frag = re.split(r"[,;.]|\band\b|\bor\b|\bwherein\b|\bcomprising\b", m_suf.group(1), maxsplit=1)[0]
        # Avoid meaningless filler like "said area" when a clearer noun follows
        candidate = _slugify(frag, max_words=4)
        if candidate and candidate not in ("area", "weight", "mixture", "layer", "portion"):
            noun_slug = candidate

    if not noun_slug:
        prefix = element_text[:start]
        # Take closest clause fragment after punctuation or conjunction
        prefix_frag = re.split(r"[,;:]|\bwherein\b|\bthat\b|\band\b|\bhaving\b", prefix, flags=re.IGNORECASE)[-1]
        noun_slug = _slugify(prefix_frag, max_words=4)
        if noun_slug == "feature":
            noun_slug = _slugify(prefix, max_words=4)

    u_slug = _unit_slug(unit)
    if noun_slug.endswith(f"_{u_slug}"):
        return noun_slug
    return f"{noun_slug}_{u_slug}"


def _parse_num_str(raw: str) -> Fraction:
    return Fraction(raw.strip().replace(",", ""))


def _extract_numeric_predicates(
    element_text: str,
    claim_number: int,
    elem_idx: int,
    used_keys: dict[str, int],
) -> list[dict[str, Any]]:
    predicates: list[dict[str, Any]] = []
    occupied_spans: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied_spans)

    def _register(
        s: int,
        e: int,
        low: Optional[Fraction],
        high: Optional[Fraction],
        low_inc: bool,
        high_inc: bool,
        unit: str,
    ) -> None:
        occupied_spans.append((s, e))
        norm_unit = _normalize_unit(unit)
        base_key = _derive_param_key(element_text, s, e, norm_unit)
        count = used_keys.get(base_key, 0) + 1
        used_keys[base_key] = count
        param_key = base_key if count == 1 else f"{base_key}_{count}"
        pred_id = f"c{claim_number}_e{elem_idx}_num_{len(predicates) + 1}"
        predicates.append(
            {
                "kind": "numeric_range",
                "predicate_id": pred_id,
                "param_key": param_key,
                "low": low,
                "high": high,
                "low_inclusive": low_inc,
                "high_inclusive": high_inc,
                "unit": norm_unit,
                "source_text": element_text[s:e].strip(),
            }
        )

    # 1. Explicit two-sided ranges: "between X and Y [unit]", "in the range of X to Y [unit]", "from X to Y [unit]"
    range_kw_re = re.compile(
        rf"(?:\bbetween\s+|(?:\bin\s+the\s+range\s+of|\bfrom)\s+)"
        rf"({_NUM_PATTERN})\s*(?:{_UNIT_PATTERN})?\s*(?:to|and|-|–|—)\s*"
        rf"({_NUM_PATTERN})\s*({_UNIT_PATTERN})?",
        flags=re.IGNORECASE,
    )
    for m in range_kw_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        low_v = _parse_num_str(m.group(1))
        high_v = _parse_num_str(m.group(2))
        if low_v > high_v:
            continue
        unit = m.group(3) or "unitless"
        _register(m.start(), m.end(), low_v, high_v, True, True, unit)

    # 2. Compact numeric ranges with required unit: "0.001 to 0.020 inches", "4-15% (w/w)", "50° C. to 100° C."
    range_unit_re = re.compile(
        rf"(?<![A-Za-z0-9.])({_NUM_PATTERN})\s*(?:{_UNIT_PATTERN})?\s*(?:to|-|–|—)\s*"
        rf"({_NUM_PATTERN})\s*({_UNIT_PATTERN})",
        flags=re.IGNORECASE,
    )
    for m in range_unit_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        low_v = _parse_num_str(m.group(1))
        high_v = _parse_num_str(m.group(2))
        if low_v > high_v:
            continue
        _register(m.start(), m.end(), low_v, high_v, True, True, m.group(3))

    # 3. Compound inclusive bounds first ("no more than", "not more than", "no less than", "not less than", "at least", "at most", "up to", "minimum of", "maximum of")
    compound_bound_re = re.compile(
        rf"\b(at\s+least|not\s+less\s+than|no\s+less\s+than|minimum\s+of|"
        rf"no\s+more\s+than|not\s+more\s+than|at\s+most|up\s+to|maximum\s+of|within)\s+"
        rf"({_NUM_PATTERN})\s*({_UNIT_PATTERN})?",
        flags=re.IGNORECASE,
    )
    for m in compound_bound_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        op = m.group(1).lower()
        val = _parse_num_str(m.group(2))
        unit = m.group(3) or "unitless"
        if "within" in op:
            _register(m.start(), m.end(), Fraction(0), val, True, True, unit)
        elif any(tok in op for tok in ("at least", "less than", "minimum")):
            _register(m.start(), m.end(), val, None, True, False, unit)
        else:
            _register(m.start(), m.end(), None, val, False, True, unit)

    # 4. Lower-bounded inequalities: "greater than 5%", "more than 5%", ">= 10 mm"
    lower_re = re.compile(
        rf"(?:\b(?<!no\s)(?<!not\s)(greater\s+than|more\s+than|above|exceeding)\s+|(>=|>)\s*)"
        rf"({_NUM_PATTERN})\s*({_UNIT_PATTERN})?",
        flags=re.IGNORECASE,
    )
    for m in lower_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        op = (m.group(1) or m.group(2) or "").lower()
        inc = op == ">="
        low_v = _parse_num_str(m.group(3))
        unit = m.group(4) or "unitless"
        _register(m.start(), m.end(), low_v, None, inc, False, unit)

    # 5. Upper-bounded strict/symbolic inequalities: "less than 5 mm", "below 5 mm", "<= 5%"
    upper_re = re.compile(
        rf"(?:\b(?<!no\s)(?<!not\s)(less\s+than|below|under)\s+|(<=|<)\s*)"
        rf"({_NUM_PATTERN})\s*({_UNIT_PATTERN})?",
        flags=re.IGNORECASE,
    )
    for m in upper_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        op = (m.group(1) or m.group(2) or "").lower()
        inc = op == "<="
        high_v = _parse_num_str(m.group(3))
        unit = m.group(4) or "unitless"
        _register(m.start(), m.end(), None, high_v, False, inc, unit)

    # 5. Exact point specifications with explicit units: "35% (w/w) of isopropyl myristate"
    point_re = re.compile(
        rf"(?<![A-Za-z0-9.])({_NUM_PATTERN})\s*({_UNIT_PATTERN})",
        flags=re.IGNORECASE,
    )
    for m in point_re.finditer(element_text):
        if _overlaps(m.start(), m.end()):
            continue
        val = _parse_num_str(m.group(1))
        _register(m.start(), m.end(), val, val, True, True, m.group(2))

    return predicates


def _split_claim_clauses(body_text: str) -> list[str]:
    # Normalize leading claim number like "1. "
    stripped = re.sub(r"^\s*\d+\.\s*", "", body_text).strip()
    if not stripped:
        return []

    # Step 1: split on EPO "characterized in that" and "wherein"
    stage1 = re.split(
        r"\b(?:characteri[sz]ed\s+in\s+that|wherein)\b",
        stripped,
        flags=re.IGNORECASE,
    )

    # Step 2: split each chunk on semicolons and lettered/roman list markers like "a) ", "(b) ", "(ii) "
    clauses: list[str] = []
    marker_re = re.compile(
        r"(?:^|\s)(?:\([a-z]{1,3}\)|[a-z]\)|\([ivxlcdm]+\)|[ivxlcdm]+\))\s+",
        flags=re.IGNORECASE,
    )
    for chunk in stage1:
        for semi in chunk.split(";"):
            sub_parts = marker_re.split(semi)
            for part in sub_parts:
                cleaned = " ".join(part.split()).strip(" ,:.")
                if len(cleaned) >= 12:
                    clauses.append(cleaned)

    # Step 3: refine long open-list clauses on ", and " / ", " if they don't already break cleanly
    refined: list[str] = []
    for cl in clauses:
        # If a single long clause enumerates multiple comma-separated apparatus elements (> 140 chars),
        # split conservatively on ", " only when each piece is substantial (>= 20 chars) and not a parenthetical.
        if len(cl) > 160 and ", " in cl:
            parts = [p.strip(" ,.") for p in re.split(r",\s+(?:and\s+)?", cl)]
            if all(len(p) >= 18 for p in parts):
                refined.extend(parts)
                continue
        refined.append(cl)

    if not refined and len(stripped) >= 12:
        refined.append(stripped)
    return refined


def decompose_claim(claim: Mapping[str, Any]) -> dict[str, Any]:
    """Decompose a patent claim into transition openness and conjunctive atomic predicates."""
    claim_number = int(claim["claim_number"])
    text = str(claim["text"]).strip()
    if not text:
        raise ValueError(f"Claim {claim_number} has empty text")

    trans_info = _detect_transition(text)
    clauses = _split_claim_clauses(text)

    used_param_keys: dict[str, int] = {}
    used_elem_keys: dict[str, int] = {}
    elements: list[dict[str, Any]] = []
    all_predicates: list[dict[str, Any]] = []

    for idx, clause_text in enumerate(clauses, start=1):
        num_preds = _extract_numeric_predicates(clause_text, claim_number, idx, used_param_keys)
        preds: list[dict[str, Any]] = list(num_preds)
        if not preds:
            base_ekey = _slugify(clause_text, max_words=5)
            cnt = used_elem_keys.get(base_ekey, 0) + 1
            used_elem_keys[base_ekey] = cnt
            ekey = base_ekey if cnt == 1 else f"{base_ekey}_{cnt}"
            preds.append(
                {
                    "kind": "structural_element",
                    "predicate_id": f"c{claim_number}_e{idx}_struct",
                    "element_key": ekey,
                    "required": True,
                    "description": clause_text,
                }
            )
        elements.append(
            {
                "element_id": f"c{claim_number}_e{idx}",
                "text": clause_text,
                "predicates": preds,
            }
        )
        all_predicates.extend(preds)

    return {
        "claim_number": claim_number,
        "text": text,
        "is_dependent": bool(claim.get("is_dependent", False)),
        "depends_on": sorted({int(x) for x in claim.get("depends_on", []) if int(x) < claim_number}),
        **trans_info,
        "elements": elements,
        "predicates": all_predicates,
    }


def _check_numeric_predicate(pred: Mapping[str, Any], params: Mapping[str, Any]) -> tuple[bool, str]:
    key = str(pred["param_key"])
    if key not in params or params[key] is None:
        return False, f"missing_param:{key}"
    val = _to_fraction(params[key])
    low = pred.get("low")
    high = pred.get("high")
    low_inc = bool(pred.get("low_inclusive", True))
    high_inc = bool(pred.get("high_inclusive", True))
    if low is not None:
        low_f = _to_fraction(low)
        if (val < low_f) if low_inc else (val <= low_f):
            return False, f"below_lower_bound({val}<{'=' if not low_inc else ''}{low_f})"
    if high is not None:
        high_f = _to_fraction(high)
        if (val > high_f) if high_inc else (val >= high_f):
            return False, f"above_upper_bound({val}>{ '=' if not high_inc else ''}{high_f})"
    return True, "satisfied"


def evaluate_claim(
    claim_model: Mapping[str, Any],
    embodiment_spec: Mapping[str, Any],
    all_claim_models: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    *,
    _visited: Optional[set[int]] = None,
) -> dict[str, Any]:
    """Evaluate a claim against an embodiment under the All-Elements Rule."""
    if isinstance(all_claim_models, Mapping):
        claim_map: dict[int, Mapping[str, Any]] = {int(k): v for k, v in all_claim_models.items()}
    else:
        claim_map = {int(c["claim_number"]): c for c in all_claim_models}

    claim_num = int(claim_model["claim_number"])
    visited = set(_visited or set())
    if claim_num in visited:
        raise ValueError(f"Circular dependency detected at claim {claim_num}")
    visited.add(claim_num)

    is_dep = bool(claim_model.get("is_dependent", False))
    depends_on = [int(x) for x in claim_model.get("depends_on", [])]

    ancestor_failed: list[int] = []
    if is_dep:
        for parent_num in depends_on:
            parent = claim_map.get(parent_num)
            if parent is None:
                ancestor_failed.append(parent_num)
                continue
            parent_eval = evaluate_claim(parent, embodiment_spec, claim_map, _visited=visited)
            if not parent_eval["infringed"]:
                ancestor_failed.append(parent_num)

    if ancestor_failed:
        return {
            "claim_number": claim_num,
            "is_dependent": is_dep,
            "depends_on": depends_on,
            "infringed": False,
            "satisfied_predicates": [],
            "broken_predicates": [
                {"kind": "ancestor_claim", "failed_ancestors": ancestor_failed}
            ],
            "ancestor_failed": ancestor_failed,
        }

    broken: list[dict[str, Any]] = []
    satisfied: list[str] = []

    if claim_model.get("closed") and embodiment_spec.get("added_material_elements"):
        broken.append(
            {
                "kind": "closed_transition",
                "transition": claim_model.get("transition", "consisting of"),
                "added_material_elements": list(embodiment_spec.get("added_material_elements", [])),
            }
        )

    params = embodiment_spec.get("params", {}) or {}
    elements = embodiment_spec.get("elements", {}) or {}

    for pred in claim_model.get("predicates", []):
        kind = pred.get("kind")
        pid = str(pred.get("predicate_id", ""))
        if kind == "numeric_range":
            ok, reason = _check_numeric_predicate(pred, params)
            if ok:
                satisfied.append(pid)
            else:
                broken.append(
                    {
                        "kind": "numeric_range",
                        "predicate_id": pid,
                        "param_key": pred["param_key"],
                        "reason": reason,
                        "observed": params.get(pred["param_key"]),
                        "low": pred.get("low"),
                        "high": pred.get("high"),
                        "unit": pred.get("unit", ""),
                    }
                )
        elif kind == "structural_element":
            ekey = str(pred["element_key"])
            if elements.get(ekey) is True:
                satisfied.append(pid)
            else:
                broken.append(
                    {
                        "kind": "structural_element",
                        "predicate_id": pid,
                        "element_key": ekey,
                        "reason": "omitted_or_substituted",
                        "description": pred.get("description", ""),
                    }
                )

    return {
        "claim_number": claim_num,
        "is_dependent": is_dep,
        "depends_on": depends_on,
        "infringed": len(broken) == 0,
        "satisfied_predicates": satisfied,
        "broken_predicates": broken,
        "ancestor_failed": [],
    }


def _collect_claim_actions(claim_model: Mapping[str, Any]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for pred in claim_model.get("predicates", []):
        if pred["kind"] == "numeric_range":
            aid = f"num:{pred['param_key']}"
            if aid not in seen_ids:
                seen_ids.add(aid)
                actions.append(
                    {
                        "action_id": aid,
                        "kind": "numeric_range",
                        "priority": 1,
                        "param_key": pred["param_key"],
                        "predicate": pred,
                    }
                )
    if claim_model.get("closed"):
        aid = "closed:added_material_elements"
        if aid not in seen_ids:
            seen_ids.add(aid)
            actions.append(
                {
                    "action_id": aid,
                    "kind": "closed_addition",
                    "priority": 2,
                    "transition": claim_model.get("transition", "consisting of"),
                }
            )
    for pred in claim_model.get("predicates", []):
        if pred["kind"] == "structural_element":
            aid = f"struct:{pred['element_key']}"
            if aid not in seen_ids:
                seen_ids.add(aid)
                actions.append(
                    {
                        "action_id": aid,
                        "kind": "structural_element",
                        "priority": 3,
                        "element_key": pred["element_key"],
                        "predicate": pred,
                    }
                )
    return actions


def solve_minimal_hitting_sets(
    independent_claim_models: Sequence[Mapping[str, Any]],
    max_solutions: int = 5,
) -> list[list[dict[str, Any]]]:
    """
    Exact iterative-deepening branch-and-bound minimum hitting set solver.

    Finds inclusion-minimal hitting sets ordered by (cardinality, disruption_priority),
    prioritizing numeric-interval negations (priority 1), then closed-transition
    additions (priority 2), then structural omissions/substitutions (priority 3).
    """
    if not independent_claim_models:
        return []

    claim_list = list(independent_claim_models)
    num_claims = len(claim_list)
    action_catalog: dict[str, dict[str, Any]] = {}
    action_covers: dict[str, int] = {}
    claim_actions: list[list[str]] = []

    for c_idx, cm in enumerate(claim_list):
        acts = _collect_claim_actions(cm)
        if not acts:
            raise ValueError(f"Independent claim {cm.get('claim_number')} has no breakable limitations")
        act_ids: list[str] = []
        for act in acts:
            aid = act["action_id"]
            if aid not in action_catalog:
                action_catalog[aid] = act
                action_covers[aid] = 0
            action_covers[aid] |= 1 << c_idx
            act_ids.append(aid)
        # Sort per-claim actions by (priority, -coverage, action_id)
        act_ids.sort(key=lambda a: (action_catalog[a]["priority"], a))
        claim_actions.append(act_ids)

    full_mask = (1 << num_claims) - 1
    max_cover = max((bin(mask).count("1") for mask in action_covers.values()), default=1)
    solutions: list[tuple[int, tuple[str, ...]]] = []
    seen_sets: set[frozenset[str]] = set()

    def _is_inclusion_minimal(chosen: list[str]) -> bool:
        for i in range(len(chosen)):
            without = 0
            for j, aid in enumerate(chosen):
                if i != j:
                    without |= action_covers[aid]
            if without == full_mask:
                return False
        return True

    def _search(covered_mask: int, chosen: list[str], budget: int) -> None:
        if covered_mask == full_mask:
            fset = frozenset(chosen)
            if fset not in seen_sets and _is_inclusion_minimal(chosen):
                seen_sets.add(fset)
                cost = sum(action_catalog[a]["priority"] for a in chosen)
                solutions.append((cost, tuple(sorted(chosen))))
            return
        if budget == 0:
            return
        uncovered_count = bin(full_mask ^ covered_mask).count("1")
        if uncovered_count > budget * max_cover:
            return

        # Pick the uncovered claim with the fewest candidate actions (MRV heuristic)
        best_c_idx = -1
        best_candidates: list[str] = []
        for c_idx in range(num_claims):
            if not (covered_mask & (1 << c_idx)):
                cands = [a for a in claim_actions[c_idx] if a not in chosen]
                if not cands:
                    return
                if best_c_idx == -1 or len(cands) < len(best_candidates):
                    best_c_idx = c_idx
                    best_candidates = cands

        # Order candidates by lowest disruption priority, then highest new coverage
        best_candidates.sort(
            key=lambda a: (
                action_catalog[a]["priority"],
                -bin((full_mask ^ covered_mask) & action_covers[a]).count("1"),
                a,
            )
        )
        for aid in best_candidates:
            chosen.append(aid)
            _search(covered_mask | action_covers[aid], chosen, budget - 1)
            chosen.pop()
            if len(solutions) >= max_solutions * 4:
                return

    for target_k in range(1, num_claims + 1):
        _search(0, [], target_k)
        if len(solutions) >= max_solutions:
            break

    solutions.sort(key=lambda item: (len(item[1]), item[0], item[1]))
    trimmed = solutions[:max_solutions]
    return [[dict(action_catalog[aid]) for aid in aid_tuple] for _, aid_tuple in trimmed]


def _pick_interior_value(pred: Mapping[str, Any]) -> Fraction:
    low = pred.get("low")
    high = pred.get("high")
    low_inc = bool(pred.get("low_inclusive", True))
    high_inc = bool(pred.get("high_inclusive", True))

    if low is not None and high is not None:
        low_f = _to_fraction(low)
        high_f = _to_fraction(high)
        if low_f == high_f:
            if not (low_inc and high_inc):
                raise ValueError(f"Empty interval for {pred.get('param_key')}: {low_f}..{high_f}")
            return low_f
        return (low_f + high_f) / 2
    if low is not None:
        low_f = _to_fraction(low)
        if low_inc:
            return low_f
        step = max(Fraction(1, 10), abs(low_f) * Fraction(1, 10))
        return low_f + step
    if high is not None:
        high_f = _to_fraction(high)
        if high_inc:
            return high_f
        step = max(Fraction(1, 10), abs(high_f) * Fraction(1, 10))
        return high_f - step
    return Fraction(1)


def _compute_doe_excursion(
    preds_for_key: Sequence[Mapping[str, Any]],
    doe_margin: Fraction,
) -> dict[str, Any]:
    unit = str(preds_for_key[0].get("unit", ""))
    is_pct = "%" in unit or unit == "pct" or unit.startswith("pct")

    all_have_high = all(p.get("high") is not None for p in preds_for_key)
    all_have_pos_low = all(p.get("low") is not None and _to_fraction(p["low"]) > 0 for p in preds_for_key)

    up_candidate: Optional[dict[str, Any]] = None
    if all_have_high:
        max_high = max(_to_fraction(p["high"]) for p in preds_for_key)
        if max_high > 0:
            threshold = max_high * (Fraction(1) + doe_margin)
            # Strict > max_high * (1 + doe_margin)
            bump = max(Fraction(1, 100), max_high * Fraction(1, 100))
            val = threshold + bump
            up_candidate = {
                "direction": "above_upper",
                "value": val,
                "boundary": max_high,
                "threshold_with_margin": threshold,
                "witness_gap": val - max_high,
                "relative_margin": (val - max_high) / max_high,
                "physically_valid_pct": (not is_pct) or (val <= Fraction(100)),
            }
        elif max_high == 0:
            val = Fraction(1)
            up_candidate = {
                "direction": "above_upper",
                "value": val,
                "boundary": Fraction(0),
                "threshold_with_margin": Fraction(0),
                "witness_gap": Fraction(1),
                "relative_margin": Fraction(1),
                "physically_valid_pct": True,
            }

    down_candidate: Optional[dict[str, Any]] = None
    if all_have_pos_low and doe_margin < Fraction(1):
        min_low = min(_to_fraction(p["low"]) for p in preds_for_key)
        threshold = min_low * (Fraction(1) - doe_margin)
        # Strict 0 < val < min_low * (1 - doe_margin)
        val = threshold * Fraction(9, 10)
        if val > 0:
            down_candidate = {
                "direction": "below_lower",
                "value": val,
                "boundary": min_low,
                "threshold_with_margin": threshold,
                "witness_gap": min_low - val,
                "relative_margin": (min_low - val) / min_low,
                "physically_valid_pct": True,
            }

    if up_candidate and down_candidate:
        if is_pct and not up_candidate["physically_valid_pct"]:
            return down_candidate
        # Prefer lower excursion when upper bound is open-ended in another claim or close to 100%
        return down_candidate if down_candidate["witness_gap"] <= up_candidate["witness_gap"] else up_candidate
    if up_candidate:
        return up_candidate
    if down_candidate:
        return down_candidate

    # Fallback if mixed unbounded bounds (e.g. one claim has >= 200, another <= 100): go negative or above max finite bound
    finite_highs = [_to_fraction(p["high"]) for p in preds_for_key if p.get("high") is not None]
    finite_lows = [_to_fraction(p["low"]) for p in preds_for_key if p.get("low") is not None]
    if finite_lows and all(l <= 0 for l in finite_lows) and not finite_highs:
        val = min(finite_lows) - Fraction(1)
        return {
            "direction": "below_lower",
            "value": val,
            "boundary": min(finite_lows),
            "threshold_with_margin": min(finite_lows),
            "witness_gap": min(finite_lows) - val,
            "relative_margin": doe_margin,
        }
    max_val = max(finite_highs + finite_lows, default=Fraction(1))
    val = max_val * (Fraction(1) + doe_margin) + Fraction(1)
    return {
        "direction": "above_upper",
        "value": val,
        "boundary": max_val,
        "threshold_with_margin": max_val * (Fraction(1) + doe_margin),
        "witness_gap": val - max_val,
        "relative_margin": doe_margin,
    }


def _build_positive_control(independent_claims: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a concrete embodiment satisfying every limitation of independent claim 1."""
    target = independent_claims[0]
    params: dict[str, Fraction] = {}
    elements: dict[str, bool] = {}

    for pred in target.get("predicates", []):
        if pred["kind"] == "numeric_range":
            pkey = pred["param_key"]
            if pkey not in params:
                params[pkey] = _pick_interior_value(pred)
        elif pred["kind"] == "structural_element":
            elements[pred["element_key"]] = True

    # Populate remaining independent claims' parameters/elements only if they don't conflict
    for cm in independent_claims[1:]:
        for pred in cm.get("predicates", []):
            if pred["kind"] == "numeric_range":
                pkey = pred["param_key"]
                if pkey not in params:
                    params[pkey] = _pick_interior_value(pred)
            elif pred["kind"] == "structural_element":
                ekey = pred["element_key"]
                if ekey not in elements:
                    elements[ekey] = True

    return {
        "label": f"positive_control_claim_{target['claim_number']}",
        "params": params,
        "elements": elements,
        "added_material_elements": [],
    }


def synthesize_design_arounds(
    parsed_patent: Mapping[str, Any],
    doe_margin: Fraction | float = Fraction(1, 4),
    max_alternatives: int = 3,
) -> dict[str, Any]:
    """Synthesize minimal hitting-set design-arounds with DOE safety margins."""
    margin_f = _to_fraction(doe_margin)
    if margin_f <= 0:
        raise ValueError(f"doe_margin must be > 0, got {doe_margin!r}")

    claims = parsed_patent.get("claims", [])
    if not claims:
        raise ValueError("parsed_patent contains no claims")

    claim_models = {c["claim_number"]: decompose_claim(c) for c in claims}
    independent_claims = [cm for cm in claim_models.values() if not cm["is_dependent"]]
    if not independent_claims:
        raise ValueError("No independent claims found in patent")

    positive_control = _build_positive_control(independent_claims)
    hitting_sets = solve_minimal_hitting_sets(independent_claims, max_solutions=max(max_alternatives, 5))

    # Index numeric predicates across all independent claims by param_key
    preds_by_param: dict[str, list[dict[str, Any]]] = {}
    for cm in independent_claims:
        for pred in cm.get("predicates", []):
            if pred["kind"] == "numeric_range":
                preds_by_param.setdefault(pred["param_key"], []).append(pred)

    alternatives: list[dict[str, Any]] = []
    for alt_idx, hs in enumerate(hitting_sets[:max_alternatives], start=1):
        alt_params = dict(positive_control["params"])
        alt_elements = dict(positive_control["elements"])
        alt_added: list[str] = []
        modifications: list[dict[str, Any]] = []

        for act in hs:
            kind = act["kind"]
            if kind == "numeric_range":
                pkey = act["param_key"]
                excursion = _compute_doe_excursion(preds_by_param[pkey], margin_f)
                alt_params[pkey] = excursion["value"]
                modifications.append(
                    {
                        "strategy": "numeric_doe_excursion",
                        "param_key": pkey,
                        "unit": preds_by_param[pkey][0].get("unit", ""),
                        "direction": excursion["direction"],
                        "claimed_boundary": excursion["boundary"],
                        "doe_margin": margin_f,
                        "design_around_value": excursion["value"],
                        "witness_gap": excursion["witness_gap"],
                        "relative_margin": excursion["relative_margin"],
                    }
                )
            elif kind == "closed_addition":
                added_item = "unclaimed_functional_stabilizer_modifier"
                alt_added.append(added_item)
                modifications.append(
                    {
                        "strategy": "closed_transition_addition",
                        "transition": act.get("transition", "consisting of"),
                        "added_material_elements": [added_item],
                    }
                )
            elif kind == "structural_element":
                ekey = act["element_key"]
                alt_elements[ekey] = False
                modifications.append(
                    {
                        "strategy": "structural_omission_substitution",
                        "element_key": ekey,
                        "required_element_present": False,
                        "substitution_note": (
                            f"Omit '{ekey}' and replace with functionally decoupled non-equivalent alternative"
                        ),
                    }
                )

        alternatives.append(
            {
                "alternative_id": f"ALT_{alt_idx}",
                "hitting_set_size": len(hs),
                "modifications": modifications,
                "embodiment_spec": {
                    "label": f"{parsed_patent.get('patent_id', 'PATENT')}_design_around_{alt_idx}",
                    "params": alt_params,
                    "elements": alt_elements,
                    "added_material_elements": alt_added,
                },
            }
        )

    return {
        "patent_id": parsed_patent.get("patent_id", ""),
        "doe_margin": margin_f,
        "independent_claims_count": len(independent_claims),
        "positive_control_infringing_spec": positive_control,
        "alternatives": alternatives,
    }


def verify_non_infringement(
    parsed_patent: Mapping[str, Any],
    candidate_spec: Mapping[str, Any],
    positive_control_spec: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """
    Independently verify non-infringement across ALL independent and dependent claims.

    Enforces dependent-claim monotonicity (no dependent claim may evaluate True
    when any ancestor is False) and optionally verifies positive-control infringement.
    """
    claims = parsed_patent.get("claims", [])
    if not claims:
        raise ValueError("parsed_patent contains no claims")

    claim_models = {c["claim_number"]: decompose_claim(c) for c in claims}

    eval_by_num: dict[int, dict[str, Any]] = {}
    infringed_claims: list[int] = []
    broken_proof: list[dict[str, Any]] = []
    indep_count = 0
    dep_count = 0

    for cnum in sorted(claim_models):
        cm = claim_models[cnum]
        res = evaluate_claim(cm, candidate_spec, claim_models)
        eval_by_num[cnum] = res
        if cm["is_dependent"]:
            dep_count += 1
        else:
            indep_count += 1
        if res["infringed"]:
            infringed_claims.append(cnum)
        else:
            broken_proof.append(
                {
                    "claim_number": cnum,
                    "is_dependent": cm["is_dependent"],
                    "depends_on": cm["depends_on"],
                    "broken_predicates": res["broken_predicates"],
                }
            )

    # Verify dependent-claim monotonicity invariant
    monotonicity_verified = True
    for cnum, cm in claim_models.items():
        if cm["is_dependent"] and eval_by_num[cnum]["infringed"]:
            for anc in cm["depends_on"]:
                if anc not in eval_by_num or not eval_by_num[anc]["infringed"]:
                    monotonicity_verified = False

    positive_control_caught: Optional[bool] = None
    positive_control_infringed: list[int] = []
    if positive_control_spec is not None:
        pos_evals: dict[int, dict[str, Any]] = {}
        for cnum in sorted(claim_models):
            pos_res = evaluate_claim(claim_models[cnum], positive_control_spec, claim_models)
            pos_evals[cnum] = pos_res
            if pos_res["infringed"]:
                positive_control_infringed.append(cnum)
        for cnum, cm in claim_models.items():
            if cm["is_dependent"] and pos_evals[cnum]["infringed"]:
                for anc in cm["depends_on"]:
                    if anc not in pos_evals or not pos_evals[anc]["infringed"]:
                        monotonicity_verified = False
        positive_control_caught = len(positive_control_infringed) > 0

    non_infringing = (len(infringed_claims) == 0) and monotonicity_verified
    receipt_core = {
        "patent_id": parsed_patent.get("patent_id", ""),
        "non_infringing": non_infringing,
        "total_claims_checked": len(claim_models),
        "independent_claims_checked": indep_count,
        "dependent_claims_checked": dep_count,
        "infringed_claims": infringed_claims,
        "monotonicity_verified": monotonicity_verified,
        "positive_control_caught": positive_control_caught,
        "broken_limitations_proof": broken_proof,
    }
    return {
        **receipt_core,
        "receipt_sha256": _canonical_sha256(receipt_core),
    }


def analyze_patent_live(patent_id: str, doe_margin: float = 0.25) -> dict[str, Any]:
    """Fetch live USPTO/EPO patent claims, synthesize design-arounds, and verify non-infringement."""
    html_text = fetch_patent_html(patent_id)
    parsed = parse_google_patents_html(html_text, patent_id)
    synthesis = synthesize_design_arounds(
        parsed,
        doe_margin=Fraction(str(doe_margin)),
        max_alternatives=3,
    )
    pos_spec = synthesis["positive_control_infringing_spec"]
    alternatives = synthesis["alternatives"]
    if not alternatives:
        raise RuntimeError(f"No design-around alternatives synthesized for {parsed['patent_id']}")

    verified_alternatives: list[dict[str, Any]] = []
    for alt in alternatives:
        verif = verify_non_infringement(
            parsed,
            alt["embodiment_spec"],
            positive_control_spec=pos_spec,
        )
        verified_alternatives.append(
            {
                "alternative_id": alt["alternative_id"],
                "hitting_set_size": alt["hitting_set_size"],
                "modifications": serialize_for_json(alt["modifications"]),
                "embodiment_spec": serialize_for_json(alt["embodiment_spec"]),
                "verification": serialize_for_json(verif),
            }
        )

    primary_verif = verified_alternatives[0]["verification"]
    all_verified = all(
        v["verification"]["non_infringing"] and bool(v["verification"]["positive_control_caught"])
        for v in verified_alternatives
    )
    claims_parsed = len(parsed["claims"])
    indep_count = sum(1 for c in parsed["claims"] if not c["is_dependent"])
    dep_count = claims_parsed - indep_count

    intel = extract_patent_intelligence(html_text, parsed["patent_id"])
    core = {
        "ok": bool(
            all_verified
            and primary_verif["non_infringing"]
            and primary_verif["infringed_claims"] == []
            and primary_verif["positive_control_caught"] is True
        ),
        "patent_id": parsed["patent_id"],
        "office": parsed["office"],
        "title": parsed["title"],
        "publication_number": parsed["publication_number"],
        "assignee": parsed["assignee"],
        "claims_parsed": claims_parsed,
        "independent_claims_count": indep_count,
        "dependent_claims_count": dep_count,
        "non_infringing": primary_verif["non_infringing"],
        "infringed_claims": primary_verif["infringed_claims"],
        "monotonicity_verified": primary_verif["monotonicity_verified"],
        "positive_control_caught": primary_verif["positive_control_caught"],
        "all_alternatives_verified": all_verified,
        "doe_margin": doe_margin,
        "design_around_alternatives": verified_alternatives,
        "primary_verification": primary_verif,
        "patent_intelligence": intel,
    }
    return {
        **core,
        "receipt_sha256": _canonical_sha256(core),
    }


def run_patent_design_around_suite(
    patent_ids: Sequence[str] = DEFAULT_PATENT_IDS,
    doe_margin: float = 0.25,
) -> dict[str, Any]:
    """Run live USPTO & EPO design-around synthesis and formal verification across a patent suite."""
    t0 = time.monotonic()
    norm_ids = [normalize_patent_id(pid) for pid in patent_ids]
    if not norm_ids:
        raise ValueError("patent_ids must not be empty")

    if len(norm_ids) == 1:
        results = [analyze_patent_live(norm_ids[0], doe_margin=doe_margin)]
    else:
        with ThreadPoolExecutor(max_workers=min(3, len(norm_ids))) as pool:
            results = list(pool.map(lambda pid: analyze_patent_live(pid, doe_margin=doe_margin), norm_ids))

    offices_covered = sorted({str(r["office"]) for r in results})
    all_verified = all(bool(r["ok"]) and bool(r["non_infringing"]) for r in results)

    deterministic_core = {
        "ok": all_verified,
        "card_id": CARD_ID,
        "offices_covered": offices_covered,
        "patents_analyzed": len(results),
        "all_design_arounds_formally_verified": all_verified,
        "doe_margin": doe_margin,
        "results": results,
    }
    return {
        **deterministic_core,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.monotonic() - t0, 3),
        "receipt_sha256": _canonical_sha256(deterministic_core),
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Card 07: USPTO/EPO Patent Design-Around Synthesizer & Formal Non-Infringement Verifier"
    )
    parser.add_argument(
        "--patents",
        type=str,
        default=",".join(DEFAULT_PATENT_IDS),
        help="Comma-separated patent IDs (default: US8387612B2,US7858662B2,EP1000000B1)",
    )
    parser.add_argument(
        "--doe-margin",
        type=float,
        default=0.25,
        help="DOE rational safety margin outside claimed intervals (default: 0.25)",
    )
    parser.add_argument(
        "--out-json",
        type=str,
        default="",
        help="Optional output path for atomic UTF-8 JSON report",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    patent_ids = [p.strip() for p in args.patents.split(",") if p.strip()]
    result = run_patent_design_around_suite(patent_ids=patent_ids, doe_margin=args.doe_margin)
    if args.out_json:
        _atomic_write_json(args.out_json, result)
    sys.stdout.write(json.dumps(serialize_for_json(result), indent=2, ensure_ascii=False) + "\n")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
