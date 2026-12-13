"""Append-only, hash-chained audit log (red-team fix 13).

Every create / recheck / context confirmation / delete appends one JSON line:
  {seq, ts, event, review_id, actor, content_sha256, prev, hash}
hash = sha256(prev + canonical JSON of the entry without hash).

* verify_chain() detects any edited, removed or reordered line.
* The latest content_sha256 per review lets the store detect a review.json
  edited on disk outside the API.
* The chain head hash is shown in the dashboard; write it down / publish it
  (e.g. in the submission) so a rewrite of the WHOLE log is also detectable.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import config

_lock = threading.Lock()
GENESIS = "0" * 64


def _path() -> Path:
    return config.DATA_DIR / "audit.log.jsonl"


def _h(prev: str, entry: Dict) -> str:
    body = json.dumps({k: entry[k] for k in sorted(entry) if k != "hash"}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + body).encode()).hexdigest()


def content_hash(rec: Dict) -> str:
    body = json.dumps({k: v for k, v in rec.items() if k not in ("updated", "integrity_warning")},
                      sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _read() -> List[Dict]:
    p = _path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def append(event: str, review_id: Optional[str], actor: str = "system", content_sha256: Optional[str] = None,
           detail: Optional[str] = None) -> Dict:
    with _lock:
        entries = _read()
        prev = entries[-1]["hash"] if entries else GENESIS
        e = {"seq": len(entries), "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "event": event, "review_id": review_id, "actor": actor, "content_sha256": content_sha256,
             "detail": detail, "prev": prev}
        e["hash"] = _h(prev, e)
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(e, sort_keys=True) + "\n")
        return e


def verify_chain() -> Dict:
    entries = _read()
    prev = GENESIS
    for i, e in enumerate(entries):
        if e.get("seq") != i or e.get("prev") != prev or _h(prev, e) != e.get("hash"):
            return {"ok": False, "broken_at": i, "entries": len(entries)}
        prev = e["hash"]
    return {"ok": True, "entries": len(entries), "head": prev}


def last_content_hash(review_id: str) -> Optional[str]:
    h = None
    for e in _read():
        if e.get("review_id") == review_id and e.get("content_sha256"):
            h = e["content_sha256"]
    return h


def history(review_id: str) -> List[Dict]:
    return [e for e in _read() if e.get("review_id") == review_id]
