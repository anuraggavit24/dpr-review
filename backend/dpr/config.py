from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
DATA_DIR = Path(os.environ.get("DPR_DATA_DIR", REPO_DIR / "data")).resolve()

REVIEWS_DIR = DATA_DIR / "reviews"
CACHE_DIR = DATA_DIR / "cache"
BENCH_DIR = DATA_DIR / "bench"
CORPUS_DIR = BENCH_DIR / "corpus"
BENCH_REPORT = BENCH_DIR / "report.json"
CALIBRATION = DATA_DIR / "calibration.json"
FRONTEND_DIST = REPO_DIR / "frontend" / "dist"


def load_dotenv(path: Path = REPO_DIR / ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines) so no extra dependency is needed."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()
