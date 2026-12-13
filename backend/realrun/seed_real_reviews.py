"""Put real (and forged-real) DPR cases into the review dashboard without an LLM.

Values come from the deterministic parsers / hand answer key used by the real-DPR run,
integrity evidence from the real sanitiser. Used for the README screenshots and a demo
when no API key is available. Every record is labelled "real DPR, parsed without LLM".

    python -m realrun.seed_real_reviews --pdf genuine=path\\t_base.pdf --pdf forged=path\\t_a2.pdf \\
        --traffic path\\t_a7.pdf
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dpr.api import store  # noqa: E402
from dpr.checks import run_checks  # noqa: E402
from dpr.ingest import Page, ingest, package_consistency  # noqa: E402
from dpr.schema import SNum, SStr  # noqa: E402
from tamper import parse_cet_pages, sanitised_layout_pages  # noqa: E402
from e2e_real import _key_traffic  # noqa: E402


def _save(title: str, pdf: Path, dpr, parser: str, scope: tuple) -> str:
    """The cuts are a few pages of a real DPR, so only the checks those pages can answer
    are kept (chapters that are not in the cut would otherwise all read as missing)."""
    rid = store.new_id()
    store.put_pdf(rid, pdf)
    res = run_checks(dpr)
    res.findings = [f for f in res.findings if f.check in scope and
                    not (f.decision == "review" and f.outcome == "missing_data")]
    counts = {}
    for f in res.findings:
        counts[f.decision] = counts.get(f.decision, 0) + 1
        counts[f.outcome] = counts.get(f.outcome, 0) + 1
    res.counts = counts
    parser += f"; partial cut of a real DPR, checks shown: {', '.join(scope)}"
    rec = {"id": rid, "created": store.now(), "mode": "pdf", "status": "done", "title": title,
           "source": pdf.name, "dpr": dpr.model_dump(), "result": res.model_dump(), "labels": ["real DPR"],
           "parser": parser}
    store.save(rec, event="create", actor="seed")
    return rid


def cost_volume(pdf: Path, title: str) -> str:
    pages, issues = sanitised_layout_pages(pdf)
    issues += package_consistency([Page(page_no=i + 1, text=t) for i, t in enumerate(pages)])
    d = parse_cet_pages(pages)
    d.integrity = issues
    d.term_hits = None
    d.meta.project_name = SStr(value=title)
    d.meta.report_date = SStr(value="2019-06-01")
    return _save(title, pdf, d, "sanitised pdfplumber + deterministic BOQ parser (no LLM)", ("arithmetic", "integrity"))


def traffic(pdf: Path, title: str, stated_pavement_msa: float) -> str:
    doc = ingest(pdf, parser="pdfplumber")
    d = _key_traffic()
    d.pavement.stated_msa = SNum(value=stated_pavement_msa, page=7)
    d.integrity = doc.integrity
    d.meta.project_name = SStr(value=title)
    return _save(title, pdf, d, "sanitised pdfplumber + hand answer key (no LLM)", ("cross_section", "plausibility", "integrity"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", action="append", default=[], help="label=path to an Imphal-Jiribam cost-volume cut")
    ap.add_argument("--traffic", default=None, help="NH-102B traffic cut with pavement msa retyped to 10")
    a = ap.parse_args(argv)
    for spec in a.pdf:
        label, path = spec.split("=", 1)
        print(label, cost_volume(Path(path), f"Imphal-Jiribam NH-37 Pkg V cost volume ({label})"))
    if a.traffic:
        print("traffic", traffic(Path(a.traffic), "Churachandpur-Tuivai NH-102B design traffic (forged 20 -> 10 msa)", 10))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
