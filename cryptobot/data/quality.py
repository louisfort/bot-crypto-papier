"""Contrôles de qualité des données de marché."""
from __future__ import annotations

from ..models import Candle


def quality_report(candles: list[Candle], bar_ms: int, lookback: int = 250) -> dict:
    """Mesure trous, bougies incohérentes et volumes nuls sur les `lookback` dernières bougies."""
    window = candles[-lookback:]
    gaps = 0
    max_gap = 0
    bad = 0
    zero_vol = 0
    for i, c in enumerate(window):
        if not (c.low <= min(c.open, c.close) and c.high >= max(c.open, c.close) and c.low > 0):
            bad += 1
        if c.volume <= 0:
            zero_vol += 1
        if i > 0:
            missing = (c.ts - window[i - 1].ts) // bar_ms - 1
            if missing > 0:
                gaps += 1
                max_gap = max(max_gap, missing)
            if c.ts <= window[i - 1].ts:
                bad += 1  # horodatages non croissants
    n = max(len(window), 1)
    return {"bars": len(window), "gaps": gaps, "max_gap_bars": max_gap,
            "invalid_bars": bad, "zero_volume_share": zero_vol / n}


def is_acceptable(rep: dict, cfg_universe: dict) -> tuple[bool, str]:
    if rep["bars"] < cfg_universe["min_history_bars"]:
        return False, f"historique insuffisant ({rep['bars']} bougies)"
    if rep["invalid_bars"] > 0:
        return False, f"{rep['invalid_bars']} bougie(s) incohérente(s)"
    if rep["max_gap_bars"] > cfg_universe["max_gap_bars"]:
        return False, f"trou de {rep['max_gap_bars']} bougies"
    if rep["zero_volume_share"] > cfg_universe["max_zero_volume_share"]:
        return False, f"{rep['zero_volume_share']:.0%} de bougies sans volume"
    return True, "ok"
