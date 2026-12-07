#!/usr/bin/env python3
"""Card 17: FDA 505(b)(2) & Generic Competition Gap Radar.

Read-only pure Python 3 stdlib scanner against the official openFDA Drugs@FDA API:
  https://api.fda.gov/drug/drugsfda.json

Identifies sole-source prescription NDAs (nda_count >= 1 and anda_count == 0)
grouped by normalized active_ingredients string, tracking distinct NDA vs ANDA
application numbers and earliest FDA approval date (submission_status == 'AP').
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

RADAR_ID = "CARD_17_FDA_505B2_GAP"
OPENFDA_DRUGSFDA_URL = "https://api.fda.gov/drug/drugsfda.json"
DEFAULT_SEARCH = "products.marketing_status:Prescription"
MAX_OPENFDA_LIMIT = 1000
TOP_GAPS_LIMIT = 15


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Write JSON atomically as UTF-8 via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _fetch_fda_json(url: str, *, max_time_s: int = 25, attempts: int = 2) -> Dict[str, Any]:
    """Fetch JSON from openFDA via subprocess curl -sSfL with transient retry and macOS RackNerd fallback."""
    t_local = min(int(max_time_s), 12)
    cmd = ["curl", "-sSfL", "--max-time", str(t_local), url]
    last_err = ""
    for attempt in range(1, max(1, attempts) + 1):
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=t_local + 5,
            )
        except subprocess.TimeoutExpired as exc:
            last_err = f"curl timed out after {t_local}s: {exc}"
        else:
            if proc.returncode == 0:
                try:
                    data = json.loads(proc.stdout)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(f"Invalid JSON from {url}: {exc}") from exc
                if not isinstance(data, dict):
                    raise RuntimeError(f"Expected JSON object from {url}, got {type(data).__name__}")
                return data
            last_err = f"curl({proc.returncode}) failed for {url}: {(proc.stderr or '').strip()[:240]}"
        if attempt < attempts:
            time.sleep(0.3 * attempt)
    if sys.platform == "darwin" and shutil.which("ssh"):
        remote_cmd = ["curl", "-sSfL", "--retry", "2", "--max-time", str(int(max_time_s)), url]
        ssh_timeout = max(18, int(max_time_s))
        for _ in range(2):
            try:
                rproc = subprocess.run(
                    ["ssh", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", "-o", "BatchMode=yes", "racknerd", shlex.join(remote_cmd)],
                    capture_output=True,
                    text=True,
                    timeout=ssh_timeout,
                )
            except subprocess.TimeoutExpired:
                continue
            if rproc.returncode == 0 and rproc.stdout.strip():
                data = json.loads(rproc.stdout)
                if isinstance(data, dict):
                    return data
    raise RuntimeError(last_err)


def normalize_active_ingredients(active_ingredients: Any) -> str:
    """Return a canonical sorted ' + '-joined active ingredient key."""
    tokens: Set[str] = set()
    if isinstance(active_ingredients, str):
        for part in active_ingredients.split("+"):
            cleaned = " ".join(part.strip().upper().split())
            if cleaned:
                tokens.add(cleaned)
    elif isinstance(active_ingredients, Iterable):
        for item in active_ingredients:
            if isinstance(item, Mapping):
                raw_name = item.get("name") or item.get("ingredient") or ""
            else:
                raw_name = item or ""
            cleaned = " ".join(str(raw_name).strip().upper().split())
            if cleaned:
                tokens.add(cleaned)
    return " + ".join(sorted(tokens))


def _classify_application_number(app_number: str) -> str:
    """Classify an FDA application number into ANDA, NDA, BLA, or OTHER."""
    upper = app_number.strip().upper()
    if upper.startswith("ANDA"):
        return "ANDA"
    if upper.startswith("NDA"):
        return "NDA"
    if upper.startswith("BLA"):
        return "BLA"
    return "OTHER"


def _normalize_fda_date(raw_date: Any) -> Optional[str]:
    """Parse FDA YYYYMMDD or YYYY-MM-DD date string into ISO YYYY-MM-DD."""
    if raw_date is None:
        return None
    s = str(raw_date).strip()
    if not s:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _extract_earliest_ap_date(record: Mapping[str, Any]) -> Optional[str]:
    """Return earliest YYYY-MM-DD submission_status_date where submission_status == 'AP'."""
    earliest: Optional[str] = None
    for sub in record.get("submissions") or []:
        if not isinstance(sub, Mapping):
            continue
        status = str(sub.get("submission_status") or "").strip().upper()
        if status != "AP":
            continue
        norm_date = _normalize_fda_date(sub.get("submission_status_date"))
        if norm_date is not None and (earliest is None or norm_date < earliest):
            earliest = norm_date
    return earliest


def _is_prescription_product(product: Mapping[str, Any]) -> bool:
    """Return True for Prescription products (or minimal records omitting marketing_status)."""
    status = str(product.get("marketing_status") or "").strip().lower()
    if not status:
        return True
    return status == "prescription"


def analyze_fda_results(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Group openFDA drugsfda records by active ingredients and flag sole-source NDAs."""
    groups: Dict[str, Dict[str, Any]] = {}
    today = datetime.now(timezone.utc).date()

    for rec in results:
        if not isinstance(rec, Mapping):
            continue
        app_number = str(rec.get("application_number") or "").strip().upper()
        if not app_number:
            continue
        app_type = _classify_application_number(app_number)
        sponsor = " ".join(str(rec.get("sponsor_name") or "").strip().split())
        earliest_ap = _extract_earliest_ap_date(rec)

        for prod in rec.get("products") or []:
            if not isinstance(prod, Mapping) or not _is_prescription_product(prod):
                continue
            norm_ing = normalize_active_ingredients(prod.get("active_ingredients"))
            if not norm_ing:
                continue

            entry = groups.get(norm_ing)
            if entry is None:
                entry = {
                    "nda_apps": set(),
                    "anda_apps": set(),
                    "bla_apps": set(),
                    "other_apps": set(),
                    "brand_names": set(),
                    "sponsors": set(),
                    "dosage_forms": set(),
                    "routes": set(),
                    "earliest_approval_date": None,
                }
                groups[norm_ing] = entry

            if app_type == "NDA":
                entry["nda_apps"].add(app_number)
            elif app_type == "ANDA":
                entry["anda_apps"].add(app_number)
            elif app_type == "BLA":
                entry["bla_apps"].add(app_number)
            else:
                entry["other_apps"].add(app_number)

            if sponsor:
                entry["sponsors"].add(sponsor)
            brand = " ".join(str(prod.get("brand_name") or "").strip().split())
            if brand:
                entry["brand_names"].add(brand)
            dosage_form = " ".join(str(prod.get("dosage_form") or "").strip().split())
            if dosage_form:
                entry["dosage_forms"].add(dosage_form)
            route = " ".join(str(prod.get("route") or "").strip().split())
            if route:
                entry["routes"].add(route)

            if earliest_ap is not None:
                cur = entry["earliest_approval_date"]
                if cur is None or earliest_ap < cur:
                    entry["earliest_approval_date"] = earliest_ap

    ingredients_out: Dict[str, Dict[str, Any]] = {}
    sole_source_gaps: List[Dict[str, Any]] = []

    for norm_ing in sorted(groups.keys()):
        entry = groups[norm_ing]
        nda_apps = sorted(entry["nda_apps"])
        anda_apps = sorted(entry["anda_apps"])
        bla_apps = sorted(entry["bla_apps"])
        other_apps = sorted(entry["other_apps"])

        nda_count = len(nda_apps)
        anda_count = len(anda_apps)
        bla_count = len(bla_apps)
        total_apps = len(set(nda_apps) | set(anda_apps) | set(bla_apps) | set(other_apps))
        is_sole_source = nda_count >= 1 and anda_count == 0

        earliest_date = entry["earliest_approval_date"]
        years_since: Optional[float] = None
        if earliest_date is not None:
            dt_obj = datetime.strptime(earliest_date, "%Y-%m-%d").date()
            years_since = round(max(0.0, (today - dt_obj).days / 365.25), 2)

        row: Dict[str, Any] = {
            "active_ingredients": norm_ing,
            "nda_count": nda_count,
            "anda_count": anda_count,
            "bla_count": bla_count,
            "total_applications": total_apps,
            "sole_source_nda": is_sole_source,
            "earliest_approval_date": earliest_date,
            "years_since_earliest_approval": years_since,
            "nda_applications": nda_apps,
            "anda_applications": anda_apps,
            "bla_applications": bla_apps,
            "brand_names": sorted(entry["brand_names"]),
            "sponsors": sorted(entry["sponsors"]),
            "dosage_forms": sorted(entry["dosage_forms"]),
            "routes": sorted(entry["routes"]),
        }
        ingredients_out[norm_ing] = row
        if is_sole_source:
            sole_source_gaps.append(row)

    # Rank oldest approved sole-source NDAs first (longest potential generic/505(b)(2) gap).
    def _gap_sort_key(item: Mapping[str, Any]) -> Tuple[int, str, int, str]:
        d = item.get("earliest_approval_date")
        return (
            0 if d else 1,
            str(d or "9999-99-99"),
            -int(item.get("nda_count") or 0),
            str(item.get("active_ingredients") or ""),
        )

    sole_source_gaps.sort(key=_gap_sort_key)

    return {
        "applications_scanned": len(results),
        "unique_ingredients": len(ingredients_out),
        "sole_source_nda_count": len(sole_source_gaps),
        "sole_source_gaps": sole_source_gaps,
        "ingredients": ingredients_out,
    }


def scan_fda_gaps(limit: int = 100) -> Dict[str, Any]:
    """Query live openFDA Drugs@FDA prescription products and return sole-source NDA gap report."""
    t0 = time.monotonic()
    clamped_limit = max(1, min(MAX_OPENFDA_LIMIT, int(limit)))
    url = f"{OPENFDA_DRUGSFDA_URL}?search={DEFAULT_SEARCH}&limit={clamped_limit}"

    try:
        payload = _fetch_fda_json(url, max_time_s=25)
    except Exception as exc:
        return {
            "ok": False,
            "radar_id": RADAR_ID,
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "elapsed_s": round(time.monotonic() - t0, 3),
            "source_url": url,
            "applications_scanned": 0,
            "unique_ingredients": 0,
            "sole_source_nda_count": 0,
            "top_sole_source_gaps": [],
            "error": str(exc)[:400],
        }

    results = payload.get("results") or []
    if not isinstance(results, list):
        results = []
    analysis = analyze_fda_results(results)
    meta_total = ((payload.get("meta") or {}).get("results") or {}).get("total")

    return {
        "ok": True,
        "radar_id": RADAR_ID,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.monotonic() - t0, 3),
        "source_url": url,
        "meta_total": meta_total,
        "applications_scanned": analysis["applications_scanned"],
        "unique_ingredients": analysis["unique_ingredients"],
        "sole_source_nda_count": analysis["sole_source_nda_count"],
        "top_sole_source_gaps": analysis["sole_source_gaps"][:TOP_GAPS_LIMIT],
    }


def _format_summary(report: Mapping[str, Any]) -> str:
    """Format a concise CLI summary for stdout."""
    lines = [
        f"[{report.get('radar_id')}] ok={report.get('ok')} "
        f"scanned={report.get('applications_scanned')} "
        f"unique_ingredients={report.get('unique_ingredients')} "
        f"sole_source_ndas={report.get('sole_source_nda_count')} "
        f"elapsed_s={report.get('elapsed_s')}"
    ]
    if not report.get("ok"):
        lines.append(f"error: {report.get('error', 'unknown error')}")
        return "\n".join(lines)

    for idx, gap in enumerate(report.get("top_sole_source_gaps") or [], start=1):
        brands = ", ".join((gap.get("brand_names") or [])[:2]) or "-"
        ndas = ", ".join((gap.get("nda_applications") or [])[:2])
        lines.append(
            f"  {idx:2d}. {gap.get('active_ingredients')} | "
            f"earliest_ap={gap.get('earliest_approval_date') or 'N/A'} | "
            f"NDAs={gap.get('nda_count')} ({ndas}) | brands={brands}"
        )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Card 17: FDA 505(b)(2) & Generic Competition Gap Radar",
    )
    parser.add_argument("--limit", type=int, default=100, help="Number of Drugs@FDA records to scan (1-1000)")
    parser.add_argument("--out-json", default="", help="Optional path to write full atomic UTF-8 JSON report")
    args = parser.parse_args(argv)

    report = scan_fda_gaps(limit=args.limit)
    if args.out_json:
        _atomic_write_json(Path(args.out_json), report)
    print(_format_summary(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
