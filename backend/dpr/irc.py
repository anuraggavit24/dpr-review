"""Deterministic engineering formulas used by the checks.

Nothing here calls an LLM. Every function is small enough to verify by hand,
and every constant that comes from a code is passed in from a YAML rule so the
code edition stays traceable.
"""
from __future__ import annotations

import math
from typing import Optional


def design_msa(
    base_cvpd: float,
    growth_rate_pct: float,
    years_to_opening: float,
    design_life_years: float,
    vdf: float,
    ldf: float,
    directional_split: float = 1.0,
) -> float:
    """Cumulative design traffic in million standard axles (IRC:37 formula).

        N = 365 * [(1 + r)^n - 1] / r * A * D * F

    A = initial traffic (CVPD) in the year of opening
      = P * (1 + r)^x, P = base-year CVPD, x = years to opening
    D = lane distribution factor, F = VDF, n = design life, r = growth rate.

    `directional_split` converts two-way CVPD into the design direction for
    divided carriageways; pass 1.0 for single carriageways where the IRC
    lane distribution factor already applies to both directions.

    The cumulative-growth formula is the same in IRC:37-2001, -2012 and -2018;
    what changes between editions is the lane distribution factor table, which
    lives in the rules YAML, not here.
    """
    r = growth_rate_pct / 100.0
    a = base_cvpd * directional_split * (1.0 + r) ** years_to_opening
    if r == 0:
        growth = design_life_years
    else:
        growth = ((1.0 + r) ** design_life_years - 1.0) / r
    n = 365.0 * growth * a * ldf * vdf
    return n / 1e6


def min_radius_superelevation(design_speed_kmph: float, e: float, f: float) -> float:
    """Minimum horizontal radius from the IRC:73 equilibrium relation.

        R = V^2 / (127 * (e + f))

    V in km/h, e = maximum superelevation, f = side friction factor.
    """
    return design_speed_kmph ** 2 / (127.0 * (e + f))


def rel_dev(stated: float, expected: float, eps: float = 1e-9) -> float:
    """Relative deviation |stated - expected| / |expected|."""
    return abs(stated - expected) / max(abs(expected), eps)


def shortfall(value: float, minimum: float) -> float:
    """How far below a minimum, as a fraction of the minimum (0 if compliant)."""
    if minimum <= 0:
        return 0.0
    return max(0.0, (minimum - value) / minimum)


def excess(value: float, maximum: float) -> float:
    """How far above a maximum, as a fraction of the maximum (0 if compliant)."""
    if maximum <= 0:
        return 0.0
    return max(0.0, (value - maximum) / maximum)


def safe(x: Optional[float]) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))
