"""AR-SOR-OWN: printed SoR table vs the official SoR file, and BOQ rate vs its SoR reference."""
from dpr.checks import run_checks
from dpr.schema import Bill, BOQItem, DPRData, SNum, SorEntry, SStr


def _doc(printed_wmm=2965.34, boq_wmm=3830.77):
    d = DPRData(provenance="extracted", term_hits=None)
    d.meta.state = SStr(value="Manipur")
    d.meta.report_date = SStr(value="2019-06-01")
    d.boq.sor_table = [SorEntry(ref="05.02", desc="WMM", unit="cum", rate=SNum(value=printed_wmm, page=3))]
    q = 1000.0
    d.boq.bills = [Bill(bill_no="03", title="Sub-base", items=[
        BOQItem(desc="WMM", unit="cum", sor_ref="05.02", qty=SNum(value=q, page=5),
                rate=SNum(value=boq_wmm, page=5), amount=SNum(value=round(q * boq_wmm), page=5))],
        stated_total=SNum(value=round(q * boq_wmm), page=5))]
    return d


def _sor(d):
    return [f for f in run_checks(d, collapse=False).findings if f.rule_id == "AR-SOR-OWN"]


def test_genuine_rate_passes():
    f = _sor(_doc())
    assert f and all(x.decision == "pass" for x in f)


def test_edited_sor_table_is_flagged():
    f = _sor(_doc(printed_wmm=3706.68, boq_wmm=4788.46))
    assert any(x.decision == "flag" and "printed in the DPR" in x.message for x in f)


def test_rate_far_above_sor_goes_to_review():
    f = _sor(_doc(boq_wmm=2965.34 * 1.7))
    assert any(x.decision == "review" for x in f)


def test_rate_below_sor_goes_to_review():
    f = _sor(_doc(boq_wmm=2500.0))
    assert any(x.decision == "review" and "below" in (x.force_review or "") for x in f)
