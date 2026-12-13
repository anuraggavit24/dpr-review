"""Integrity checks: evidence from the sanitiser and the pipeline (red-team fixes 2, 11)."""
from __future__ import annotations

import re
from typing import List

from ..rules import Rule
from ..schema import DPRData, Finding
from .base import ev, register


@register("integrity_issue")
def integrity_issue(dpr: DPRData, rule: Rule) -> List[Finding]:
    kinds = set(rule.params.get("kinds", []))
    issues = [i for i in dpr.integrity if i.kind in kinds]
    if not issues:
        return [ev(rule, 0.0, "No issues of this kind found" if dpr.provenance == "extracted"
                   else f"Not measured ({dpr.provenance} input)")]
    out: List[Finding] = []
    as_flag = rule.params.get("decision", "flag") == "flag"
    for i in issues[:50]:
        out.append(ev(rule, 2.0 if as_flag else 0.0, f"p.{i.page or '-'}: {i.detail}",
                      pages=[i.page] if i.page else [], values={"kind": i.kind}, target=f"{i.kind}@{i.page}",
                      force_review=None if as_flag else i.detail[:120]))
    if len(issues) > 50:
        out.append(ev(rule, 2.0 if as_flag else 0.0, f"... and {len(issues) - 50} more",
                      force_review=None if as_flag else "more issues"))
    return out


@register("scanned_pages")
def scanned_pages(dpr: DPRData, rule: Rule) -> List[Finding]:
    sc = [i for i in dpr.integrity if i.kind == "scanned"]
    if not sc:
        return [ev(rule, 0.0, "All pages have a text layer" if dpr.provenance == "extracted"
                   else f"Not measured ({dpr.provenance} input)")]
    m = next((re.search(r"has (\d+) pages", i.detail) for i in sc if "has " in i.detail), None)
    n_pages = int(m.group(1)) if m else len(sc)
    ratio = len(sc) / max(n_pages, 1)
    pages = [i.page for i in sc if i.page][:40]
    f = ev(rule, (ratio / float(rule.params.get("flag_ratio", 0.1))) if ratio > 0 else 0.0,
           f"{len(sc)} of {n_pages} pages have no text layer (scanned images): their values cannot be "
           f"extracted or checked. Pages: {', '.join(map(str, pages[:15]))}{' ...' if len(pages) > 15 else ''}",
           pages=pages, values={"scanned_pages": len(sc), "ratio": round(ratio, 3)},
           force_review="scanned pages present" if ratio <= float(rule.params.get("flag_ratio", 0.1)) else None)
    f.request = rule.request
    return [f]


@register("provenance")
def provenance(dpr: DPRData, rule: Rule) -> List[Finding]:
    if dpr.provenance == "json":
        return [ev(rule, 0.0, "Values were uploaded as JSON, not extracted from the source PDF by this system. "
                              "Passes are not evidence; flags are only as good as the uploaded numbers.",
                   force_review="unverified provenance")]
    return [ev(rule, 0.0, f"Provenance: {dpr.provenance}")]
