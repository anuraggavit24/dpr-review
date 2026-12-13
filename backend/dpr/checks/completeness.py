from __future__ import annotations

from typing import List

from ..rules import Rule
from ..schema import DPRData, Finding
from .base import ev, register


@register("section_present")
def section_present(dpr: DPRData, rule: Rule) -> List[Finding]:
    key = rule.params["key"]
    hit = dpr.sections.has(key)
    name = rule.title.replace("Section present: ", "")
    vol = (dpr.sections.in_volumes or {}).get(key)
    if vol and (hit is None or hit.content_ok is False):
        # Real DPRs are volume sets: the main report legitimately has no BOQ when the
        # report itself says "Volume VIII: Bill of Quantities". Not a defect of this file,
        # but the reviewer must have that volume.
        f = ev(rule, 0.0, f"{name}: not in this file; the report says it is in '{vol}'. Supply that volume.",
               pages=[hit.page] if hit and hit.page else [], target=key, values={"declared_in": vol},
               force_review=f"in separate volume ({vol})")
        f.request = f"Upload {vol}."
        return [f]
    if hit:
        # red-team fix 10: a heading with nothing under it is not a chapter
        if hit.content_ok is False:
            f = ev(rule, 1.0,
                   f"Heading '{hit.heading or key}' found but the chapter has no substantive content "
                   f"({hit.words or 0} words, none of the expected subject terms).",
                   pages=[hit.page] if hit.page else [], target=key,
                   values={"heading": hit.heading, "words": hit.words},
                   expected={"min_words": rule.params.get("min_words", 25),
                             "any_of_terms": rule.params.get("content_terms", [])})
            f.request = rule.request
            return [f]
        return [ev(rule, 0.0, f"Found: '{hit.heading or key}'" + (f" ({hit.words} words)" if hit.words else ""),
                   pages=[hit.page] if hit.page else [], target=key,
                   values={"heading": hit.heading, "words": hit.words})]
    f = ev(rule, 1.0, f"Required section not found: {name}",
           target=key, values={"searched_for": rule.params.get("synonyms", [])})
    f.request = rule.request
    return [f]
