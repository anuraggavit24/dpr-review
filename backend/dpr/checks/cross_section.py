"""Witness-chain checks: one fact verified along independent paths.

traffic inputs --(IRC:37)--> recomputed MSA  ==  stated MSA (traffic chapter)
                                                ==  stated MSA (pavement chapter)
pavement layers x length x width          ==  BOQ layer quantities
"""
from __future__ import annotations

from typing import List

from ..irc import design_msa
from ..rules import Rule
from ..schema import DPRData, Finding
from .base import ev, layer_key_of, missing, need, print_unit, register, v

DIVIDED = ("4-lane-divided", "6-lane-divided", "8-lane-divided")


def _carriageway(dpr: DPRData) -> str:
    return (dpr.meta.carriageway.value or "").strip().lower()


@register("msa_recompute")
def msa_recompute(dpr: DPRData, rule: Rule) -> List[Finding]:
    """Directional check (red-team fix 5): understating MSA beyond printed rounding
    plus `under` is flagged; overstating beyond `over` goes to review.
    Missing secondary inputs are replaced by the assumption MOST favourable to the
    DPR (red-team fix 4), so a flag survives any value the consultant could claim."""
    t = dpr.traffic
    miss = need(base_cvpd=t.base_cvpd, growth_rate_pct=t.growth_rate_pct, vdf=t.vdf, ldf=t.ldf, stated_msa=t.stated_msa)
    cw = _carriageway(dpr)
    if not cw:
        miss.append("carriageway")
    if miss:
        return [missing(rule, miss, dpr=dpr, nums=[t.stated_msa])]
    assumed = []
    convention = False
    x = v(t.years_to_opening)
    if x is None:
        x = 0.0
        assumed.append("years to opening = 0 (lowest possible)")
    n = v(t.design_life_years)
    if n is None:
        n = 15.0
        assumed.append("design life = 15 y (lowest code value)")
    if cw in DIVIDED:
        split = v(t.directional_split)
        if split is None:
            split = 0.5  # IRC convention when not stated; also the lowest possible value
            convention = True
        split = max(split, 0.5)  # below 0.5 is impossible by definition; PL-SPLIT flags it
    else:
        split = 1.0
    exp = design_msa(v(t.base_cvpd), v(t.growth_rate_pct), x, n, v(t.vdf), v(t.ldf), split)
    st = v(t.stated_msa)
    under_p, over_p = float(rule.params.get("under", 0.02)), float(rule.params.get("over", 0.15))
    rounding = print_unit(st, cap=1, floor=0.01) / 2 / max(exp, 1e-9)
    tol_under = under_p + rounding
    dev = (st - exp) / max(exp, 1e-9)
    score = max(0.0, -dev) / tol_under
    force = None
    if dev > over_p + rounding:
        force = f"stated MSA {dev:.0%} above recomputed (conservative, but pads pavement cost)"
    if assumed and score <= 1.0:
        force = "inputs missing; consistent only under the most favourable assumption: " + ", ".join(assumed)
    note = (" Assumed: " + "; ".join(assumed) + ".") if assumed else ""
    if convention:
        note += " Directional split not stated: 0.5 used (IRC convention)."
    return [ev(
        rule, score,
        f"Stated {st:,.1f} MSA vs recomputed {exp:,.1f} MSA ({dev:+.1%}) "
        f"(CVPD {v(t.base_cvpd):,.0f}, r {v(t.growth_rate_pct)}%, x {x:g} y, n {n:g} y, VDF {v(t.vdf)}, "
        f"LDF {v(t.ldf)}, split {split}). Understatement allowed: {tol_under:.1%}.{note}",
        nums=[t.stated_msa, t.base_cvpd, t.growth_rate_pct, t.vdf, t.ldf, t.design_life_years, t.years_to_opening],
        values={"stated_msa": st},
        expected={"recomputed_msa": round(exp, 2), "deviation": round(dev, 4)},
        inputs=["traffic.stated_msa", "traffic.base_cvpd", "traffic.growth_rate_pct", "traffic.vdf",
                "traffic.ldf", "traffic.design_life_years", "traffic.years_to_opening"],
        force_review=force,
    )]


@register("ldf_edition")
def ldf_edition(dpr: DPRData, rule: Rule) -> List[Finding]:
    t = dpr.traffic
    cw = _carriageway(dpr)
    table = rule.params.get("table", {})
    if v(t.ldf) is None or not cw:
        return [missing(rule, need(ldf=t.ldf) + ([] if cw else ["carriageway"]), dpr=dpr, nums=[t.ldf])]
    if cw not in table:
        return [missing(rule, [f"LDF table entry for '{cw}'"], nums=[t.ldf], defect_if_absent=False,
                        note="Add the carriageway type to the rule table.")]
    exp = float(table[cw])
    got = v(t.ldf)
    return [ev(
        rule, abs(got - exp) / 0.005,
        f"LDF {got} adopted for {cw}; IRC:37-{rule.source.edition} gives {exp}",
        nums=[t.ldf], values={"ldf": got, "carriageway": cw}, expected={"ldf": exp},
        inputs=["traffic.ldf", "meta.carriageway"],
    )]


@register("msa_cross_volume")
def msa_cross_volume(dpr: DPRData, rule: Rule) -> List[Finding]:
    a, b = dpr.traffic.stated_msa, dpr.pavement.stated_msa
    miss = need(traffic_msa=a, pavement_msa=b)
    if miss:
        return [missing(rule, miss, dpr=dpr, nums=[a, b])]
    tol = print_unit(v(a), cap=1) / 2 + print_unit(v(b), cap=1) / 2 + 1e-9
    # Real DPRs legitimately design for MORE than the traffic MSA (e.g. NH-102B: 3 msa
    # computed, 20 msa adopted as the IRC:SP:73 minimum). Only a pavement designed for
    # LESS traffic than the traffic chapter derives is a defect; more goes to review.
    under = max(0.0, v(a) - v(b)) / tol
    over = v(b) - v(a) > tol
    if over and (dpr.meta.carriageway.value or "").lower() == "2-lane" and abs(v(b) - 20.0) < 1e-6:
        over = False  # 20 msa adopted as the IRC:SP:73 minimum (NH-102B does exactly this)
    return [ev(
        rule, under,
        f"Traffic chapter {v(a):,.1f} MSA vs pavement chapter {v(b):,.1f} MSA",
        nums=[a, b], values={"pavement_msa": v(b)}, expected={"traffic_msa": v(a)},
        inputs=["traffic.stated_msa", "pavement.stated_msa"],
        force_review=(f"pavement designed for {v(b):g} MSA, above the {v(a):g} MSA derived from traffic: "
                      f"confirm a code minimum (e.g. IRC:SP:73) or other reason is stated") if over else None,
    )]


@register("layer_quantity")
def layer_quantity(dpr: DPRData, rule: Rule) -> List[Finding]:
    L, W = dpr.meta.length_km, dpr.geometry.carriageway_width_m
    all_layers = [(i, l) for i, l in enumerate(dpr.pavement.layers) if v(l.thickness_mm) is not None]
    layers = [(i, l, layer_key_of(l.name, l.key)) for i, l in all_layers]
    keyed = [(i, l, k) for i, l, k in layers if k]
    if not dpr.boq.bills:
        return []  # no BOQ: AR-* rules and CP-BOQ report it
    if all_layers and not keyed:
        return [missing(rule, ["identifiable pavement layers (BC/DBM/WMM/GSB)"], defect_if_absent=False,
                        nums=[l.thickness_mm for _, l in all_layers])]
    if not keyed:
        return [missing(rule, ["pavement layers"], dpr=dpr)]
    miss = need(length_km=L, carriageway_width_m=W)
    if miss:
        return [missing(rule, miss, dpr=dpr)]
    allow = float(rule.params.get("extra_allowance", 0.0))
    over_tol, under_tol = float(rule.params.get("over_tol", 0.02)), float(rule.params.get("under_tol", 0.03))
    out: List[Finding] = []
    for li, layer, key in keyed:
        items = [(bi, ii, it) for bi, b in enumerate(dpr.boq.bills) for ii, it in enumerate(b.items)
                 if layer_key_of(it.desc, it.layer_key) == key]
        if not items:
            out.append(ev(rule, 2.0, f"{layer.name} ({v(layer.thickness_mm):g} mm) is in the pavement design "
                                     f"but no BOQ item provides it", nums=[layer.thickness_mm],
                          inputs=[f"pavement.layers[{li}].thickness_mm"], target=layer.name))
            continue
        if any(v(it.qty) is None for _, _, it in items):
            out.append(ev(rule, 2.0, f"BOQ item for {layer.name} has no quantity (lump sum): cannot be reconciled "
                                     f"with the design thickness", nums=[it.amount for _, _, it in items],
                          inputs=[f"boq.bills[{bi}].items[{ii}].qty" for bi, ii, _ in items], target=layer.name))
            continue
        qty = sum(v(it.qty) for _, _, it in items)
        exp = v(L) * 1000.0 * v(W) * v(layer.thickness_mm) / 1000.0
        hi = exp * (1.0 + allow)
        if qty > hi:
            score = (qty - hi) / (hi * over_tol)
        elif qty < exp:
            score = (exp - qty) / (exp * under_tol)
        else:
            score = 0.0
        out.append(ev(
            rule, score,
            f"{layer.name} {v(layer.thickness_mm):g} mm: BOQ {qty:,.0f} cum vs design {exp:,.0f} cum "
            f"(allowed {exp * (1 - under_tol):,.0f} to {hi * (1 + over_tol):,.0f}; {qty / exp - 1:+.1%})",
            nums=[layer.thickness_mm, L, W] + [it.qty for _, _, it in items],
            values={"boq_qty_cum": qty},
            expected={"design_qty_cum": round(exp, 1), "max_qty_cum": round(hi * (1 + over_tol), 1)},
            inputs=[f"pavement.layers[{li}].thickness_mm", "meta.length_km", "geometry.carriageway_width_m"]
                   + [f"boq.bills[{bi}].items[{ii}].qty" for bi, ii, _ in items],
            target=layer.name,
        ))
    return out
