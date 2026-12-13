"""End-to-end pipeline: PDF -> sanitise + ingest -> LLM extract -> ground -> checks."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import config
from .checks import ReviewResult, load_calibration, run_checks
from .extract import Extractor
from .extract.providers import get_provider
from .ingest import IngestedDoc, ingest
from .schema import DPRData


def extract_pdf(pdf: Path, provider: Optional[str] = None) -> Tuple[DPRData, IngestedDoc, Dict]:
    doc = ingest(Path(pdf))
    prov = get_provider(provider)
    ex = Extractor(prov, config.CACHE_DIR)
    dpr = ex.extract(doc)
    info = {"parser": doc.parser, "n_pages": doc.n_pages, "sha256": doc.sha256,
            "provider": prov.name, "model": prov.model, "extraction_log": ex.log,
            "structured_output_form": getattr(prov, "structured_style", None)}
    return dpr, doc, info


def check(dpr: DPRData) -> ReviewResult:
    """Calibrated thresholds come from the synthetic corpus, so they are applied
    to synthetic documents only. The decision is taken from the server-set
    provenance, never from the caller."""
    calib = load_calibration(config.CALIBRATION) if dpr.provenance == "synthetic" else {}
    return run_checks(dpr, calibration=calib)


def review_pdf(pdf: Path, provider: Optional[str] = None) -> Tuple[DPRData, ReviewResult, Dict]:
    dpr, _doc, info = extract_pdf(pdf, provider)
    return dpr, check(dpr), info


def summarize(res: ReviewResult) -> List[str]:
    lines = [f"editions applied: {', '.join(res.editions) or 'n/a'}", f"counts: {res.counts}",
             f"unconfirmed context: {', '.join(res.unconfirmed_context) or 'none'}"]
    for f in res.findings:
        if f.decision == "pass":
            continue
        pages = ",".join(map(str, f.pages)) or "-"
        lines.append(f"[{f.decision.upper():6}] {f.severity:8} {f.rule_id:16} p.{pages:8} {f.message}")
    return lines
