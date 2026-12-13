"""End-to-end run on REAL DPRs with the real LLM extractor (Gemini or Grok).

Answers the question "what happens when the LLM, not a hand parser, reads a real DPR?".

Two real cases, cut from the public DPRs (same numbering as the downloaded set):
  T  Churachandpur-Tuivai NH-102B (3.pdf), traffic + pavement design pages 271-280.
     Answer key typed by hand from the printed page (see TRAFFIC_KEY).
  C  Imphal-Jiribam NH-37 Pkg V (1.pdf): cover, SoR table, general abstract, BOQ summary.
     Answer key = deterministic parse of the sanitised text, which is self-verifying:
     every item reconciles qty x rate = amount and every bill sums to its printed total.

For each case it measures field / item extraction accuracy, how many values grounded on
their cited page, and whether the final decisions (rule ids flagged) match the decisions
made from the answer key. Output: data/e2e_real/report.json and report.md.

Usage (from backend/, with GEMINI_API_KEY or XAI_API_KEY in the repo .env):
    python -m realrun.e2e_real --dpr-dir "C:\\path\\to\\A"            # folder with 1.pdf and 3.pdf
    python -m realrun.e2e_real --dpr-dir ... --provider grok
Free tier: about 20 LLM calls in total; raise DPR_LLM_MIN_INTERVAL_S in .env on 429 errors.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pypdf import PdfReader, PdfWriter  # noqa: E402

from dpr import config  # noqa: E402
from dpr.checks import run_checks  # noqa: E402
from dpr.pipeline import extract_pdf  # noqa: E402
from dpr.schema import DPRData, SNum, SStr  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tamper import parse_cet_pages, sanitised_layout_pages  # noqa: E402

# 0-based page indices into the public PDFs
CASES = {
    "T": {"file": "3.pdf", "pages": list(range(270, 280)),
          "name": "Churachandpur-Tuivai NH-102B: traffic + pavement design"},
    "C": {"file": "1.pdf", "pages": [0, 1, 100, 101, 102] + list(range(175, 180)) + [204, 205, 206],
          "name": "Imphal-Jiribam NH-37 Pkg V: SoR table, abstract, BOQ summary"},
}

# typed by hand from 3.pdf p.277 ("6.8 ESTIMATION OF DESIGN ESA", homogeneous section I)
TRAFFIC_KEY = {
    "traffic.growth_rate_pct": 7.5,
    "traffic.vdf": 1.27,
    "traffic.ldf": 0.5,
    "traffic.base_cvpd": 184,        # section I; section II prints 46
    "traffic.design_life_years": 20,
    "traffic.years_to_opening": 0,   # "A: initial traffic in the year of completion of construction"
    "traffic.stated_msa": 3,         # section I; section II prints 1
    "pavement.stated_msa": 20,       # "20 msa (minimum) is adopted" (IRC:SP:73)
}


def subdoc(src: Path, pages: List[int], out: Path) -> Path:
    r = PdfReader(str(src))
    w = PdfWriter()
    for i in pages:
        w.add_page(r.pages[i])
    out.parent.mkdir(parents=True, exist_ok=True)
    w.write(str(out))
    return out


def _get(d: DPRData, path: str) -> Optional[float]:
    obj = d
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj.value


def _close(a: Optional[float], b: Optional[float], rel: float = 0.005, abs_: float = 0.011) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_, rel * abs(b))


def _decisions(d: DPRData) -> Dict[str, set]:
    res = run_checks(d, collapse=False)
    out = {"flag": set(), "review": set()}
    for f in res.findings:
        if f.decision in out and f.check in ("arithmetic", "cross_section", "plausibility", "limits"):
            out[f.decision].add(f.rule_id)
    return out


def score_traffic(ext: DPRData) -> Dict:
    rows = []
    for path, want in TRAFFIC_KEY.items():
        got = _get(ext, path)
        rows.append({"field": path, "expected": want, "extracted": got, "ok": _close(got, want)})
    return {"fields": rows, "accuracy": round(sum(r["ok"] for r in rows) / len(rows), 3)}


def _key_traffic() -> DPRData:
    d = DPRData(provenance="extracted", term_hits=None)
    for path, val in TRAFFIC_KEY.items():
        grp, fld = path.split(".")
        setattr(getattr(d, grp), fld, SNum(value=val, page=7))
    d.meta.carriageway = SStr(value="2-lane")
    d.meta.report_date = SStr(value="2019-12-01")
    d.meta.stage = SStr(value="dpr")
    return d


def score_boq(ext: DPRData, key: DPRData) -> Dict:
    ref = [(b.bill_no, it) for b in key.boq.bills for it in b.items]
    got = [(b.bill_no, it) for b in ext.boq.bills for it in b.items]
    used = set()
    n_match = n_qty = n_rate = n_amt = n_ref = n_ref_total = 0
    for _bn, r in ref:
        hit = None
        for j, (_gb, g) in enumerate(got):
            if j in used:
                continue
            if _close(g.amount.value, r.amount.value, 0.0, 1.01) and (_close(g.rate.value, r.rate.value) or
                                                                     _close(g.qty.value, r.qty.value)):
                hit = j
                break
        if hit is None:
            continue
        used.add(hit)
        g = got[hit][1]
        n_match += 1
        n_qty += _close(g.qty.value, r.qty.value)
        n_rate += _close(g.rate.value, r.rate.value)
        n_amt += _close(g.amount.value, r.amount.value, 0.0, 1.01)
        if r.sor_ref:
            n_ref_total += 1
            n_ref += (g.sor_ref or "").strip() == r.sor_ref
    kt = {b.bill_no.lstrip("0"): b.stated_total.value for b in key.boq.bills}
    gt = {b.bill_no.strip().lstrip("0"): b.stated_total.value for b in ext.boq.bills}
    totals_ok = sum(_close(gt.get(k), v, 0.0, 1.01) for k, v in kt.items())
    ka = [l.amount.value for l in key.cost.abstract]
    ga = [l.amount.value for l in ext.cost.abstract]
    abs_ok = sum(any(_close(g, k, 0.001, 1.01) for g in ga) for k in ka)
    ks = {e.ref: e.rate.value for e in key.boq.sor_table}
    gs = {e.ref.strip(): e.rate.value for e in ext.boq.sor_table}
    sor_ok = sum(_close(gs.get(k), v) for k, v in ks.items())
    n = max(len(ref), 1)
    return {
        "boq_items_reference": len(ref), "boq_items_extracted": len(got),
        "item_recall": round(n_match / n, 3),
        "spurious_items": len(got) - len(used),
        "qty_accuracy": round(n_qty / max(n_match, 1), 3),
        "rate_accuracy": round(n_rate / max(n_match, 1), 3),
        "amount_accuracy": round(n_amt / max(n_match, 1), 3),
        "sor_ref_accuracy": round(n_ref / max(n_ref_total, 1), 3),
        "bill_totals_correct": f"{totals_ok}/{len(kt)}",
        "abstract_lines_correct": f"{abs_ok}/{len(ka)}",
        "sor_table_rates_correct": f"{sor_ok}/{len(ks)}",
    }


def decision_agreement(ext: DPRData, key: DPRData) -> Dict:
    a, b = _decisions(ext), _decisions(key)
    return {
        "flags_from_answer_key": sorted(b["flag"]), "flags_from_llm_extraction": sorted(a["flag"]),
        "missed_flags": sorted(b["flag"] - a["flag"]), "extra_flags": sorted(a["flag"] - b["flag"]),
        "reviews_from_answer_key": sorted(b["review"]), "reviews_from_llm_extraction": sorted(a["review"]),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dpr-dir", required=True, help="folder holding the public DPRs as 1.pdf, 3.pdf ...")
    ap.add_argument("--provider", default=None, help="gemini (default) or grok")
    ap.add_argument("--cases", default="T,C")
    args = ap.parse_args(argv)

    out_dir = config.DATA_DIR / "e2e_real"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {"provider": None, "model": None, "cases": {}}
    for cid in [c.strip() for c in args.cases.split(",") if c.strip()]:
        case = CASES[cid]
        src = Path(args.dpr_dir) / case["file"]
        if not src.exists():
            print(f"[{cid}] missing {src}, skipped")
            continue
        sub = subdoc(src, case["pages"], out_dir / f"case_{cid}.pdf")
        print(f"[{cid}] {case['name']}: extracting {len(case['pages'])} pages ...", flush=True)
        t0 = time.time()
        ext, doc, info = extract_pdf(sub, args.provider)
        secs = round(time.time() - t0, 1)
        report["provider"], report["model"] = info["provider"], info["model"]
        if cid == "T":
            key = _key_traffic()
            ext.meta.carriageway = key.meta.carriageway  # context fields are confirmed by the reviewer
            ext.meta.report_date = key.meta.report_date
            ext.meta.stage = key.meta.stage
            score = score_traffic(ext)
        else:
            pages, _issues = sanitised_layout_pages(sub)
            key = parse_cet_pages(pages)
            key.term_hits = None
            ext.meta.state = key.meta.state
            score = score_boq(ext, key)
        grounded = len(ext.ungrounded)
        report["cases"][cid] = {
            "name": case["name"], "pages": len(case["pages"]), "seconds": secs,
            "llm_calls": len(info.get("extraction_log") or []),
            "ungrounded_values": grounded, "ungrounded_examples": ext.ungrounded[:10],
            "score": score, "decisions": decision_agreement(ext, key),
        }
        (out_dir / f"case_{cid}_extracted.json").write_text(ext.model_dump_json(indent=2), encoding="utf-8")
        print(json.dumps(report["cases"][cid], indent=2, default=str))

    (out_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md = [f"# Real-DPR end-to-end run ({report['provider']} / {report['model']})", ""]
    for cid, c in report["cases"].items():
        md += [f"## {cid}: {c['name']}", "", f"{c['pages']} pages, {c['llm_calls']} LLM calls, {c['seconds']} s, "
               f"{c['ungrounded_values']} ungrounded values", ""]
        s = c["score"]
        if "fields" in s:
            md += ["| field | printed | extracted | ok |", "|---|---|---|---|"]
            md += [f"| {r['field']} | {r['expected']} | {r['extracted']} | {'yes' if r['ok'] else 'NO'} |" for r in s["fields"]]
            md += ["", f"Field accuracy: **{s['accuracy']:.0%}**"]
        else:
            md += [f"- {k}: {v}" for k, v in s.items()]
        d = c["decisions"]
        md += ["", f"Flags from answer key: {', '.join(d['flags_from_answer_key']) or 'none'}",
               f"Flags from LLM extraction: {', '.join(d['flags_from_llm_extraction']) or 'none'}",
               f"Missed: {', '.join(d['missed_flags']) or 'none'}; extra: {', '.join(d['extra_flags']) or 'none'}", ""]
    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nreport -> {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
