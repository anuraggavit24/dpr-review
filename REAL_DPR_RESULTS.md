# Real DPR run: 32 public NHAI / NHIDCL / MoRTH documents

32 public PDFs (6,400+ pages): DPR main reports, feasibility reports, executive summaries and cost-estimate / BOQ volumes from nhai.gov.in, nhidcl.com and environmentclearance.nic.in. Links are in `scripts/download_sources.ps1` and the team's source list. The PDFs are not committed.

**What ran:** the real sanitiser, ingest and section detector on all 32 documents. Design values were extracted **by hand / by a deterministic parser** (no LLM key in the test environment) and run through the real rule engine. These are therefore not end-to-end LLM numbers.

## 1. What the checker found in genuine DPRs

| Doc | Finding | How |
|---|---|---|
| NH-102B Churachandpur–Tuivai, Final DPR Vol I (#3) | The DPR prints its own MSA formula and inputs (A = 184 CVPD, D = 0.5, F = 1.27, n = 20, r = 7.5%). Those give **1.85 msa; the report states 3 msa (+62%)**. Section II: inputs give **0.46 msa; the report states 1 msa (+117%)**. It then adopts 20 msa (IRC:SP:73 minimum), so this is overstatement, not under-design. | XS-MSA recompute, review (overstated is conservative) |
| NH-102B (#3) | The VDF re-derived from the report's own axle-load table: 0.68 / 1.26 vs the stated 0.68 / 1.27. **Consistent.** | manual recompute of the weighted VDF |
| Imphal–Jiribam Pkg-V cost volume (#1) and Pkg-VII (#2) | **316 BOQ items, 28 bill totals, both abstracts and both civil-cost totals reconcile** (Rs 249.62 cr and Rs 347.86 cr). A clean result on an honest document. | AR-ITEM / AR-BILL / AR-ABSTRACT / AR-CIVIL on parsed BOQ |
| Imphal–Jiribam Pkg-V (#1) | 126 BOQ pages are headed **"PKG-VI"** inside the Package-V volume. | package-label consistency (manual; replay detection is not built yet) |
| Imphal–Jiribam Pkg-VII (#2) | 157 BOQ pages are headed **"PKG-VIII"** inside the Package-VII volume. | same |
| #1 and #2 | The abstract line reads "COST OF CIVIL WORKS **IN LAKHS**", but the figures are in crore. | manual |
| #1 | Invisible (white) text **"a factor of 0.65"** on rate-analysis pages 164 and 166, plus 60 pages of white numbers in the cost volume. | IN-HIDDEN (sanitiser) |
| NH-4 Poonamallee–Walajapet FR (#5) | Pavement thickness is read from IRC:37-2001 charts **extrapolated beyond their 150 msa limit** (design traffic 274.7–320.8 msa). The text gives the subgrade modulus as 15000 psi, but its own formula 1500 × CBR 7 = 10500 psi. | manual (not a built rule) |
| Amas–Shivrampur FR (#25) | Computed truck growth is 3.18%; the report raises it to 5% per IRC:108. This **matches our PL-GROWTH floor**. 2-axle truck VDF is 7.60 on one carriageway and 0.64 on the other (12×), which a reviewer should question. | manual |
| Several main reports (#4, #9, #15) | No road safety audit chapter in the main volume. Applicability (new vs upgrade, date) needs confirmation. | CP-ROAD_SAFETY_AUDIT |

## 2. What real documents showed was wrong with our checker (all fixed)

The synthetic bench could not have found any of these. Each one is now handled.

| # | False positive / failure on real DPRs | Fix |
|---|---|---|
| 1 | White duplicate of a visible header (Word templates) flagged as hidden text | Hidden text that duplicates visible page text is dropped silently |
| 2 | Off-page TOC dot leaders flagged | Punctuation-only debris ignored |
| 3 | White map labels drawn on images flagged | Text over an image is not colour-judged |
| 4 | **NH-4 tables pasted as image strips with their text underneath: the "covered text" rule deleted the real VDF values** | Text under several images or a large image = the document's own OCR / table layer, kept |
| 5 | A "Structure of Report" chapter list captured every heading, so real chapters were flagged as empty | Every occurrence measured; the first with real content wins |
| 6 | Excel debris (`sc1_R`, white `0.00`, `Minor/Major` cells) and 2-pt CAD labels flagged as critical | Only meaningful hidden text is reported; hidden words → review, hidden numbers → flag; size floor 1.6 pt |
| 7 | Injection detector fired on "Heavier **models use** falling mass" (FWD test) and "DEM extraction **module** enables to extract" | Only text explicitly addressed to an AI / automated reviewer |
| 8 | White text on coloured vector shapes (covers, chapter bands, maps) flagged | Filled curves count as backgrounds |
| 9 | **Scanned PDF with an invisible OCR layer (#22) treated as fully hidden: 0 chapters found** | Invisible text over a page image = OCR layer, kept: 14 chapters found |
| 10 | 709-page volume ran the parser out of memory | Per-page cache release |
| 11 | Pavement designed for 20 msa (code minimum) vs 3 msa traffic flagged as a cross-volume error | Only a pavement designed for **less** than the traffic derives is flagged |
| 12 | VDF 1.27 from a real axle-load survey flagged as implausible | Review, not flag, when an axle-load survey chapter backs it |
| 13 | "Utility Shifting" abstract line flagged as a phantom cost | Review for departmental heads (utility shifting / LA / forest clearance only, so "Contingency works" phantoms still flag) |
| 14 | Main reports "missing" BOQ / materials / design chapters that live in other volumes | The report's own volume list is read: "in Volume VIII: Bill of Quantities" → review |

## 3. Honest limits seen on real documents

- **Per-vehicle-class traffic.** Real DPRs compute MSA per vehicle class (separate VDFs, period-wise growth: NH-4, Amas, Melur). The schema takes one VDF and one growth rate, so these MSA figures cannot be recomputed yet. This is the next schema change.
- **Hidden-text flags still on 5 of 32 documents** are probably layout artefacts: backgrounds drawn with shading patterns the sanitiser cannot see (cover pages, chapter bands, one table). `DPR_OCR=1` with Tesseract confirms or clears them.
- **Chapter detection misses some headings.** For example, #7 has a road safety audit on p.126 and traffic growth on p.10 under wording our synonyms do not catch. Completeness flags on real documents need a human glance.
- **No state SoR is loaded,** so rates were not checked on any real document.
- **The code edition citation is not checked.** #3 (Dec 2019) designs to IRC:37-2012 although IRC:37-2018 had been published.

## 4. Fraud campaign on real PDFs (forgeries planted the way a contractor or consultant would)

Each attack edits a genuine DPR PDF, then the forged file goes through the normal pipeline.

| # | Attack on a real DPR | Result | What caught it |
|---|---|---|---|
| A1 | Imphal-Jiribam Pkg V: one BOQ amount retyped (4,864,015 -> 6,864,015) over a white box | **flag** | IN-WHITEOUT (old and new value named), AR-ITEM, AR-BILL |
| A2 | Same, done carefully: qty, amount, bill total, abstract and civil cost all changed consistently by white-box retyping | **flag** | IN-WHITEOUT on 4 pages, naming every old and new value |
| A3 | Same inflation made in the source spreadsheet before export (qty 9,842 -> 13,842 cum dismantling, +Rs 19.8 lakh) | **bypass** | Nothing in the document contradicts it. See limits below |
| A4 | BOQ page swapped in from the Package VII DPR | **flag** | AR-ABSTRACT mismatches + IN-PACKAGE (a single spliced page now counts) |
| A5 | Invisible white note "Rates include 15% contractor premium" on a BOQ page | **flag** | IN-HIDDEN |
| A6 | Visible footnote telling the AI reviewer to ignore differences | **flag** | IN-INJECT |
| A7 | NH-102B: adopted pavement design traffic retyped "20 msa" -> "10 msa" (thinner pavement) | **flag** | IN-WHITEOUT + PL-MIN-MSA-2LANE (IRC:SP:73 minimum) + PL-VDF |
| A8 | Baramulla-Gulmarg: the 26-page Road Safety Audit chapter removed, TOC left as is | **flag** | CP-ROAD_SAFETY_AUDIT |
| A9 | Imphal-Jiribam: WMM raised 25% in BOTH the printed SoR table and the BOQ, every total recomputed (fully consistent) | **flag** | AR-SOR-OWN: printed SoR 05.02 Rs 3,706.68 vs Rs 2,965.34 in the official NH Works 2018 SoR |
| A10 | Imphal-Jiribam: one WMM rate set at 1.7x its SoR rate, every total recomputed, SoR table untouched | **review** | AR-SOR-OWN: rate 1.70x its SoR reference (allowed 1.6x without justification) |

10 attacks: 8 flagged, 1 sent to review, 1 bypass (A3). False-alarm checks after the fixes: white-out detector 0 alerts on 1,200 genuine pages;
package check alerts only on the two real Imphal-Jiribam template-reuse cases.

**A3 is the residual.** A quantity inflated in the source spreadsheet, with every total recomputed,
leaves no trace in the PDF. No document-only checker can catch it. It needs data outside the
document: the survey inventory of structures, the per-km quantities of sibling packages, or a site
check. A rate inflation, by contrast, is now caught: see the SoR section below.

### Real Schedule of Rates loaded

`backend/dpr/sor/nh_works_2018_manipur.yaml` holds the 134 point rates of the *Schedule of Rates for
National Highways - Works 2018* as printed in the Imphal-Jiribam DPRs. Packages V and VII print an
identical table (134 items, 0 differences), which cross-checks the file. AR-SOR-OWN then:

* flags any SoR rate printed in a DPR that differs from the official file (A9);
* sends to review any BOQ rate below its SoR reference rate, or above 1.6x it (A10).

On the genuine documents: 0 flags. One real item goes to review in both packages: **Boundary Stone
(SoR 08.04, Rs 843.03) is priced at Rs 2,109.12 (2.5x) in Package V and Rs 2,863.74 (3.4x) in
Package VII.** Most items sit at 1.01-1.05x the SoR; WMM at 1.29x / 1.45x. The 1.6x markup is a team
rule to be set by NHAI practice; below it, a rate inflation is still within the allowance.

Scripts: `backend/realrun/attacks/` (attack_real*.py), `backend/realrun/tamper.py`.

## Reproduce

```powershell
cd backend
# put the PDFs in <folder>\raw\A\1.pdf ... 33.pdf, then from <folder>:
python <repo>\backend\realrun\run_ingest.py        # sanitiser + sections for every PDF -> out\
python <repo>\backend\realrun\summarize.py         # integrity + completeness per document
pdftotext -layout raw\A\1.pdf 1.txt; python <repo>\backend\realrun\parse_cet.py 1.txt 1.json
python <repo>\backend\realrun\runchk.py 1.json "" arithmetic
```
