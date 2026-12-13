"""Trust boundary (red-team fix 1).

Anything that arrives from outside (an uploaded JSON, a hand-edited file) is
data about the DPR, never data about how much to trust it. Every
server-controlled field is reset here:

  ungrounded  -> recomputed from the PDF, or empty
  provenance  -> "json"
  confirmed   -> []  (only a reviewer action on the server confirms context)
  integrity   -> recomputed from the PDF, or empty
  term_hits   -> recomputed from the PDF, or None
  sections    -> recomputed from the PDF when one is attached; otherwise kept
                 but marked unmeasured (content_ok = None)
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .schema import CONTEXT_FIELDS, DPRData


def sanitize_untrusted(dpr: DPRData, pdf: Optional[Path] = None) -> DPRData:
    d = dpr.model_copy(deep=True)
    d.provenance = "json"
    d.confirmed = []
    d.integrity = []
    d.ungrounded = []
    d.term_hits = None
    for h in d.sections.present:
        h.content_ok = None
        h.words = None
    if pdf is not None:
        from .extract import ground
        from .ingest import detect_sections, ingest
        doc = ingest(Path(pdf))
        d.sections = detect_sections(doc)
        d.integrity = list(doc.integrity)
        d.term_hits = doc.term_hits
        d.ungrounded = ground(d, doc)
    return d


def apply_context(dpr: DPRData, updates: dict) -> DPRData:
    """Reviewer confirms (and optionally corrects) context fields."""
    d = dpr.model_copy(deep=True)
    for k, val in updates.items():
        if k not in CONTEXT_FIELDS:
            raise ValueError(f"not a context field: {k}")
        if k == "design_speed_kmph":
            if val is not None:
                d.geometry.design_speed_kmph.value = float(val)
        elif val is not None:
            getattr(d.meta, k).value = str(val)
        if k not in d.confirmed:
            d.confirmed.append(k)
    return d
