"""File-system review store: data/reviews/<id>/{review.json, source.pdf}.

Every save is recorded in the hash-chained audit log with the content hash.
On load, a review.json whose content no longer matches its last audited hash
is returned with `integrity_warning` set (edited outside the API).
Deletes are soft: the folder moves to data/reviews/_deleted/ and is audited.
"""
from __future__ import annotations

import json
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .. import audit, config

_lock = threading.Lock()


def _root() -> Path:
    return config.DATA_DIR / "reviews"


def _dir(rid: str) -> Path:
    if not rid or len(rid) > 64 or any(c not in "0123456789abcdef-" for c in rid):
        raise KeyError(rid)
    return _root() / rid


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(rec: Dict, event: str = "save", actor: str = "system") -> Dict:
    d = _dir(rec["id"])
    d.mkdir(parents=True, exist_ok=True)
    rec.pop("integrity_warning", None)
    rec["updated"] = now()
    tmp = d / "review.json.tmp"
    with _lock:
        tmp.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
        tmp.replace(d / "review.json")
    audit.append(event, rec["id"], actor=actor, content_sha256=audit.content_hash(json.loads(json.dumps(rec, default=str))))
    return rec


def load(rid: str) -> Dict:
    p = _dir(rid) / "review.json"
    if not p.exists():
        raise KeyError(rid)
    rec = json.loads(p.read_text(encoding="utf-8"))
    expected = audit.last_content_hash(rid)
    if expected is None or audit.content_hash(rec) != expected:
        rec["integrity_warning"] = ("review.json does not match its audited hash: it was edited outside the API "
                                    "or the audit log is missing. Do not rely on it.")
    return rec


def pdf_path(rid: str) -> Optional[Path]:
    p = _dir(rid) / "source.pdf"
    return p if p.exists() else None


def put_pdf(rid: str, src: Path) -> Path:
    d = _dir(rid)
    d.mkdir(parents=True, exist_ok=True)
    dst = d / "source.pdf"
    if Path(src).resolve() != dst.resolve():
        shutil.copyfile(src, dst)
    return dst


def delete(rid: str, actor: str = "system") -> None:
    d = _dir(rid)
    if d.exists():
        dst = _root() / "_deleted" / f"{rid}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(d), str(dst))
        audit.append("delete", rid, actor=actor, detail=f"moved to {dst.name}")


def list_all() -> List[Dict]:
    out = []
    root = _root()
    if not root.exists():
        return out
    for p in root.glob("*/review.json"):
        if p.parent.name.startswith("_"):
            continue
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        res = r.get("result") or {}
        out.append({k: r.get(k) for k in ("id", "title", "mode", "status", "created", "updated", "error")}
                   | {"counts": res.get("counts", {}), "has_pdf": (p.parent / "source.pdf").exists(),
                      "n_planted": len(r.get("labels") or [])})
    out.sort(key=lambda r: r.get("created") or "", reverse=True)
    return out
