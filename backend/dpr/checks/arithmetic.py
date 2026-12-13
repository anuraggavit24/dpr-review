"""Arithmetic, pricing and BOQ-structure checks.

Scores are |deviation| / allowed rounding, where the allowed rounding comes
from how precisely the numbers are printed (red-team fix 5). Score > 1 means
the gap cannot be explained by rounding.
"""
from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from ..rules import Rule, report_date
from ..schema import DPRData, Finding
from .base import bill_key, ev, fmt_inr, is_dpr_stage, layer_key_of, missing, print_unit, register, v

SOR_DIR = Path(__file__).resolve().parent.parent / "sor"


def _no_boq(dpr: DPRData) -> bool:
    return not dpr.boq.bills


def _boq_missing(dpr: DPRData, rule: Rule) -> List[Finding]:
    if not is_dpr_stage(dpr):
        return []  # a feasibility report has no BOQ (stage itself is policed by PL-STAGE)
    return [missing(rule, ["BOQ"], dpr=dpr, request="Provide the bill of quantities volume.")]


@register("boq_item_amount")
def boq_item_amount(dpr: DPRData, rule: Rule) -> List[Finding]:
    if _no_boq(dpr):
        return _boq_missing(dpr, rule)
    out: List[Finding] = []
    for bi, bill in enumerate(dpr.boq.bills):
        for ii, it in enumerate(bill.items):
            q, r, a = v(it.qty), v(it.rate), v(it.amount)
            if q is None or r is None or a is None:
                continue  # lump sums are policed by AR-LUMPSUM
            exp = q * r
            # amount rounding + quantity printed to 2 dp (half a hundredth times the rate)
            tol = print_unit(a) / 2 + abs(r) * 0.005 + 0.01
            base = f"boq.bills[{bi}].items[{ii}]"
            out.append(ev(
                rule, abs(a - exp) / tol,
                f"Bill {bill.bill_no} item '{it.desc[:60]}': amount {a:,.0f} vs qty x rate {exp:,.0f} "
                f"(rounding allows +/-{tol:,.0f})",
                nums=[it.qty, it.rate, it.amount],
                values={"qty": q, "rate": r, "amount": a},
                expected={"amount": round(exp, 2), "allowed_rounding": round(tol, 2)},
                inputs=[f"{base}.qty", f"{base}.rate", f"{base}.amount"],
                target=f"Bill {bill.bill_no} / {it.desc[:40]}",
                force_review="negative quantity/rate/amount (deduction item: check it is genuine)"
                if min(q, r, a) < 0 else None,
            ))
    return out


@register("boq_bill_total")
def boq_bill_total(dpr: DPRData, rule: Rule) -> List[Finding]:
    if _no_boq(dpr):
        return _boq_missing(dpr, rule)
    out: List[Finding] = []
    for bi, bill in enumerate(dpr.boq.bills):
        st = v(bill.stated_total)
        amounts = [v(it.amount) for it in bill.items]
        if st is None or not amounts or any(a is None for a in amounts):
            out.append(missing(rule, ["bill total" if st is None else "item amounts"], dpr=dpr,
                               target=f"Bill {bill.bill_no}", nums=[bill.stated_total]))
            continue
        exp = sum(amounts)
        tol = print_unit(st) / 2 + sum(print_unit(a) for a in amounts) / 2 + 0.01
        out.append(ev(
            rule, abs(st - exp) / tol,
            f"Bill {bill.bill_no} ({bill.title}): stated total {fmt_inr(st)} vs sum of items {fmt_inr(exp)}",
            nums=[bill.stated_total], values={"stated_total": st},
            expected={"sum_of_items": round(exp, 2), "allowed_rounding": round(tol, 2)},
            inputs=[f"boq.bills[{bi}].stated_total"] + [f"boq.bills[{bi}].items[{i}].amount" for i in range(len(bill.items))],
            target=f"Bill {bill.bill_no}",
        ))
    return out


def _bill_total(bill) -> Optional[float]:
    st = v(bill.stated_total)
    if st is not None:
        return st
    amounts = [v(it.amount) for it in bill.items]
    if amounts and all(a is not None for a in amounts):
        return sum(amounts)
    return None


@register("abstract_vs_boq")
def abstract_vs_boq(dpr: DPRData, rule: Rule) -> List[Finding]:
    """Every abstract line must match a BOQ bill and every BOQ bill must appear in
    the abstract (red-team fix 4: renaming bills no longer hides a mismatch)."""
    if not dpr.cost.abstract:
        return [missing(rule, ["cost abstract"], dpr=dpr, request="Provide the abstract of cost.")]
    if _no_boq(dpr):
        return _boq_missing(dpr, rule)
    bills: Dict[str, tuple] = {}
    out: List[Finding] = []
    for i, b in enumerate(dpr.boq.bills):
        k = bill_key(b.bill_no, b.title)
        if k in bills:
            out.append(ev(rule, 2.0, f"Two BOQ bills resolve to the same number '{k}': "
                                     f"'{bills[k][1].bill_no}' and '{b.bill_no}'",
                          inputs=[f"boq.bills[{i}].bill_no"], target=f"Bill {b.bill_no}"))
            continue
        bills[k] = (i, b)
    seen = set()
    for ai, line in enumerate(dpr.cost.abstract):
        amt = v(line.amount)
        k = bill_key(line.bill_no, line.title)
        hit = bills.get(k)
        if hit is None and re.search(r"(?i)\butilit(y|ies)\s+shifting|land acquisition|forest clearance",
                                     line.title or ""):
            # Departmental / non-BOQ heads (utility shifting, LA, forest) are legitimately
            # estimated outside the BOQ (Imphal-Jiribam Pkg-V): review, not a phantom cost.
            out.append(ev(rule, 0.0, f"Abstract line '{line.title}' ({fmt_inr(amt)}) is a non-BOQ head; "
                                     f"check its separate estimate", nums=[line.amount],
                          inputs=[f"cost.abstract[{ai}].amount"], target=f"Abstract {line.bill_no}",
                          force_review="non-BOQ cost head"))
            continue
        if hit is None:
            out.append(ev(rule, 2.0, f"Abstract line '{line.bill_no} {line.title}' ({fmt_inr(amt)}) has no "
                                     f"matching BOQ bill: cost not backed by quantities",
                          nums=[line.amount], values={"abstract_amount": amt}, inputs=[f"cost.abstract[{ai}].amount"],
                          target=f"Abstract {line.bill_no}"))
            continue
        seen.add(k)
        bi, bill = hit
        exp = _bill_total(bill)
        if amt is None or exp is None:
            out.append(missing(rule, ["abstract amount" if amt is None else "BOQ bill total"], dpr=dpr,
                               target=f"Bill {bill.bill_no}", nums=[line.amount]))
            continue
        tol = print_unit(amt) / 2 + print_unit(exp) / 2 + 0.01
        out.append(ev(
            rule, abs(amt - exp) / tol,
            f"Abstract line {line.bill_no} ({line.title}): {fmt_inr(amt)} vs BOQ bill total {fmt_inr(exp)}",
            nums=[line.amount, bill.stated_total],
            values={"abstract_amount": amt}, expected={"boq_total": round(exp, 2), "allowed_rounding": round(tol, 2)},
            inputs=[f"cost.abstract[{ai}].amount", f"boq.bills[{bi}].stated_total"],
            target=f"Bill {bill.bill_no}",
        ))
    for k, (bi, bill) in bills.items():
        if k not in seen:
            out.append(ev(rule, 2.0, f"BOQ bill '{bill.bill_no} {bill.title}' ({fmt_inr(_bill_total(bill))}) "
                                     f"is missing from the cost abstract",
                          nums=[bill.stated_total], inputs=[f"boq.bills[{bi}].stated_total"],
                          target=f"Bill {bill.bill_no}"))
    return out


@register("civil_cost_sum")
def civil_cost_sum(dpr: DPRData, rule: Rule) -> List[Finding]:
    cc = v(dpr.cost.civil_cost)
    amounts = [v(l.amount) for l in dpr.cost.abstract]
    if cc is None or not amounts or any(a is None for a in amounts):
        return [missing(rule, ["civil cost" if cc is None else "abstract amounts"], dpr=dpr,
                        nums=[dpr.cost.civil_cost])]
    exp = sum(amounts)
    tol = print_unit(cc) / 2 + sum(print_unit(a) for a in amounts) / 2 + 0.01
    return [ev(
        rule, abs(cc - exp) / tol,
        f"Civil cost {fmt_inr(cc)} vs sum of abstract {fmt_inr(exp)}",
        nums=[dpr.cost.civil_cost], values={"civil_cost": cc},
        expected={"sum_of_abstract": round(exp, 2), "allowed_rounding": round(tol, 2)},
        inputs=["cost.civil_cost"] + [f"cost.abstract[{i}].amount" for i in range(len(amounts))],
    )]


@register("cost_per_km")
def cost_per_km(dpr: DPRData, rule: Rule) -> List[Finding]:
    cc, L, ck = v(dpr.cost.civil_cost), v(dpr.meta.length_km), v(dpr.cost.cost_per_km)
    if ck is None:
        return []  # optional figure; civil cost itself is checked by AR-CIVIL
    if cc is None or L is None or L <= 0:
        return [missing(rule, [n for n, x in (("civil cost", cc), ("length", L)) if x is None or x <= 0],
                        dpr=dpr, nums=[dpr.cost.cost_per_km])]
    exp = cc / L
    tol = print_unit(ck) / 2 + print_unit(cc) / 2 / L + 0.01
    return [ev(
        rule, abs(ck - exp) / tol,
        f"Stated cost/km {fmt_inr(ck)} vs civil cost / length {fmt_inr(exp)}",
        nums=[dpr.cost.cost_per_km, dpr.cost.civil_cost, dpr.meta.length_km],
        values={"cost_per_km": ck}, expected={"cost_per_km": round(exp, 2), "allowed_rounding": round(tol, 2)},
        inputs=["cost.cost_per_km", "cost.civil_cost", "meta.length_km"],
    )]


@register("rounding_bias")
def rounding_bias(dpr: DPRData, rule: Rule) -> List[Finding]:
    """Sign test: honest rounding residuals go both ways. Salami padding under the
    per-item tolerance pushes them all one way."""
    res = []
    for b in dpr.boq.bills:
        for it in b.items:
            q, r, a = v(it.qty), v(it.rate), v(it.amount)
            if q is not None and r is not None and a is not None:
                d = a - q * r
                if abs(d) > 0.5:
                    res.append(d)
    n = len(res)
    if n < rule.params.get("min_items", 8):
        return []
    k = sum(1 for d in res if d > 0)
    kk = max(k, n - k)
    p = sum(math.comb(n, j) for j in range(kk, n + 1)) / 2 ** n * 2
    share = kk / n
    excess = sum(res)
    msg = (f"{n} items with residual > Rs 0.5: {k} up, {n - k} down (two-sided p = {p:.4f}); "
           f"net {'excess' if excess > 0 else 'shortfall'} Rs {abs(excess):,.0f}")
    biased = p < rule.params.get("p_value", 0.01) and share >= rule.params.get("min_share", 0.8)
    return [ev(rule, 0.0, msg, values={"n": n, "up": k, "p_value": round(p, 6), "net_residual": round(excess, 2)},
               force_review="systematic one-sided rounding across BOQ items" if biased else None)]


@register("lump_sum_measurable")
def lump_sum_measurable(dpr: DPRData, rule: Rule) -> List[Finding]:
    if _no_boq(dpr):
        return []
    terms = [t.lower() for t in rule.params.get("measurable_terms", [])]
    out: List[Finding] = []
    total = ls_total = 0.0
    for bi, b in enumerate(dpr.boq.bills):
        for ii, it in enumerate(b.items):
            a = v(it.amount)
            if a is None:
                continue
            total += a
            is_ls = v(it.qty) is None or v(it.rate) is None or (it.unit or "").strip().lower() in ("ls", "l.s.", "lump sum", "lumpsum")
            if not is_ls:
                continue
            ls_total += a
            desc = (it.desc or "").lower()
            hit = next((t for t in terms if t in desc), None) or layer_key_of(it.desc)
            if hit:
                out.append(ev(rule, 1.0 + a / 1e7,
                              f"Bill {b.bill_no} '{it.desc[:60]}' is measurable work ('{hit}') priced as a lump sum "
                              f"{fmt_inr(a)}: quantity x rate cannot be checked",
                              nums=[it.amount], values={"amount": a, "unit": it.unit},
                              inputs=[f"boq.bills[{bi}].items[{ii}].amount"], target=f"Bill {b.bill_no} / {it.desc[:40]}"))
    share = ls_total / total if total else 0.0
    lim = rule.params.get("max_ls_share", 0.05)
    out.append(ev(rule, 0.0, f"Lump-sum items are {share:.1%} of BOQ value (review above {lim:.0%})",
                  values={"ls_share": round(share, 4)},
                  force_review=f"lump sums {share:.1%} of BOQ" if share > lim else None))
    return out


# ------------------------------------------------------------------ SoR

def _load_sor(dpr: DPRData) -> Optional[Dict]:
    d = report_date(dpr) or date.today()
    state = (dpr.meta.state.value or "").strip().lower()
    best = None
    for p in sorted(SOR_DIR.glob("*.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        prov = data.get("provenance", "real")
        if prov == "synthetic" and dpr.provenance != "synthetic":
            continue  # never price a real DPR against test bands
        if prov != "synthetic" and dpr.provenance == "synthetic":
            continue
        st = str(data.get("state", "")).strip().lower()
        if st not in ("*", state):
            continue
        vf = date.fromisoformat(str(data.get("valid_from", "1900-01-01")))
        vt = date.fromisoformat(str(data.get("valid_to", "2999-12-31")))
        if vf <= d <= vt:
            best = {**data, "_file": p.name}
    return best


@register("rate_vs_sor")
def rate_vs_sor(dpr: DPRData, rule: Rule) -> List[Finding]:
    if _no_boq(dpr):
        return []
    sor = _load_sor(dpr)
    if sor is None:
        f = missing(rule, [f"Schedule of Rates for {dpr.meta.state.value or 'unknown state'} "
                           f"{dpr.meta.report_date.value or ''}".strip()], defect_if_absent=False)
        f.message = ("No SoR loaded for this state and date, so rates are NOT checked. "
                     "This is the largest overpricing route; load the state SoR.")
        return [f]
    items = sor.get("items", [])
    out: List[Finding] = []
    for bi, b in enumerate(dpr.boq.bills):
        for ii, it in enumerate(b.items):
            r = v(it.rate)
            if r is None:
                continue
            desc = (it.desc or "").lower()
            match = next((s for s in items if any(m.lower() in desc for m in s.get("match", []))), None)
            if match is None:
                continue
            lo, hi = float(match["min"]), float(match["max"])
            if r > hi:
                score = 1.0 + (r - hi) / hi * 100
            else:
                score = 0.0
            out.append(ev(rule, score,
                          f"Bill {b.bill_no} '{it.desc[:50]}': rate Rs {r:,.0f}/{it.unit or match.get('unit')} vs "
                          f"SoR band Rs {lo:,.0f}-{hi:,.0f} ({sor['_file']})",
                          nums=[it.rate], values={"rate": r}, expected={"sor_min": lo, "sor_max": hi},
                          inputs=[f"boq.bills[{bi}].items[{ii}].rate"], target=f"Bill {b.bill_no} / {it.desc[:40]}",
                          force_review="rate below SoR band (check specification / quantity)" if r < lo else None))
    return out



@register("rate_vs_own_sor")
def rate_vs_own_sor(dpr: DPRData, rule: Rule) -> List[Finding]:
    """Point-rate check by SoR reference.

    (a) The SoR table printed in the DPR must equal the official SoR file for the same
        reference. Inflating the printed SoR and the BOQ together is the consistent way
        to overprice; this catches it.
    (b) Every BOQ rate that carries a SoR reference is compared with that SoR rate:
        below SoR -> review (wrong mapping or specification); above SoR x max_markup ->
        review (lead / carriage / hill-area factors must be shown).
    """
    sor = _load_sor(dpr) if dpr.provenance != "synthetic" else None
    official = {str(x["ref"]): float(x["rate"]) for x in (sor or {}).get("point_rates", [])}
    printed = {e.ref: e for e in dpr.boq.sor_table if v(e.rate) is not None}
    if not official and not printed:
        return []
    p = rule.params or {}
    rel = float(p.get("table_tolerance", 0.005))
    markup = float(p.get("max_markup", 1.6))
    out: List[Finding] = []
    for i, (ref, e) in enumerate(printed.items()):
        if ref not in official:
            continue
        pr, of = v(e.rate), official[ref]
        diff = abs(pr - of) / of if of else 0.0
        out.append(ev(rule, 1.0 + diff * 100 if diff > rel else 0.0,
                      f"SoR {ref} printed in the DPR at Rs {pr:,.2f} vs Rs {of:,.2f} in the official "
                      f"{sor.get('name', 'SoR')} ({sor['_file']})",
                      nums=[e.rate], values={"printed": pr}, expected={"official": of},
                      inputs=[f"boq.sor_table[{i}].rate"], target=f"SoR {ref}"))
    for bi, b in enumerate(dpr.boq.bills):
        for ii, it in enumerate(b.items):
            r = v(it.rate)
            if r is None or not it.sor_ref:
                continue
            base = v(printed[it.sor_ref].rate) if it.sor_ref in printed else official.get(it.sor_ref)
            if not base:
                continue
            ratio = r / base
            reason = None
            if ratio < 1 - rel:
                reason = f"rate is {ratio:.2f}x its SoR rate: below the schedule (check the SoR mapping / specification)"
            elif ratio > markup:
                reason = (f"rate is {ratio:.2f}x its SoR rate (allowed up to {markup}x without justification): "
                          f"lead, carriage or area factors must be shown")
            f = ev(rule, 0.0,
                   f"Bill {b.bill_no} '{it.desc[:50]}': Rs {r:,.2f} vs SoR {it.sor_ref} Rs {base:,.2f} ({ratio:.2f}x)",
                   nums=[it.rate], values={"rate": r, "ratio": round(ratio, 3)}, expected={"sor_rate": base},
                   inputs=[f"boq.bills[{bi}].items[{ii}].rate"], target=f"Bill {b.bill_no} / {it.desc[:40]}",
                   force_review=reason)
            out.append(f)
    return out
