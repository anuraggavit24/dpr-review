"""Synthetic DPR generator.

Produces an internally consistent DPR (the "clean" ground truth) whose numbers
follow the same IRC relations the checks use. It is NOT a substitute for a
real DPR: it exists to build and score the checker under full control. Real
public DPRs are run separately and reported separately.

Clean documents still carry realistic printing noise (MSA rounded, abstract in
crore to 2 decimals, BOQ quantities with a small allowance for junctions) so
that tolerances and conformal thresholds are calibrated against something
other than exact zeros.
"""
from __future__ import annotations

import random
from datetime import date
from typing import Optional

from ..irc import design_msa, min_radius_superelevation
from ..rules import load_rules
from ..schema import (
    CONTEXT_FIELDS, BOQ, AbstractLine, Bill, BOQItem, Cost, Curve, DPRData, Economics, Geometry, Layer,
    Meta, Pavement, SectionHit, Sections, SNum, SStr, Traffic,
)

PLACES = [
    ("Maharashtra", ["Nashik", "Dhule", "Jalna", "Satara", "Solapur", "Latur", "Akola", "Wardha"]),
    ("Karnataka", ["Hubballi", "Belagavi", "Tumakuru", "Hassan", "Ballari", "Vijayapura"]),
    ("Madhya Pradesh", ["Sagar", "Rewa", "Katni", "Betul", "Satna", "Guna"]),
    ("Telangana", ["Karimnagar", "Nizamabad", "Khammam", "Adilabad", "Warangal"]),
    ("Gujarat", ["Rajkot", "Bhuj", "Palanpur", "Godhra", "Amreli"]),
    ("Odisha", ["Sambalpur", "Angul", "Bargarh", "Balangir", "Keonjhar"]),
]

SECTION_TITLES = {
    "executive_summary": "Executive Summary",
    "traffic_survey": "Traffic Surveys",
    "axle_load_survey": "Axle Load Survey",
    "traffic_projection": "Traffic Projection",
    "geotechnical_investigation": "Geotechnical Investigation",
    "geometric_design": "Geometric Design",
    "pavement_design": "Pavement Design",
    "drainage_structures": "Drainage and Cross Drainage Structures",
    "environmental_screening": "Environmental Screening",
    "land_acquisition": "Land Acquisition",
    "utility_relocation": "Utility Relocation",
    "road_safety_audit": "Road Safety Audit",
    "cost_estimate": "Cost Estimate",
    "economic_analysis": "Economic Analysis",
    "boq": "Bill of Quantities",
}
SECTION_ORDER = list(SECTION_TITLES)
FEASIBILITY_SECTIONS = ["executive_summary", "traffic_survey", "axle_load_survey", "traffic_projection",
                        "geometric_design", "pavement_design", "environmental_screening", "land_acquisition",
                        "cost_estimate", "economic_analysis"]

WIDTH = {"2-lane": 7.0, "4-lane-divided": 14.0, "6-lane-divided": 21.0}
LANES_WORD = {"2-lane": "Two-laning with paved shoulders", "4-lane-divided": "Four-laning",
              "6-lane-divided": "Six-laning"}


def _rule_params():
    rules = load_rules()
    ldf_tables = []
    radius = None
    for r in rules:
        if r.impl == "ldf_edition":
            ldf_tables.append((r.valid_from, r.valid_to, r.params["table"]))
        if r.impl == "min_radius":
            radius = r.params["terrain"]
    return ldf_tables, radius


def _ldf_for(d: date, cw: str, tables) -> float:
    for vf, vt, table in tables:
        f = date.fromisoformat(vf) if vf else date.min
        t = date.fromisoformat(vt) if vt else date.max
        if f <= d < t:
            return float(table[cw])
    return float(tables[-1][2][cw])


def n(value, page: Optional[int] = None) -> SNum:
    return SNum(value=value, page=page)


def s(value, page: Optional[int] = None) -> SStr:
    return SStr(value=value, page=page)


def generate(seed: int, stage: Optional[str] = None, report_date: Optional[str] = None,
             carriageway: Optional[str] = None) -> DPRData:
    rng = random.Random(seed)
    ldf_tables, radius_params = _rule_params()

    state, towns = rng.choice(PLACES)
    a, b = rng.sample(towns, 2)
    nh = rng.choice([44, 48, 52, 53, 160, 161, 166, 30, 34, 548, 753])
    cw = carriageway or rng.choices(["4-lane-divided", "2-lane", "6-lane-divided"], [0.6, 0.3, 0.1])[0]
    stg = stage or rng.choices(["dpr", "feasibility"], [0.85, 0.15])[0]
    if report_date:
        rd = date.fromisoformat(report_date)
    else:
        rd = date(rng.randint(2009, 2025), rng.randint(1, 12), 1)
    ptype = rng.choices(["upgrade", "new"], [0.6, 0.4])[0]
    L = round(rng.uniform(12, 85), 3)
    terrain = rng.choices(["plain", "rolling", "mountainous"], [0.6, 0.3, 0.1])[0]
    V = {"plain": 100.0, "rolling": 80.0, "mountainous": 50.0}[terrain]
    W = WIDTH[cw]

    meta = Meta(
        project_name=s(f"{LANES_WORD[cw]} of {a}-{b} section of NH-{nh}"),
        state=s(state), report_date=s(rd.isoformat()), stage=s(stg), project_type=s(ptype),
        length_km=n(L), terrain=s(terrain), carriageway=s(cw),
    )

    # ---------------------------------------------------------- traffic
    cv_range = {"2-lane": (1500, 5000), "4-lane-divided": (4000, 14000), "6-lane-divided": (12000, 25000)}[cw]
    cvpd = float(rng.randint(*cv_range))
    r = round(rng.uniform(5.0, 7.5), 1)
    # VDF realistic for the traffic level (stays above the PL-VDF plausibility floor)
    vdf_lo = {"plain": 3.0, "rolling": 3.0, "mountainous": 2.0}[terrain]
    vdf = round(rng.uniform(vdf_lo, 5.5), 2)
    life = 15.0 if rd < date(2018, 12, 1) else 20.0
    x = float(rng.choice([2, 3]))
    ldf = _ldf_for(rd, cw, ldf_tables)
    split_stated = None
    split = 1.0
    if cw != "2-lane":
        if rng.random() < 0.7:
            split_stated = round(rng.uniform(0.50, 0.55), 2)
            split = split_stated
        else:
            split = 0.5
    msa_exact = design_msa(cvpd, r, x, life, vdf, ldf, split)
    msa = round(msa_exact, 1) if msa_exact < 50 else float(round(msa_exact))
    traffic = Traffic(
        base_year=n(float(rd.year - 1)), base_cvpd=n(cvpd),
        directional_split=n(split_stated), growth_rate_pct=n(r), vdf=n(vdf), ldf=n(ldf),
        design_life_years=n(life), years_to_opening=n(x), stated_msa=n(msa),
    )

    # ---------------------------------------------------------- pavement
    bc = 40.0 if msa < 30 else 50.0
    dbm = float(min(150, max(60, round((40 + 1.1 * msa) / 5) * 5)))
    wmm, gsb = 250.0, float(rng.choice([200, 250, 300]))
    pav_msa = msa
    if cw == "2-lane" and rd >= date(2015, 1, 1) and msa < 20:
        pav_msa = 20.0  # IRC:SP:73 minimum, as real 2-lane DPRs adopt
    pavement = Pavement(
        design_cbr=n(float(rng.randint(6, 12))), stated_msa=n(pav_msa),
        layers=[
            Layer(name="Bituminous Concrete (BC)", key="bc", thickness_mm=n(bc)),
            Layer(name="Dense Bituminous Macadam (DBM)", key="dbm", thickness_mm=n(dbm)),
            Layer(name="Wet Mix Macadam (WMM)", key="wmm", thickness_mm=n(wmm)),
            Layer(name="Granular Sub-base (GSB)", key="gsb", thickness_mm=n(gsb)),
        ],
    )

    # ---------------------------------------------------------- geometry
    tp = radius_params[terrain]
    rmin = min_radius_superelevation(V, tp["e"], tp["f"])
    curves = []
    ch = 0.0
    for i in range(rng.randint(4, 12)):
        ch += rng.uniform(0.8, L / 6)
        if ch >= L:
            break
        R = round(rmin * rng.uniform(1.15, 4.0) / 10) * 10
        km = int(ch)
        curves.append(Curve(chainage=f"Km {km}+{int((ch - km) * 1000):03d}", radius_m=n(float(R))))
    if not curves:
        curves.append(Curve(chainage="Km 1+200", radius_m=n(float(round(rmin * 1.5 / 10) * 10))))
    grad_rng = {"plain": (0.5, 2.5), "rolling": (2.0, 4.0), "mountainous": (4.0, 5.8)}[terrain]
    geometry = Geometry(
        design_speed_kmph=n(V), min_radius_m=n(min(c.radius_m.value for c in curves)),
        max_gradient_pct=n(round(rng.uniform(*grad_rng), 1)), lane_width_m=n(3.5),
        carriageway_width_m=n(W), curves=curves,
    )

    # ---------------------------------------------------------- BOQ
    Lm = L * 1000.0

    def item(desc, unit, qty, rate, key=None):
        qty = round(qty, 2)
        rate = float(round(rate))
        return BOQItem(desc=desc, layer_key=key, unit=unit, qty=n(qty), rate=n(float(rate)),
                       amount=n(float(round(qty * rate))))

    def ls(desc, amount):
        return BOQItem(desc=desc, unit="LS", amount=n(float(round(amount))))

    def layer_qty(t_mm):
        return Lm * W * t_mm / 1000.0 * (1.0 + rng.uniform(0.0, 0.06))

    bills = [
        Bill(bill_no="1", title="Site Clearance and Dismantling", items=[
            item("Clearing and grubbing road land", "sqm", Lm * 60, rng.randint(15, 30)),
            ls("Dismantling of existing structures", rng.uniform(0.5e7, 2.5e7)),
        ]),
        Bill(bill_no="2", title="Earthwork", items=[
            item("Construction of embankment with approved material", "cum", Lm * (W + 6) * 1.4, rng.randint(180, 320)),
            item("Construction of subgrade and earthen shoulders", "cum", Lm * (W + 4) * 0.5, rng.randint(250, 400)),
        ]),
        Bill(bill_no="3", title="Granular Sub-base and Base Courses", items=[
            item("Granular sub-base (GSB)", "cum", layer_qty(gsb), rng.randint(1600, 2200), "gsb"),
            item("Wet mix macadam (WMM)", "cum", layer_qty(wmm), rng.randint(2000, 2600), "wmm"),
        ]),
        Bill(bill_no="4", title="Bituminous Courses", items=[
            item("Prime coat", "sqm", Lm * W, rng.randint(25, 40)),
            item("Tack coat", "sqm", Lm * W * 2, rng.randint(10, 18)),
            item("Dense bituminous macadam (DBM)", "cum", layer_qty(dbm), rng.randint(8000, 11000), "dbm"),
            item("Bituminous concrete (BC)", "cum", layer_qty(bc), rng.randint(10000, 13500), "bc"),
        ]),
        Bill(bill_no="5", title="Culverts", items=[
            item("Pipe culverts", "nos", rng.randint(int(L * 0.6), int(L * 1.2) + 1), rng.randint(8, 15) * 1e5),
            item("Box culverts", "nos", rng.randint(int(L * 0.2), int(L * 0.5) + 1), rng.randint(30, 60) * 1e5),
        ]),
        Bill(bill_no="6", title="Bridges", items=[
            item("Minor bridges", "nos", rng.randint(2, 8), rng.uniform(2.5, 7.0) * 1e7),
        ]),
        Bill(bill_no="7", title="Junctions", items=[
            item("At-grade junction improvement", "nos", rng.randint(4, 15), rng.randint(20, 60) * 1e5),
        ]),
        Bill(bill_no="8", title="Road Safety and Furniture", items=[
            item("Signs, markings, crash barriers", "km", L, rng.randint(20, 40) * 1e5),
        ]),
        Bill(bill_no="9", title="Drainage and Protection Works", items=[
            item("Lined roadside drains", "m", Lm * rng.uniform(0.3, 0.8), rng.randint(2500, 4000)),
        ]),
    ]
    for bl in bills:
        bl.stated_total = n(float(sum(i.amount.value for i in bl.items)))

    abstract = [AbstractLine(bill_no=bl.bill_no, title=bl.title, amount=n(float(round(bl.stated_total.value, -5))))
                for bl in bills]
    civil = float(sum(x.amount.value for x in abstract))
    cost = Cost(
        abstract=abstract, civil_cost=n(civil), cost_per_km=n(float(round(civil / L, -5))),
        total_project_cost=n(float(round(civil * rng.uniform(1.25, 1.45), -5))),
    )

    keys = SECTION_ORDER if stg == "dpr" else FEASIBILITY_SECTIONS
    sections = Sections(present=[SectionHit(key=k, heading=SECTION_TITLES[k]) for k in keys])

    return DPRData(
        meta=meta, sections=sections, traffic=traffic, pavement=pavement, geometry=geometry,
        boq=BOQ(bills=bills if stg == "dpr" else []), cost=cost,
        economics=Economics(eirr_pct=n(round(rng.uniform(12.5, 24.0), 2))),
        provenance="synthetic", confirmed=list(CONTEXT_FIELDS),
    )


def recompute_dependent(dpr: DPRData) -> None:
    """Propagate BOQ changes up the chain the way a consultant's spreadsheet would:
    item amount -> bill total -> abstract -> civil cost -> cost per km."""
    for bl in dpr.boq.bills:
        bl.stated_total.value = float(sum(i.amount.value for i in bl.items if i.amount.value is not None))
    by_no = {bl.bill_no: bl for bl in dpr.boq.bills}
    for line in dpr.cost.abstract:
        if line.bill_no in by_no:
            line.amount.value = float(round(by_no[line.bill_no].stated_total.value, -5))
    recompute_costs(dpr)


def recompute_costs(dpr: DPRData) -> None:
    civil = float(sum(x.amount.value for x in dpr.cost.abstract))
    dpr.cost.civil_cost.value = civil
    L = dpr.meta.length_km.value
    if L:
        dpr.cost.cost_per_km.value = float(round(civil / L, -5))
