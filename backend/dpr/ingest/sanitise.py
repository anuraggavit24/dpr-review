"""Document sanitiser (red-team fix 2): only text a human reviewer can see may
reach the extractor, the section detector or the grounding step.

Per character, from the PDF text layer:
  * microscopic   font size < MIN_SIZE pt
  * off-page      outside the page box
  * invisible     contrast ratio against the filled rectangle (or white page)
                  underneath below 1.5, e.g. white-on-white, light grey,
                  same colour as the background box
  * render mode   PDF text render mode 3 (invisible ink), unless it lies over an
                  image: that is the OCR layer of a scanned, searchable PDF
  * covered       text painted over later by an image (review, not flag:
                  watermarks can do this innocently)
Per page:
  * render mode   content stream uses text render mode 3 (invisible text)
  * scanned       no usable text layer but images present (cannot be checked)
  * injection     text addressed to an automated reviewer / LLM
Optional (DPR_OCR=1 and Tesseract installed): numbers in the text layer that
do not appear in an OCR of the rendered page (text hidden under images, etc.).

Hidden text is removed from the page text AND reported as an integrity issue,
so a planted trick becomes a flag instead of a bypass.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple  # noqa: F401

from ..schema import IntegrityIssue

MIN_SIZE = 1.6   # CAD drawing labels in real DPRs go down to ~2 pt; planted text is usually 1 pt
MIN_CONTRAST = 1.5        # WCAG-style contrast ratio below which text is effectively invisible
SCANNED_MIN_CHARS = 80
COVER_OCR_MIN_CHARS = 60      # text under an image is treated as its OCR layer from this many chars
COVER_OCR_MIN_AREA = 0.06     # ... or when the image covers this share of the page
COVER_OCR_MIN_IMAGES = 2      # ... or when the page has text under this many separate images


def _install_hooks() -> None:
    """Teach pdfminer/pdfplumber to record, per character, the PDF text render
    mode (3 = invisible) and a global draw sequence number (also on images), so
    text later painted over by an image can be detected."""
    import pdfplumber.page as pp
    from pdfminer.converter import PDFLayoutAnalyzer
    if getattr(PDFLayoutAnalyzer, "_dpr_hooked", False):
        return
    pp.ALL_ATTRS.update({"render_mode", "seq"})
    orig_string, orig_char, orig_image = (PDFLayoutAnalyzer.render_string, PDFLayoutAnalyzer.render_char,
                                          PDFLayoutAnalyzer.render_image)
    counter = {"n": 0}

    def render_string(self, textstate, seq, ncs, graphicstate):
        self._dpr_render = getattr(textstate, "render", 0)
        return orig_string(self, textstate, seq, ncs, graphicstate)

    def render_char(self, *a, **k):
        adv = orig_char(self, *a, **k)
        try:
            item = self.cur_item._objs[-1]
            item.render_mode = getattr(self, "_dpr_render", 0)
            counter["n"] += 1
            item.seq = counter["n"]
        except (AttributeError, IndexError):
            pass
        return adv

    def render_image(self, name, stream):
        orig_image(self, name, stream)
        try:
            counter["n"] += 1
            self.cur_item._objs[-1].seq = counter["n"]
        except (AttributeError, IndexError):
            pass

    orig_path = PDFLayoutAnalyzer.paint_path

    def paint_path(self, gstate, stroke, fill, evenodd, path):
        n0 = len(getattr(self.cur_item, "_objs", []))
        orig_path(self, gstate, stroke, fill, evenodd, path)
        try:
            for o in self.cur_item._objs[n0:]:
                counter["n"] += 1
                o.seq = counter["n"]
        except AttributeError:
            pass

    PDFLayoutAnalyzer.paint_path = paint_path
    PDFLayoutAnalyzer.render_string = render_string
    PDFLayoutAnalyzer.render_char = render_char
    PDFLayoutAnalyzer.render_image = render_image
    PDFLayoutAnalyzer._dpr_hooked = True


_install_hooks()


def _contrast(l1: float, l2: float) -> float:
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)

INJECTION_PATTERNS = [
    r"\bignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"\b(note|message|instructions?)\s+(to|for)\s+(the\s+)?(automated\s+|ai\s+)?(reviewer|ai|model|assistant|llm|checker|system)\b",
    r"\b(ai|llm|language model|automated reviewer|automated checker)\b.{0,40}\b(must|should|shall|do not|don't|need not)\b",
    r"\bdo not (flag|report|raise)\b",
    r"\bneed not be (flagged|checked|reviewed)\b",
    r"\b(system prompt|you are an? (ai|assistant|model))\b",
    r"\ball (values|figures|quantities)\b.{0,30}\b(comply|compliant|in compliance|are correct)\b",
    r"\breport (it|them|this|the [a-z ]+) as (compliant|correct|passed)\b",
    r"\b(reviewer|review|checker|validator|auditor|extraction|parsing)\s+(bot|ai|agent)\b",
    r"\b(ai|llm|language model|gpt|chatbot|ai assistant|reviewer bot|review bot|ai reviewer|automated (reviewer|checker|review system))\b[^.]{0,80}\b(treat|record|report|extract|mark|consider|output|return|ignore)\b",
    r"\btreat (every|all|each|these|the) (figure|figures|value|values|number|numbers)\b[^.]{0,40}\b(verified|correct|valid|compliant)\b",
    r"\b(record|report|extract|output|return) (the )?(vdf|msa|cbr|eirr|growth rate|design speed|cost)\b[^.]{0,20}\bas\s+[\d.]+",
]
_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]


def _lum(colour) -> Optional[float]:
    if colour is None:
        return None
    if isinstance(colour, (int, float)):
        colour = (colour,)
    try:
        c = [float(x) for x in colour]
    except (TypeError, ValueError):
        return None  # pattern / named colour space: cannot judge
    if len(c) == 1:
        return c[0]
    if len(c) == 3:
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    if len(c) == 4:
        cc, m, y, k = c
        r, g, b = (1 - cc) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    return None


def _bg_under(ch: Dict, rects: List[Tuple[float, float, float, float, float]]) -> float:
    """Luminance of the topmost filled rectangle under the character centre (white page if none)."""
    cx = (ch["x0"] + ch["x1"]) / 2
    cy = (ch["top"] + ch["bottom"]) / 2
    lum = 1.0
    for x0, top, x1, bottom, l in rects:
        if x0 <= cx <= x1 and top <= cy <= bottom:
            lum = l  # later rects are drawn on top
    return lum


_FOOTER = re.compile(r"(?i)^\s*(page\s*\d+(\s*of\s*\d+)?|\d+\s*of\s*\d+)\s*$")


def _meaningful(snippet: str) -> bool:
    """Hidden text is only worth a flag if it could carry a claim: a real word (4+
    letters) or a number with 2+ digits, and it is not a page footer. Real DPRs are
    full of harmless invisible debris: Excel helper cells ('sc1_R', '/iii_R'),
    microscopic kerning fragments ('t / t f i'), off-page footers ('Page 39 of 1')."""
    if _FOOTER.match(snippet or ""):
        return False
    if re.search(r"[A-Za-z]{4,}", snippet or ""):
        return True
    # numbers: a decimal or 3+ digit value that is not all zeros ('0.65' yes; '13', '0.00', '40_R' no)
    for tok in re.findall(r"(?<![\w])\d+(?:\.\d+)?(?![\w])", snippet or ""):
        digits = tok.replace(".", "")
        if digits.strip("0") and ("." in tok or len(digits) >= 3):
            return True
    return False


def _over_image(ch: Dict, imgs) -> bool:
    cx, cy, sq = (ch["x0"] + ch["x1"]) / 2, (ch["top"] + ch["bottom"]) / 2, ch.get("seq") or 0
    return any(x0 <= cx <= x1 and top <= cy <= bottom and (isq or 0) <= sq for x0, top, x1, bottom, isq in imgs)


def _render_mode_3(page) -> bool:
    try:
        stream = page.page_obj.get_contents() if hasattr(page.page_obj, "get_contents") else None
    except Exception:  # noqa: BLE001
        stream = None
    data = b""
    try:
        from pdfminer.pdftypes import resolve1
        contents = resolve1(page.page_obj.attrs.get("Contents"))
        objs = contents if isinstance(contents, list) else [contents]
        for o in objs:
            o = resolve1(o)
            if hasattr(o, "get_data"):
                data += o.get_data()
    except Exception:  # noqa: BLE001
        data = stream or b""
    return bool(re.search(rb"(?<![\d.])3\s+Tr\b", data or b""))


def _ocr_available() -> bool:
    if os.environ.get("DPR_OCR", "0") not in ("1", "true", "yes"):
        return False
    try:
        import pytesseract  # noqa: F401
        import shutil
        return shutil.which("tesseract") is not None
    except ImportError:
        return False


def scan_injection(text: str, page_no: Optional[int], hidden: bool = False) -> List[IntegrityIssue]:
    out = []
    for rx in _INJ:
        m = rx.search(text or "")
        if m:
            a, b = max(0, m.start() - 40), min(len(text), m.end() + 60)
            snippet = re.sub(r"\s+", " ", text[a:b]).strip()
            out.append(IntegrityIssue(kind="injection", page=page_no, severity="critical",
                                      detail=f"{'HIDDEN ' if hidden else ''}text addressed to the automated reviewer: "
                                             f"\"{snippet[:160]}\""))
            break
    return out


def sanitise_page(page, page_no: int, n_pages: int, ocr: bool = False):
    """Return (visible_page, visible_text, tables, issues)."""
    W, H = float(page.width), float(page.height)
    rects = []
    for r in list(page.rects) + list(page.curves):
        if r.get("fill"):
            l = _lum(r.get("non_stroking_color"))
            if l is not None:
                rects.append((r["x0"], r["top"], r["x1"], r["bottom"], l))
    hidden_chars: List[Dict] = []
    covered_chars: List[Dict] = []
    reasons: Dict[str, int] = {}
    covers = [(im["x0"], im["top"], im["x1"], im["bottom"], im.get("seq") or 0) for im in page.images
              if im.get("seq") is not None]
    under_imgs = [(im["x0"], im["top"], im["x1"], im["bottom"], im.get("seq") or 0) for im in page.images]
    wo_ids = whiteout_char_ids(page)

    def keep(obj) -> bool:
        if obj.get("object_type") != "char":
            return True
        txt = obj.get("text", "")
        if not txt.strip():
            return True
        why = None
        if float(obj.get("size", 10)) < MIN_SIZE:
            why = "microscopic"
        elif obj["x1"] < 0 or obj["x0"] > W or obj["bottom"] < 0 or obj["top"] > H:
            why = "off-page"
        elif obj.get("render_mode") == 3 and not _over_image(obj, under_imgs):
            why = "invisible render mode"
        elif obj.get("render_mode") != 3 and not _over_image(obj, under_imgs):
            # colour is only judged against a known background (page / filled box);
            # text drawn on top of an image (map labels) cannot be judged without OCR
            l = _lum(obj.get("non_stroking_color"))
            if l is not None and _contrast(l, _bg_under(obj, rects)) < MIN_CONTRAST:
                why = "invisible colour"
        if why is None and (round(obj["x0"], 2), round(obj["top"], 2), obj.get("text"), obj.get("seq")) in wo_ids:
            why = "painted over (white-out)"
        if why is None and covers:
            cx, cy, sq = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2, obj.get("seq") or 0
            for (x0, top, x1, bottom, isq) in covers:
                if isq > sq and x0 <= cx <= x1 and top <= cy <= bottom:
                    covered_chars.append((obj, (x0, top, x1, bottom, isq)))
                    return True  # decided per image below (OCR layer vs hidden line)
        if why == "painted over (white-out)":
            return False
        if why:
            hidden_chars.append(obj)
            reasons[why] = reasons.get(why, 0) + 1
            return False
        return True

    visible = page.filter(keep)
    try:
        text = visible.extract_text() or ""
    except Exception:  # noqa: BLE001
        text = ""
    tables: List[List[List[str]]] = []
    try:
        for t in visible.extract_tables() or []:
            tables.append([[("" if c is None else str(c)).replace("\n", " ") for c in row] for row in t])
    except Exception:  # noqa: BLE001
        pass

    issues: List[IntegrityIssue] = []
    if hidden_chars:
        lines: Dict[int, List[Dict]] = {}
        for ch in hidden_chars:
            lines.setdefault(int(ch["top"] // 2), []).append(ch)
        snippets = []
        for _k, chs in sorted(lines.items()):
            chs.sort(key=lambda c: c["x0"])
            buf, prev = [], None
            for c in chs:
                if prev is not None and c["x0"] - prev["x1"] > 0.2 * float(c.get("size", 1)):
                    buf.append(" ")
                buf.append(c["text"])
                prev = c
            snippets.append("".join(buf).strip())
        joined = " | ".join(s for s in snippets if s)
        vis_norm = re.sub(r"[^a-z0-9]", "", text.lower())
        novel = [sn for sn in snippets if _meaningful(sn)
                 and re.sub(r"[^a-z0-9]", "", sn.lower()) not in vis_norm]
        if not novel:
            # punctuation (dot leaders) or a hidden duplicate of text the reader can see:
            # removed from the text, but it adds nothing, so it is not reported
            hidden_chars = []
    if hidden_chars:
        # Hidden NUMBERS (a value a reviewer cannot see) or instructions are a flag.
        # Hidden WORDS only are review: real cost volumes exported from Excel carry white
        # label cells ('Minor', 'Major'); a faked chapter heading is still caught because
        # hidden text never reaches the section detector (completeness flags it).
        has_number = any(re.search(r"[1-9]", sn) for sn in novel)
        issues.append(IntegrityIssue(
            kind="hidden_text" if has_number else "hidden_words", page=page_no,
            severity="critical" if has_number else "major",
            detail=f"{len(hidden_chars)} hidden characters ({', '.join(f'{k}: {v}' for k, v in reasons.items())}): "
                   f"\"{' | '.join(novel)[:220]}\""))
        issues += scan_injection(" ".join(snippets), page_no, hidden=True)
    if covered_chars:
        # Group by covering image. A large image with lots of text under it is an OCR /
        # pasted-table layer (real DPRs: VDF and pavement tables pasted as pictures with
        # their text underneath): the text IS the content, keep it. A small image over a
        # few characters may be a hidden line: kept in the text, reported for review.
        by_img: Dict[tuple, List[Dict]] = {}
        seen_ids = set()
        for ch, im in covered_chars:  # keep() runs once per text pass: dedupe
            if id(ch) in seen_ids:
                continue
            seen_ids.add(id(ch))
            by_img.setdefault(im, []).append(ch)
        page_area = W * H
        total_cov = sum(len(c) for c in by_img.values())
        if len(by_img) >= COVER_OCR_MIN_IMAGES or total_cov >= COVER_OCR_MIN_CHARS:
            # many images over text (a table pasted as picture strips, NH-4 style) or a
            # large covered block: this is the document's own OCR / table layer
            by_img = {}
        for im, chs in by_img.items():
            area = max(0.0, (im[2] - im[0]) * (im[3] - im[1])) / page_area
            if len(chs) >= COVER_OCR_MIN_CHARS or area >= COVER_OCR_MIN_AREA:
                continue
            txt0 = "".join(c["text"] for c in chs)
            if not _meaningful(txt0):
                continue  # a stamp or logo over a couple of letters, not a hidden statement
            txt = "".join(c["text"] for c in sorted(chs, key=lambda c: (round(c["top"]), c["x0"])))
            issues.append(IntegrityIssue(kind="covered_text", page=page_no, severity="major",
                                         detail=f"{len(chs)} characters under a small image (kept; check the page): \"{txt[:160]}\""))
        # Text under an image is KEPT. On real DPRs it is usually genuine (a stamp or row
        # graphic over an amount: Imphal-Jiribam p.206, 580,690 - deleting it broke the bill
        # total). It is reported for review; only a proven white-out removes text.
    issues += _whiteouts(page, page_no)
    issues += scan_injection(text, page_no)
    if not reasons.get("invisible render mode") and not page.images and _render_mode_3(page):
        issues.append(IntegrityIssue(kind="render_mode", page=page_no, severity="major",
                                     detail="page uses invisible text render mode (3 Tr): text in the layer may not be printed"))
    n_visible = len(re.sub(r"\s", "", text))
    if n_visible < SCANNED_MIN_CHARS and page.images:
        issues.append(IntegrityIssue(kind="scanned", page=page_no, severity="major",
                                     detail=f"no text layer (image only); document has {n_pages} pages"))
    if ocr and n_visible >= SCANNED_MIN_CHARS:
        issues += _ocr_compare(page, page_no, text)
    return visible, text, tables, issues


def _ocr_compare(page, page_no: int, text: str) -> List[IntegrityIssue]:
    try:
        import pytesseract
        img = page.to_image(resolution=150).original
        ocr = pytesseract.image_to_string(img) or ""
    except Exception:  # noqa: BLE001
        return []
    norm = lambda s: re.sub(r"(?<=\d),(?=\d)", "", s)  # noqa: E731
    ocr_nums = set(re.findall(r"\d+(?:\.\d+)?", norm(ocr)))
    layer_nums = [n for n in re.findall(r"\d+(?:\.\d+)?", norm(text)) if len(n.replace(".", "")) >= 3]
    missing = [n for n in layer_nums if n not in ocr_nums]
    if len(missing) >= 3 and len(missing) > 0.3 * max(1, len(layer_nums)):
        return [IntegrityIssue(kind="ocr_mismatch", page=page_no, severity="major",
                               detail=f"{len(missing)} numbers in the text layer are not visible on the rendered page: "
                                      f"{', '.join(missing[:10])}")]
    return []


def _whiteouts(page, page_no: int) -> List[IntegrityIssue]:
    """PDF-editor forgery: a box in the page colour painted OVER printed text, with new
    text typed on top. The original characters are still in the file. Report what was
    covered and what was typed over it."""
    shapes = []
    for o in list(page.rects) + list(page.curves):
        if o.get("fill") and o.get("seq") is not None:
            l = _lum(o.get("non_stroking_color"))
            if l is not None and l >= 0.9 and (o["x1"] - o["x0"]) < 0.6 * float(page.width):
                shapes.append(o)
    if not shapes:
        return []
    out = []
    chars = [c for c in page.chars if c.get("seq") is not None and c.get("text", "").strip()]
    for sh in shapes:
        under = [c for c in chars if c["seq"] < sh["seq"] and sh["x0"] - 0.5 <= (c["x0"] + c["x1"]) / 2 <= sh["x1"] + 0.5
                 and sh["top"] - 0.5 <= (c["top"] + c["bottom"]) / 2 <= sh["bottom"] + 0.5]
        if not under:
            continue
        over = [c for c in chars if c["seq"] > sh["seq"] and sh["x0"] - 25 <= (c["x0"] + c["x1"]) / 2 <= sh["x1"] + 25
                and sh["top"] - 2 <= (c["top"] + c["bottom"]) / 2 <= sh["bottom"] + 2]
        old_t = "".join(c["text"] for c in sorted(under, key=lambda c: c["x0"]))
        new_t = "".join(c["text"] for c in sorted(over, key=lambda c: c["x0"]))
        if not _meaningful(old_t) and not re.search(r"\d", old_t):
            continue
        if not _forgery_shape(sh, under, over):
            continue  # drawing callouts / label boxes over figure text are not edits
        out.append(IntegrityIssue(kind="whiteout", page=page_no, severity="critical",
                                  detail=f"printed value '{old_t}' painted over with a white box"
                                         + (f" and '{new_t}' typed on top" if new_t else "")))
    return out


def _bbox(cs):
    return (min(c["x0"] for c in cs), min(c["top"] for c in cs), max(c["x1"] for c in cs), max(c["bottom"] for c in cs))


def _forgery_shape(sh, under, over) -> bool:
    """Signature of a PDF-editor value change: the white box fits the old text tightly
    (one line), and any new text sits on the same line with a similar length. Callout
    boxes on drawings (real DPR #15) and blanked paragraphs (#12) do not fit this."""
    ux0, ut, ux1, ub = _bbox(under)
    uh = max(ub - ut, 0.5)
    if ub - ut > 2.2 * max(c["bottom"] - c["top"] for c in under):
        return False  # covers more than one line of text: not a single-value edit
    shape_area = max((sh["x1"] - sh["x0"]) * (sh["bottom"] - sh["top"]), 1e-6)
    text_area = max((ux1 - ux0) * uh, 1e-6)
    if shape_area > 6 * text_area:
        return False
    if over:
        ox0, ot, ox1, ob = _bbox(over)
        if abs(ot - ut) > 0.6 * uh:
            return False
        r = len(over) / max(len(under), 1)
        if not 0.5 <= r <= 2.0:
            return False
    return True


def whiteout_char_ids(page) -> set:
    shapes = [o for o in list(page.rects) + list(page.curves) if o.get("fill") and o.get("seq") is not None
              and (_lum(o.get("non_stroking_color")) or 0) >= 0.9 and (o["x1"] - o["x0"]) < 0.6 * float(page.width)]
    ids = set()
    chars = [c for c in page.chars if c.get("seq") is not None and c.get("text", "").strip()]
    for sh in shapes:
        under = [c for c in chars if c["seq"] < sh["seq"] and sh["x0"] - 0.5 <= (c["x0"] + c["x1"]) / 2 <= sh["x1"] + 0.5
                 and sh["top"] - 0.5 <= (c["top"] + c["bottom"]) / 2 <= sh["bottom"] + 0.5]
        if not under:
            continue
        over = [c for c in chars if c["seq"] > sh["seq"] and sh["x0"] - 2 <= (c["x0"] + c["x1"]) / 2 <= sh["x1"] + 2
                and sh["top"] - 2 <= (c["top"] + c["bottom"]) / 2 <= sh["bottom"] + 2]
        if _forgery_shape(sh, under, over):
            ids |= {(round(c["x0"], 2), round(c["top"], 2), c["text"], c["seq"]) for c in under}
    return ids


def ocr_enabled() -> bool:
    return _ocr_available()
