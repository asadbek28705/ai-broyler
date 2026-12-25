"""Claude API sarfini hisoblash: har bir so'rovning tokenlari kunlik yig'iladi (data/usage.json).

Narx taxminiy (1 mln token uchun, AQSh dollari); aniq hisob Anthropic Console'da.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from app.config import ROOT
from app.db import now

FILE = ROOT / "data" / "usage.json"
_lock = threading.Lock()
# model -> (input, output, cache_read, cache_write_5m)
PRICES = {
    "default": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku": (0.10, 0.50, 0.01, 0.125),
    "claude-opus": (4.0, 20.0, 0.20, 5.0),
}


def _price(model: str):
    for k, v in PRICES.items():
        if k != "default" and model.startswith(k):
            return v
    return PRICES["default"]


def _load() -> dict:
    try:
        return json.loads(Path(FILE).read_text())
    except (OSError, ValueError):
        return {}


def record(model: str, role: str, u) -> None:
    """u - javobdagi usage (input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens)."""
    inp = getattr(u, "input_tokens", 0) or 0
    out = getattr(u, "output_tokens", 0) or 0
    cr = getattr(u, "cache_read_input_tokens", 0) or 0
    cw = getattr(u, "cache_creation_input_tokens", 0) or 0
    pi, po, pcr, pcw = _price(model)
    cost = (inp * pi + out * po + cr * pcr + cw * pcw) / 1e6
    day = now().date().isoformat()
    with _lock:
        d = _load()
        dd = d.setdefault(day, {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "usd": 0.0, "roles": {}})
        dd["calls"] += 1
        dd["input"] += inp
        dd["output"] += out
        dd["cache_read"] += cr
        dd["cache_write"] += cw
        dd["usd"] = round(dd["usd"] + cost, 4)
        r = dd["roles"].setdefault(role, {"calls": 0, "usd": 0.0})
        r["calls"] += 1
        r["usd"] = round(r["usd"] + cost, 4)
        keep = sorted(d)[-62:]
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: d[k] for k in keep}, ensure_ascii=False))
        tmp.replace(FILE)


def summary() -> dict:
    d = _load()
    days = sorted(d)[-30:]
    month = now().strftime("%Y-%m")
    return {
        "days": [{"day": k, **{x: d[k][x] for x in ("calls", "input", "output", "cache_read", "usd")}} for k in days],
        "today": d.get(now().date().isoformat()),
        "month_usd": round(sum(v["usd"] for k, v in d.items() if k.startswith(month)), 2),
        "note": "Narx taxminiy; aniq hisob Anthropic Console'da",
    }
