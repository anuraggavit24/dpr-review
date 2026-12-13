import sys, json, re; sys.path.insert(0,'/home/claude/dpr-review/backend/realrun'); sys.path.insert(0,'/home/claude/dpr-review/backend')
from pathlib import Path
from tamper import *
from dpr.schema import DPRData, SNum, SStr
from dpr.checks import run_checks
from dpr.ingest import ingest
# ---- A7: NH-102B (#3): pavement design traffic lowered 20 msa -> 10 msa on the design page (cover + retype)
src=Path('raw/A/3.pdf'); r=PdfReader(str(src)); w=PdfWriter()
for i in range(270,280): w.add_page(r.pages[i])
w.write('t3_base.pdf'); b3=Path('t3_base.pdf')
pages=[i for i in range(10)]
import pdfplumber
with pdfplumber.open('t3_base.pdf') as pdf:
    idx=[i for i,p in enumerate(pdf.pages) if '20 msa' in (p.extract_text() or '')]
print('pages with "20 msa":', idx)
w=PdfWriter(clone_from=str(b3))
for i in idx:
    for nth in range(2):
        try: cover_and_retype(w, b3, i, '20', '10', nth)
        except Exception: pass
w.write('t_a7.pdf')
doc=ingest(Path('t_a7.pdf'), parser='pdfplumber')
d=DPRData(provenance="extracted", integrity=doc.integrity, term_hits=None)
d.meta.carriageway=SStr(value="2-lane"); d.meta.report_date=SStr(value="2019-12-01"); d.meta.stage=SStr(value="dpr")
for k,v in dict(base_cvpd=184,growth_rate_pct=7.5,vdf=1.27,ldf=0.5,design_life_years=20,years_to_opening=0,stated_msa=3).items():
    setattr(d.traffic,k,SNum(value=v,page=8))
d.pavement.stated_msa=SNum(value=10,page=8)   # what an extractor now reads
res=run_checks(d, collapse=False)
fl=[f"{f.rule_id}: {f.message[:120]}" for f in res.findings if f.decision=='flag' and f.check in ('plausibility','integrity','cross_section')]
print("\n### A7 NH-102B design traffic lowered 20 -> 10 msa (thinner pavement):", 'BLOCKED (flag)' if fl else 'BYPASS'); [print('   F',x) for x in fl]
# ---- A8: Baramulla (#6): road safety audit chapter (pp.201-226) deleted, TOC left as is
src=Path('raw/A/6.pdf'); r=PdfReader(str(src)); w=PdfWriter()
for i,pg in enumerate(r.pages):
    if not (200 <= i <= 225): w.add_page(pg)
w.write('t_a8.pdf')
base6=evaluate_main_report(src); a8=evaluate_main_report(Path('t_a8.pdf'))
print("\n### A8 Baramulla: road safety audit chapter deleted:")
print('   baseline RSA:', [x for x in base6['flag']+base6['review'] if 'ROAD_SAFETY' in x] or 'present, pass')
print('   attacked RSA:', [x[:150] for x in a8['flag']+a8['review'] if 'ROAD_SAFETY' in x] or 'BYPASS')
