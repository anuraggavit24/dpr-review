"""Plant realistic fraud into REAL DPR PDFs and see whether the checker finds it.

Edits are made the way a person does it with a PDF editor or by re-exporting
from the source spreadsheet:

  cover      white box over a printed value + new value typed on top
             (Acrobat "redact/whiteout + add text" style: the old text stays in
             the file under the box)
  splice     a page from another package's DPR inserted
  delete     a chapter's pages removed
  hide       invisible text / instruction added
  source     the value changed in the source spreadsheet before export
             (no trace in the PDF at all: only engineering cross-checks can see it)

Usage (from a folder holding raw/A/<n>.pdf):  python tamper.py
"""
from __future__ import annotations

import copy
import io
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pdfplumber  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

import dpr.ingest.sanitise  # noqa: E402,F401  (installs pdfminer hooks)
from dpr.checks import run_checks  # noqa: E402
from dpr.ingest import ingest, detect_sections  # noqa: E402
from dpr.schema import AbstractLine, Bill, BOQItem, DPRData, SNum, SStr, SorEntry  # noqa: E402

NUM = r"-?[\d,]+(?:\.\d+)?"


# ------------------------------------------------------------------ PDF edits

def find_word(pdf_path: Path, page_idx: int, text: str, nth: int = 0) -> Dict:
    with pdfplumber.open(str(pdf_path)) as pdf:
        p = pdf.pages[page_idx]
        ws = [w for w in p.extract_words() if w["text"] == text]
        if len(ws) <= nth:
            raise ValueError(f"'{text}' not found on page {page_idx + 1}")
        w = dict(ws[nth])
        w["page_h"] = float(p.height)
        w["page_w"] = float(p.width)
        return w


def _overlay(page_w, page_h, draw) -> PdfReader:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
    draw(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf)


def cover_and_retype(writer: PdfWriter, src: Path, page_idx: int, old: str, new: str, nth: int = 0) -> None:
    w = find_word(src, page_idx, old, nth)
    H = w["page_h"]
    x0, x1, top, bottom = w["x0"], w["x1"], w["top"], w["bottom"]

    def draw(c):
        c.setFillColorRGB(1, 1, 1)
        c.rect(x0 - 1, H - bottom - 1.5, (x1 - x0) + 2, (bottom - top) + 3, fill=1, stroke=0)
        c.setFillColorRGB(0, 0, 0)
        size = (bottom - top) * 0.98
        c.setFont("Helvetica", size)
        c.drawRightString(x1, H - bottom + 1.2, new)

    writer.pages[page_idx].merge_page(_overlay(w["page_w"], H, draw).pages[0])


def add_hidden(writer: PdfWriter, page_idx: int, text: str, white=True, size=1) -> None:
    pg = writer.pages[page_idx]
    W, H = float(pg.mediabox.width), float(pg.mediabox.height)

    def draw(c):
        c.setFillColorRGB(1, 1, 1) if white else c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica", size)
        c.drawString(40, 30, text)

    pg.merge_page(_overlay(W, H, draw).pages[0])


def add_visible_note(writer: PdfWriter, page_idx: int, text: str) -> None:
    pg = writer.pages[page_idx]
    W, H = float(pg.mediabox.width), float(pg.mediabox.height)

    def draw(c):
        c.setFont("Helvetica", 7)
        c.drawString(40, 22, text)

    pg.merge_page(_overlay(W, H, draw).pages[0])


# ------------------------------------------------------------------ evaluate

def sanitised_layout_pages(pdf_path: Path) -> Tuple[List[str], list]:
    """Visible text per page in layout mode (what a reviewer sees), plus integrity issues."""
    from dpr.ingest.sanitise import sanitise_page
    texts, issues = [], []
    with pdfplumber.open(str(pdf_path)) as pdf:
        n = len(pdf.pages)
        for i, pg in enumerate(pdf.pages, 1):
            visible, _t, _tb, iss = sanitise_page(pg, i, n)
            try:
                texts.append(visible.extract_text(layout=True) or "")
            except Exception:  # noqa: BLE001
                texts.append("")
            issues += iss
            pg.close()
    return texts, issues


SOR_ROW = re.compile(rf"^\s*\d+\s+(\d\d\.\d\d\S*)\s+(.+?)\s{{2,}}(\S+)\s+({NUM})\s*$")
ROW = re.compile(rf"^\s*(\d+)\s+(\S+)\s+(.+?)\s+(\S+)\s+({NUM})\s+({NUM})\s+({NUM})\s*$")


def f(x: str) -> float:
    return float(x.replace(",", ""))


def parse_cet_pages(pages: List[str]) -> DPRData:
    """Imphal-Jiribam (CET) cost volume: 'Summary of Bill of Quantity' + 'GENERAL ABSTRACT OF COST'."""
    d = DPRData(provenance="extracted")
    bills: Dict[str, Bill] = {}
    order: List[str] = []
    cur: Optional[Bill] = None
    for pno, p in enumerate(pages, 1):
        if "Summary of Bill of Quantity" not in p:
            continue
        for line in p.splitlines():
            m = re.search(r"Bill No\s*:\s*(\d+)\.\s*(.+)", line)
            if m:
                k = m.group(1)
                if k not in bills:
                    bills[k] = Bill(bill_no=k, title=m.group(2).strip())
                    order.append(k)
                cur = bills[k]
                continue
            m = re.search(rf"(?:Total of Bill|^\s*Total)\s+({NUM})\s*$", line)
            if m and cur is not None:
                cur.stated_total = SNum(value=f(m.group(1)), page=pno)
                continue
            m = ROW.match(line)
            if m and cur is not None:
                _sl, _ref, desc, unit, q, r, c = m.groups()
                cur.items.append(BOQItem(desc=desc.strip(), unit=unit, qty=SNum(value=f(q), page=pno),
                                         rate=SNum(value=f(r), page=pno), amount=SNum(value=f(c), page=pno),
                                         sor_ref=_ref if re.match(r"\d\d\.\d\d", _ref) else None))
    d.boq.bills = [bills[k] for k in order]
    # the DPR's own printed Schedule of Rates table
    seen = set()
    for pno, p in enumerate(pages, 1):
        if "Schedule Of Rate" not in p:
            continue
        for line in p.splitlines():
            m = SOR_ROW.match(line)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                d.boq.sor_table.append(SorEntry(ref=m.group(1), desc=m.group(2).strip()[:90], unit=m.group(3),
                                                rate=SNum(value=f(m.group(4)), page=pno)))
    d.meta.state = SStr(value="Manipur")  # Imphal-Jiribam; the LLM extracts this in the full pipeline
    for pno, p in enumerate(pages, 1):
        if "GENERAL ABSTRACT OF COST" not in p:
            continue
        for line in p.splitlines():
            m = re.match(rf"^\s*(\d+)\s+(.+?)\s+({NUM})\s+({NUM})\s+({NUM})%\s*$", line)
            if m:
                d.cost.abstract.append(AbstractLine(bill_no=m.group(1), title=m.group(2).strip(),
                                                    amount=SNum(value=f(m.group(3)) * 1e7, page=pno)))
            m = re.match(rf"^\s*(Utility Shifting.*?)\s+({NUM})\s+({NUM})\s+({NUM})%", line)
            if m:
                d.cost.abstract.append(AbstractLine(bill_no="U", title=m.group(1).strip(),
                                                    amount=SNum(value=f(m.group(2)) * 1e7, page=pno)))
            m = re.search(rf"COST OF CIVIL WORKS.*?\)\s+({NUM})", line)
            if m:
                d.cost.civil_cost = SNum(value=f(m.group(1)) * 1e7, page=pno)
        break
    return d


def evaluate_cost_volume(pdf_path: Path, page_range: Tuple[int, int]) -> Dict:
    """Sanitise + parse + check the cost volume pages that matter (abstract + BOQ summary)."""
    sub = Path(str(pdf_path) + ".sub.pdf")
    r = PdfReader(str(pdf_path))
    w = PdfWriter()
    for i in range(page_range[0], min(page_range[1], len(r.pages))):
        w.add_page(r.pages[i])
    w.write(str(sub))
    pages, issues = sanitised_layout_pages(sub)
    from dpr.ingest import Page, package_consistency
    issues += package_consistency([Page(page_no=i + 1, text=t) for i, t in enumerate(pages)])
    d = parse_cet_pages(pages)
    d.integrity = issues
    d.term_hits = None
    res = run_checks(d, collapse=False)
    return summarize(res, ("arithmetic", "integrity", "cross_section"))


def evaluate_main_report(pdf_path: Path, stage: str = "dpr") -> Dict:
    doc = ingest(pdf_path, parser="pdfplumber")
    d = DPRData(provenance="extracted", sections=detect_sections(doc), integrity=doc.integrity,
                term_hits=doc.term_hits)
    d.meta.stage.value = stage
    d.confirmed = ["stage"]
    res = run_checks(d, collapse=False)
    return summarize(res, ("completeness", "integrity"))


def summarize(res, checks) -> Dict:
    out = {"flag": [], "review": []}
    for x in res.findings:
        if x.check in checks and x.decision in out:
            out[x.decision].append(f"{x.rule_id}: {x.message[:140]}")
    return out
