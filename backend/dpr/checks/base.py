"""Check registry and helpers.

A check implementation receives (dpr, rule) and returns raw findings with a
nonconformity `score` (0 = perfectly consistent; 1 = at the edge of what
printed rounding / the rule allows; > 1 = violation) or an outcome of
missing_data. It never decides flag / pass: the engine does that in one place.

Missing data policy (red-team fix 4): a missing input is only "review" when it
looks like the extractor missed it (the term is printed somewhere in the DPR).
If the DPR never states a required design input, that omission IS the defect
and is flagged.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, Iterable, List, Optional

from ..rules import Rule
from ..schema import DPRData, Finding, SNum

CheckFn = Callable[[DPRData, Rule], List[Finding]]
REGISTRY: Dict[str, CheckFn] = {}


def register(impl: str):
    def deco(fn: CheckFn) -> CheckFn:
        if impl in REGISTRY:
            raise ValueError(f"duplicate check impl {impl}")
        REGISTRY[impl] = fn
        return fn
    return deco


def _pages(nums: Iterable[Optional[SNum]]) -> List[int]:
    out: List[int] = []
    for n in nums:
        if n is not None and n.page is not None and n.page not in out:
            out.append(n.page)
    return sorted(out)


def ev(rule: Rule, score: float, message: str, *, nums: Iterable[Optional[SNum]] = (),
       values: Optional[dict] = None, expected: Optional[dict] = None,
       inputs: Optional[List[str]] = None, target: Optional[str] = None,
       pages: Optional[List[int]] = None, force_review: Optional[str] = None,
       cap_review: Optional[str] = None) -> Finding:
    nums = list(nums)
    return Finding(
        rule_id=rule.id, impl=rule.impl, check=rule.check, title=rule.title,
        severity=rule.severity, outcome="consistent", score=float(score),
        message=message, pages=pages if pages is not None else _pages(nums),
        values=values or {}, expected=expected or {}, inputs=inputs or [],
        target=target, source=rule.source, force_review=force_review, cap_review=cap_review,
    )


# ------------------------------------------------------------------ missing data

# input name -> terms that would be printed if the DPR states it
INPUT_TERMS: Dict[str, List[str]] = {
    "base_cvpd": ["cvpd", "commercial vehicle", "aadt"],
    "growth_rate_pct": ["growth rate", "growth factor"],
    "years_to_opening": ["construction period", "year of opening", "opening year"],
    "design_life_years": ["design life", "design period"],
    "vdf": ["vdf", "vehicle damage factor"],
    "ldf": ["lane distribution"],
    "stated_msa": ["msa", "million standard axle"],
    "traffic_msa": ["msa", "million standard axle"],
    "pavement_msa": ["msa", "million standard axle"],
    "directional_split": ["directional split", "directional distribution"],
    "design_speed_kmph": ["design speed"],
    "carriageway_width_m": ["carriageway width", "width of carriageway"],
    "lane_width_m": ["lane width"],
    "eirr_pct": ["eirr", "economic internal rate"],
    "max_gradient_pct": ["gradient"],
    "civil cost": ["civil cost", "construction cost"],
    "length": ["length"],
    "length_km": ["length"],
    "BOQ": ["bill of quantities", "bill no"],
    "cost abstract": ["abstract of cost", "cost abstract"],
}

# input -> chapters where it must be printed. The term printed in some OTHER
# chapter does not count (MSA in the traffic chapter does not excuse a pavement
# chapter that never states it).
INPUT_SECTIONS: Dict[str, List[str]] = {
    "pavement_msa": ["pavement_design"],
    "traffic_msa": ["traffic_projection", "traffic_survey", "axle_load_survey"],
    "stated_msa": ["traffic_projection", "traffic_survey", "axle_load_survey", "pavement_design"],
    "vdf": ["axle_load_survey", "traffic_projection", "traffic_survey", "pavement_design"],
    "design_speed_kmph": ["geometric_design"],
    "carriageway_width_m": ["geometric_design"],
    "lane_width_m": ["geometric_design"],
    "max_gradient_pct": ["geometric_design"],
}


def _section_ranges(dpr: DPRData) -> Dict[str, range]:
    hits = sorted([h for h in dpr.sections.present if h.page], key=lambda h: h.page)
    out: Dict[str, range] = {}
    for i, h in enumerate(hits):
        end = hits[i + 1].page if i + 1 < len(hits) else 10 ** 6
        out[h.key] = range(h.page, max(end, h.page + 1))
    return out


REQUESTS = {
    "base_cvpd": "Provide the classified traffic volume count (commercial vehicles per day).",
    "growth_rate_pct": "Provide the traffic growth rates adopted for design.",
    "years_to_opening": "State the construction period / year of opening to traffic.",
    "design_life_years": "State the pavement design life.",
    "vdf": "Provide the axle load survey and the VDF adopted.",
    "ldf": "State the lane distribution factor adopted.",
    "stated_msa": "State the design traffic in MSA.",
    "traffic_msa": "State the design traffic in MSA in the traffic chapter.",
    "pavement_msa": "State the design MSA in the pavement design chapter.",
    "carriageway": "State the carriageway configuration (2-lane / 4-lane divided / 6-lane divided).",
    "length_km": "State the project length.",
    "carriageway_width_m": "State the main carriageway width.",
    "design_speed_kmph": "State the design speed adopted.",
    "terrain": "State the terrain classification.",
}


def is_dpr_stage(dpr: DPRData) -> bool:
    return (dpr.meta.stage.value or "dpr").lower() != "feasibility"


def missing(rule: Rule, what: List[str], *, dpr: Optional[DPRData] = None, request: Optional[str] = None,
            target: Optional[str] = None, nums: Iterable[Optional[SNum]] = (), note: str = "",
            defect_if_absent: bool = True) -> Finding:
    """Missing-input finding. If `dpr` is given and the DPR is at DPR stage, decide
    whether the omission is itself a defect (term never printed) or an extraction
    miss (term printed somewhere -> review, with the pages to look at)."""
    msg = "Cannot evaluate: missing " + ", ".join(what)
    defect = False
    look_pages: List[int] = []
    if dpr is not None and defect_if_absent and is_dpr_stage(dpr):
        if dpr.term_hits is None:
            # synthetic truth: a missing value really is absent. JSON: unknown -> review.
            defect = dpr.provenance == "synthetic"
        else:
            printed = False
            ranges = _section_ranges(dpr)
            for w in what:
                allowed = [ranges[k] for k in INPUT_SECTIONS.get(w, []) if k in ranges]
                for t in INPUT_TERMS.get(w, [w.lower()]):
                    pg = dpr.term_hits.get(t) or []
                    if w in INPUT_SECTIONS and allowed:  # chapter located: only hits inside it count
                        pg = [p for p in pg if any(p in r for r in allowed)]
                    if pg:
                        printed = True
                        look_pages += pg[:3]
            defect = not printed
        if defect:
            msg = "Not stated anywhere in the DPR: " + ", ".join(what) + ". A DPR must state this; omission is a defect."
        elif look_pages:
            msg += f". The term appears on p.{','.join(map(str, sorted(set(look_pages))[:6]))}: likely an extraction miss, check there."
    if note:
        msg += f" {note}"
    return Finding(
        rule_id=rule.id, impl=rule.impl, check=rule.check, title=rule.title,
        severity=rule.severity, outcome="missing_data", score=None,
        message=msg, pages=sorted(set(_pages(nums) + look_pages)), inputs=list(what),
        request=request or rule.request or " ".join(REQUESTS[w] for w in what if w in REQUESTS) or None,
        target=target, source=rule.source, missing_is_defect=defect,
    )


def v(n: Optional[SNum]) -> Optional[float]:
    return None if n is None else n.value


def need(**named: Optional[SNum]) -> List[str]:
    """Names of inputs whose value is missing."""
    return [k for k, n in named.items() if n is None or n.value is None]


# ------------------------------------------------------------------ print precision

def print_unit(x: float, cap: float = 1e5, floor: float = 0.01) -> float:
    """Coarsest power-of-ten unit the printed number is a multiple of (capped).
    45,67,00,000 -> 1e5 (printed as 45.67 crore). 12,345 -> 1. 3.75 -> 0.01."""
    x = abs(float(x))
    u = cap
    while u >= floor:
        q = x / u
        if abs(q - round(q)) < 1e-6 * max(1.0, q):
            return u
        u /= 10.0
    return floor


def fmt_inr(x: Optional[float]) -> str:
    if x is None:
        return "n/a"
    return f"Rs {x / 1e7:,.2f} cr"


# ------------------------------------------------------------------ naming helpers

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12, "xiii": 13, "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18}


def bill_key(bill_no: str, title: str = "") -> str:
    """Canonical bill identifier: 'Bill No. 4', 'BILL-4', '4', 'IV' -> '4'."""
    s = (bill_no or "").lower()
    s = re.sub(r"\b(bill|no|number|item|sub[- ]?head|schedule)\b\.?", " ", s)
    m = re.search(r"\d+[a-z]?", s)
    if m:
        return m.group(0).lstrip("0") or "0"
    for tok in re.findall(r"[a-z]+", s):
        if tok in _ROMAN:
            return str(_ROMAN[tok])
    t = re.sub(r"[^a-z]", "", (title or bill_no).lower())
    return t or (bill_no or "").strip().lower()


LAYER_PATTERNS = {
    "bc": r"\bbituminous concrete\b|\(bc\)|\bbc\b",
    "dbm": r"\bdense bituminous macadam\b|\(dbm\)|\bdbm\b",
    "wmm": r"\bwet mix macadam\b|\(wmm\)|\bwmm\b",
    "gsb": r"\bgranular sub[- ]?base\b|\(gsb\)|\bgsb\b",
}


def layer_key_of(text: Optional[str], declared: Optional[str] = None) -> Optional[str]:
    """Deterministic layer identification (red-team fix 12): the LLM's label is a
    hint, the description decides. Renaming an item no longer hides it."""
    t = (text or "").lower()
    for k, pat in LAYER_PATTERNS.items():
        if re.search(pat, t):
            return k
    d = (declared or "").strip().lower()
    return d if d in LAYER_PATTERNS else None
