#!/usr/bin/env python3
"""Card 17: Official FDA Orange Book Patent-Expiry & Exclusivity-Cliff Radar.

Pure Python 3 standard library, zero-mock, read-only scanner performing a full
3-table relational join over the official FDA Orange Book ZIP distribution:
  https://www.fda.gov/media/76860/download

Tables joined on `(Appl_Type, Appl_No, Product_No)` (tilde-delimited `~`):
  1. `products.txt`    — active Rx NDAs (`Appl_Type == 'N'`, `Type == 'RX'`) and
                         active Rx ANDAs (`Appl_Type == 'A'`, `Type != 'DISCN'`),
                         skipping discontinued (`Type == 'DISCN'`) rows.
  2. `patent.txt`      — active (non-delisted) patents & expiration dates.
  3. `exclusivity.txt` — regulatory exclusivity codes & expiration dates.

Identifies:
  - Active Rx sole-source NDAs (zero active ANDAs for the normalized Ingredient)
  - Upcoming patent cliffs (last remaining active patent expiring in `[0, horizon_days]`)
  - Open 505(b)(2)/ANDA golden targets (sole-source NDAs whose latest active
    patent AND exclusivity have already expired `< reference_date`)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import date, datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
import zipfile

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from patent_fda_breakout.net_utils import fetch_bytes  # noqa: E402

RADAR_ID = "CARD_17_ORANGE_BOOK_PATENTS"
ORANGE_BOOK_ZIP_URL = "https://www.fda.gov/media/76860/download"
ORANGE_BOOK_HEADERS: Dict[str, str] = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "*/*",
}
DEFAULT_HORIZON_DAYS = 1095
TOP_GOLDEN_WINDOWS_LIMIT = 25
TOP_UPCOMING_CLIFFS_LIMIT = 25

_DATE_FORMATS: Tuple[str, ...] = (
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y-%m-%d",
    "%Y%m%d",
    "%m/%d/%Y",
    "%d-%b-%Y",
    "%b %d %Y",
)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Write JSON atomically as UTF-8 via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _canonical_sha256(payload: Any) -> str:
    """Return deterministic SHA-256 hex digest over canonical JSON."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_orange_book_date(raw_date: Any) -> Optional[date]:
    """Parse an FDA Orange Book date string (e.g. 'Aug 24, 2026') into datetime.date."""
    if raw_date is None:
        return None
    if isinstance(raw_date, datetime):
        return raw_date.date()
    if isinstance(raw_date, date):
        return raw_date
    cleaned = " ".join(str(raw_date).strip().split())
    if not cleaned or cleaned.upper() in ("N/A", "NA", "NONE", "NULL"):
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def normalize_ingredient(raw_ingredient: Any) -> str:
    """Normalize an Orange Book `Ingredient` string into a canonical sorted key."""
    if raw_ingredient is None:
        return ""
    parts: Set[str] = set()
    for part in str(raw_ingredient).split(";"):
        cleaned = " ".join(part.strip().upper().split())
        if cleaned:
            parts.add(cleaned)
    return "; ".join(sorted(parts))


def _coerce_reference_date(reference_date: Optional[Any]) -> date:
    """Resolve reference_date to a datetime.date (defaults to current UTC date)."""
    if reference_date is None:
        return datetime.now(timezone.utc).date()
    if isinstance(reference_date, datetime):
        return reference_date.date()
    if isinstance(reference_date, date):
        return reference_date
    parsed = parse_orange_book_date(reference_date)
    if parsed is None:
        raise ValueError(f"Invalid reference_date: {reference_date!r}")
    return parsed


def _read_tilde_table(zf: zipfile.ZipFile, target_filename: str) -> List[Dict[str, str]]:
    """Locate and parse a tilde-delimited (`~`) file inside an Orange Book ZIP."""
    target_lower = target_filename.lower()
    matched_name: Optional[str] = None
    for name in zf.namelist():
        if Path(name).name.lower() == target_lower:
            matched_name = name
            break
    if matched_name is None:
        raise ValueError(f"Required Orange Book table {target_filename!r} not found in ZIP")

    text = zf.read(matched_name).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text), delimiter="~")
    rows: List[Dict[str, str]] = []
    for row in reader:
        if not row:
            continue
        cleaned_row = {
            (k.strip() if isinstance(k, str) else ""): (v.strip() if isinstance(v, str) else "")
            for k, v in row.items()
            if k is not None
        }
        rows.append(cleaned_row)
    return rows


def _clean_cell(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().split())


def analyze_orange_book_zip(
    zip_bytes: bytes,
    reference_date: Optional[Any] = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> Dict[str, Any]:
    """Parse and join `products.txt`, `patent.txt`, and `exclusivity.txt` from ZIP bytes."""
    ref_date = _coerce_reference_date(reference_date)
    horizon = int(horizon_days)
    if horizon < 0:
        raise ValueError(f"horizon_days must be >= 0, got {horizon_days}")
    if not zip_bytes:
        raise ValueError("zip_bytes must not be empty")

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        products_rows = _read_tilde_table(zf, "products.txt")
        patent_rows = _read_tilde_table(zf, "patent.txt")
        exclusivity_rows = _read_tilde_table(zf, "exclusivity.txt")

    # 1. Index active Rx NDAs and active Rx ANDAs from products.txt (skipping DISCN).
    active_anda_ingredients: Set[str] = set()
    active_rx_ndas: Dict[str, List[Dict[str, str]]] = defaultdict(list)

    for row in products_rows:
        prod_type = _clean_cell(row.get("Type")).upper()
        if prod_type == "DISCN":
            continue
        appl_type = _clean_cell(row.get("Appl_Type")).upper()
        appl_no = _clean_cell(row.get("Appl_No"))
        norm_ing = normalize_ingredient(row.get("Ingredient"))
        if not appl_no or not norm_ing:
            continue

        if appl_type == "A" and prod_type == "RX":
            active_anda_ingredients.add(norm_ing)
        elif appl_type == "N" and prod_type == "RX":
            active_rx_ndas[appl_no].append(row)

    # 2. Index active (non-delisted) patents by (Appl_Type, Appl_No, Product_No).
    patents_by_product: Dict[Tuple[str, str, str], List[Tuple[date, str]]] = defaultdict(list)
    for row in patent_rows:
        if _clean_cell(row.get("Delist_Flag")).upper() == "Y":
            continue
        appl_type = _clean_cell(row.get("Appl_Type")).upper()
        appl_no = _clean_cell(row.get("Appl_No"))
        prod_no = _clean_cell(row.get("Product_No"))
        patent_no = _clean_cell(row.get("Patent_No"))
        exp_date = parse_orange_book_date(row.get("Patent_Expire_Date_Text"))
        if not appl_type or not appl_no or not prod_no or not patent_no or exp_date is None:
            continue
        patents_by_product[(appl_type, appl_no, prod_no)].append((exp_date, patent_no))

    # 3. Index regulatory exclusivities by (Appl_Type, Appl_No, Product_No).
    exclusivities_by_product: Dict[Tuple[str, str, str], List[Tuple[date, str]]] = defaultdict(list)
    for row in exclusivity_rows:
        appl_type = _clean_cell(row.get("Appl_Type")).upper()
        appl_no = _clean_cell(row.get("Appl_No"))
        prod_no = _clean_cell(row.get("Product_No"))
        excl_code = _clean_cell(row.get("Exclusivity_Code"))
        excl_date = parse_orange_book_date(row.get("Exclusivity_Date"))
        if not appl_type or not appl_no or not prod_no or excl_date is None:
            continue
        exclusivities_by_product[(appl_type, appl_no, prod_no)].append((excl_date, excl_code))

    # 4. Evaluate each active Rx NDA across all its active Product_No entries.
    sole_source_nda_count = 0
    upcoming_patent_cliffs: List[Dict[str, Any]] = []
    expired_patent_sole_source: List[Dict[str, Any]] = []

    for appl_no in sorted(active_rx_ndas.keys()):
        rows = active_rx_ndas[appl_no]
        ingredients: Set[str] = set()
        trade_names: List[str] = []
        applicants: Set[str] = set()
        te_codes: Set[str] = set()
        rld_flag = False
        rs_flag = False

        nda_patents: Dict[Tuple[date, str], None] = {}
        nda_exclusivities: Dict[Tuple[date, str], None] = {}

        for row in rows:
            ing = normalize_ingredient(row.get("Ingredient"))
            if ing:
                ingredients.add(ing)
            trade = _clean_cell(row.get("Trade_Name"))
            if trade and trade not in trade_names:
                trade_names.append(trade)
            applicant = _clean_cell(row.get("Applicant_Full_Name")) or _clean_cell(row.get("Applicant"))
            if applicant:
                applicants.add(applicant)
            te_code = _clean_cell(row.get("TE_Code"))
            if te_code:
                te_codes.add(te_code)
            if _clean_cell(row.get("RLD")).upper() == "YES":
                rld_flag = True
            if _clean_cell(row.get("RS")).upper() == "YES":
                rs_flag = True

            prod_no = _clean_cell(row.get("Product_No"))
            join_key = ("N", appl_no, prod_no)
            for pat_entry in patents_by_product.get(join_key, ()):
                nda_patents[pat_entry] = None
            for excl_entry in exclusivities_by_product.get(join_key, ()):
                nda_exclusivities[excl_entry] = None

        is_sole_source = any(ing not in active_anda_ingredients for ing in ingredients)
        if is_sole_source:
            sole_source_nda_count += 1

        max_patent_expire_date: Optional[date] = None
        max_patent_no: Optional[str] = None
        if nda_patents:
            max_patent_expire_date, max_patent_no = max(nda_patents.keys(), key=lambda x: (x[0], x[1]))

        max_exclusivity_date: Optional[date] = None
        max_exclusivity_code: Optional[str] = None
        if nda_exclusivities:
            max_exclusivity_date, max_exclusivity_code = max(
                nda_exclusivities.keys(), key=lambda x: (x[0], x[1])
            )

        exclusivity_expired = max_exclusivity_date is None or max_exclusivity_date < ref_date
        ingredient_label = " | ".join(sorted(ingredients))
        trade_name_label = ", ".join(trade_names)
        applicant_label = "; ".join(sorted(applicants))

        record_base: Dict[str, Any] = {
            "Appl_No": appl_no,
            "Trade_Name": trade_name_label,
            "Ingredient": ingredient_label,
            "Patent_No": max_patent_no,
            "max_patent_expire_date": (
                max_patent_expire_date.isoformat() if max_patent_expire_date is not None else None
            ),
            "max_exclusivity_date": (
                max_exclusivity_date.isoformat() if max_exclusivity_date is not None else None
            ),
            "max_exclusivity_code": max_exclusivity_code,
            "is_sole_source": is_sole_source,
            "active_patent_count": len(nda_patents),
            "exclusivity_count": len(nda_exclusivities),
            "applicant": applicant_label,
            "te_codes": sorted(te_codes),
            "rld": rld_flag,
            "rs": rs_flag,
        }

        if max_patent_expire_date is not None:
            days_until_expiry = (max_patent_expire_date - ref_date).days
            if 0 <= days_until_expiry <= horizon:
                cliff_row = dict(record_base)
                cliff_row["days_to_patent_cliff"] = days_until_expiry
                cliff_row["exclusivity_expired_at_ref"] = exclusivity_expired
                upcoming_patent_cliffs.append(cliff_row)

            if is_sole_source and max_patent_expire_date < ref_date and exclusivity_expired:
                golden_row = dict(record_base)
                golden_row["days_since_patent_expired"] = (ref_date - max_patent_expire_date).days
                golden_windows_status = "OPEN_EXPIRED"
                golden_row["window_status"] = golden_windows_status
                expired_patent_sole_source.append(golden_row)

    # Sort upcoming patent cliffs: sole-source first, then soonest expiry date, then Appl_No.
    upcoming_patent_cliffs.sort(
        key=lambda item: (
            0 if item["is_sole_source"] else 1,
            str(item["max_patent_expire_date"] or "9999-99-99"),
            str(item["Appl_No"]),
        )
    )

    # Sort open sole-source golden windows: most recently cleared patent cliff first, then RLD/Appl_No.
    expired_patent_sole_source.sort(
        key=lambda item: (
            -int(datetime.strptime(str(item["max_patent_expire_date"]), "%Y-%m-%d").date().toordinal()),
            0 if item["rld"] else 1,
            str(item["Appl_No"]),
        )
    )

    return {
        "reference_date": ref_date.isoformat(),
        "horizon_days": horizon,
        "products_rows": len(products_rows),
        "patent_rows": len(patent_rows),
        "exclusivity_rows": len(exclusivity_rows),
        "active_rx_nda_count": len(active_rx_ndas),
        "sole_source_nda_count": sole_source_nda_count,
        "upcoming_patent_cliffs_count": len(upcoming_patent_cliffs),
        "expired_patent_sole_source_count": len(expired_patent_sole_source),
        "upcoming_patent_cliffs": upcoming_patent_cliffs,
        "golden_windows": expired_patent_sole_source,
    }


def scan_orange_book_live(horizon_days: int = DEFAULT_HORIZON_DAYS) -> Dict[str, Any]:
    """Download official FDA Orange Book ZIP, run 3-table join, and emit signed report."""
    t0 = time.monotonic()
    timestamp_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    horizon = int(horizon_days)
    max_local = 3 if sys.platform == "darwin" else 30

    try:
        zip_bytes = fetch_bytes(
            ORANGE_BOOK_ZIP_URL,
            headers=ORANGE_BOOK_HEADERS,
            timeout=30,
            max_local_timeout=max_local,
        )
        zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()
        analysis = analyze_orange_book_zip(zip_bytes, horizon_days=horizon)
    except Exception as exc:
        err_core = {
            "ok": False,
            "radar_id": RADAR_ID,
            "source_url": ORANGE_BOOK_ZIP_URL,
            "horizon_days": horizon,
            "products_rows": 0,
            "patent_rows": 0,
            "exclusivity_rows": 0,
            "sole_source_nda_count": 0,
            "upcoming_patent_cliffs_count": 0,
            "expired_patent_sole_source_count": 0,
            "top_golden_windows": [],
            "error": str(exc)[:400],
        }
        return {
            **err_core,
            "timestamp_utc": timestamp_utc,
            "elapsed_s": round(time.monotonic() - t0, 3),
            "receipt_sha256": _canonical_sha256(err_core),
        }

    top_golden = analysis["golden_windows"][:TOP_GOLDEN_WINDOWS_LIMIT]
    top_upcoming = analysis["upcoming_patent_cliffs"][:TOP_UPCOMING_CLIFFS_LIMIT]

    deterministic_core = {
        "ok": True,
        "radar_id": RADAR_ID,
        "source_url": ORANGE_BOOK_ZIP_URL,
        "zip_sha256": zip_sha256,
        "reference_date": analysis["reference_date"],
        "horizon_days": analysis["horizon_days"],
        "products_rows": analysis["products_rows"],
        "patent_rows": analysis["patent_rows"],
        "exclusivity_rows": analysis["exclusivity_rows"],
        "active_rx_nda_count": analysis["active_rx_nda_count"],
        "sole_source_nda_count": analysis["sole_source_nda_count"],
        "upcoming_patent_cliffs_count": analysis["upcoming_patent_cliffs_count"],
        "expired_patent_sole_source_count": analysis["expired_patent_sole_source_count"],
        "top_golden_windows": top_golden,
        "top_upcoming_patent_cliffs": top_upcoming,
    }

    return {
        **deterministic_core,
        "timestamp_utc": timestamp_utc,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "receipt_sha256": _canonical_sha256(deterministic_core),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Card 17: Official FDA Orange Book Patent-Expiry & Exclusivity-Cliff Radar",
    )
    parser.add_argument(
        "--horizon-days",
        type=int,
        default=DEFAULT_HORIZON_DAYS,
        help="Lookahead window in days for upcoming patent cliffs (default: %(default)s)",
    )
    parser.add_argument(
        "--out-json",
        default="",
        help="Optional path to write full atomic UTF-8 JSON report",
    )
    args = parser.parse_args(argv)

    report = scan_orange_book_live(horizon_days=args.horizon_days)
    if args.out_json:
        _atomic_write_json(Path(args.out_json), report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
