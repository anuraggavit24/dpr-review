"""Check engine: select rules for this DPR, run checks, decide flag/review/pass.

Decision policy (one place, applied to every check):

* missing_data, omission is a defect (never printed)   -> flag
* missing_data, likely extraction miss / unknown       -> review (with `request`)
* score <= lo                                          -> pass
* score >  hi, or >= hi when hi > lo                   -> flag
* lo < score < hi                                      -> review (conformal band)
* check set force_review and decision is pass          -> review
* check set cap_review, or the rule only runs because
  the document's own context is unconfirmed            -> flag becomes review
* flag/review whose inputs were not found on the cited
  page                                                 -> review, outcome extraction_error

lo = hi = the rule's tolerance unless calibrated thresholds are supplied.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from ..rules import APPLY, CONDITIONAL, SKIP, Rule, applicable, editions_applied, latest_edition_of, load_rules
from ..schema import DPRData, Finding
from . import arithmetic, completeness, cross_section, integrity, limits, plausibility  # noqa: F401
from .base import REGISTRY

SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}
DECISION_ORDER = {"flag": 0, "review": 1, "pass": 2}


class ReviewResult(BaseModel):
    findings: List[Finding] = Field(default_factory=list)
    rules_applied: List[str] = Field(default_factory=list)
    rules_skipped: List[Dict[str, str]] = Field(default_factory=list)
    editions: List[str] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)
    calibration: str = "rule tolerances"
    unconfirmed_context: List[str] = Field(default_factory=list)


def load_calibration(path: Optional[Path]) -> Dict:
    if path is None or not Path(path).exists():
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _ungrounded(f: Finding, ungrounded: List[str]) -> bool:
    for p in f.inputs:
        for u in ungrounded:
            if p == u or p.startswith(u + ".") or p.startswith(u + "["):
                return True
    return False


def decide(f: Finding, rule: Rule, calib: Dict, ungrounded: List[str]) -> Finding:
    if f.outcome == "missing_data" or f.score is None:
        f.outcome = "missing_data"
        f.decision = "flag" if f.missing_is_defect else "review"
    else:
        tol = float(rule.params.get("tolerance", 0.0))
        lo = hi = tol
        src = "rule tolerance"
        c = (calib.get("impls") or {}).get(f.impl)
        if c and c.get("calibrated"):
            lo, hi, src = float(c["lo"]), float(c["hi"]), f"calibrated (alpha={calib.get('alpha')})"
        s = f.score
        if s != s:  # NaN never passes
            f.decision, f.outcome = "review", "uncertain"
        elif s <= lo:
            f.decision, f.outcome = "pass", "consistent"
        elif s > hi or (hi > lo and s >= hi):
            f.decision, f.outcome = "flag", "inconsistency"
        else:
            f.decision, f.outcome = "review", "uncertain"
        f.thresholds = {"lo": round(lo, 6), "hi": round(hi, 6), "source": src}
        if f.decision == "pass" and f.force_review:
            f.decision, f.outcome = "review", "uncertain"
            f.message += f" [review: {f.force_review}]"
        if f.decision != "pass" and _ungrounded(f, ungrounded):
            f.decision, f.outcome = "review", "extraction_error"
            f.message += " [input value not found on the cited page: possible extraction error]"
    if f.decision == "flag" and f.cap_review:
        f.decision = "review"
        f.message += f" [capped at review: {f.cap_review}]"
    return f


def _collapse(findings: List[Finding]) -> List[Finding]:
    """Keep every non-pass finding; fold passes of per-element rules into one line."""
    by_rule: Dict[str, List[Finding]] = {}
    for f in findings:
        by_rule.setdefault(f.rule_id, []).append(f)
    out: List[Finding] = []
    for rid, fs in by_rule.items():
        passes = [f for f in fs if f.decision == "pass"]
        others = [f for f in fs if f.decision != "pass"]
        # reviews that share one reason (e.g. "passes only under unconfirmed terrain")
        # are folded into one line so the reviewer confirms once, not per curve
        groups: Dict[str, List[Finding]] = {}
        for f in others:
            if f.decision == "review" and f.force_review:
                groups.setdefault(f.force_review.split(";")[0], []).append(f)
            else:
                out.append(f)
        for reason, g in groups.items():
            if len(g) == 1:
                out.append(g[0])
                continue
            g0 = g[0].model_copy(deep=True)
            g0.message = f"{len(g)} elements: {g[0].message}"
            g0.pages = sorted({p for f in g for p in f.pages})
            g0.inputs = [i for f in g for i in f.inputs]
            g0.target = None
            out.append(g0)
        if len(passes) == 1:
            out.append(passes[0])
        elif len(passes) > 1:
            p0 = passes[0].model_copy(deep=True)
            worst = max((p.score or 0.0) for p in passes)
            p0.message = f"{len(passes)} of {len(fs)} checked elements consistent (max score {worst:.4f})"
            p0.target, p0.values, p0.expected, p0.pages, p0.inputs = None, {}, {}, [], []
            p0.score = worst
            out.append(p0)
    return out


def run_checks(dpr: DPRData, rules: Optional[List[Rule]] = None, calibration: Optional[Dict] = None,
               collapse: bool = True) -> ReviewResult:
    rules = rules if rules is not None else load_rules()
    calib = calibration or {}
    res = ReviewResult()
    applied: List[Rule] = []
    date_unconfirmed = "report_date" not in dpr.confirmed
    # If the document claims "feasibility" (unconfirmed) but carries a BOQ, the
    # claim is contradicted by its own content: evaluate it as a DPR.
    declared = dpr
    if ((dpr.meta.stage.value or "").lower() == "feasibility" and "stage" not in dpr.confirmed
            and dpr.boq.bills):
        dpr = dpr.model_copy(deep=True)
        dpr.meta.stage.value = "dpr"
    for r in rules:
        status, why = applicable(r, dpr)
        if status == SKIP:
            res.rules_skipped.append({"id": r.id, "reason": why})
            continue
        fn = REGISTRY.get(r.impl)
        if fn is None:
            res.rules_skipped.append({"id": r.id, "reason": f"no implementation '{r.impl}'"})
            continue
        applied.append(r)
        found = fn(declared if r.impl == "stage_consistency" else dpr, r)
        if status == CONDITIONAL:
            for f in found:
                f.cap_review = why
        # An older code edition was chosen by the DPR's own (unconfirmed) date:
        # also run the current edition; anything that fails ONLY under the
        # current edition goes to review (backdating defence).
        newer = latest_edition_of(r, rules) if date_unconfirmed else None
        if newer is not None and REGISTRY.get(newer.impl):
            for g in REGISTRY[newer.impl](dpr, newer):
                g = decide(g, newer, {}, dpr.ungrounded)
                if g.decision == "flag":
                    g.rule_id = f"{newer.id}*"
                    g.decision = "review"
                    g.outcome = "uncertain"
                    g.message = (f"Passes under IRC edition {r.source.edition} selected by the DPR's own report date "
                                 f"({dpr.meta.report_date.value}), fails under {newer.source.edition}: {g.message}. "
                                 f"Confirm the report date.")
                    res.findings.append(g)
        for f in found:
            res.findings.append(decide(f, r, calib, dpr.ungrounded))
    if collapse:
        res.findings = _collapse(res.findings)
    res.findings.sort(key=lambda f: (DECISION_ORDER.get(f.decision, 9), SEVERITY_ORDER.get(f.severity, 9), f.rule_id))
    res.rules_applied = [r.id for r in applied]
    res.editions = editions_applied(applied)
    for f in res.findings:
        res.counts[f.decision] = res.counts.get(f.decision, 0) + 1
        res.counts[f.outcome] = res.counts.get(f.outcome, 0) + 1
    from ..schema import CONTEXT_FIELDS
    res.unconfirmed_context = [c for c in CONTEXT_FIELDS if c not in dpr.confirmed]
    if calib.get("impls"):
        res.calibration = f"calibrated thresholds (alpha={calib.get('alpha')})"
    return res


__all__ = ["run_checks", "decide", "load_calibration", "ReviewResult", "APPLY"]
