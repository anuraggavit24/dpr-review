"""Rate attacks against the real Imphal-Jiribam cost volume, checked against the official SoR."""
import sys, copy; sys.path.insert(0,'/home/claude/dpr-review/backend/realrun'); sys.path.insert(0,'/home/claude/dpr-review/backend')
from tamper import *
from dpr.checks import run_checks
def run(name, d):
    r=run_checks(d, collapse=False)
    fl=[f"{f.rule_id}: {f.message[:130]}" for f in r.findings if f.rule_id.startswith('AR') and f.decision=='flag']
    rv=[f"{f.rule_id}: {f.message[:130]}" for f in r.findings if f.rule_id=='AR-SOR-OWN' and f.decision=='review']
    print(f"\n### {name}: {'BLOCKED (flag)' if fl else 'BLOCKED (review)' if rv else 'BYPASS'}")
    for x in fl[:6]: print('   F', x)
    for x in rv[:6]: print('   R', x)
    return r
for n in (1,2):
    pages=open(f'txt/{n}.txt',errors='ignore').read().split('\f')
    d=parse_cet_pages(pages); d.term_hits=None
    n_ref=sum(1 for b in d.boq.bills for it in b.items if it.sor_ref)
    print(f"doc {n}: bills {len(d.boq.bills)}, items with SoR ref {n_ref}, printed SoR entries {len(d.boq.sor_table)}")
    base=run(f"BASELINE genuine doc {n}", d)
    if n!=1: continue
    # A9: the consultant raises WMM in the source sheet: SoR table AND BOQ both +25%, everything recomputed
    a=copy.deepcopy(d)
    for e in a.boq.sor_table:
        if e.ref=='05.02': e.rate.value=round(e.rate.value*1.25,2)
    for b in a.boq.bills:
        for it in b.items:
            if it.sor_ref=='05.02':
                it.rate.value=round(it.rate.value*1.25,2); it.amount.value=round(it.qty.value*it.rate.value)
        b.stated_total.value=sum(i.amount.value for i in b.items)
    tot={int(b.bill_no):b.stated_total.value for b in a.boq.bills}
    for l in a.cost.abstract:
        k=int(''.join(c for c in l.bill_no if c.isdigit()) or -1)
        if k in tot: l.amount.value=tot[k]
    a.cost.civil_cost.value=sum(l.amount.value for l in a.cost.abstract)
    run("A9 WMM +25% in the SoR table and BOQ, all totals recomputed", a)
    # A10: BOQ rate only, consistent totals, 1.7x SoR on one item (no SoR table edit)
    a=copy.deepcopy(d); it=next(it for b in a.boq.bills for it in b.items if it.sor_ref=='05.02')
    sr=next(e.rate.value for e in a.boq.sor_table if e.ref=='05.02'); it.rate.value=round(sr*1.7,2)
    it.amount.value=round(it.qty.value*it.rate.value)
    for b in a.boq.bills: b.stated_total.value=sum(i.amount.value for i in b.items)
    tot={int(b.bill_no):b.stated_total.value for b in a.boq.bills}
    for l in a.cost.abstract:
        k=int(''.join(c for c in l.bill_no if c.isdigit()) or -1)
        if k in tot: l.amount.value=tot[k]
    a.cost.civil_cost.value=sum(l.amount.value for l in a.cost.abstract)
    run("A10 one BOQ rate set at 1.7x its SoR rate, all totals recomputed (SoR table untouched)", a)
