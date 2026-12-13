"""DPR-Bench: build a seeded-fault corpus, calibrate thresholds, score the checker.

Modes, always reported separately:
  oracle : values from the generator's ground truth; section map and integrity
           evidence from ingesting the rendered PDF (real sanitiser, real
           section detector). Measures the checks + document defences, with
           LLM extraction assumed perfect. Upper bound.
  e2e    : values extracted by the LLM from the rendered PDFs. Whole pipeline.

Detection is LOCATION-MATCHED (red-team fix 15): a planted fault counts as
caught only if a FLAG from one of its `detected_by` checks lands on the
fault's locator (field path or section key). A flag anywhere else is a false
positive, even in a faulty document.

Calibration (split conformal, Bonferroni over check implementations):
  clean signal = per-document max score where no planted fault targets the impl
  fault signal = per-document max score where one does
  tau_clean    = upper conformal quantile of clean signals at 1 - alpha/k
  tau_fault    = lower conformal quantile of fault signals at alpha/k
  lo, hi       = min/max of the two. Synthetic noise is not real noise: these
                 thresholds are applied to synthetic documents only.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..checks import run_checks
from ..injector import FAULTS, inject, render_attacks
from ..rules import load_rules
from ..schema import DPRData, Finding
from ..synth import generate, render


# ------------------------------------------------------------------ corpus

def _build_one(args) -> str:
    """Build one corpus document. Each document has its own RNG stream, so the
    corpus is identical whatever the number of worker processes."""
    out_dir, i, seed, clean_frac, max_faults, pdf = args
    from ..demo import attach_pdf_evidence
    out_dir = Path(out_dir)
    doc_id = f"syn_{seed}_{i:05d}"
    rng = random.Random(seed * 1_000_003 + i * 7919)
    d = generate(seed * 100003 + i)
    labels: List[Dict] = []
    if rng.random() >= clean_frac:
        labels = inject(d, rng, n_faults=rng.randint(1, max_faults), pdf_available=pdf)
    if pdf:
        pp = out_dir / f"{doc_id}.pdf"
        render(d, pp, render_attacks(labels))
        attach_pdf_evidence(d, pp)
    (out_dir / f"{doc_id}.truth.json").write_text(d.model_dump_json(), encoding="utf-8")
    (out_dir / f"{doc_id}.labels.json").write_text(json.dumps({
        "doc_id": doc_id, "clean": not labels, "faults": labels}), encoding="utf-8")
    return doc_id


def build_corpus(out_dir: Path, n_docs: int = 3000, seed: int = 7, clean_frac: float = 0.25,
                 max_faults: int = 3, pdf: bool = True, workers: Optional[int] = None,
                 progress: bool = True) -> List[str]:
    import os
    import time
    from concurrent.futures import ProcessPoolExecutor
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    workers = max(1, workers or os.cpu_count() or 1)
    jobs = [(str(out_dir), i, seed, clean_frac, max_faults, pdf) for i in range(n_docs)]
    ids: List[str] = []
    t0 = time.time()
    if workers == 1:
        it = map(_build_one, jobs)
        for k, doc_id in enumerate(it, 1):
            ids.append(doc_id)
            if progress and (k % 250 == 0 or k == n_docs):
                print(f"  {k}/{n_docs} documents ({time.time() - t0:.0f}s)", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for k, doc_id in enumerate(ex.map(_build_one, jobs, chunksize=16), 1):
                ids.append(doc_id)
                if progress and (k % 250 == 0 or k == n_docs):
                    print(f"  {k}/{n_docs} documents ({time.time() - t0:.0f}s, {workers} workers)", flush=True)
    (out_dir / "manifest.json").write_text(json.dumps({
        "created": datetime.now(timezone.utc).isoformat(), "seed": seed, "n_docs": n_docs, "pdf": pdf,
        "clean_frac": clean_frac, "workers": workers, "fault_types": [
            {"name": f.name, "split": f.split, "detected_by": f.detected_by, "description": f.description}
            for f in FAULTS]}, indent=1), encoding="utf-8")
    return ids


def load_corpus(corpus_dir: Path, source: str = "truth") -> List[Tuple[str, DPRData, Dict]]:
    corpus_dir = Path(corpus_dir)
    out = []
    for lp in sorted(corpus_dir.glob("*.labels.json")):
        doc_id = lp.name.replace(".labels.json", "")
        fp = corpus_dir / f"{doc_id}.{source}.json"
        if not fp.exists():
            continue
        data = DPRData.model_validate_json(fp.read_text(encoding="utf-8"))
        out.append((doc_id, data, json.loads(lp.read_text(encoding="utf-8"))))
    return out


# ------------------------------------------------------------------ matching

def matches(loc: str, f: Finding) -> bool:
    """Exact path, or a child of it ('boq.bills[1]' matches 'boq.bills[1].items[0].qty' but NOT 'boq.bills[10]')."""
    if any(i == loc or i.startswith(loc + ".") or i.startswith(loc + "[") for i in f.inputs):
        return True
    return bool(f.target) and (f.target == loc or f.target.startswith(loc + "@"))


def fault_outcome(fault: Dict, findings: List[Finding]) -> str:
    impls = set(fault["detected_by"])
    rel = [f for f in findings if f.impl in impls and any(matches(l, f) for l in fault.get("locator", []))]
    if any(f.decision == "flag" for f in rel):
        return "flag"
    if any(f.decision == "review" for f in rel):
        return "review"
    return "missed"


def is_explained(f: Finding, faults: List[Dict]) -> bool:
    """A flag is a true positive if it lands on a planted fault's locator (or is an
    allowed collateral of one)."""
    for fl in faults:
        if f.impl in fl["detected_by"] and any(matches(l, f) for l in fl.get("locator", [])):
            return True
        if f.impl in fl.get("may_trigger", []):
            return True
    return False


# ------------------------------------------------------------------ conformal

def conformal_upper(scores: List[float], alpha: float) -> Optional[float]:
    n = len(scores)
    k = math.ceil((n + 1) * (1 - alpha))
    if n == 0 or k > n:
        return None
    return sorted(scores)[k - 1]


def conformal_lower(scores: List[float], alpha: float) -> Optional[float]:
    n = len(scores)
    k = math.floor((n + 1) * alpha)
    if n == 0 or k < 1:
        return None
    return sorted(scores)[k - 1]


def _split(doc_id: str, calib_frac: float) -> str:
    h = int(hashlib.sha256(doc_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "calib" if h < calib_frac else "test"


def calibrate(docs, alpha: float) -> Dict:
    impls = sorted({r.impl for r in load_rules()})
    alpha_impl = alpha / max(1, len(impls))
    clean: Dict[str, List[float]] = {i: [] for i in impls}
    fault: Dict[str, List[float]] = {i: [] for i in impls}
    for _doc_id, dpr, lab in docs:
        targeted = {i for f in lab["faults"] for i in f["detected_by"] + f.get("may_trigger", [])}
        sig: Dict[str, float] = {}
        for f in run_checks(dpr, collapse=False).findings:
            if f.score is not None:
                sig[f.impl] = max(sig.get(f.impl, 0.0), f.score)
        for impl, s in sig.items():
            (fault if impl in targeted else clean)[impl].append(s)
    out = {"alpha": alpha, "alpha_per_impl": alpha_impl, "created": datetime.now(timezone.utc).isoformat(),
           "impls": {}, "domain": "synthetic corpus only; never applied to real DPRs"}
    for impl in impls:
        tc = conformal_upper(clean[impl], alpha_impl)
        tf = conformal_lower(fault[impl], alpha_impl)
        rec = {"n_clean": len(clean[impl]), "n_fault": len(fault[impl]), "tau_clean": tc, "tau_fault": tf}
        if tc is None:
            rec.update(calibrated=False,
                       reason=f"need >= {math.ceil(1 / alpha_impl) - 1} clean documents, have {len(clean[impl])}")
        else:
            if tf is None:
                lo = hi = tc
                rec["note"] = "too few faulty documents for tau_fault; single threshold"
            else:
                lo, hi = min(tc, tf), max(tc, tf)
            rec.update(calibrated=True, lo=lo, hi=hi)
        out["impls"][impl] = rec
    return out


# ------------------------------------------------------------------ scoring

def _rate(a: int, b: int) -> Optional[float]:
    return None if b == 0 else round(a / b, 4)


def _validity(st: Dict) -> str:
    n_pos = st["tp"] + st["fn"]
    if n_pos < 5 or st["clean_docs"] < 10:
        return "insufficient"
    rec = st["tp"] / n_pos
    ffr = st["clean_flagged"] / st["clean_docs"]
    prec = st["tp"] / max(1, st["tp"] + st["fp"])
    if rec >= 0.9 and ffr <= 0.05 and prec >= 0.9:
        return "green"
    if rec >= 0.7 and ffr <= 0.15 and prec >= 0.7:
        return "amber"
    return "red"


def evaluate(docs, calibration: Optional[Dict]) -> Dict:
    rules = load_rules()
    check_of = {r.impl: r.check for r in rules}
    per_fault: Dict[str, Dict] = {}
    per_impl: Dict[str, Dict] = {i: {"tp": 0, "fp": 0, "fn": 0, "clean_docs": 0, "clean_flagged": 0}
                                 for i in check_of}
    clean_docs = clean_docs_no_flag = 0
    for _doc_id, dpr, lab in docs:
        findings = run_checks(dpr, calibration=calibration, collapse=False).findings
        faults = lab["faults"]
        targeted = {i for f in faults for i in f["detected_by"] + f.get("may_trigger", [])}
        flags = [f for f in findings if f.decision == "flag"]
        # true / false positives at finding level
        fp_impls = set()
        for f in flags:
            if not is_explained(f, faults):
                per_impl[f.impl]["fp"] += 1
                fp_impls.add(f.impl)
        for impl, st in per_impl.items():
            if impl not in targeted:
                st["clean_docs"] += 1
                if impl in fp_impls:
                    st["clean_flagged"] += 1
        if lab["clean"]:
            clean_docs += 1
            clean_docs_no_flag += 0 if flags else 1
        for fl in faults:
            outcome = fault_outcome(fl, findings)
            for impl in fl["detected_by"]:
                per_impl[impl]["tp" if outcome == "flag" else "fn"] += 1
            pf = per_fault.setdefault(fl["type"], {"split": fl["split"], "n": 0, "flag": 0, "review": 0,
                                                   "missed": 0, "bands": {}})
            pf["n"] += 1
            pf[outcome] += 1
            b = pf["bands"].setdefault(fl.get("band", "n/a"), {"n": 0, "flag": 0, "review": 0, "missed": 0})
            b["n"] += 1
            b[outcome] += 1
    for pf in per_fault.values():
        pf["recall_flag"] = _rate(pf["flag"], pf["n"])
        pf["recall_flag_or_review"] = _rate(pf["flag"] + pf["review"], pf["n"])
        for b in pf["bands"].values():
            b["recall_flag"] = _rate(b["flag"], b["n"])
    for impl, st in per_impl.items():
        st["check"] = check_of[impl]
        st["precision"] = _rate(st["tp"], st["tp"] + st["fp"])
        st["recall"] = _rate(st["tp"], st["tp"] + st["fn"])
        st["false_flag_rate"] = _rate(st["clean_flagged"], st["clean_docs"])
        st["validity"] = _validity(st)
    splits = {}
    for split in ("known", "heldout"):
        fs = [p for p in per_fault.values() if p["split"] == split]
        n = sum(p["n"] for p in fs)
        splits[split] = {"faults": n, "flagged": sum(p["flag"] for p in fs),
                         "recall_flag": _rate(sum(p["flag"] for p in fs), n)}
    by_check: Dict[str, Dict] = {}
    for impl, st in per_impl.items():
        c = by_check.setdefault(st["check"], {"tp": 0, "fp": 0, "fn": 0, "clean_docs": 0, "clean_flagged": 0})
        for k in c:
            c[k] += st[k]
    for c in by_check.values():
        c["precision"] = _rate(c["tp"], c["tp"] + c["fp"])
        c["recall"] = _rate(c["tp"], c["tp"] + c["fn"])
        c["false_flag_rate"] = _rate(c["clean_flagged"], c["clean_docs"])
        c["validity"] = _validity(c)
    return {"n_docs": len(docs), "clean_docs": clean_docs, "clean_docs_without_any_flag": clean_docs_no_flag,
            "splits": splits, "per_fault": per_fault, "per_impl": per_impl, "per_check": by_check}


def run_bench(corpus_dir: Path, out_report: Path, out_calibration: Path,
              alpha: float = 0.1, calib_frac: float = 0.5, mode: str = "oracle") -> Dict:
    if mode not in ("oracle", "e2e"):
        raise ValueError("mode must be oracle or e2e")
    docs = load_corpus(corpus_dir, "truth" if mode == "oracle" else "extracted")
    if not docs:
        raise FileNotFoundError(f"no {'truth' if mode == 'oracle' else 'extracted'} documents in {corpus_dir}"
                                + ("" if mode == "oracle" else "; run `python -m dpr.cli extract-corpus` first"))
    calib_docs = [d for d in docs if _split(d[0], calib_frac) == "calib"]
    test_docs = [d for d in docs if _split(d[0], calib_frac) == "test"]
    cal = calibrate(calib_docs, alpha)
    report = {
        "created": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "mode_note": (("oracle: ground-truth values, but sections and integrity evidence come from the real "
                       "sanitiser on the rendered PDFs; LLM extraction assumed perfect. "
                       if mode == "oracle" else
                       "e2e: LLM-extracted values from the rendered PDFs; measures the whole pipeline. ")
                      + "Detection is location-matched. Synthetic corpus: shows the checks behave as designed on "
                        "faults we know about; it is not real-world accuracy."),
        "corpus": str(corpus_dir), "alpha": alpha,
        "n_calib": len(calib_docs), "n_test": len(test_docs),
        "test_with_rule_tolerances": evaluate(test_docs, None),
        "test_with_calibrated_thresholds": evaluate(test_docs, cal),
        "calibration": cal,
        "fault_types": [{"name": f.name, "split": f.split, "detected_by": f.detected_by,
                         "description": f.description} for f in FAULTS],
    }
    Path(out_report).parent.mkdir(parents=True, exist_ok=True)
    Path(out_report).write_text(json.dumps(report, indent=1), encoding="utf-8")
    Path(out_calibration).write_text(json.dumps(cal, indent=1), encoding="utf-8")
    return report
