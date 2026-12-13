"""Rule loading and edition-aware, context-aware selection.

Rules are data (YAML), not code. Each rule names an `impl` (a registered
check function), its source clause and code edition, an optional validity
window and optional applicability conditions.

Context the document declares about itself (stage, project type, report date,
terrain ...) is a claim, not a fact. A rule is only *skipped* because of a
context value when a reviewer has confirmed that value. If the value is
unconfirmed, the rule still runs and its findings are capped at "review"
("this would be skipped only if you confirm stage = feasibility"). A
contractor can no longer switch rules off by relabelling the document.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml
from pydantic import BaseModel, Field

from ..schema import Citation, DPRData

RULES_DIR = Path(__file__).parent

APPLY, SKIP, CONDITIONAL = "apply", "skip", "conditional"


class Rule(BaseModel):
    id: str
    impl: str
    check: str
    title: str
    severity: str
    source: Citation
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    applies_when: Dict = Field(default_factory=dict)
    params: Dict = Field(default_factory=dict)
    request: Optional[str] = None


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    s = str(s).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    try:
        return date.fromisoformat(s[:7] + "-01")
    except ValueError:
        pass
    try:
        y = int(s[:4])
        if 1950 <= y <= 2100:
            return date(y, 1, 1)
    except ValueError:
        pass
    return None


_CACHE: Dict[tuple, List[Rule]] = {}


def load_rules(rules_dir: Path = RULES_DIR) -> List[Rule]:
    """Cached on (dir, file mtimes): edits to the YAML are picked up immediately."""
    key = (str(rules_dir),) + tuple((p.name, p.stat().st_mtime_ns) for p in sorted(Path(rules_dir).glob("*.yaml")))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = _load_rules(rules_dir)
    return _CACHE[key]


def _load_rules(rules_dir: Path) -> List[Rule]:
    rules: List[Rule] = []
    for path in sorted(rules_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for r in data.get("rules", []) or []:
            rules.append(Rule(**r))
        if "required_sections" in data:
            default_src = data.get("default_source", {})
            for s in data["required_sections"]:
                src = s.get("source") or default_src
                rules.append(Rule(
                    id=f"CP-{s['key'].upper()}",
                    impl="section_present",
                    check="completeness",
                    title=f"Section present: {s['title']}",
                    severity=s.get("severity", "major"),
                    source=Citation(**src),
                    valid_from=s.get("valid_from"),
                    valid_to=s.get("valid_to"),
                    applies_when={**(s.get("applies_when") or {}), "stage": s.get("stages", ["feasibility", "dpr"])},
                    params={"key": s["key"], "synonyms": s.get("synonyms", []),
                            "content_terms": s.get("content_terms", []), "min_words": s.get("min_words", 25)},
                    request=s.get("request"),
                ))
    ids = [r.id for r in rules]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate rule ids: {sorted(dupes)}")
    return rules


def section_specs(rules: Optional[List[Rule]] = None) -> Dict[str, Dict]:
    rules = rules if rules is not None else load_rules()
    return {r.params["key"]: r.params for r in rules if r.impl == "section_present"}


def section_synonyms(rules: Optional[List[Rule]] = None) -> Dict[str, List[str]]:
    return {k: v.get("synonyms", []) for k, v in section_specs(rules).items()}


def report_date(dpr: DPRData) -> Optional[date]:
    return _parse_date(dpr.meta.report_date.value)


def _in_window(rule: Rule, d: Optional[date]) -> Tuple[bool, str]:
    vf, vt = _parse_date(rule.valid_from), _parse_date(rule.valid_to)
    if not (vf or vt):
        return True, ""
    if d is None:
        # No usable date: only the latest edition (open-ended window) applies.
        return (vt is None), "no report date; older edition skipped"
    if vf and d < vf:
        return False, f"report date {d} before {vf}"
    if vt and d >= vt:
        return False, f"report date {d} on/after {vt}"
    return True, ""


def applicable(rule: Rule, dpr: DPRData) -> Tuple[str, str]:
    """Return (APPLY | SKIP | CONDITIONAL, reason)."""
    ok, why = _in_window(rule, report_date(dpr))
    if not ok:
        return SKIP, why
    aw = rule.applies_when or {}
    conf = set(dpr.confirmed)
    reasons: List[str] = []
    stage = (dpr.meta.stage.value or "dpr").lower()
    if "stage" in aw and stage not in aw["stage"]:
        if "stage" in conf:
            return SKIP, f"not required at {stage} stage"
        reasons.append(f"skipped only if a reviewer confirms stage = {stage}")
    if "project_type" in aw:
        pt = (dpr.meta.project_type.value or "").lower()
        if pt and pt not in aw["project_type"]:
            if "project_type" in conf:
                return SKIP, f"project type {pt}"
            reasons.append(f"skipped only if a reviewer confirms project type = {pt}")
    if "min_length_km" in aw:
        L = dpr.meta.length_km.value
        if L is not None and L < aw["min_length_km"]:
            return SKIP, f"length {L} km < {aw['min_length_km']} km"
    if reasons:
        return CONDITIONAL, "; ".join(reasons)
    return APPLY, ""


def latest_edition_of(rule: Rule, rules: List[Rule]) -> Optional[Rule]:
    """The open-ended (current) rule of the same impl family, if `rule` is an older edition."""
    if rule.valid_to is None:
        return None
    fam = [r for r in rules if r.impl == rule.impl and r.valid_from and r.valid_to is None]
    return fam[0] if fam else None


def editions_applied(rules: List[Rule]) -> List[str]:
    seen = []
    for r in rules:
        tag = f"{r.source.code} {r.source.edition}"
        if r.source.code.startswith("IRC") and r.source.edition not in ("any", "n/a") and tag not in seen:
            seen.append(tag)
    return seen
