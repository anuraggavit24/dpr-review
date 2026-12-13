"""Command line entry point.  python -m dpr.cli <command> --help"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from . import config


def cmd_synth(a):
    from .demo import attach_pdf_evidence
    from .injector import inject, render_attacks
    from .synth import generate, render
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    d = generate(a.seed, stage=a.stage, report_date=a.date, carriageway=a.carriageway)
    labels = inject(d, random.Random(a.seed + 17), n_faults=a.faults) if a.faults else []
    stem = out / f"synthetic_{a.seed}"
    render(d, stem.with_suffix(".pdf"), render_attacks(labels))
    attach_pdf_evidence(d, stem.with_suffix(".pdf"))
    stem.with_suffix(".truth.json").write_text(d.model_dump_json(indent=1), encoding="utf-8")
    stem.with_suffix(".labels.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")
    print(f"wrote {stem}.pdf / .truth.json / .labels.json ({len(labels)} planted faults)")
    for lab in labels:
        print(f"  planted: {lab['type']} ({lab.get('band')})")


def cmd_corpus(a):
    from .scorer import build_corpus
    out = Path(a.out)
    if out.exists() and any(out.glob("*.labels.json")):
        if not a.fresh:
            sys.exit(f"{out} already holds a corpus; pass --fresh to replace it")
        import shutil
        shutil.rmtree(out)
    ids = build_corpus(out, n_docs=a.n, seed=a.seed, clean_frac=a.clean_frac,
                       max_faults=a.max_faults, pdf=not a.no_pdf, workers=a.workers or None)
    print(f"built {len(ids)} documents in {a.out}")


def cmd_bench(a):
    from .scorer import run_bench
    rep = run_bench(Path(a.corpus), config.BENCH_REPORT, config.CALIBRATION, alpha=a.alpha,
                    calib_frac=a.calib_frac, mode=a.mode)
    for name in ("test_with_rule_tolerances", "test_with_calibrated_thresholds"):
        ev = rep[name]
        print(f"\n== {name}  (mode={rep['mode']}, test docs={ev['n_docs']}, "
              f"clean docs with zero flags: {ev['clean_docs_without_any_flag']}/{ev['clean_docs']})")
        for split, s in ev["splits"].items():
            print(f"   {split:8} faults={s['faults']:4} flagged={s['flagged']:4} recall={s['recall_flag']}")
        print(f"   {'fault type':24} {'split':8} {'n':>4} {'flag':>5} {'review':>6} {'miss':>5}  recall  subtle/gross")
        for ft, p in sorted(rep[name]["per_fault"].items()):
            bands = " / ".join(f"{b}:{v['recall_flag']}" for b, v in sorted(p["bands"].items()))
            print(f"   {ft:24} {p['split']:8} {p['n']:4} {p['flag']:5} {p['review']:6} {p['missed']:5}  "
                  f"{p['recall_flag']}  {bands}")
        print(f"   {'check':16} precision recall false_flag_rate validity")
        for c, s in sorted(ev["per_check"].items()):
            print(f"   {c:16} {s['precision']!s:9} {s['recall']!s:6} {s['false_flag_rate']!s:15} {s['validity']}")
    print(f"\nreport -> {config.BENCH_REPORT}\ncalibration -> {config.CALIBRATION}")


def cmd_extract_corpus(a):
    from .pipeline import extract_pdf
    corpus = Path(a.corpus)
    pdfs = sorted(corpus.glob("*.pdf"))[: a.limit or None]
    for i, pdf in enumerate(pdfs, 1):
        out = pdf.with_suffix("").with_suffix(".extracted.json")
        if out.exists() and not a.force:
            continue
        print(f"[{i}/{len(pdfs)}] {pdf.name}")
        dpr, _doc, info = extract_pdf(pdf, a.provider)
        out.write_text(dpr.model_dump_json(indent=1), encoding="utf-8")
        for line in info["extraction_log"]:
            print("   log:", line)


def cmd_review(a):
    from .api import store
    from .pipeline import review_pdf, summarize
    dpr, res, info = review_pdf(Path(a.pdf), a.provider)
    print("\n".join(summarize(res)))
    for line in info["extraction_log"]:
        print("log:", line)
    if dpr.ungrounded:
        print(f"ungrounded values ({len(dpr.ungrounded)}): {', '.join(dpr.ungrounded[:20])}")
    rid = store.new_id()
    store.put_pdf(rid, Path(a.pdf))
    store.save({"id": rid, "created": store.now(), "mode": "pdf", "status": "done",
                "title": dpr.meta.project_name.value or Path(a.pdf).name, "source": Path(a.pdf).name,
                "dpr": dpr.model_dump(), "result": res.model_dump(), "labels": [], **info},
               event="create", actor="cli")
    print(f"\nsaved review {rid} (open it in the dashboard)")


def cmd_review_json(a):
    from .api import store
    from .pipeline import check, summarize
    from .schema import DPRData
    from .trust import sanitize_untrusted
    raw = DPRData.model_validate_json(Path(a.json).read_text(encoding="utf-8"))
    dpr = sanitize_untrusted(raw, Path(a.pdf) if a.pdf else None)  # uploaded trust fields discarded
    res = check(dpr)
    print("\n".join(summarize(res)))
    rid = store.new_id()
    if a.pdf:
        store.put_pdf(rid, Path(a.pdf))
    store.save({"id": rid, "created": store.now(), "mode": "json",
                "status": "done", "title": dpr.meta.project_name.value or Path(a.json).name,
                "source": Path(a.json).name, "dpr": dpr.model_dump(), "result": res.model_dump(),
                "labels": [], "parser": "json (unverified)"}, event="create", actor="cli")
    print(f"\nsaved review {rid}")


def cmd_seed_demo(_a):
    from .demo import seed_demo
    for r in seed_demo():
        c = r["result"]["counts"]
        print(f"{r['id']}  flags={c.get('flag', 0)} review={c.get('review', 0)}  {r['title']}")


def cmd_serve(a):
    import os
    import uvicorn
    if a.host not in ("127.0.0.1", "localhost", "::1") and not os.environ.get("DPR_API_TOKEN"):
        sys.exit("refusing to listen on a non-local address without DPR_API_TOKEN set")
    uvicorn.run("dpr.api.app:app", host=a.host, port=a.port, reload=a.reload)


def main(argv=None):
    p = argparse.ArgumentParser(prog="dpr", description="AI-assisted DPR review (NHAI Hackathon 8.0)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("synth", help="generate one synthetic DPR (PDF + truth + labels)")
    s.add_argument("--out", default=str(config.DATA_DIR / "samples"))
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--faults", type=int, default=0)
    s.add_argument("--stage", choices=["dpr", "feasibility"], default="dpr")
    s.add_argument("--date", help="report date yyyy-mm-dd")
    s.add_argument("--carriageway", choices=["2-lane", "4-lane-divided", "6-lane-divided"])
    s.set_defaults(fn=cmd_synth)

    s = sub.add_parser("corpus", help="build the seeded-fault DPR-Bench corpus")
    s.add_argument("--out", default=str(config.CORPUS_DIR))
    s.add_argument("--n", type=int, default=3000)
    s.add_argument("--workers", type=int, default=0, help="parallel processes (default: all CPU cores)")
    s.add_argument("--fresh", action="store_true", help="delete an existing corpus first")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--clean-frac", type=float, default=0.25)
    s.add_argument("--max-faults", type=int, default=3)
    s.add_argument("--no-pdf", action="store_true",
                   help="skip PDF rendering + ingest (faster; document-level attacks are then not planted)")
    s.set_defaults(fn=cmd_corpus)

    s = sub.add_parser("bench", help="calibrate + score the checker on the corpus")
    s.add_argument("--corpus", default=str(config.CORPUS_DIR))
    s.add_argument("--mode", choices=["oracle", "e2e"], default="oracle")
    s.add_argument("--alpha", type=float, default=0.1)
    s.add_argument("--calib-frac", type=float, default=0.5)
    s.set_defaults(fn=cmd_bench)

    s = sub.add_parser("extract-corpus", help="run LLM extraction over corpus PDFs (for --mode e2e)")
    s.add_argument("--corpus", default=str(config.CORPUS_DIR))
    s.add_argument("--provider", default=None)
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_extract_corpus)

    s = sub.add_parser("review", help="review a PDF end to end (needs an LLM key)")
    s.add_argument("--pdf", required=True)
    s.add_argument("--provider", default=None)
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("review-json", help="run checks on a DPRData JSON")
    s.add_argument("--json", required=True)
    s.add_argument("--pdf")
    s.set_defaults(fn=cmd_review_json)

    s = sub.add_parser("seed-demo", help="add synthetic demo reviews to the dashboard")
    s.set_defaults(fn=cmd_seed_demo)

    s = sub.add_parser("audit", help="verify the hash-chained audit log")
    s.set_defaults(fn=lambda _a: print(json.dumps(__import__("dpr.audit", fromlist=["x"]).verify_chain(), indent=1)))

    s = sub.add_parser("serve", help="run the API (and the built dashboard)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")
    s.set_defaults(fn=cmd_serve)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
