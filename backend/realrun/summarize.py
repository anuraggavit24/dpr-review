import sys, json, glob
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from collections import Counter
from dpr.schema import DPRData, Sections, SectionHit, IntegrityIssue, SStr
from dpr.checks import run_checks
MAIN = {3:"dpr",4:"dpr",5:"feasibility",6:"dpr",7:"dpr",9:"dpr",10:"dpr",11:"dpr",12:"dpr",15:"dpr",16:"dpr",
        17:"dpr",18:"dpr",19:"dpr",22:"dpr",23:"dpr",25:"feasibility",26:"feasibility",27:"feasibility",
        29:"feasibility",30:"feasibility",31:"feasibility"}
rows=[]
for f in sorted(glob.glob("out/*.ingest.json"), key=lambda x:int(x.split("/")[-1].split(".")[0])):
    ing=json.load(open(f)); n=ing["n"]
    d=DPRData(provenance="extracted")
    from dpr.ingest import IngestedDoc, Page, detect_sections
    pj=json.load(open(f"out/{n}.pages.json"))
    doc=IngestedDoc(path="x", sha256="0", parser="p", n_pages=len(pj),
                    pages=[Page(page_no=q["p"], text=q["t"], tables=q["tables"]) for q in pj])
    d.sections=detect_sections(doc)
    d.integrity=[IntegrityIssue(**i) for i in ing["integrity"]]
    d.term_hits=ing["term_hits"]
    stage=MAIN.get(n)
    d.meta.stage=SStr(value=stage or "dpr"); d.confirmed=["stage"] if stage else []
    r=run_checks(d, collapse=False)
    integ=[x for x in r.findings if x.check=="integrity" and x.decision!="pass"]
    comp=[x for x in r.findings if x.check=="completeness" and x.decision!="pass"] if stage else []
    kinds=Counter(i.kind for i in d.integrity)
    rows.append((n, ing["pages"], stage or "volume/summary", dict(kinds),
                 sorted({x.rule_id+":"+x.decision for x in integ}),
                 [x.target for x in comp if x.decision=="flag" and "not found" in x.message],
                 [x.target for x in comp if x.decision=="flag" and "no substantive" in x.message],
                 [x.target for x in comp if "separate volume" in (x.force_review or "")]))
for r in rows:
    print(f"#{r[0]:<3} {r[1]:>4}p {r[2]:<15} integrity={r[3]} -> {r[4]}")
    if r[5] or r[6] or r[7]: print(f"      FLAG missing={r[5]} empty={r[6]} | review: in other volume={r[7]}")
