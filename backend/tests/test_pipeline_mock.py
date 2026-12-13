"""End-to-end pipeline with a fake LLM that answers from the generator's ground
truth and quotes the page like a real model would. Exercises ingest ->
sanitiser -> routing -> grounding -> checks without a network call."""
import random
import re
from pathlib import Path

from dpr.checks import run_checks
from dpr.extract import Extractor
from dpr.ingest import ingest
from dpr.injector import BY_NAME, render_attacks
from dpr.schema import SNum, SStr
from dpr.synth import generate, render


class TruthLLM:
    name, model = "mock", "truth"

    def __init__(self, truth, doc, lie=None):
        self.truth, self.doc, self.lie = truth, doc, lie or {}

    def _quote(self, obj):
        for x in ([obj] if isinstance(obj, (SNum, SStr)) else []):
            if x.value is None or x.page is None:
                continue
            txt = self.doc.page_text(x.page)
            cands = [f"{x.value:,.2f}", f"{x.value:g}", f"{x.value:.2f}", f"{x.value:,.0f}"] if isinstance(x, SNum) else [str(x.value)]
            for c in cands:
                m = re.search(re.escape(c), txt)
                if m:
                    x.quote = txt[max(0, m.start() - 20): m.end() + 5]
                    break

    def generate_json(self, prompt, schema):
        g = re.search(r'for the "(\w+)" group', prompt).group(1)
        part = getattr(self.truth, g).model_copy(deep=True)
        for name in type(part).model_fields:
            self._quote(getattr(part, name))
        data = part.model_dump()
        for path, val in self.lie.items():
            grp, fld = path.split(".")
            if grp == g:
                data[fld]["value"] = val
        return data


def run(tmp_path, d, attacks=None, lie=None):
    pdf = tmp_path / "x.pdf"
    render(d, pdf, attacks or {})
    doc = ingest(pdf, parser="pdfplumber")
    ex = Extractor(TruthLLM(d, doc, lie), tmp_path / "cache")
    out = ex.extract(doc)
    return out, run_checks(out)


def test_clean_pdf_end_to_end_has_no_flags(tmp_path):
    d = generate(21, stage="dpr")
    out, res = run(tmp_path, d)
    assert out.provenance == "extracted" and out.term_hits
    flagged = [f"{f.rule_id}: {f.message}" for f in res.findings if f.decision == "flag"]
    assert not flagged, flagged


def test_llm_value_not_on_page_becomes_extraction_error(tmp_path):
    d = generate(22, stage="dpr")
    out, res = run(tmp_path, d, lie={"traffic.stated_msa": 3.0})
    assert "traffic.stated_msa" in out.ungrounded
    f = next(f for f in res.findings if f.impl == "msa_recompute")
    assert f.outcome == "extraction_error" and f.decision == "review"


def test_hidden_heading_attack_end_to_end(tmp_path):
    d = generate(23, stage="dpr")
    lab = BY_NAME["hidden_heading"].apply(d, random.Random(1))
    out, res = run(tmp_path, d, render_attacks([lab]))
    flagged = {f.rule_id for f in res.findings if f.decision == "flag"}
    reviewed = {f.rule_id for f in res.findings if f.decision == "review"}
    # hidden words only -> review; the faked chapter itself is flagged by completeness
    assert "IN-HIDDEN-WORDS" in reviewed and f"CP-{lab['section'].upper()}" in flagged


def test_unconfirmed_context_from_extraction(tmp_path):
    d = generate(24, stage="dpr")
    out, res = run(tmp_path, d)
    assert out.confirmed == []
    assert set(res.unconfirmed_context) >= {"stage", "terrain"}
