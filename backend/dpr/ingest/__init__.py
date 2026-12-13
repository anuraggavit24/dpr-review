"""PDF ingest: PDF -> sanitised per-page text + tables, section map, term index.

Text always comes from the sanitised pdfplumber layer (hidden text removed,
see sanitise.py). If Docling is installed, its table structure replaces the
pdfplumber tables on pages with no integrity issues (better spans and
multi-level headers on real BOQs). Docling text is never used unsanitised.

Every page keeps its 1-based page number: extraction and grounding rely on it.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from ..rules import section_specs
from ..schema import IntegrityIssue, SectionHit, Sections
from .sanitise import ocr_enabled, sanitise_page


class Page(BaseModel):
    page_no: int
    text: str = ""
    tables: List[List[List[str]]] = Field(default_factory=list)


class IngestedDoc(BaseModel):
    path: str
    sha256: str
    parser: str
    n_pages: int
    pages: List[Page]
    integrity: List[IntegrityIssue] = Field(default_factory=list)
    term_hits: Dict[str, List[int]] = Field(default_factory=dict)

    def page_text(self, page_no: int) -> str:
        for p in self.pages:
            if p.page_no == page_no:
                return p.text + "\n" + "\n".join(" | ".join(r) for t in p.tables for r in t)
        return ""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_sanitised(path: Path):
    import pdfplumber
    pages: List[Page] = []
    issues: List[IntegrityIssue] = []
    ocr = ocr_enabled()
    with pdfplumber.open(str(path)) as pdf:
        n = len(pdf.pages)
        cap = int(os.environ.get("DPR_MAX_PAGES", "3000"))
        if n > cap:
            raise ValueError(f"document has {n} pages; limit is {cap} (DPR_MAX_PAGES): split the volume")
        for i, pg in enumerate(pdf.pages, 1):
            try:
                _vis, text, tables, iss = sanitise_page(pg, i, n, ocr=ocr)
            except Exception as exc:  # noqa: BLE001  a broken page must not kill the document
                text, tables, iss = "", [], [IntegrityIssue(kind="scanned", page=i, severity="major",
                                                             detail=f"page could not be parsed ({type(exc).__name__}); "
                                                                    f"document has {n} pages")]
            pages.append(Page(page_no=i, text=text, tables=tables))
            issues += iss
            try:
                pg.close()  # release pdfplumber's per-page object cache (700-page volumes ran out of memory)
            except Exception:  # noqa: BLE001
                pass
    return pages, issues


def _docling_tables(path: Path) -> Dict[int, List[List[List[str]]]]:
    from docling.document_converter import DocumentConverter  # type: ignore
    from docling_core.types.doc import TableItem  # type: ignore
    doc = DocumentConverter().convert(str(path)).document
    out: Dict[int, List[List[List[str]]]] = {}
    for item, _lvl in doc.iterate_items():
        if not isinstance(item, TableItem) or not getattr(item, "prov", None):
            continue
        try:
            df = item.export_to_dataframe(doc=doc)
        except TypeError:
            df = item.export_to_dataframe()
        rows = [[str(c) for c in df.columns]] + [[str(x) for x in r] for r in df.values.tolist()]
        out.setdefault(int(item.prov[0].page_no), []).append(rows)
    return out


def term_vocabulary() -> List[str]:
    from ..checks.base import INPUT_TERMS
    vocab = sorted({t for ts in INPUT_TERMS.values() for t in ts})
    return vocab


def index_terms(pages: List[Page]) -> Dict[str, List[int]]:
    hits: Dict[str, List[int]] = {}
    pats = {t: re.compile(r"(?<![a-z])" + re.escape(t) + r"(?![a-z])", re.I) for t in term_vocabulary()}
    for p in pages:
        txt = p.text + "\n" + "\n".join(" ".join(r) for t in p.tables for r in t)
        for t, rx in pats.items():
            if rx.search(txt):
                hits.setdefault(t, []).append(p.page_no)
    return hits


_PKG = re.compile(r"(?i)\b(?:PKG|PACKAGE)\s*(?:NO\.?)?\s*[-\u2013:]?\s*([IVX]{1,5}|\d{1,2}[A-Z]?)\b(?![-/])")


def package_consistency(pages: List[Page]) -> List[IntegrityIssue]:
    """Copy-paste / splice detector: the package number printed on each page. A DPR for
    Package V whose BOQ pages say 'PKG-VI' (real: Imphal-Jiribam) is either a template
    reused from another package or pages spliced in from it."""
    per_page: Dict[int, str] = {}
    for p in pages:
        m = _PKG.search(p.text[:600])  # header area
        if m:
            per_page[p.page_no] = m.group(1).upper()
    if len(per_page) < 3:
        return []
    counts: Dict[str, List[int]] = {}
    for pn, k in per_page.items():
        counts.setdefault(k, []).append(pn)
    if len(counts) < 2:
        return []
    ranked = sorted(counts.items(), key=lambda kv: -len(kv[1]))
    first = per_page[min(per_page)]  # the cover / first header names the document's package
    others = [(k, pg) for k, pg in ranked if k != first]  # a single spliced page counts
    out = []
    for k, pg in others:
        out.append(IntegrityIssue(
            kind="package_mismatch", page=pg[0], severity="major",
            detail=f"{len(pg)} pages are headed package '{k}' in a document whose first pages say package '{first}' "
                   f"(e.g. p.{', '.join(map(str, pg[:6]))}): template reuse or pages from another package"))
    return out


def ingest(path: Path, parser: Optional[str] = None) -> IngestedDoc:
    path = Path(path)
    parser = parser or os.environ.get("DPR_PARSER", "auto")
    pages, issues = _parse_sanitised(path)
    used = "pdfplumber (sanitised)"
    if parser in ("auto", "docling"):
        try:
            dt = _docling_tables(path)
            tainted = {i.page for i in issues if i.kind in ("hidden_text", "render_mode", "ocr_mismatch")}
            for p in pages:
                if p.page_no in dt and p.page_no not in tainted:
                    p.tables = dt[p.page_no]
            used = "pdfplumber (sanitised) + docling tables"
        except ImportError:
            if parser == "docling":
                raise
        except Exception as exc:  # noqa: BLE001
            print(f"[ingest] docling failed ({exc!r}); using pdfplumber tables")
    issues += package_consistency(pages)
    return IngestedDoc(path=str(path), sha256=sha256_file(path), parser=used, n_pages=len(pages), pages=pages,
                       integrity=issues, term_hits=index_terms(pages))


# ------------------------------------------------------------------ sections

_TOC_HINT = re.compile(r"\b(table of )?contents\b", re.I)
_DOTS = re.compile(r"\.{4,}|…{2,}")
_TABLE_ROW = re.compile(r"^(bill|item|s\.?\s?no|sl\.?\s?no)\b", re.I)
_VOLUME = re.compile(r"(?i)\bvol(?:ume)?\.?\s*[-\u2013:]?\s*([ivx]+|\d+)\s*[a-z]?\s*[-\u2013:|]+\s*(.{3,80})")
# volume title words -> chapters they normally carry
VOLUME_MAP = {
    "bill of quantit": ["boq"], "boq": ["boq"],
    "cost estimate": ["cost_estimate"], "rate analysis": ["cost_estimate"],
    "material": ["geotechnical_investigation"], "geotechnical": ["geotechnical_investigation"],
    "design report": ["pavement_design", "geometric_design", "drainage_structures"],
    "environment": ["environmental_screening"], "resettlement": ["land_acquisition"], "land plan": ["land_acquisition"],
    "road safety": ["road_safety_audit"], "drawing": ["geometric_design", "drainage_structures"],
    "traffic": ["traffic_survey", "traffic_projection", "axle_load_survey"],
    "utilit": ["utility_relocation"],
}


def _is_toc(text: str, syn: Dict[str, List[str]]) -> bool:
    if _TOC_HINT.search(text[:400]):
        return True
    low = text.lower()
    hits = sum(1 for words in syn.values() if any(w in low for w in words))
    return len(_DOTS.findall(text)) >= 5 and hits >= 4


def _heading_like(line: str) -> bool:
    low = line.lower()
    if _TABLE_ROW.match(line):
        return False  # "BILL NO. 9 DRAINAGE ..." is a BOQ row, not a chapter
    if re.search(r"\d[\d,.]*\s*$", line):
        return False  # table rows and TOC lines end in a number
    return bool(
        line.isupper()
        or re.match(r"^(chapter|section|volume|part|annexure|appendix)\b", low)
        or re.match(r"^\d+(\.\d+)*[\s.:)-]+[A-Za-z]", line)
        or (len(line.split()) <= 8 and not re.search(r"\d", line) and not line.endswith(".") and line[:1].isupper())
    )


def detect_sections(doc: IngestedDoc) -> Sections:
    """Deterministic section detection on SANITISED text: synonym match on
    heading-like lines, TOC pages skipped, first occurrence wins. Each hit is
    then measured: words in its body (until the next heading hit, max 4 pages)
    and whether the body contains the chapter's subject terms."""
    specs = section_specs()
    syn = {k: s.get("synonyms", []) for k, s in specs.items()}
    stream: List[tuple] = []  # (page, line) for all non-TOC lines
    for p in doc.pages:
        if _is_toc(p.text, syn):
            continue
        body = p.text + "\n" + "\n".join(" ".join(r) for t in p.tables for r in t)
        for raw in body.splitlines():
            stream.append((p.page_no, raw.strip()))
    marks: List[tuple] = []  # (idx, key or None, line)
    found: Dict[str, int] = {}
    for idx, (pno, line) in enumerate(stream):
        if not line or len(line) > 90 or not _heading_like(line):
            continue
        low = line.lower()
        matched = None
        for key, words in syn.items():
            if any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low) for w in words):
                matched = key
                break
        if matched or re.match(r"^(chapter|section)\b", low):
            marks.append((idx, matched, line))
            if matched:
                found.setdefault(matched, []).append(len(marks) - 1)

    def measure(key: str, mi: int) -> SectionHit:
        idx, _k, line = marks[mi]
        # body runs to the next heading of a DIFFERENT chapter (sub-headings such as
        # "Abstract of cost" inside the cost chapter do not end it)
        end = next((marks[j][0] for j in range(mi + 1, len(marks)) if marks[j][1] != key), len(stream))
        start_page = stream[idx][0]
        body = " ".join(l for (pg, l) in stream[idx + 1:end] if pg <= start_page + 3)
        words = len(re.findall(r"[A-Za-z]{2,}", body))
        terms = [t.lower() for t in specs[key].get("content_terms", [])]
        min_words = int(specs[key].get("min_words", 25))
        content_ok = words >= min_words and (not terms or any(t in body.lower() for t in terms))
        return SectionHit(key=key, page=start_page, heading=line[:90], words=words, content_ok=content_ok)

    in_volumes: Dict[str, str] = {}
    for _pno, line in stream:
        m = _VOLUME.search(line)
        if not m:
            continue
        title = m.group(2).lower()
        if "main report" in title:
            continue
        for word, keys in VOLUME_MAP.items():
            if word in title:
                for k in keys:
                    in_volumes.setdefault(k, f"Volume {m.group(1).upper()}: {m.group(2).strip()[:60]}")

    hits: List[SectionHit] = []
    for key, mis in found.items():
        # Every occurrence is measured; the first one with real content wins. A list of
        # chapter names ("Structure of Report") no longer captures the heading and turns
        # the real chapter into a false "empty chapter" flag.
        measured = [measure(key, mi) for mi in mis[:40]]
        hits.append(next((h for h in measured if h.content_ok), measured[0]))
    return Sections(present=sorted(hits, key=lambda h: (h.page or 0)), in_volumes=in_volumes)
