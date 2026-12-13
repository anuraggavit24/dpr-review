import sys, json
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from dpr.schema import DPRData
from dpr.checks import run_checks
d = DPRData.model_validate_json(open(sys.argv[1]).read())
if len(sys.argv) > 2 and sys.argv[2]:
    ing = json.load(open(sys.argv[2]))
    from dpr.schema import Sections, SectionHit, IntegrityIssue
    d.sections = Sections(present=[SectionHit(**h) for h in ing["sections"]])
    d.integrity = [IntegrityIssue(**i) for i in ing["integrity"]]
    d.term_hits = ing["term_hits"]
only = sys.argv[3].split(",") if len(sys.argv) > 3 else None
r = run_checks(d)
for f in r.findings:
    if only and f.check not in only: continue
    if f.decision == "pass" and not (len(sys.argv) > 4): continue
    print(f"[{f.decision.upper():6}] {f.rule_id:14} p.{','.join(map(str,f.pages[:4])):10} {f.message[:230]}")
print(r.counts)
