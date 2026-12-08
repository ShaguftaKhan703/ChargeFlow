"""Explicit service credentials for local workload/maintenance tools."""
from functools import lru_cache
import os
from pathlib import Path


@lru_cache(maxsize=1)
def internal_headers():
    key = os.getenv("SERVICE_API_KEY", "")
    if not key:
        path = Path(__file__).resolve().parents[1] / ".env"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("SERVICE_API_KEY="):
                    key = line.split("=",1)[1].strip().strip("\"'")
    if not key:
        raise RuntimeError("Set SERVICE_API_KEY or run python scripts/dev.py up before using a trusted workload tool")
    return {"X-Service-Key":key}
