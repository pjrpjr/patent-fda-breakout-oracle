#!/usr/bin/env python3
"""Card F08: Patent Design-Around x FDA Regulatory Shortcut x Monopoly Breakout Engine.

Pure Python 3 standard library, zero-mock, zero-synthetic-fallback fusion engine
combining:
  1. Card 17 FDA Orange Book 3-Table Join Radar (`foundry.radars.card17_orange_book_patents`)
  2. Card 17 openFDA Drugs@FDA Competition Gap Radar (`foundry.radars.card17_fda_radar`)
  3. Card 07 Formal Patent Design-Around & All-Elements Verifier (`foundry.kernels.card07_patent_design_around`)

Discovers active sole-source Rx NDAs (open expired golden windows and upcoming
patent cliffs), classifies Drug-Device Hardware vs. Pharma Composition/Salt domains,
synthesizes formal Card 07 non-infringing design-arounds over live USPTO claims,
enforces statutory FDA exclusivity guards, and produces a deterministically scored,
SHA-256-receipted breakout target dossier.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from patent_fda_breakout.patent_design_around import (  # noqa: E402
    analyze_patent_live,
    normalize_patent_id,
    parse_google_patents_html,
    synthesize_design_arounds,
    verify_non_infringement,
)
from patent_fda_breakout.fda_radar import (  # noqa: E402
    normalize_active_ingredients,
    scan_fda_gaps,
)
from patent_fda_breakout.fda_orange_book import (  # noqa: E402
    parse_orange_book_date,
    scan_orange_book_live,
)
from patent_fda_breakout.patent_intel import decode_fda_exclusivity_code  # noqa: E402

CARD_ID = "CARD_F08_PATENT_FDA_BREAKOUT"
DEFAULT_MAX_TARGETS = 5
DEFAULT_HORIZON_DAYS = 1095
DEFAULT_DOE_MARGIN = 0.25
DEFAULT_OPENFDA_LIMIT = 100

LEGAL_DISCLAIMER: Dict[str, Any] = {
    "not_legal_advice": True,
    "requires_patent_counsel_fto": True,
    "notice": (
        "Automated computational regulatory & claim-element mapping dossier only. "
        "Does NOT constitute legal advice or a formal Freedom-to-Operate (FTO) opinion. "
        "Requires independent review by registered patent counsel and FDA regulatory specialists "
        "prior to any Paragraph IV certification, 505(b)(2) NDA, or ANDA 505(j) submission."
    ),
}

_HARDWARE_INDICATORS: Tuple[str, ...] = (
    "heating unit",
    "inhaler",
    "respimat",
    "device",
    "apparatus",
    "enclosure",
    "substrate",
    "igniter",
    "auto-injector",
    "autoinjector",
    "implant",
    "pump",
    "syringe",
    "cartridge",
    "kit",
    "delivery unit",
    "nebulizer",
    "transdermal",
)

_ORANGE_BOOK_HARDWARE_HINTS: Tuple[str, ...] = (
    "respimat",
    "inhaler",
    "kit",
    "adasuve",
    "auto-injector",
    "autoinjector",
    "pen",
    "pump",
    "implant",
    "syringe",
    "cartridge",
    "nebulizer",
    "transdermal",
    "device",
    "patch",
    "supprelin la",
)

_SALT_OR_METHOD_INDICATORS: Tuple[str, ...] = (
    "salt",
    "salts",
    "hydrochloride",
    "polymorph",
    "crystal",
    "crystalline",
    "solvate",
    "hydrate",
    "method of treating",
    "method for treating",
    "method of administering",
    "process for preparing",
    "process of preparing",
)

_HARDWARE_PATTERNS: Tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.IGNORECASE)
    for term in _HARDWARE_INDICATORS
)

_OB_HARDWARE_PATTERNS: Tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.IGNORECASE)
    for term in _ORANGE_BOOK_HARDWARE_HINTS
)

_SALT_OR_METHOD_PATTERNS: Tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", re.IGNORECASE)
    for term in _SALT_OR_METHOD_INDICATORS
)


def _json_safe(obj: Any) -> Any:
    """Recursively convert Fraction, date, datetime, and set objects into deterministic JSON-safe types."""
    if isinstance(obj, Fraction):
        return {
            "rational": f"{obj.numerator}/{obj.denominator}" if obj.denominator != 1 else str(obj.numerator),
            "float": round(float(obj), 8),
        }
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Mapping):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(_json_safe(v) for v in obj)
    return obj


def _canonical_sha256(payload: Any) -> str:
    """Compute deterministic SHA-256 hex digest over canonical JSON."""
    encoded = json.dumps(
        _json_safe(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _atomic_write_json(path: str | Path, payload: Any) -> None:
    """Write JSON atomically as UTF-8 via a sibling temporary file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_json_safe(payload), indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_card_f08_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _coerce_reference_date(reference_date: Optional[Any]) -> date:
    """Resolve reference_date into datetime.date (defaults to current UTC date)."""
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


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().split())


def _normalize_ob_ingredient_to_openfda_key(raw_ingredient: Any) -> str:
    """Convert Orange Book ';'-separated ingredient string into openFDA '+'-joined canonical key."""
    cleaned = _clean_text(raw_ingredient)
    if not cleaned:
        return ""
    return normalize_active_ingredients(cleaned.replace(";", "+").replace("|", "+"))


def build_openfda_index(openfda_report: Optional[Mapping[str, Any]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Build deterministic lookup indices over a Card 17 openFDA gap report."""
    by_ingredient: Dict[str, Dict[str, Any]] = {}
    by_appl_no: Dict[str, Dict[str, Any]] = {}
    by_brand: Dict[str, Dict[str, Any]] = {}

    if not isinstance(openfda_report, Mapping):
        return {"by_ingredient": by_ingredient, "by_appl_no": by_appl_no, "by_brand": by_brand}

    rows: List[Mapping[str, Any]] = []
    for item in openfda_report.get("top_sole_source_gaps") or []:
        if isinstance(item, Mapping):
            rows.append(item)
    ingredients_map = openfda_report.get("ingredients")
    if isinstance(ingredients_map, Mapping):
        for item in ingredients_map.values():
            if isinstance(item, Mapping):
                rows.append(item)

    for row in rows:
        ing_key = normalize_active_ingredients(row.get("active_ingredients"))
        if ing_key and ing_key not in by_ingredient:
            by_ingredient[ing_key] = dict(row)
        for app_id in row.get("nda_applications") or []:
            raw_app = _clean_text(app_id).upper()
            if not raw_app:
                continue
            digits = re.sub(r"^(?:NDA|ANDA|BLA)", "", raw_app)
            for key in (raw_app, digits, digits.lstrip("0")):
                if key and key not in by_appl_no:
                    by_appl_no[key] = dict(row)
        for brand in row.get("brand_names") or []:
            bkey = _clean_text(brand).upper()
            if bkey and bkey not in by_brand:
                by_brand[bkey] = dict(row)

    return {
        "by_ingredient": by_ingredient,
        "by_appl_no": by_appl_no,
        "by_brand": by_brand,
    }


def _lookup_openfda_match(
    fda_target: Mapping[str, Any],
    openfda_index: Optional[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Find matching openFDA record by NDA number, normalized active ingredient, or brand name."""
    if not isinstance(openfda_index, Mapping):
        return None

    by_appl = openfda_index.get("by_appl_no") or {}
    by_ing = openfda_index.get("by_ingredient") or {}
    by_brand = openfda_index.get("by_brand") or {}

    appl_no = _clean_text(fda_target.get("Appl_No")).upper()
    if appl_no:
        for key in (appl_no, f"NDA{appl_no}", appl_no.lstrip("0")):
            if key in by_appl:
                return dict(by_appl[key])

    ing_key = _normalize_ob_ingredient_to_openfda_key(fda_target.get("Ingredient"))
    if ing_key and ing_key in by_ing:
        return dict(by_ing[ing_key])

    trade_upper = _clean_text(fda_target.get("Trade_Name")).upper()
    if trade_upper:
        for brand_part in trade_upper.split(","):
            bkey = brand_part.strip()
            if bkey in by_brand:
                return dict(by_brand[bkey])
    return None


def _looks_like_ob_hardware(row: Mapping[str, Any]) -> bool:
    """Lightweight pre-patent heuristic checking Orange Book trade/route fields for hardware cues."""
    haystack = " ".join(
        _clean_text(row.get(k))
        for k in ("Trade_Name", "Ingredient", "DF;Route", "dosage_form", "route")
        if row.get(k)
    )
    if not haystack:
        return False
    return any(pat.search(haystack) for pat in _OB_HARDWARE_PATTERNS)


def select_high_value_fda_targets(
    orange_book_report: Mapping[str, Any],
    max_targets: int = DEFAULT_MAX_TARGETS,
) -> List[Dict[str, Any]]:
    """Select a deduplicated, balanced cohort of sole-source NDAs from Card 17 Orange Book output.

    Balances BOTH:
      - Open expired sole-source NDAs (`top_golden_windows`, including drug-device hardware
        and composition targets), AND
      - Active/upcoming-cliff sole-source NDAs (`top_upcoming_patent_cliffs`, where Card 07
        design-arounds can unlock early 505(b)(2) / Paragraph IV entry before patent expiry).

    Normalizes each `Patent_No` via `card07.normalize_patent_id` (stripping `*PED` cleanly)
    and deduplicates by `(Appl_No, normalized_patent_id)`.
    """
    limit = int(max_targets)
    if limit <= 0:
        return []

    golden_raw = (
        orange_book_report.get("top_golden_windows")
        if orange_book_report.get("top_golden_windows") is not None
        else orange_book_report.get("golden_windows")
    ) or []
    upcoming_raw = (
        orange_book_report.get("top_upcoming_patent_cliffs")
        if orange_book_report.get("top_upcoming_patent_cliffs") is not None
        else orange_book_report.get("upcoming_patent_cliffs")
    ) or []

    seen_keys: Set[Tuple[str, str]] = set()
    golden_pool: List[Dict[str, Any]] = []
    upcoming_pool: List[Dict[str, Any]] = []

    def _prepare_candidate(raw_row: Mapping[str, Any], cohort: str) -> Optional[Dict[str, Any]]:
        if not isinstance(raw_row, Mapping):
            return None
        if not bool(raw_row.get("is_sole_source")):
            return None
        appl_no = _clean_text(raw_row.get("Appl_No"))
        raw_patent_no = _clean_text(raw_row.get("Patent_No"))
        if not appl_no or not raw_patent_no:
            return None
        try:
            norm_patent = normalize_patent_id(raw_patent_no)
        except ValueError:
            return None

        dedup_key = (appl_no, norm_patent)
        if dedup_key in seen_keys:
            return None
        seen_keys.add(dedup_key)

        candidate = dict(raw_row)
        candidate["Appl_No"] = appl_no
        candidate["raw_patent_no"] = raw_patent_no
        candidate["normalized_patent_id"] = norm_patent
        candidate["source_cohort"] = cohort
        if cohort == "OPEN_GOLDEN_WINDOW":
            candidate.setdefault("window_status", "OPEN_EXPIRED")
        else:
            candidate.setdefault("window_status", "UPCOMING_CLIFF")
        return candidate

    for row in golden_raw:
        prepared = _prepare_candidate(row, "OPEN_GOLDEN_WINDOW")
        if prepared is not None:
            golden_pool.append(prepared)

    upcoming_indexed: List[Tuple[int, int, Dict[str, Any]]] = []
    for idx, row in enumerate(upcoming_raw):
        prepared = _prepare_candidate(row, "UPCOMING_PATENT_CLIFF")
        if prepared is not None:
            excl_clear = bool(
                prepared.get("exclusivity_expired_at_ref", prepared.get("max_exclusivity_date") is None)
            )
            upcoming_indexed.append((0 if excl_clear else 1, idx, prepared))
    upcoming_indexed.sort(key=lambda item: (item[0], item[1]))
    upcoming_pool = [item[2] for item in upcoming_indexed]

    # Interleave open golden windows and upcoming cliffs for balanced coverage.
    selected: List[Dict[str, Any]] = []
    g_idx = 0
    u_idx = 0
    turn_golden = True
    while len(selected) < limit and (g_idx < len(golden_pool) or u_idx < len(upcoming_pool)):
        if turn_golden and g_idx < len(golden_pool):
            selected.append(golden_pool[g_idx])
            g_idx += 1
        elif not turn_golden and u_idx < len(upcoming_pool):
            selected.append(upcoming_pool[u_idx])
            u_idx += 1
        elif g_idx < len(golden_pool):
            selected.append(golden_pool[g_idx])
            g_idx += 1
        elif u_idx < len(upcoming_pool):
            selected.append(upcoming_pool[u_idx])
            u_idx += 1
        turn_golden = not turn_golden

    # Ensure hardware representation if available in unselected tail and none selected yet.
    if limit >= 2 and not any(_looks_like_ob_hardware(item) for item in selected):
        hw_candidate = next(
            (item for item in golden_pool[g_idx:] + upcoming_pool[u_idx:] if _looks_like_ob_hardware(item)),
            None,
        )
        if hw_candidate is not None:
            replace_idx: Optional[int] = None
            for idx in range(len(selected) - 1, -1, -1):
                if selected[idx]["source_cohort"] == hw_candidate["source_cohort"]:
                    replace_idx = idx
                    break
            if replace_idx is None:
                replace_idx = len(selected) - 1
            selected[replace_idx] = hw_candidate

    return selected[:limit]


def _collect_patent_searchable_text(
    fda_target: Mapping[str, Any],
    patent_analysis: Mapping[str, Any],
) -> Tuple[str, str]:
    """Collect (full_domain_text, title_and_claim_text) from FDA target and Card 07 output."""
    parts: List[str] = []
    title_claim_parts: List[str] = []

    title = _clean_text(patent_analysis.get("title"))
    if title:
        parts.append(title)
        title_claim_parts.append(title)

    for key in ("Trade_Name", "DF;Route", "dosage_form", "route"):
        val = _clean_text(fda_target.get(key))
        if val:
            parts.append(val)

    for key in ("openfda_dosage_forms", "openfda_routes", "dosage_forms", "routes"):
        vals = fda_target.get(key)
        if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
            for v in vals:
                cv = _clean_text(v)
                if cv:
                    parts.append(cv)

    for claim in patent_analysis.get("claims") or []:
        ctext = _clean_text(claim.get("text") if isinstance(claim, Mapping) else claim)
        if ctext:
            parts.append(ctext)
            title_claim_parts.append(ctext)

    for ctext_raw in patent_analysis.get("claim_texts") or []:
        ctext = _clean_text(ctext_raw)
        if ctext:
            parts.append(ctext)
            title_claim_parts.append(ctext)

    for alt in patent_analysis.get("design_around_alternatives") or []:
        if not isinstance(alt, Mapping):
            continue
        for mod in alt.get("modifications") or []:
            if not isinstance(mod, Mapping):
                continue
            for mkey in ("param_key", "element_key", "substitution_note"):
                mval = _clean_text(mod.get(mkey)).replace("_", " ")
                if mval:
                    parts.append(mval)
        emb = alt.get("embodiment_spec")
        if isinstance(emb, Mapping):
            for ekey in (emb.get("elements") or {}).keys():
                parts.append(_clean_text(ekey).replace("_", " "))
            for pkey in (emb.get("params") or {}).keys():
                parts.append(_clean_text(pkey).replace("_", " "))

    prim_verif = patent_analysis.get("primary_verification")
    if isinstance(prim_verif, Mapping):
        for bclaim in prim_verif.get("broken_limitations_proof") or []:
            if not isinstance(bclaim, Mapping):
                continue
            for bpred in bclaim.get("broken_predicates") or []:
                if not isinstance(bpred, Mapping):
                    continue
                for bkey in ("param_key", "element_key"):
                    bval = _clean_text(bpred.get(bkey)).replace("_", " ")
                    if bval:
                        parts.append(bval)

    return " | ".join(parts), " | ".join(title_claim_parts)


def classify_target_domain(
    fda_target: Mapping[str, Any],
    patent_analysis: Mapping[str, Any],
) -> str:
    """Classify a target into DRUG_DEVICE_HARDWARE, PHARMA_COMPOSITION, or PHARMA_METHOD_OR_SALT."""
    full_text, title_claim_text = _collect_patent_searchable_text(fda_target, patent_analysis)
    if any(pat.search(full_text) for pat in _HARDWARE_PATTERNS):
        return "DRUG_DEVICE_HARDWARE"
    if any(pat.search(title_claim_text or full_text) for pat in _SALT_OR_METHOD_PATTERNS):
        return "PHARMA_METHOD_OR_SALT"
    return "PHARMA_COMPOSITION"


def _is_formal_non_infringing(patent_analysis: Mapping[str, Any]) -> bool:
    """Return True iff Card 07 formal non-infringement and positive-control non-vacuity both hold."""
    if not bool(patent_analysis.get("non_infringing")):
        return False
    if not bool(patent_analysis.get("positive_control_caught")):
        return False
    if patent_analysis.get("infringed_claims", []) != []:
        return False
    if not bool(patent_analysis.get("monotonicity_verified", True)):
        return False
    return True


def classify_regulatory_pathway(
    fda_target: Mapping[str, Any],
    patent_analysis: Mapping[str, Any],
    reference_date: Optional[Any] = None,
) -> Dict[str, Any]:
    """Determine FDA regulatory pathway, enforcing statutory exclusivity guard before patent entry."""
    ref_date = _coerce_reference_date(reference_date)
    domain = classify_target_domain(fda_target, patent_analysis)

    max_excl_date = parse_orange_book_date(fda_target.get("max_exclusivity_date"))
    max_excl_code = _clean_text(fda_target.get("max_exclusivity_code")) or None
    max_pat_date = parse_orange_book_date(fda_target.get("max_patent_expire_date"))

    exclusivity_clear = max_excl_date is None or max_excl_date < ref_date
    days_to_excl_expiry = (
        max(0, (max_excl_date - ref_date).days)
        if (max_excl_date is not None and max_excl_date >= ref_date)
        else 0
    )

    days_to_patent_cliff: Optional[int] = None
    if max_pat_date is not None:
        days_to_patent_cliff = (max_pat_date - ref_date).days
    elif fda_target.get("days_to_patent_cliff") is not None:
        days_to_patent_cliff = int(fda_target["days_to_patent_cliff"])

    window_status = _clean_text(fda_target.get("window_status")).upper()
    is_open_expired = (window_status == "OPEN_EXPIRED") or (
        max_pat_date is not None and max_pat_date < ref_date
    )
    formal_non_infringing = _is_formal_non_infringing(patent_analysis)

    if not exclusivity_clear:
        pathway = "EXCLUSIVITY_GATED_505B2_PREP"
        days_saved = 0
        excl_label = max_excl_code or "STATUTORY_EXCLUSIVITY"
        excl_iso = max_excl_date.isoformat() if max_excl_date is not None else "unknown"
        rationale = (
            f"Active FDA statutory exclusivity ({excl_label}) extends to {excl_iso} "
            f"({days_to_excl_expiry}d remaining); patent design-around cannot bypass statutory "
            f"exclusivity and can only prepare 505(b)(2) filing ahead of exclusivity expiry."
        )
    elif is_open_expired:
        pathway = "ANDA_505J_OR_505B2_IMMEDIATE_OPEN"
        days_saved = 0
        rationale = (
            "Orange Book patent and statutory exclusivity have expired; Card 07 formal "
            "non-infringement verification confirms zero residual claim overlap for "
            "generic ANDA 505(j) or improved 505(b)(2) entry."
        )
    elif formal_non_infringing:
        if domain == "DRUG_DEVICE_HARDWARE":
            pathway = "HARDWARE_505B2_PARAGRAPH_IV_DESIGN_AROUND"
        else:
            pathway = "PHARMA_505B2_PARAGRAPH_IV_DESIGN_AROUND"
        days_saved = max(0, days_to_patent_cliff if days_to_patent_cliff is not None else 0)
        rationale = (
            f"Statutory exclusivity is clear and Card 07 formally verified non-infringing "
            f"design-around across all parsed claims with positive control caught; unlocks "
            f"early 505(b)(2) / Paragraph IV entry ~{days_saved} days before patent expiry."
        )
    else:
        pathway = "WAIT_FOR_PATENT_CLIFF"
        days_saved = 0
        rationale = (
            "Statutory exclusivity is clear, but Card 07 formal non-infringement with "
            "positive-control verification did not succeed; wait for patent cliff."
        )

    return {
        "domain": domain,
        "pathway": pathway,
        "exclusivity_clear": exclusivity_clear,
        "max_exclusivity_date": max_excl_date.isoformat() if max_excl_date is not None else None,
        "max_exclusivity_code": max_excl_code,
        "days_to_exclusivity_expiry": days_to_excl_expiry,
        "max_patent_expire_date": max_pat_date.isoformat() if max_pat_date is not None else None,
        "days_to_patent_cliff": days_to_patent_cliff,
        "days_saved_by_design_around": days_saved,
        "formal_non_infringing": formal_non_infringing,
        "pathway_rationale": rationale,
        "not_legal_advice": True,
        "requires_patent_counsel_fto": True,
    }


def _extract_design_around_metrics(patent_analysis: Mapping[str, Any]) -> Dict[str, Any]:
    """Extract hitting-set cardinality, DOE corridor availability, and primary modifications."""
    alternatives = patent_analysis.get("design_around_alternatives")
    if not isinstance(alternatives, Sequence) or isinstance(alternatives, (str, bytes)):
        alternatives = []

    has_numeric_doe = False
    min_hitting_size: Optional[int] = None
    primary_modifications: List[Dict[str, Any]] = []
    primary_hitting_size: Optional[int] = None

    for idx, alt in enumerate(alternatives):
        if not isinstance(alt, Mapping):
            continue
        mods = alt.get("modifications") or []
        hsize_raw = alt.get("hitting_set_size")
        hsize = int(hsize_raw) if hsize_raw is not None else (len(mods) if isinstance(mods, Sequence) else None)
        if idx == 0:
            primary_hitting_size = hsize
            if isinstance(mods, Sequence):
                primary_modifications = [_json_safe(m) for m in mods]
        if hsize is not None and hsize > 0:
            if min_hitting_size is None or hsize < min_hitting_size:
                min_hitting_size = hsize
        if isinstance(mods, Sequence):
            for mod in mods:
                if isinstance(mod, Mapping) and mod.get("strategy") == "numeric_doe_excursion":
                    has_numeric_doe = True

    return {
        "alternatives_count": len(alternatives),
        "has_numeric_doe_corridor": has_numeric_doe,
        "primary_hitting_set_size": primary_hitting_size,
        "min_hitting_set_size": min_hitting_size,
        "primary_modifications": primary_modifications,
    }


def compute_breakout_score(
    fda_target: Mapping[str, Any],
    patent_analysis: Mapping[str, Any],
    pathway_info: Mapping[str, Any],
) -> Tuple[int, Dict[str, int]]:
    """Compute deterministic 0..100 breakout score strictly from observable verifiable features."""
    metrics = _extract_design_around_metrics(patent_analysis)
    days_to_cliff = pathway_info.get("days_to_patent_cliff")
    domain = pathway_info.get("domain")
    pathway = pathway_info.get("pathway")

    sole_source_pts = 25 if bool(fda_target.get("is_sole_source")) else 0
    rld_rs_pts = 10 if (bool(fda_target.get("rld")) or bool(fda_target.get("rs"))) else 0
    excl_pts = 15 if bool(pathway_info.get("exclusivity_clear")) else 0
    card07_pts = 25 if bool(pathway_info.get("formal_non_infringing")) else 0
    doe_pts = 10 if bool(metrics["has_numeric_doe_corridor"]) else 0

    hsize = metrics["min_hitting_set_size"]
    low_hs_pts = 10 if (hsize is not None and 1 <= hsize <= 2) else 0

    is_urgent = (
        domain == "DRUG_DEVICE_HARDWARE"
        or pathway == "ANDA_505J_OR_505B2_IMMEDIATE_OPEN"
        or (days_to_cliff is not None and 0 <= int(days_to_cliff) <= 365)
    )
    urgency_pts = 5 if is_urgent else 0

    breakdown = {
        "sole_source_monopoly": sole_source_pts,
        "rld_rs_reference": rld_rs_pts,
        "exclusivity_clear": excl_pts,
        "card07_formal_verified": card07_pts,
        "numeric_doe_corridor": doe_pts,
        "low_hitting_set_cardinality": low_hs_pts,
        "hardware_or_cliff_urgency": urgency_pts,
    }
    return sum(breakdown.values()), breakdown


def build_breakout_target_entry(
    fda_target: Mapping[str, Any],
    patent_analysis: Mapping[str, Any],
    openfda_index: Optional[Mapping[str, Any]] = None,
    reference_date: Optional[Any] = None,
) -> Dict[str, Any]:
    """Fuse an Orange Book target, openFDA context, and Card 07 analysis into a dossier entry."""
    enriched_target = dict(fda_target)
    openfda_match = _lookup_openfda_match(enriched_target, openfda_index)
    if openfda_match is not None:
        if openfda_match.get("dosage_forms"):
            enriched_target["openfda_dosage_forms"] = list(openfda_match["dosage_forms"])
        if openfda_match.get("routes"):
            enriched_target["openfda_routes"] = list(openfda_match["routes"])

    raw_pat = _clean_text(enriched_target.get("raw_patent_no") or enriched_target.get("Patent_No"))
    pat_id_raw = _clean_text(patent_analysis.get("patent_id")) or _clean_text(
        enriched_target.get("normalized_patent_id")
    )
    if not pat_id_raw and raw_pat:
        pat_id_raw = normalize_patent_id(raw_pat)
    norm_patent_id = normalize_patent_id(pat_id_raw) if pat_id_raw else ""

    pathway_info = classify_regulatory_pathway(
        enriched_target,
        patent_analysis,
        reference_date=reference_date,
    )
    score, breakdown = compute_breakout_score(enriched_target, patent_analysis, pathway_info)
    metrics = _extract_design_around_metrics(patent_analysis)

    infringed_claims = list(patent_analysis.get("infringed_claims") or [])
    non_infringing = bool(patent_analysis.get("non_infringing"))
    pos_caught = bool(patent_analysis.get("positive_control_caught"))
    mono_ok = bool(patent_analysis.get("monotonicity_verified", True))

    return _json_safe(
        {
            "Appl_No": _clean_text(enriched_target.get("Appl_No")),
            "Trade_Name": _clean_text(enriched_target.get("Trade_Name")),
            "Ingredient": _clean_text(enriched_target.get("Ingredient")),
            "applicant": _clean_text(enriched_target.get("applicant")),
            "source_cohort": _clean_text(enriched_target.get("source_cohort")) or "UNKNOWN",
            "window_status": _clean_text(enriched_target.get("window_status")) or "UNKNOWN",
            "is_sole_source": bool(enriched_target.get("is_sole_source")),
            "rld": bool(enriched_target.get("rld")),
            "rs": bool(enriched_target.get("rs")),
            "raw_patent_no": raw_pat,
            "patent_id": norm_patent_id,
            "publication_number": _clean_text(patent_analysis.get("publication_number")) or norm_patent_id,
            "office": _clean_text(patent_analysis.get("office")) or "USPTO",
            "patent_title": _clean_text(patent_analysis.get("title")),
            "patent_assignee": _clean_text(patent_analysis.get("assignee")),
            "domain": pathway_info["domain"],
            "pathway": pathway_info["pathway"],
            "exclusivity_clear": pathway_info["exclusivity_clear"],
            "max_exclusivity_date": pathway_info["max_exclusivity_date"],
            "max_exclusivity_code": pathway_info["max_exclusivity_code"],
            "exclusivity_decoded": decode_fda_exclusivity_code(pathway_info["max_exclusivity_code"]),
            "days_to_exclusivity_expiry": pathway_info["days_to_exclusivity_expiry"],
            "max_patent_expire_date": pathway_info["max_patent_expire_date"],
            "days_to_patent_cliff": pathway_info["days_to_patent_cliff"],
            "days_saved_by_design_around": pathway_info["days_saved_by_design_around"],
            "pathway_rationale": pathway_info["pathway_rationale"],
            "breakout_score": score,
            "score_breakdown": breakdown,
            "non_infringing": non_infringing,
            "infringed_claims": infringed_claims,
            "monotonicity_verified": mono_ok,
            "positive_control_caught": pos_caught,
            "all_alternatives_verified": bool(patent_analysis.get("all_alternatives_verified", non_infringing)),
            "claims_parsed": int(patent_analysis.get("claims_parsed") or 0),
            "independent_claims_count": int(patent_analysis.get("independent_claims_count") or 0),
            "dependent_claims_count": int(patent_analysis.get("dependent_claims_count") or 0),
            "design_around_alternatives_count": metrics["alternatives_count"],
            "primary_hitting_set_size": metrics["primary_hitting_set_size"],
            "has_numeric_doe_corridor": metrics["has_numeric_doe_corridor"],
            "primary_modifications": metrics["primary_modifications"],
            "openfda_match": (
                {
                    "active_ingredients": openfda_match.get("active_ingredients"),
                    "nda_applications": openfda_match.get("nda_applications"),
                    "earliest_approval_date": openfda_match.get("earliest_approval_date"),
                    "years_since_earliest_approval": openfda_match.get("years_since_earliest_approval"),
                    "dosage_forms": openfda_match.get("dosage_forms"),
                    "routes": openfda_match.get("routes"),
                }
                if openfda_match is not None
                else None
            ),
            "patent_receipt_sha256": patent_analysis.get("receipt_sha256"),
            "patent_intelligence": patent_analysis.get("patent_intelligence"),
            "not_legal_advice": True,
            "requires_patent_counsel_fto": True,
        }
    )


def _analyze_selected_target_live(
    target: Mapping[str, Any],
    doe_margin: float,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Run live Card 07 analysis for one selected FDA target, catching per-target fetch failures."""
    norm_pid = str(target["normalized_patent_id"])
    try:
        patent_res = analyze_patent_live(norm_pid, doe_margin=doe_margin)
    except Exception as exc:
        return None, {
            "Appl_No": target.get("Appl_No"),
            "Trade_Name": target.get("Trade_Name"),
            "patent_id": norm_pid,
            "error": str(exc)[:400],
        }
    if not patent_res.get("ok"):
        return dict(patent_res), {
            "Appl_No": target.get("Appl_No"),
            "Trade_Name": target.get("Trade_Name"),
            "patent_id": norm_pid,
            "error": "Card 07 formal non-infringement or positive-control verification returned ok=False",
        }
    return dict(patent_res), None


def run_f08_breakout_engine(
    *,
    max_targets: int = DEFAULT_MAX_TARGETS,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    doe_margin: float = DEFAULT_DOE_MARGIN,
    openfda_limit: int = DEFAULT_OPENFDA_LIMIT,
) -> Dict[str, Any]:
    """Run live Card 17 (Orange Book + openFDA) -> Card 07 design-around fusion breakout engine."""
    t0 = time.monotonic()
    timestamp_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    ob_report = scan_orange_book_live(horizon_days=horizon_days)
    if not ob_report.get("ok"):
        raise RuntimeError(
            f"Card 17 Orange Book live scan failed: {ob_report.get('error', 'unknown error')}"
        )

    fda_report = scan_fda_gaps(limit=openfda_limit)
    openfda_index = build_openfda_index(fda_report if fda_report.get("ok") else None)

    selected_targets = select_high_value_fda_targets(ob_report, max_targets=max_targets)
    if not selected_targets:
        raise RuntimeError("No high-value sole-source NDA targets selected from Card 17 Orange Book")

    def _worker(tgt: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        pat_res, err = _analyze_selected_target_live(tgt, doe_margin=doe_margin)
        return tgt, pat_res, err

    max_workers = min(2, max(1, len(selected_targets)))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = list(pool.map(_worker, selected_targets))

    breakout_dossier: List[Dict[str, Any]] = []
    failed_targets: List[Dict[str, Any]] = []
    ref_date_str = ob_report.get("reference_date")

    for tgt, pat_res, err in results:
        if err is not None:
            failed_targets.append(err)
        if pat_res is not None:
            entry = build_breakout_target_entry(
                tgt,
                pat_res,
                openfda_index=openfda_index,
                reference_date=ref_date_str,
            )
            breakout_dossier.append(entry)

    breakout_dossier.sort(
        key=lambda item: (-float(item["breakout_score"]), str(item["Appl_No"]), str(item["patent_id"]))
    )

    verified_entries = [
        e
        for e in breakout_dossier
        if e["non_infringing"] is True
        and e["positive_control_caught"] is True
        and e["infringed_claims"] == []
        and e["monotonicity_verified"] is True
    ]
    verified_hardware_count = sum(1 for e in verified_entries if e["domain"] == "DRUG_DEVICE_HARDWARE")
    verified_pharma_comp_count = sum(1 for e in verified_entries if e["domain"] == "PHARMA_COMPOSITION")
    hardware_targets_count = sum(1 for e in breakout_dossier if e["domain"] == "DRUG_DEVICE_HARDWARE")
    pharma_targets_count = sum(
        1 for e in breakout_dossier if e["domain"] in ("PHARMA_COMPOSITION", "PHARMA_METHOD_OR_SALT")
    )
    all_verified_pos_caught = bool(verified_entries) and all(
        e["positive_control_caught"] is True for e in verified_entries
    )

    ok = (
        len(verified_entries) >= 3
        and verified_hardware_count >= 1
        and verified_pharma_comp_count >= 1
        and all_verified_pos_caught
    )

    ob_summary = {
        "ok": bool(ob_report.get("ok")),
        "radar_id": ob_report.get("radar_id"),
        "source_url": ob_report.get("source_url"),
        "zip_sha256": ob_report.get("zip_sha256"),
        "reference_date": ob_report.get("reference_date"),
        "horizon_days": ob_report.get("horizon_days"),
        "active_rx_nda_count": ob_report.get("active_rx_nda_count"),
        "sole_source_nda_count": ob_report.get("sole_source_nda_count"),
        "upcoming_patent_cliffs_count": ob_report.get("upcoming_patent_cliffs_count"),
        "expired_patent_sole_source_count": ob_report.get("expired_patent_sole_source_count"),
        "receipt_sha256": ob_report.get("receipt_sha256"),
    }

    openfda_summary = {
        "ok": bool(fda_report.get("ok")),
        "radar_id": fda_report.get("radar_id"),
        "source_url": fda_report.get("source_url"),
        "applications_scanned": fda_report.get("applications_scanned"),
        "unique_ingredients": fda_report.get("unique_ingredients"),
        "sole_source_nda_count": fda_report.get("sole_source_nda_count"),
        "error": fda_report.get("error"),
    }

    deterministic_core = _json_safe(
        {
            "ok": ok,
            "card_id": CARD_ID,
            "doe_margin": doe_margin,
            "card17_orange_book_summary": ob_summary,
            "card17_openfda_summary": openfda_summary,
            "targets_selected": len(selected_targets),
            "targets_analyzed": len(breakout_dossier) + len(failed_targets),
            "formally_verified_targets_count": len(verified_entries),
            "hardware_targets_count": hardware_targets_count,
            "pharma_targets_count": pharma_targets_count,
            "pharma_composition_targets_count": verified_pharma_comp_count,
            "all_verified_positive_controls_caught": all_verified_pos_caught,
            "breakout_dossier": breakout_dossier,
            "failed_targets": failed_targets,
            "legal_disclaimer": LEGAL_DISCLAIMER,
        }
    )

    return {
        **deterministic_core,
        "timestamp_utc": timestamp_utc,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "receipt_sha256": _canonical_sha256(deterministic_core),
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Card F08: Patent Design-Around x FDA Regulatory Shortcut Breakout Engine",
    )
    parser.add_argument(
        "--max-targets",
        type=int,
        default=DEFAULT_MAX_TARGETS,
        help="Maximum sole-source NDA targets to analyze (default: %(default)s)",
    )
    parser.add_argument(
        "--horizon-days",
        type=int,
        default=DEFAULT_HORIZON_DAYS,
        help="Orange Book patent-cliff lookahead window in days (default: %(default)s)",
    )
    parser.add_argument(
        "--doe-margin",
        type=float,
        default=DEFAULT_DOE_MARGIN,
        help="Minimum DOE excursion safety margin for Card 07 (default: %(default)s)",
    )
    parser.add_argument(
        "--openfda-limit",
        type=int,
        default=DEFAULT_OPENFDA_LIMIT,
        help="Number of openFDA Drugs@FDA prescription records to scan (default: %(default)s)",
    )
    parser.add_argument(
        "--out-json",
        default="",
        help="Optional path to write full atomic UTF-8 JSON report",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    report = run_f08_breakout_engine(
        max_targets=args.max_targets,
        horizon_days=args.horizon_days,
        doe_margin=args.doe_margin,
        openfda_limit=args.openfda_limit,
    )
    if args.out_json:
        _atomic_write_json(args.out_json, report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
