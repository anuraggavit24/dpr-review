import sys; sys.path.insert(0,'/home/claude/dpr-review/backend')
import dpr.ingest.sanitise as S
import pdfplumber
from concurrent.futures import ProcessPoolExecutor
def one(n):
    out=[]; 
    try:
        with pdfplumber.open(f'raw/A/{n}.pdf') as pdf:
            N=len(pdf.pages); idx=list(range(0,N,max(1,N//60)))[:60]
            for i in idx:
                pg=pdf.pages[i]
                out+= [(i+1,x.detail[:100]) for x in S._whiteouts(pg,i+1)]
                pg.close()
        return n, len(idx), out
    except Exception as e: return n, 0, [('ERR',repr(e)[:80])]
if __name__=='__main__':
  with ProcessPoolExecutor(2, max_tasks_per_child=1) as ex:
    for n,k,o in ex.map(one, [1,2,3,4,5,6,7,9,10,12,13,15,16,17,22,23,25,26,27,31]):
        print(n, f'{k} pages sampled', len(o), 'whiteouts', o[:2], flush=True)
