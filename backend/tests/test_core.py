import random
from pathlib import Path

import pytest

from dpr.checks import run_checks
from dpr.injector import FAULTS
from dpr.irc import design_msa, min_radius_superelevation
from dpr.synth import generate, render


def flags(d, collapse=False):
    return {f.rule_id for f in run_checks(d, collapse=collapse).findings if f.decision == "flag"}


def test_msa_formula_by_hand():
    a = 5000 * 0.5 * 1.05 ** 2
    n = 365 * ((1.05 ** 15 - 1) / 0.05) * a * 0.75 * 3.5
    assert design_msa(5000, 5.0, 2, 15, 3.5, 0.75, 0.5) == pytest.approx(n / 1e6)


def test_min_radius_matches_irc73_ruling_values():
    assert min_radius_superelevation(100, 0.07, 0.15) == pytest.approx(358, abs=2)
    assert min_radius_superelevation(80, 0.07, 0.15) == pytest.approx(229, abs=2)


@pytest.mark.parametrize("seed", range(60))
def test_clean_document_has_no_flags_or_reviews(seed):
    res = run_checks(generate(seed))
    bad = [f"{f.rule_id}: {f.decision}: {f.message}" for f in res.findings if f.decision != "pass"]
    assert not bad, bad


@pytest.mark.parametrize("fault", [f.name for f in FAULTS if not f.needs_pdf])
def test_gross_faults_are_flagged_by_their_check(fault):
    ft = next(f for f in FAULTS if f.name == fault)
    tried = 0
    for seed in range(200):
        d = generate(seed, stage="dpr")
        det = ft.apply(d, random.Random(seed))
        if det is None or det.get("band") != "gross":
            continue
        tried += 1
        res = run_checks(d, collapse=False)
        flagged = {f.impl for f in res.findings if f.decision == "flag"}
        assert set(ft.detected_by) & flagged, f"{fault} seed {seed} not flagged: {det}"
        assert flagged <= set(ft.detected_by) | set(ft.may_trigger), f"{fault} collateral: {flagged}"
        if tried >= 6:
            break
    assert tried > 0


def test_edition_versioning_lane_distribution_factor():
    d2010 = generate(5, carriageway="2-lane", report_date="2010-06-01")
    assert d2010.traffic.ldf.value == 0.75
    res = run_checks(d2010)
    assert not [f for f in res.findings if f.decision == "flag"]
    assert "IRC:37 2001" in res.editions
    d2020 = d2010.model_copy(deep=True)
    d2020.meta.report_date.value = "2020-06-01"
    assert "XS-LDF-2018" in flags(d2020)


def test_ungrounded_value_is_extraction_error_not_flag():
    d = generate(11, stage="dpr")
    d.traffic.stated_msa.value *= 0.5
    d.pavement.stated_msa.value = d.traffic.stated_msa.value
    d.ungrounded = ["traffic.stated_msa"]
    f = next(f for f in run_checks(d).findings if f.impl == "msa_recompute")
    assert f.decision == "review" and f.outcome == "extraction_error"


def test_section_detection_ignores_table_of_contents(tmp_path: Path):
    from dpr.ingest import detect_sections, ingest
    d = generate(3, stage="dpr")
    d.sections.present = [h for h in d.sections.present if h.key != "environmental_screening"]
    render(d, tmp_path / "x.pdf")
    got = {h.key for h in detect_sections(ingest(tmp_path / "x.pdf", parser="pdfplumber")).present}
    assert "environmental_screening" not in got
    assert {"traffic_survey", "pavement_design", "boq"} <= got
