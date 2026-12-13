"""Deterministic parser for the CET (C.E. Testing) Imphal-Jiribam cost-estimate volumes:
'Summary of Bill of Quantity' pages -> BOQ items; 'GENERAL ABSTRACT OF COST' -> abstract."""
import re, sys, json
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from dpr.schema import DPRData, Bill, BOQItem, SNum, SStr, AbstractLine
NUM = r"-?[\d,]+(?:\.\d+)?"
ROW = re.compile(rf"^\s*(\d+)\s+(\S+)\s+(.+?)\s{{2,}}(\S+)\s+({NUM})\s+({NUM})\s+({NUM})\s*$")
def f(x): return float(x.replace(",", ""))
def parse(path, summary_range=None):
    pages = open(path, errors="ignore").read().split("\f")
    d = DPRData(provenance="extracted")
    bills = {}; cur = None; order = []
    for pno, p in enumerate(pages, 1):
        if "Summary of Bill of Quantity" not in p:
            continue
        for line in p.splitlines():
            m = re.search(r"Bill No\s*:\s*(\d+)\.\s*(.+)", line)
            if m:
                key = m.group(1)
                if key not in bills:
                    bills[key] = Bill(bill_no=key, title=m.group(2).strip()); order.append(key)
                cur = bills[key]; continue
            m = re.search(rf"Total of Bill\s+({NUM})\s*$", line)
            if m and cur is not None:
                cur.stated_total = SNum(value=f(m.group(1)), page=pno, quote=line.strip()[:120]); continue
            m = ROW.match(line)
            if m and cur is not None:
                sl, ref, desc, unit, q, r, c = m.groups()
                cur.items.append(BOQItem(desc=desc.strip(), unit=unit,
                    qty=SNum(value=f(q), page=pno, quote=line.strip()[:120]),
                    rate=SNum(value=f(r), page=pno, quote=line.strip()[:120]),
                    amount=SNum(value=f(c), page=pno, quote=line.strip()[:120])))
    d.boq.bills = [bills[k] for k in order]
    # general abstract
    for pno, p in enumerate(pages, 1):
        if "GENERAL ABSTRACT OF COST" in p:
            for line in p.splitlines():
                m = re.match(rf"^\s*(\d+)\s+(.+?)\s{{2,}}({NUM})\s+({NUM})\s+({NUM})%\s*$", line)
                if m:
                    d.cost.abstract.append(AbstractLine(bill_no=m.group(1), title=m.group(2).strip(),
                        amount=SNum(value=f(m.group(3))*1e7, page=pno, quote=line.strip()[:120])))
                m = re.match(rf"^\s*(Utility Shifting.*?)\s{{2,}}({NUM})\s+({NUM})\s+({NUM})%", line)
                if m:
                    d.cost.abstract.append(AbstractLine(bill_no="U", title=m.group(1).strip(),
                        amount=SNum(value=f(m.group(2))*1e7, page=pno, quote=line.strip()[:120])))
                m = re.search(rf"COST OF CIVIL WORKS.*?\)\s+({NUM})", line)
                if m: d.cost.civil_cost = SNum(value=f(m.group(1))*1e7, page=pno, quote=line.strip()[:120])
                m = re.search(rf"Length of Road \(KM\)\s*:\s*({NUM})", line)
                if m: d.meta.length_km = SNum(value=f(m.group(1)), page=pno, quote=line.strip())
            break
    return d, pages
if __name__ == "__main__":
    d, pages = parse(sys.argv[1])
    print("bills", len(d.boq.bills), "items", sum(len(b.items) for b in d.boq.bills))
    for b in d.boq.bills:
        s = sum(i.amount.value for i in b.items)
        print(f"  bill {b.bill_no:>2} {b.title[:40]:40} items={len(b.items):3} sum={s:,.0f} stated={b.stated_total.value if b.stated_total.value else None}")
    print("abstract", [(a.bill_no, a.amount.value/1e7) for a in d.cost.abstract], "civil", d.cost.civil_cost.value)
    open(sys.argv[2], "w").write(d.model_dump_json())
