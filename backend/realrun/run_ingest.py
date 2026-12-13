import sys, json, time, os, traceback
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
os.environ["DPR_PARSER"]="pdfplumber"
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
def one(n):
    from dpr.ingest import ingest, detect_sections
    p=Path(f"raw/A/{n}.pdf")
    if not p.exists(): return n, None
    t=time.time()
    try:
        doc=ingest(p, parser="pdfplumber")
        sec=detect_sections(doc)
        out={"n":n,"pages":doc.n_pages,"secs":time.time()-t,
             "integrity":[i.model_dump() for i in doc.integrity],
             "sections":[h.model_dump() for h in sec.present],
             "term_hits":doc.term_hits}
        Path(f"out/{n}.ingest.json").write_text(json.dumps(out))
        Path(f"out/{n}.pages.json").write_text(json.dumps([{"p":pg.page_no,"t":pg.text,"tables":pg.tables} for pg in doc.pages]))
        return n, f"{doc.n_pages}p {time.time()-t:.0f}s issues={len(doc.integrity)} sections={len(sec.present)}"
    except Exception as e:
        return n, "ERR "+repr(e)[:200]
if __name__=="__main__":
    os.makedirs("out",exist_ok=True)
    import glob
    done={int(x.split("/")[-1].split(".")[0]) for x in glob.glob("out/*.ingest.json")} - set(int(a) for a in sys.argv[1:])
    order=[22,2,1,13,31,4,3,23,5,26,25,6,27,10,11,17,18,19,15,16,7,12,9,24,20,21,8,30,29,33,28,14]
    with ProcessPoolExecutor(2, max_tasks_per_child=1) as ex:
        for n,r in ex.map(one, order):
            print(n, r, flush=True)
