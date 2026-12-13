"""Plausibility checks (red-team fixes 3 and 8): bound the DPR's inputs and its
claims about itself, so a self-consistent lie or a relabelled document fails."""
from __future__ import annotations

from typing import List, Optional

from ..rules import Rule, report_date
from ..schema import DPRData, Finding, SNum
from .base import ev, missing, register, v


def _get(dpr: DPRData, path: str) -> Optional[SNum]:
    obj = dpr
    for part in path.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj if isinstance(obj, SNum) else None


@register("input_range")
def input_range(dpr: DPRData, rule: Rule) -> List[Finding]:
    p = rule.params
    num = _get(dpr, p["path"])
    if num is None or num.value is None:
        return []  # absence is handled by the checks that consume the input
    x = num.value
    lo, hi = p.get("min"), p.get("max")
    if lo is not None and x < lo:
        score = (lo - x) / max(abs(lo), 1e-9) * 100 + 1.0
        how = p.get("below", "flag")
        return [ev(rule, score if how == "flag" else 0.0,
                   f"{p['path']} = {x:g} is below {lo:g}",
                   nums=[num], values={p["path"]: x}, expected={"min": lo}, inputs=[p["path"]],
                   force_review=None if how == "flag" else f"below {lo:g}")]
    if hi is not None and x > hi:
        score = (x - hi) / max(abs(hi), 1e-9) * 100 + 1.0
        how = p.get("above", "review")
        return [ev(rule, score if how == "flag" else 0.0,
                   f"{p['path']} = {x:g} is above {hi:g}",
                   nums=[num], values={p["path"]: x}, expected={"max": hi}, inputs=[p["path"]],
                   force_review=None if how == "flag" else f"above {hi:g}")]
    return [ev(rule, 0.0, f"{p['path']} = {x:g} within [{lo}, {hi}]", nums=[num], values={p["path"]: x},
               inputs=[p["path"]])]


@register("vdf_plausible")
def vdf_plausible(dpr: DPRData, rule: Rule) -> List[Finding]:
    t = dpr.traffic
    if v(t.vdf) is None or v(t.base_cvpd) is None:
        return []
    cw = (dpr.meta.carriageway.value or "").lower()
    cvpd = v(t.base_cvpd)
    # indicative table is per direction of design; use the heavier-direction CVPD for divided roads
    if "divided" in cw:
        cvpd *= max(v(t.directional_split) or 0.5, 0.5)
    hilly = (dpr.meta.terrain.value or "").lower() in ("mountainous", "steep")
    if hilly and "terrain" not in dpr.confirmed:
        hilly = False  # unconfirmed hilly claim would lower the floor: use the plain value
    ind = None
    for upto, plain, hill in rule.params["bands"]:
        if cvpd <= upto:
            ind = hill if hilly else plain
            break
    floor = ind * float(rule.params.get("floor_factor", 0.6))
    vdf = v(t.vdf)
    survey = dpr.sections.has("axle_load_survey")
    measured = survey is not None and survey.content_ok is not False and dpr.provenance != "synthetic"
    if vdf < floor and measured:
        # A low VDF backed by an axle-load survey chapter is evidence, not a lie (NH-102B:
        # 1.27 from a 2-day survey, re-derived from its own table). Review, never flag.
        return [ev(rule, 0.0,
                   f"VDF {vdf:g} is below {floor:.2f} (0.6 x indicative {ind}) but an axle-load survey chapter is "
                   f"present (p.{survey.page}): verify the VDF against the survey table.",
                   nums=[t.vdf], values={"vdf": vdf}, expected={"indicative_vdf": ind, "floor": round(floor, 2)},
                   inputs=["traffic.vdf"], pages=[p for p in (t.vdf.page, survey.page) if p],
                   force_review="low VDF backed by an axle-load survey: check the survey table")]
    if vdf < floor:
        return [ev(rule, (floor - vdf) / floor * 100 + 1.0,
                   f"VDF {vdf:g} is below {floor:.2f} (= {rule.params.get('floor_factor')} x indicative {ind} "
                   f"for {cvpd:,.0f} CVPD in the design direction). A low VDF lowers MSA and pavement thickness.",
                   nums=[t.vdf, t.base_cvpd], values={"vdf": vdf}, expected={"indicative_vdf": ind, "floor": round(floor, 2)},
                   inputs=["traffic.vdf", "traffic.base_cvpd"])]
    fr = f"VDF {vdf:g} above {rule.params.get('ceiling')}" if vdf > float(rule.params.get("ceiling", 99)) else None
    return [ev(rule, 0.0, f"VDF {vdf:g} vs floor {floor:.2f} (indicative {ind})", nums=[t.vdf],
               values={"vdf": vdf}, expected={"floor": round(floor, 2)}, inputs=["traffic.vdf"], force_review=fr)]


@register("survey_recency")
def survey_recency(dpr: DPRData, rule: Rule) -> List[Finding]:
    d = report_date(dpr)
    by = v(dpr.traffic.base_year)
    if d is None:
        return [missing(rule, ["report date"], defect_if_absent=False,
                        note="The code edition is chosen by report date; it must be stated.")]
    if by is None:
        return []
    age = d.year - by
    maxa = rule.params.get("max_age_years", 3)
    if age < 0:
        return [ev(rule, 2.0, f"Traffic survey year {by:g} is after the report date {d}: the report date "
                              f"(which selects the code edition) is inconsistent",
                   nums=[dpr.traffic.base_year, dpr.meta.report_date], values={"survey_year": by, "report_date": str(d)},
                   inputs=["traffic.base_year", "meta.report_date"])]
    if age > maxa:
        return [ev(rule, 1.0 + (age - maxa), f"Traffic survey ({by:g}) is {age:g} years older than the report ({d})",
                   nums=[dpr.traffic.base_year], values={"survey_year": by}, expected={"max_age_years": maxa},
                   inputs=["traffic.base_year", "meta.report_date"])]
    return [ev(rule, 0.0, f"Survey {by:g}, report {d}", inputs=["traffic.base_year"])]


@register("design_speed_min")
def design_speed_min(dpr: DPRData, rule: Rule) -> List[Finding]:
    V = v(dpr.geometry.design_speed_kmph)
    terrain = (dpr.meta.terrain.value or "").lower()
    table = rule.params["table"]
    if V is None or terrain not in table:
        return []
    ruling, minimum = table[terrain]
    if V < minimum:
        return [ev(rule, (minimum - V) / minimum * 100 + 1.0,
                   f"Design speed {V:g} km/h is below the NH minimum {minimum} km/h for {terrain} terrain",
                   nums=[dpr.geometry.design_speed_kmph], values={"design_speed": V},
                   expected={"ruling": ruling, "minimum": minimum}, inputs=["geometry.design_speed_kmph"])]
    fr = None
    if V < ruling:
        fr = f"design speed {V:g} below ruling {ruling} km/h for {terrain}: needs justification"
    if "terrain" not in dpr.confirmed and terrain != "plain" and V < table["plain"][1]:
        fr = (f"design speed {V:g} km/h is acceptable only because the DPR declares '{terrain}' terrain "
              f"(unconfirmed); plain-terrain minimum is {table['plain'][1]} km/h")
    return [ev(rule, 0.0, f"Design speed {V:g} km/h ({terrain}: ruling {ruling}, minimum {minimum})",
               nums=[dpr.geometry.design_speed_kmph], inputs=["geometry.design_speed_kmph"], force_review=fr)]


@register("width_consistency")
def width_consistency(dpr: DPRData, rule: Rule) -> List[Finding]:
    cw = (dpr.meta.carriageway.value or "").lower()
    lanes = rule.params["lanes"].get(cw)
    W, lw = v(dpr.geometry.carriageway_width_m), v(dpr.geometry.lane_width_m)
    if lanes is None or W is None or lw is None:
        return []
    exp = lanes * lw
    dev = abs(W - exp)
    return [ev(rule, dev / float(rule.params.get("abs_tol_m", 0.25)),
               f"Carriageway width {W:g} m vs {lanes} lanes x {lw:g} m = {exp:g} m ({cw})",
               nums=[dpr.geometry.carriageway_width_m, dpr.geometry.lane_width_m],
               values={"carriageway_width_m": W}, expected={"lanes_x_lane_width": exp},
               inputs=["geometry.carriageway_width_m", "geometry.lane_width_m", "meta.carriageway"])]


@register("stage_consistency")
def stage_consistency(dpr: DPRData, rule: Rule) -> List[Finding]:
    stage = (dpr.meta.stage.value or "").lower()
    markers = rule.params.get("dpr_markers", [])
    present = [m for m in markers if dpr.sections.has(m)]
    if dpr.boq.bills and "boq" not in present:
        present.append("boq (extracted bills)")
    if not stage:
        return [missing(rule, ["stage"], defect_if_absent=False,
                        note="Stage decides which chapters are required; reviewer must confirm it.")]
    if stage == "feasibility" and present:
        return [ev(rule, 2.0,
                   f"Document declares itself a feasibility report but contains DPR-stage content: "
                   f"{', '.join(present)}. DPR-stage requirements are applied.",
                   pages=[dpr.meta.stage.page] if dpr.meta.stage.page else [],
                   values={"declared_stage": stage, "dpr_content": present}, inputs=["meta.stage"])]
    return [ev(rule, 0.0, f"Declared stage '{stage}' consistent with content", inputs=["meta.stage"])]


@register("min_design_msa")
def min_design_msa(dpr: DPRData, rule: Rule) -> List[Finding]:
    cw = (dpr.meta.carriageway.value or "").lower()
    if cw not in rule.params.get("carriageway", []):
        return []
    m = dpr.pavement.stated_msa
    if v(m) is None:
        return []  # absence is handled by the MSA checks
    lim = float(rule.params["min_msa"])
    got = v(m)
    if got < lim:
        return [ev(rule, (lim - got) / lim * 100 + 1.0,
                   f"Pavement designed for {got:g} msa; IRC:SP:73 requires at least {lim:g} msa for 2-lane NH",
                   nums=[m], values={"pavement_msa": got}, expected={"min_msa": lim}, inputs=["pavement.stated_msa"])]
    return [ev(rule, 0.0, f"Pavement {got:g} msa >= {lim:g} msa minimum", nums=[m], inputs=["pavement.stated_msa"])]
