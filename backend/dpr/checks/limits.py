"""Limit checks. Terrain and design speed are the DPR's own claims; unless a
reviewer has confirmed them, each limit is also evaluated under the strictest
NH case (plain terrain, ruling 100 km/h). A value that passes only because of
the declared terrain / speed goes to review (red-team fix 8)."""
from __future__ import annotations

from typing import List

from ..irc import excess, min_radius_superelevation, shortfall
from ..rules import Rule
from ..schema import DPRData, Finding
from .base import ev, missing, need, register, v

STRICT_TERRAIN = "plain"
STRICT_SPEED = 100.0


def _terrain(dpr: DPRData) -> str:
    return (dpr.meta.terrain.value or "").strip().lower()


@register("min_radius")
def min_radius(dpr: DPRData, rule: Rule) -> List[Finding]:
    g = dpr.geometry
    terrain = _terrain(dpr)
    tparams = rule.params.get("terrain", {})
    miss = need(design_speed_kmph=g.design_speed_kmph) + ([] if terrain in tparams else ["terrain"])
    if miss:
        return [missing(rule, miss, dpr=dpr, nums=[g.design_speed_kmph])]
    e, f = tparams[terrain]["e"], tparams[terrain]["f"]
    V = v(g.design_speed_kmph)
    rmin = min_radius_superelevation(V, e, f)
    conf = set(dpr.confirmed)
    strict = None
    if not {"terrain", "design_speed_kmph"} <= conf:
        Vs = V if "design_speed_kmph" in conf else max(V, STRICT_SPEED)
        ps = tparams[terrain] if "terrain" in conf else tparams[STRICT_TERRAIN]
        strict = min_radius_superelevation(Vs, ps["e"], ps["f"])
    targets = []
    if v(g.min_radius_m) is not None:
        targets.append(("adopted minimum", g.min_radius_m, "geometry.min_radius_m"))
    for i, c in enumerate(g.curves):
        if v(c.radius_m) is not None:
            targets.append((f"curve at {c.chainage or i + 1}", c.radius_m, f"geometry.curves[{i}].radius_m"))
    if not targets:
        return [missing(rule, ["curve radii"], dpr=dpr, request="Provide the horizontal curve schedule.")]
    out: List[Finding] = []
    for label, num, path in targets:
        R = v(num)
        fr = None
        if strict is not None and shortfall(R, rmin) == 0 and R < strict:
            fr = (f"passes only under the DPR's own unconfirmed terrain '{terrain}' / {V:g} km/h; "
                  f"needs {strict:,.0f} m for plain terrain at 100 km/h")
        out.append(ev(
            rule, shortfall(R, rmin) * 100,
            f"{label}: R {R:,.0f} m vs minimum {rmin:,.0f} m for {V:g} km/h ({terrain}, e={e}, f={f})",
            nums=[num, g.design_speed_kmph], values={"radius_m": R},
            expected={"min_radius_m": round(rmin, 1)} | ({"strict_min_radius_m": round(strict, 1)} if strict else {}),
            inputs=[path, "geometry.design_speed_kmph"], target=label, force_review=fr,
        ))
    return out


@register("max_gradient")
def max_gradient(dpr: DPRData, rule: Rule) -> List[Finding]:
    g = dpr.geometry
    terrain = _terrain(dpr)
    lim_tab = rule.params.get("limiting_pct", {})
    miss = need(max_gradient_pct=g.max_gradient_pct) + ([] if terrain in lim_tab else ["terrain"])
    if miss:
        return [missing(rule, miss, dpr=dpr, nums=[g.max_gradient_pct])]
    lim = float(lim_tab[terrain])
    got = v(g.max_gradient_pct)
    fr = None
    if "terrain" not in dpr.confirmed and got <= lim and got > float(lim_tab[STRICT_TERRAIN]):
        fr = (f"passes only under the DPR's own unconfirmed terrain '{terrain}'; "
              f"plain-terrain limit is {lim_tab[STRICT_TERRAIN]}%")
    return [ev(
        rule, excess(got, lim) * 100,
        f"Max gradient {got:g}% vs limiting {lim:g}% ({terrain})",
        nums=[g.max_gradient_pct], values={"max_gradient_pct": got}, expected={"limiting_pct": lim},
        inputs=["geometry.max_gradient_pct"], force_review=fr,
    )]


@register("min_lane_width")
def min_lane_width(dpr: DPRData, rule: Rule) -> List[Finding]:
    g = dpr.geometry
    if v(g.lane_width_m) is None:
        return [missing(rule, ["lane_width_m"], dpr=dpr, nums=[g.lane_width_m])]
    m = float(rule.params["min_m"])
    got = v(g.lane_width_m)
    return [ev(
        rule, shortfall(got, m) * 100, f"Lane width {got:g} m vs minimum {m:g} m",
        nums=[g.lane_width_m], values={"lane_width_m": got}, expected={"min_m": m},
        inputs=["geometry.lane_width_m"],
    )]


@register("min_eirr")
def min_eirr(dpr: DPRData, rule: Rule) -> List[Finding]:
    e = dpr.economics.eirr_pct
    if v(e) is None:
        return [missing(rule, ["eirr_pct"], dpr=dpr, nums=[e])]
    m = float(rule.params["min_pct"])
    got = v(e)
    return [ev(
        rule, shortfall(got, m) * 100, f"EIRR {got:g}% vs viability threshold {m:g}%",
        nums=[e], values={"eirr_pct": got}, expected={"min_pct": m}, inputs=["economics.eirr_pct"],
    )]
