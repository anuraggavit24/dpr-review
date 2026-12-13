# DPR Review: a highway DPR checker whose accuracy you can measure, built to resist the document it checks

[![Watch the demo video](https://img.youtube.com/vi/lBOpiSJBb_k/hqdefault.jpg)](https://youtu.be/lBOpiSJBb_k)

**[Watch the demo video (about 3 minutes)](https://youtu.be/lBOpiSJBb_k)**: a forged real DPR page, caught.

Entry for **NHAI Innovation Hackathon 8.0**: AI-enabled checks for reviewing Detailed Project Reports (DPRs) of National Highway projects.

**AI proposes, algorithms decide.** An LLM reads the PDF and fills a fixed schema. Every value carries the page it came from. Plain Python then checks those values against the DPR's own arithmetic and against IRC rules, picking the code edition that was in force on the report's date. Every flag links to a PDF page and a rule clause. Accuracy is measured by planting known faults in DPRs and counting how many are caught (**DPR-Bench**).

![Architecture](docs/architecture.png)

## See it

**A forged real DPR.** The Imphal-Jiribam (NH-37) Package V cost volume, with an amount, quantity, bill total and abstract retyped consistently over white boxes. Every edit is caught and named with its original value, and the abstract no longer matches the BOQ:

![Forged cost volume](docs/screenshots/01_forged_cost_volume.png)

**A thinner pavement.** The Churachandpur-Tuivai (NH-102B) design traffic retyped from 20 msa to 10 msa. Caught three ways: the white-out, the IRC:SP:73 20 msa minimum for 2-lane NH, and a VDF too low for the traffic. The real page is open beside the finding:

![Forged design traffic](docs/screenshots/02_forged_design_traffic.png)

**The same genuine volume: no flags.** Four items go to review, each a real point to check (text under an image, a package-number mismatch, a non-BOQ cost head, a rate at 2.5x the SoR):

![Genuine cost volume](docs/screenshots/03_genuine_cost_volume.png)

**DPR-Bench: measured, not claimed.** Corpus of 3,000 synthetic DPRs with planted faults; zero flags on all 387 clean documents:

![DPR-Bench](docs/screenshots/04_dpr_bench.png)

**Rule base.** Every rule shows its code, edition, clause and whether an engineer has verified it:

![Rule base](docs/screenshots/05_rule_base.png)

The screenshots use real public DPR pages, parsed without an LLM (`python -m realrun.seed_real_reviews`), so they can be reproduced without an API key.

## What it does

| Stage | What it does |
|---|---|
| `ingest/sanitise.py` | Keeps only text a human can see. It drops white, light-grey, microscopic and off-page text, text in invisible render mode, and text an image is painted over. It also detects instructions addressed to the AI, and scanned pages that can't be checked. Everything it removes is reported as an integrity flag. |
| `ingest/` | Per-page sanitised text and tables (Docling tables when installed). Deterministic section detection: TOC pages are skipped, table rows are rejected, and every chapter must have real content under its heading. |
| `extract/` | The LLM (Gemini by default, Grok optional) fills fixed schemas with a page and a quote for every value. Pages are chosen by the chapter map first, so keyword-stuffing elsewhere can't push the real chapter out. A deterministic grounding pass matches whole numbers only, and refuses values cited from a page that carries an injection. |
| `rules/` | YAML rules with source code, edition, clause, validity window and a `verified` flag. |
| `checks/` | **Integrity**, **completeness**, **arithmetic** (tolerances derived from print precision; sign test; lump sums; rates against the SoR), **cross-section** (directional MSA recompute, edition LDF, cross-volume MSA, BOQ layer quantities), **limits**, **plausibility** (VDF, growth, design life, CBR, survey age, design speed, widths, declared stage vs content). |
| `trust.py` | Uploads can't set trust fields. Context the document claims about itself (stage, project type, terrain, date, design speed) can't switch a rule off until a reviewer confirms it. |
| `audit.py` | Hash-chained, append-only log of every action. A review edited on disk is detected. Deletes are soft. |
| `synth/`, `injector/`, `scorer/` | Synthetic DPRs, 26 planted fault types (including document-level attacks planted in the PDF itself), and a location-matched DPR-Bench. |
| `redteam/brutal_attack.py` | 35 attacks against the running code. Each is classified as blocked by a flag, blocked by sending it to review, or a bypass. |
| `api/` + `frontend/` | FastAPI backend and React dashboard: token auth, confirm-context panel, and audit status. |

Every finding ends in one of three decisions: **flag**, **review** or **pass**.

- An omitted design input is a **flag**. The exception is when the term is printed somewhere in the DPR: then it's a likely extraction miss, so it goes to **review** with the pages to check.
- A value that passes only because of the document's own unconfirmed claims goes to **review**.
- A value the LLM cited from the wrong page is a *possible extraction error* (**review**), never a pass.

## Quick start (Windows PowerShell)

```powershell
# backend
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest -q                      # 124 tests, incl. one per red-team finding + real-DPR regressions
python -m redteam.brutal_attack          # 35 live attacks -> redteam/last_attack_report.json

python -m dpr.cli corpus                 # 3000 synthetic DPR PDFs with planted faults, built in parallel
                                         # (~5 min on 2 cores, ~100 MB; --n 300 for a quick run, --fresh to rebuild)
python -m dpr.cli bench                  # calibrate + score -> data/bench/report.json
python -m dpr.cli seed-demo              # 5 synthetic reviews for the dashboard
python -m dpr.cli serve                  # API on http://127.0.0.1:8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                              # http://localhost:5173 (proxies /api to :8000)
```

To serve everything from one port, run `npm run build` in `frontend/`. `dpr.cli serve` then serves `frontend/dist`.

### Real PDFs (needs an LLM key)

```powershell
copy .env.example .env                   # put GEMINI_API_KEY in it (free key: aistudio.google.com)
powershell -ExecutionPolicy Bypass -File scripts\download_sources.ps1
cd backend
python -m dpr.cli review --pdf ..\data\real\01_NHAI_NH4_Poonamallee_Walajapet_FR_Vol1.pdf
```

You can also upload the PDF in the dashboard with "Review a PDF".

Optional: `pip install docling` gives much better table parsing for real BOQs. It's heavy, because it pulls in torch.

### End-to-end bench (extraction included)

```powershell
python -m dpr.cli extract-corpus --limit 40   # LLM-extracts the corpus PDFs (cached)
python -m dpr.cli bench --mode e2e
```

## CLI

| Command | Purpose |
|---|---|
| `synth --seed N --faults K` | Writes one synthetic DPR (PDF with any document attacks, truth and labels). |
| `corpus [--n 3000] [--workers N] [--fresh] [--no-pdf]` | Builds the DPR-Bench corpus in parallel. The output is identical for any worker count. |
| `bench [--mode oracle\|e2e]` | Runs calibration and location-matched scoring. |
| `extract-corpus` | Runs LLM extraction over the corpus PDFs, for e2e mode. |
| `review --pdf file.pdf` | Runs a full review and saves it to the dashboard. |
| `review-json --json dpr.json [--pdf file.pdf]` | Runs the checks on a JSON extraction (its trust fields are discarded). |
| `seed-demo` | Loads the demo reviews, including two attack sets. |
| `audit` | Verifies the hash-chained audit log. |
| `serve` | Starts the API, plus the dashboard if built. Refuses a non-local address without `DPR_API_TOKEN`. |

## Security model

- **Set `DPR_API_TOKEN` whenever anyone but you can reach the server.** Without it, only direct localhost requests are accepted. Requests carrying proxy headers are refused.
- After a review is extracted, the reviewer confirms the context (stage, project type, terrain, carriageway, report date, design speed) in the dashboard. Until then, any rule the document's own claim would switch off still runs, capped at review.
- Publish the audit **head hash** shown in the dashboard, for example in the submission. The chain detects edits to individual entries. Only the published head can detect a complete rewrite of the log by someone with disk access.

## How to read the numbers

- **Oracle mode** runs the checks on ground-truth values, so it measures the check logic only. **e2e mode** runs them on LLM-extracted values, so it measures the whole pipeline. The two are reported separately.
- **Synthetic corpus.** A high score proves the checks catch the faults we know how to plant. It does **not** prove real-world accuracy. Real DPRs are run live and reported separately; they carry no labels.
- **Subtle vs gross faults.** Subtle faults sit near the tolerance on purpose, so their recall shows where detection stops working.
- **Held-out faults** must be written blind, by someone who hasn't read `dpr/checks/`. The one held-out fault in `injector/` is a placeholder and **is not blind**.
- **Conformal thresholds** (alpha split across checks, Bonferroni) are calibrated on synthetic rounding noise. They are applied **only to synthetic reviews**. Real DPRs use the rule tolerances until thresholds are recalibrated on labelled real documents.

## Rule status

All IRC-derived rules are `verified: false`. They are the team's reading of the codes, not checked clause by clause against the code text. Notable assumptions:

- Minimum radius uses the IRC:73 relation R = V²/127(e+f) with e = 0.07 / 0.10 and f = 0.15. The IRC:SP:84 / SP:87 tables should replace it for 4-lane and 6-lane projects.
- IRC:37 edition dates (2001 / 2012 / 2018) are approximate publication dates.
- LDF tables: two-lane single carriageway is 0.75 in IRC:37-2001 and 0.50 from IRC:37-2012.
- Gradient limits and the 12% EIRR threshold (IRC:SP:30) need checking against the text.

A highway engineer should flip each rule to `verified: true` only after checking the clause. The dashboard badges unverified rules.

## Data

Real DPR PDFs are **not** committed. `scripts/download_sources.ps1` fetches the public volumes into `data/real/` (git-ignored). Synthetic documents are labelled SYNTHETIC on every page and in the dashboard.

## Real DPR run

32 public NHAI / NHIDCL / MoRTH documents (6,400+ pages) were put through the sanitiser, the section detector and the rule engine. The results are in **[REAL_DPR_RESULTS.md](REAL_DPR_RESULTS.md)**: real catches (an MSA misstated against the DPR's own formula, BOQ volumes headed with the wrong package number, invisible text in a cost volume) and 14 false-positive classes that real documents exposed and that are now fixed.

A fraud campaign then forged 10 real DPR PDFs the way a contractor or consultant would: retyped amounts over white boxes, a spliced page from another package, hidden notes, a note addressed to the AI reviewer, design traffic lowered from 20 to 10 msa, a deleted Road Safety Audit chapter, and rates inflated in both the SoR table and the BOQ. 8 are flagged and 1 goes to review. The one that passes is a quantity inflated in the source spreadsheet before export (see residual 6).

The real *Schedule of Rates for National Highways - Works 2018* (134 point rates, taken from the Imphal-Jiribam DPRs and cross-checked between two packages) is loaded, so rates in real DPRs are checked. It found Boundary Stone priced at 2.5x and 3.4x its SoR rate in the two genuine packages.

### Real-DPR run with the LLM

```powershell
cd backend
python -m realrun.e2e_real --dpr-dir "C:\path\to\A"   # folder with the public 1.pdf and 3.pdf
```

Gemini (or Grok) extracts two real cuts: the NH-102B traffic page and the Imphal-Jiribam cost volume. Its values are scored against a hand-checked answer key, and its flags against the flags the answer key produces. The report goes to `data/e2e_real/report.md`.

## Known residual risks (from the last red-team run)

These attacks still pass, by design or for lack of data:

1. **A lie that stays inside every plausibility bound.** VDF just above 0.6 × the indicative value, growth at 5%, split 0.5: design MSA drops about 35% with no flag. Closing this needs the VDF recomputed from the axle-load survey tables, not bounds.
2. **The 8% BOQ layer allowance** (plus 2% tolerance) is about 4% of civil cost that can be padded without a flag. It's a policy number; tighten it if NHAI's practice allows.
3. **The 2% MSA method allowance.** An understatement just under it passes.
4. **SoR coverage and markup.** One real SoR is loaded (NH Works 2018, as used in Manipur). Other states need their files. A rate inflated within the 1.6x markup allowance passes; the allowance is a policy number.
5. **Regex-based injection detection** catches known phrasings, not every paraphrase. Values cited from a flagged page are distrusted, but an injection that goes undetected and an LLM that obeys it remain a risk. A cross-check by a second model family is the next step.
6. **Inflation made before the PDF exists.** A BOQ quantity raised in the source spreadsheet, with every total recomputed, is internally consistent and leaves no PDF trace. Catching it needs outside data: the structure inventory, per-km quantities of sibling packages, or a site check.

## Next

Replay/boilerplate detection, VDF recompute from axle-load tables, real state SoR files, sceptic agent on a second model family (Grok), consultant portal and disputes, GIS overlay against forest and protected-area layers.
