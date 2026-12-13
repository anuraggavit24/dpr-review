"""FastAPI backend for the reviewer dashboard.

Security model (red-team fix 13):
* DPR_API_TOKEN set  -> every /api route except /api/health needs
                        `Authorization: Bearer <token>`.
* DPR_API_TOKEN unset -> requests are only accepted from localhost (dev mode).
* Every state change is written to the hash-chained audit log; deletes are soft.
* One extraction job runs at a time; uploads are capped per day (quota burn).
* JSON upload is a developer tool: off unless DPR_ALLOW_JSON_UPLOAD=1, and the
  uploaded trust fields are always discarded (see dpr.trust).

Run:  uvicorn dpr.api.app:app --port 8000   (from backend/)
"""
from __future__ import annotations

import hmac
import json
import os
import tempfile
import threading
import traceback
from datetime import date
from pathlib import Path
from typing import Dict, Optional

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from .. import audit, config
from ..checks import load_calibration
from ..demo import seed_demo, synthetic_review
from ..extract.providers import LLMError, get_provider
from ..pipeline import check, extract_pdf
from ..rules import load_rules
from ..schema import CONTEXT_FIELDS, DPRData
from ..trust import apply_context, sanitize_untrusted
from . import store

app = FastAPI(title="DPR Review", version="0.2.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])

MAX_UPLOAD_MB = int(os.environ.get("DPR_MAX_UPLOAD_MB", "200"))
MAX_UPLOADS_PER_DAY = int(os.environ.get("DPR_MAX_UPLOADS_PER_DAY", "50"))
_job_lock = threading.Semaphore(1)
_quota = {"day": date.today().isoformat(), "n": 0}
_quota_lock = threading.Lock()
LOCAL = {"127.0.0.1", "::1", "localhost", "testclient"}


def auth(request: Request) -> str:
    """Returns the actor name for the audit log."""
    token = os.environ.get("DPR_API_TOKEN", "")
    if token:
        got = request.headers.get("authorization", "")
        if not (got.startswith("Bearer ") and hmac.compare_digest(got[7:].strip(), token)):
            raise HTTPException(401, "missing or invalid API token")
        return "token-holder"
    host = request.client.host if request.client else ""
    if host not in LOCAL:
        raise HTTPException(403, "no DPR_API_TOKEN configured: only localhost requests are accepted")
    # Behind a reverse proxy / tunnel every request arrives from 127.0.0.1, which
    # would make the localhost rule meaningless. Proxies announce themselves with
    # forwarding headers: without a token, such requests are refused.
    if any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host",
                                           "cf-connecting-ip", "true-client-ip")):
        raise HTTPException(403, "request came through a proxy: set DPR_API_TOKEN to serve beyond localhost")
    return "localhost"


def _take_quota() -> None:
    with _quota_lock:
        today = date.today().isoformat()
        if _quota["day"] != today:
            _quota.update(day=today, n=0)
        if _quota["n"] >= MAX_UPLOADS_PER_DAY:
            raise HTTPException(429, f"daily upload limit ({MAX_UPLOADS_PER_DAY}) reached")
        _quota["n"] += 1


def _get(rid: str) -> dict:
    try:
        return store.load(rid)
    except KeyError:
        raise HTTPException(404, "review not found")


@app.get("/api/health")
def health():
    llm = os.environ.get("DPR_LLM", "gemini")
    key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")) if llm == "gemini" \
        else bool(os.environ.get("XAI_API_KEY"))
    return {"ok": True, "llm": llm, "llm_key_present": key, "auth": bool(os.environ.get("DPR_API_TOKEN")),
            "calibration": config.CALIBRATION.exists(), "bench_report": config.BENCH_REPORT.exists(),
            "json_upload": os.environ.get("DPR_ALLOW_JSON_UPLOAD") == "1"}


@app.get("/api/reviews")
def list_reviews(actor: str = Depends(auth)):
    return store.list_all()


@app.get("/api/reviews/{rid}")
def get_review(rid: str, actor: str = Depends(auth)):
    return _get(rid)


@app.get("/api/reviews/{rid}/pdf")
def get_pdf(rid: str, actor: str = Depends(auth)):
    _get(rid)
    p = store.pdf_path(rid)
    if not p:
        raise HTTPException(404, "no PDF stored for this review")
    return FileResponse(p, media_type="application/pdf",
                        headers={"Content-Disposition": "inline; filename=source.pdf"})


@app.get("/api/reviews/{rid}/history")
def get_history(rid: str, actor: str = Depends(auth)):
    _get(rid)
    return audit.history(rid)


@app.delete("/api/reviews/{rid}")
def delete_review(rid: str, actor: str = Depends(auth)):
    _get(rid)
    store.delete(rid, actor=actor)
    return {"deleted": rid, "soft": True}


def _save_upload(up: UploadFile, dst: Path) -> None:
    size = 0
    with open(dst, "wb") as fh:
        while True:
            chunk = up.file.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_UPLOAD_MB * (1 << 20):
                raise HTTPException(413, f"file larger than {MAX_UPLOAD_MB} MB")
            fh.write(chunk)


def _run_pdf(rid: str, actor: str) -> None:
    with _job_lock:  # one extraction at a time: protects the LLM quota
        rec = store.load(rid)
        rec["status"] = "running"
        store.save(rec, event="running", actor=actor)
        try:
            dpr, _doc, info = extract_pdf(store.pdf_path(rid))
            res = check(dpr)
            rec.update(status="done", dpr=dpr.model_dump(), result=res.model_dump(), **info)
            if dpr.meta.project_name.value:
                rec["title"] = dpr.meta.project_name.value
        except Exception as exc:  # noqa: BLE001  fail safe: record, never crash the server
            rec.update(status="error", error=f"{type(exc).__name__}: {exc}", trace=traceback.format_exc()[-2000:])
        store.save(rec, event="extracted", actor=actor)


@app.post("/api/reviews/pdf")
def upload_pdf(background: BackgroundTasks, file: UploadFile = File(...), actor: str = Depends(auth)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "upload a .pdf file")
    try:
        get_provider()
    except LLMError as exc:
        raise HTTPException(400, f"LLM not configured: {exc}")
    _take_quota()
    rid = store.new_id()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "in.pdf"
        _save_upload(file, tmp)
        with open(tmp, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                raise HTTPException(400, "file is not a PDF")
        store.put_pdf(rid, tmp)
    rec = {"id": rid, "created": store.now(), "mode": "pdf", "status": "queued",
           "title": file.filename, "source": file.filename, "labels": []}
    store.save(rec, event="create", actor=actor)
    background.add_task(_run_pdf, rid, actor)
    return rec


@app.post("/api/reviews/json")
def upload_json(file: UploadFile = File(...), pdf: Optional[UploadFile] = File(None), actor: str = Depends(auth)):
    if os.environ.get("DPR_ALLOW_JSON_UPLOAD") != "1":
        raise HTTPException(403, "JSON upload is disabled (developer tool: set DPR_ALLOW_JSON_UPLOAD=1)")
    try:
        raw = DPRData.model_validate_json(file.file.read())
    except ValidationError as exc:
        raise HTTPException(400, f"JSON does not match the DPR schema: {exc.errors()[:3]}")
    rid = store.new_id()
    pdf_path = None
    if pdf is not None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "in.pdf"
            _save_upload(pdf, tmp)
            pdf_path = store.put_pdf(rid, tmp)
    dpr = sanitize_untrusted(raw, pdf_path)   # trust fields from the upload are discarded
    res = check(dpr)
    rec = {"id": rid, "created": store.now(), "mode": "json", "status": "done",
           "title": dpr.meta.project_name.value or file.filename, "source": file.filename,
           "dpr": dpr.model_dump(), "result": res.model_dump(), "labels": [],
           "parser": "json upload (unverified)" + (" + sanitised PDF evidence" if pdf_path else "")}
    return store.save(rec, event="create", actor=actor)


@app.post("/api/reviews/{rid}/recheck")
def recheck(rid: str, actor: str = Depends(auth)):
    """Re-run checks on the stored extraction (after editing rules). No LLM call."""
    rec = _get(rid)
    if rec.get("integrity_warning"):
        raise HTTPException(409, rec["integrity_warning"])
    if not rec.get("dpr"):
        raise HTTPException(409, "review has no extracted data yet")
    dpr = DPRData.model_validate(rec["dpr"])
    rec["result"] = check(dpr).model_dump()
    return store.save(rec, event="recheck", actor=actor)


@app.post("/api/reviews/{rid}/context")
def confirm_context(rid: str, updates: Dict = Body(...), actor: str = Depends(auth)):
    """Reviewer confirms (optionally corrects) context the document declares about
    itself: stage, project_type, terrain, carriageway, report_date, design_speed_kmph."""
    rec = _get(rid)
    if rec.get("integrity_warning"):
        raise HTTPException(409, rec["integrity_warning"])
    if not rec.get("dpr"):
        raise HTTPException(409, "review has no extracted data yet")
    bad = [k for k in updates if k not in CONTEXT_FIELDS]
    if bad:
        raise HTTPException(400, f"not context fields: {bad}")
    dpr = apply_context(DPRData.model_validate(rec["dpr"]), updates)
    rec["dpr"] = dpr.model_dump()
    rec["result"] = check(dpr).model_dump()
    return store.save(rec, event="context:" + ",".join(f"{k}={v}" for k, v in updates.items()), actor=actor)


@app.post("/api/demo")
def demo(actor: str = Depends(auth)):
    return [{"id": r["id"], "title": r["title"]} for r in seed_demo()]


@app.post("/api/synthetic")
def synthetic(seed: int = 1, faults: int = 2, actor: str = Depends(auth)):
    r = synthetic_review(seed, n_random=max(0, min(faults, 5)))
    return {"id": r["id"], "title": r["title"]}


@app.get("/api/rules")
def rules(actor: str = Depends(auth)):
    return [r.model_dump() for r in load_rules()]


@app.get("/api/bench")
def bench(actor: str = Depends(auth)):
    if not config.BENCH_REPORT.exists():
        raise HTTPException(404, "no bench report yet: run `python -m dpr.cli bench`")
    return JSONResponse(json.loads(config.BENCH_REPORT.read_text(encoding="utf-8")))


@app.get("/api/calibration")
def calibration(actor: str = Depends(auth)):
    return load_calibration(config.CALIBRATION)


@app.get("/api/audit")
def audit_status(actor: str = Depends(auth)):
    return audit.verify_chain()


# ------------------------------------------------------------------ frontend
if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (config.FRONTEND_DIST / path).resolve()
        if path and f.is_file() and config.FRONTEND_DIST.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(config.FRONTEND_DIST / "index.html")
