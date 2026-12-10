"""Lecture / écriture de bougies OHLCV au format CSV (un fichier par paire)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from ..models import Candle


def symbol_to_filename(symbol: str) -> str:
    return symbol.replace("/", "-") + ".csv"


def save_candles(directory: str | Path, symbol: str, candles: list[Candle]) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    p = d / symbol_to_filename(symbol)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        for c in candles:
            w.writerow([c.ts, c.open, c.high, c.low, c.close, c.volume])
    return p


def load_dir(directory: str | Path) -> tuple[dict, dict]:
    """Charge tous les CSV d'un dossier + metadata.json s'il existe."""
    d = Path(directory)
    if not d.exists():
        raise FileNotFoundError(f"Dossier de données introuvable : {d}")
    candles: dict[str, list[Candle]] = {}
    for p in sorted(d.glob("*.csv")):
        sym = p.stem.replace("-", "/")
        rows = []
        with p.open("r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append(Candle(int(r["ts"]), float(r["open"]), float(r["high"]),
                                   float(r["low"]), float(r["close"]), float(r["volume"])))
        rows.sort(key=lambda c: c.ts)
        candles[sym] = rows
    meta_path = d / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    for sym in candles:
        meta.setdefault(sym, {"base": sym.split("/")[0], "quote": sym.split("/")[1],
                              "status": "online", "spread_pct": None, "min_order_eur": None})
    return candles, meta
