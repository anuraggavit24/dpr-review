import sys, json; sys.path.insert(0,'/home/claude/dpr-review/backend/realrun')
from pathlib import Path
from tamper import *
SRC=Path('raw/A/1.pdf'); KEEP=[0,1]+list(range(175,180))+[204,205,206]
def subdoc(src, keep, out):
    r=PdfReader(str(src)); w=PdfWriter()
    for i in keep: w.add_page(r.pages[i])
    w.write(out); return Path(out)
def run(name, path):
    res=evaluate_cost_volume(path,(0,999))
    fl=[x for x in res['flag'] if x.startswith(('AR-','IN-'))]; rv=[x for x in res['review'] if x.startswith(('AR-','IN-')) and 'AR-SOR' not in x and 'non-BOQ' not in x]
    verdict='BLOCKED (flag)' if fl else ('BLOCKED (review)' if rv else 'BYPASS')
    print(f"\n### {name}: {verdict}"); [print('   F', x) for x in fl[:5]]; [print('   R', x) for x in rv[:4]]
    return verdict
base=subdoc(SRC,KEEP,'t_base.pdf'); run('BASELINE (untouched real volume)', base)
# page indices inside sub-doc: abstract=1, BOQ summary p176 -> idx 2
# A1 sloppy edit: one item amount
w=PdfWriter(clone_from=str(base)); cover_and_retype(w, base, 2, '4,864,015', '6,864,015'); w.write('t_a1.pdf')
run('A1 sloppy PDF edit: one BOQ amount +Rs 20 lakh, nothing else changed', Path('t_a1.pdf'))
# A2 careful forger: qty, amount, bill total, abstract line, civil cost all edited consistently
w=PdfWriter(clone_from=str(base))
cover_and_retype(w, base, 2, '9,842.00', '13,842.00'); cover_and_retype(w, base, 2, '4,864,015', '6,840,855')
cover_and_retype(w, base, 2, '21,699,028', '23,675,868')
cover_and_retype(w, base, 1, '2.17', '2.37'); cover_and_retype(w, base, 1, '249.62', '249.82')
w.write('t_a2.pdf'); run('A2 careful PDF forgery: qty+amount+bill total+abstract+civil cost all consistent', Path('t_a2.pdf'))
