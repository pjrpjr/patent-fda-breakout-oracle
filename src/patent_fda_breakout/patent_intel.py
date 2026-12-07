"""Live Google Patents global family, citation graph, legal events & FDA exclusivity decoder.

Pure Python 3 standard library. Extracts structured microdata from Google Patents HTML
(`itemprop="family"`, `forwardReferencesOrig`, `backwardReferencesOrig`, `legalEvents`,
`classifications`, `expiration`, `hasLitigation`) and decodes FDA Orange Book statutory
exclusivity codes (`NCE`, `ODE`, `PED`, `NP`, `NS`, `NDF`, `GAIN`, `CGT`).
"""

from __future__ import annotations

from html.parser import HTMLParser
import re
from typing import Any, Dict, List, Mapping, Optional

_EXCLUSIVITY_CODE_DESCRIPTIONS: Dict[str, str] = {
    "NCE": "New Chemical Entity (5-year statutory data exclusivity; 4 years before PIV NCE-1)",
    "NP": "New Product (3-year clinical investigation exclusivity)",
    "NS": "New Strength (3-year clinical exclusivity)",
    "NDF": "New Dosage Form (3-year clinical exclusivity)",
    "NR": "New Route of Administration (3-year clinical exclusivity)",
    "NC": "New Combination (3-year clinical exclusivity)",
    "NP*": "New Patient Population / Indication (3-year clinical exclusivity)",
    "PED": "Pediatric Exclusivity (+6 months added to existing patents and exclusivities)",
    "GAIN": "Generating Antibiotic Incentives Now (+5 years QIDP extension)",
    "CGT": "Competitive Generic Therapy (180-day exclusivity for first approved generic)",
    "PC": "Patent Challenge (180-day Paragraph IV first-to-file generic exclusivity)",
}


def decode_fda_exclusivity_code(code: Optional[str]) -> Dict[str, Any]:
    """Decode an FDA Orange Book exclusivity code into statutory category and blocking notes."""
    raw = (code or "").strip().upper()
    if not raw:
        return {"code": None, "category": "NONE", "description": "No active statutory exclusivity listed."}
    if raw in _EXCLUSIVITY_CODE_DESCRIPTIONS:
        return {"code": raw, "category": raw, "description": _EXCLUSIVITY_CODE_DESCRIPTIONS[raw]}
    if raw.startswith("ODE"):
        return {
            "code": raw,
            "category": "ODE",
            "description": "Orphan Drug Exclusivity (7-year statutory market exclusivity for orphan indication)",
        }
    if raw.startswith("I-"):
        return {
            "code": raw,
            "category": "NEW_INDICATION",
            "description": "New Clinical Indication Exclusivity (3-year Hatch-Waxman exclusivity)",
        }
    if raw.startswith("M-"):
        return {
            "code": raw,
            "category": "MISC_EXCLUSIVITY",
            "description": "Miscellaneous Clinical / Labeling Exclusivity (3-year statutory period)",
        }
    if raw.startswith("D-"):
        return {
            "code": raw,
            "category": "DOSING_REGIMEN",
            "description": "New Dosing Schedule / Regimen Exclusivity (3-year statutory period)",
        }
    if raw.startswith("RTO"):
        return {
            "code": raw,
            "category": "RTO",
            "description": "OTC Switch / Prescription-to-OTC Exclusivity",
        }
    return {
        "code": raw,
        "category": "STATUTORY_EXCLUSIVITY",
        "description": f"FDA statutory exclusivity code {raw}; verify scope before ANDA or 505(b)(2) filing.",
    }


def _clean(text: str) -> str:
    return " ".join(text.split()).strip()


class _PatentIntelParser(HTMLParser):
    """Extract family, forward/backward citations, legal events, CPCs, dates, and litigation flags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.priority_dates: List[str] = []
        self.filing_dates: List[str] = []
        self.publication_dates: List[str] = []
        self.expiration_dates: List[str] = []
        self.has_litigation: bool = False
        self.litigation_link: str = ""
        self.family_id: str = ""
        self.family_applications: List[Dict[str, str]] = []
        self.forward_citations: List[Dict[str, str]] = []
        self.backward_citations: List[Dict[str, str]] = []
        self.npl_count: int = 0
        self.legal_events: List[Dict[str, str]] = []
        self.cpc_codes: List[Dict[str, str]] = []

        self._stack: List[str] = []
        self._in_family_section: int = 0
        self._in_family_h2: bool = False
        self._family_h2_parts: List[str] = []

        self._row_mode: Optional[str] = None
        self._row_depth: int = 0
        self._row_data: Dict[str, Any] = {}
        self._capture_field: Optional[str] = None
        self._capture_depth: int = 0
        self._capture_parts: List[str] = []

        self._in_cpc_li: int = 0
        self._cpc_code: str = ""
        self._cpc_desc: str = ""
        self._in_top_date: Optional[str] = None
        self._top_date_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        tl = tag.lower()
        amap = {k.lower(): (v or "") for k, v in attrs}
        prop = amap.get("itemprop", "").strip()
        self._stack.append(tl)
        depth = len(self._stack)

        if tl == "meta" and prop == "hasLitigation":
            if amap.get("content", "").strip().lower() == "true":
                self.has_litigation = True
        elif tl == "a" and prop == "litigationLink":
            href = amap.get("href", "").strip()
            if href and not self.litigation_link:
                self.litigation_link = href

        if tl == "section" and prop == "family" and self._in_family_section == 0:
            self._in_family_section = depth
        if self._in_family_section and tl == "h2":
            self._in_family_h2 = True
            self._family_h2_parts = []

        if tl == "li" and prop == "classifications" and self._in_cpc_li == 0:
            self._in_cpc_li = depth
            self._cpc_code = ""
            self._cpc_desc = ""

        if tl == "tr" and self._row_mode is None:
            if prop in ("applications", "forwardReferencesOrig", "backwardReferencesOrig", "legalEvents"):
                self._row_mode = prop
                self._row_depth = depth
                self._row_data = {}
            elif prop == "detailedNonPatentLiterature":
                self.npl_count += 1

        if self._row_mode is not None:
            if prop in (
                "applicationNumber",
                "representativePublication",
                "publicationNumber",
                "priorityDate",
                "filingDate",
                "publicationDate",
                "ifiStatus",
                "assigneeOriginal",
                "title",
                "date",
                "code",
                "value",
            ):
                self._capture_field = prop
                self._capture_depth = depth
                self._capture_parts = []
                if prop in ("date", "priorityDate", "filingDate", "publicationDate") and amap.get("datetime"):
                    self._capture_parts.append(amap["datetime"])
        elif self._in_cpc_li and prop in ("Code", "Description"):
            self._capture_field = f"cpc_{prop}"
            self._capture_depth = depth
            self._capture_parts = []
        elif tl == "time" and prop in ("priorityDate", "filingDate", "publicationDate", "expiration"):
            dt_val = amap.get("datetime", "").strip()
            if dt_val:
                self._record_top_date(prop, dt_val)
            else:
                self._in_top_date = prop
                self._top_date_parts = []

    def _record_top_date(self, kind: str, value: str) -> None:
        v = _clean(value)
        if not v:
            return
        mapping = {
            "priorityDate": self.priority_dates,
            "filingDate": self.filing_dates,
            "publicationDate": self.publication_dates,
            "expiration": self.expiration_dates,
        }
        lst = mapping.get(kind)
        if lst is not None and v not in lst:
            lst.append(v)

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        if not self._stack:
            return
        # Pop carefully
        depth_before = len(self._stack)
        if self._stack[-1] == tl:
            self._stack.pop()
        else:
            for i in range(len(self._stack) - 1, -1, -1):
                if self._stack[i] == tl:
                    del self._stack[i:]
                    break
        depth_after = len(self._stack)

        if self._in_top_date and tl == "time":
            self._record_top_date(self._in_top_date, "".join(self._top_date_parts))
            self._in_top_date = None
            self._top_date_parts = []

        if self._in_family_h2 and tl == "h2":
            h2_txt = _clean("".join(self._family_h2_parts))
            m = re.search(r"\bID=(\d+)", h2_txt)
            if m and not self.family_id:
                self.family_id = m.group(1)
            self._in_family_h2 = False

        if self._capture_field is not None and depth_after < self._capture_depth:
            val = _clean("".join(self._capture_parts))
            if self._capture_field == "cpc_Code":
                self._cpc_code = val
            elif self._capture_field == "cpc_Description":
                self._cpc_desc = val
            elif self._row_mode is not None and val:
                if self._capture_field not in self._row_data:
                    self._row_data[self._capture_field] = val
            self._capture_field = None
            self._capture_parts = []

        if self._in_cpc_li and depth_before == self._in_cpc_li and tl == "li":
            if self._cpc_code and len(self._cpc_code) >= 4:
                if not any(c["code"] == self._cpc_code for c in self.cpc_codes):
                    self.cpc_codes.append({"code": self._cpc_code, "description": self._cpc_desc})
            self._in_cpc_li = 0

        if self._row_mode is not None and depth_after < self._row_depth:
            self._finalize_row()
            self._row_mode = None

        if self._in_family_section and depth_after < self._in_family_section:
            self._in_family_section = 0

    def handle_data(self, data: str) -> None:
        if self._in_family_h2:
            self._family_h2_parts.append(data)
        if self._in_top_date:
            self._top_date_parts.append(data)
        if self._capture_field is not None:
            if not (self._capture_field in ("date", "priorityDate", "filingDate", "publicationDate") and self._capture_parts):
                self._capture_parts.append(data)

    def _finalize_row(self) -> None:
        d = self._row_data
        mode = self._row_mode
        if mode == "applications":
            pub = d.get("representativePublication") or d.get("publicationNumber") or ""
            app = d.get("applicationNumber") or ""
            if pub or app:
                self.family_applications.append(
                    {
                        "application_number": app,
                        "publication_number": pub,
                        "status": d.get("ifiStatus", ""),
                        "priority_date": d.get("priorityDate", ""),
                        "filing_date": d.get("filingDate", ""),
                        "title": d.get("title", ""),
                    }
                )
        elif mode == "forwardReferencesOrig":
            pub = d.get("publicationNumber", "")
            if pub:
                self.forward_citations.append(
                    {
                        "publication_number": pub,
                        "priority_date": d.get("priorityDate", ""),
                        "publication_date": d.get("publicationDate", ""),
                        "assignee": d.get("assigneeOriginal", ""),
                        "title": d.get("title", ""),
                    }
                )
        elif mode == "backwardReferencesOrig":
            pub = d.get("publicationNumber", "")
            if pub:
                self.backward_citations.append(
                    {
                        "publication_number": pub,
                        "priority_date": d.get("priorityDate", ""),
                        "publication_date": d.get("publicationDate", ""),
                        "assignee": d.get("assigneeOriginal", ""),
                        "title": d.get("title", ""),
                    }
                )
        elif mode == "legalEvents":
            dt = d.get("date", "")
            title = d.get("title", "")
            if dt or title:
                self.legal_events.append(
                    {
                        "date": dt,
                        "code": d.get("code", ""),
                        "title": title,
                        "detail": d.get("value", ""),
                    }
                )


def extract_patent_intelligence(html_text: str, patent_id: str) -> Dict[str, Any]:
    """Parse global family, citations, CPC codes, legal events & litigation metadata from Google Patents HTML."""
    parser = _PatentIntelParser()
    parser.feed(html_text or "")
    parser.close()

    jurisdictions = sorted(
        {
            m.group(1)
            for app in parser.family_applications
            for m in [re.match(r"^([A-Z]{2})", (app.get("publication_number") or app.get("application_number") or "").upper())]
            if m
        }
    )
    if not jurisdictions and len(patent_id) >= 2 and patent_id[:2].isalpha():
        jurisdictions = [patent_id[:2].upper()]

    # Highlight substantive post-grant events (PTE/PTA, fees, assignments, expiration, litigation)
    key_legal_events = [
        ev
        for ev in parser.legal_events
        if any(
            kw in (ev.get("title", "") + " " + ev.get("code", "")).lower()
            for kw in ("expir", "extend", "extension", "fee", "assign", "terminal", "disclaim", "reexam", "litig", "cert")
        )
    ]

    return {
        "patent_id": patent_id,
        "family_id": parser.family_id or None,
        "priority_date": parser.priority_dates[0] if parser.priority_dates else None,
        "filing_date": parser.filing_dates[0] if parser.filing_dates else None,
        "publication_date": parser.publication_dates[0] if parser.publication_dates else None,
        "adjusted_expiration_date": parser.expiration_dates[0] if parser.expiration_dates else None,
        "has_litigation": parser.has_litigation,
        "litigation_link": parser.litigation_link or None,
        "family_jurisdictions": jurisdictions,
        "global_family_count": len(parser.family_applications),
        "global_family_sample": parser.family_applications[:12],
        "forward_citations_count": len(parser.forward_citations),
        "forward_citations_sample": parser.forward_citations[:10],
        "backward_citations_count": len(parser.backward_citations),
        "backward_citations_sample": parser.backward_citations[:10],
        "non_patent_literature_count": parser.npl_count,
        "cpc_classifications": parser.cpc_codes[:8],
        "legal_events_count": len(parser.legal_events),
        "key_legal_events": key_legal_events[:10],
    }
