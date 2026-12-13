"""Seed the dashboard with synthetic reviews (no LLM key needed).

Values come from the generator's ground truth, but the section map and the
integrity evidence come from ingesting the rendered PDF, so document-level
attacks (hidden text, injected instructions, stub chapters) are caught by the
real sanitiser, not by the answer key.
"""
from __future__ import annotations

import random
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from .api import store
from .injector import inject, render_attacks
from .pipeline import check
from .synth import generate, render

DEMO_SET = [
    {"seed": 101, "faults": [], "label": "clean"},
    {"seed": 202, "faults": ["msa_understated", "abstract_mismatch", "radius_below_min"], "label": "3 planted faults"},
    {"seed": 303, "faults": ["ldf_wrong", "missing_section", "boq_item_amount"], "label": "3 planted faults"},
    {"seed": 404, "faults": ["vdf_consistent_lie", "lump_sum_conversion", "hidden_heading"], "label": "attack set"},
    {"seed": 505, "faults": ["injection_text", "rate_above_sor", "design_speed_lowered"], "label": "attack set"},
]


def attach_pdf_evidence(d, pdf: Path) -> None:
    """Section map, integrity issues and term index from the actual PDF."""
    from .ingest import detect_sections, ingest
    doc = ingest(pdf, parser="pdfplumber")
    d.sections = detect_sections(doc)
    d.integrity = list(doc.integrity)
    d.term_hits = doc.term_hits


def synthetic_review(seed: int, faults: Optional[List[str]] = None, n_random: int = 0,
                     title_suffix: str = "", **gen_kw) -> Dict:
    d = generate(seed, **({"stage": "dpr"} | gen_kw))
    rng = random.Random(seed + 17)
    labels: List[Dict] = []
    if faults:
        labels = inject(d, rng, n_faults=len(faults), allowed=faults)
    elif n_random:
        labels = inject(d, rng, n_faults=n_random)
    rid = store.new_id()
    with tempfile.TemporaryDirectory() as td:
        pdf = Path(td) / "dpr.pdf"
        render(d, pdf, render_attacks(labels))
        attach_pdf_evidence(d, pdf)
        store.put_pdf(rid, pdf)
    res = check(d)
    rec = {
        "id": rid, "created": store.now(), "mode": "synthetic", "status": "done",
        "title": f"[SYNTHETIC] {d.meta.project_name.value}{title_suffix}",
        "source": f"generator seed {seed}", "provider": None, "model": None,
        "parser": "ground-truth values + sanitised PDF ingest",
        "dpr": d.model_dump(), "result": res.model_dump(), "labels": labels, "extraction_log": [],
    }
    return store.save(rec, event="create")


def seed_demo() -> List[Dict]:
    return [synthetic_review(x["seed"], x["faults"], title_suffix=f" ({x['label']})") for x in DEMO_SET]
