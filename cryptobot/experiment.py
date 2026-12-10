"""Comparaison honnête de plusieurs méthodes sur des données réelles.

Protocole :
  1. Les données sont coupées en deux dans l'ordre chronologique :
     DÉVELOPPEMENT (60 %) pour choisir, ÉVALUATION (40 %) pour vérifier, une seule fois.
  2. Chaque variante (méthode × curseurs) repart de 100 € sur chaque période.
  3. On mesure aussi la distribution des rendements par SEMAINE (tranches de 7 jours
     sans chevauchement) : part de semaines gagnantes, médiane, pire et meilleure semaine.
  4. Le nombre de variantes est volontairement limité (moins de 45) : plus on en essaie,
     plus le « meilleur » résultat est dû au hasard (Bailey et al.).
"""
from __future__ import annotations

import statistics
from pathlib import Path

from .backtest import buy_and_hold, metrics, run_backtest
from .config import load_config

WEEK = 7 * 86_400_000


def weekly_returns(curve: list[tuple[int, float]]) -> list[float]:
    if not curve:
        return []
    out, t0, e0 = [], curve[0][0], curve[0][1]
    for ts, e in curve:
        if ts - t0 >= WEEK:
            out.append(e / e0 - 1)
            t0, e0 = ts, e
    return out


def week_stats(rets: list[float]) -> dict:
    if not rets:
        return {}
    return {"semaines": len(rets), "semaines_gagnantes_pct": round(100 * sum(r > 0 for r in rets) / len(rets), 1),
            "semaine_mediane_pct": round(100 * statistics.median(rets), 2),
            "pire_semaine_pct": round(100 * min(rets), 2), "meilleure_semaine_pct": round(100 * max(rets), 2)}


def btc_weekly(candles: dict, start_ts: int, end_ts: int, reg: str) -> list[float]:
    cs = [c for c in candles.get(reg, []) if start_ts <= c.ts < end_ts]
    return weekly_returns([(c.ts, c.close) for c in cs])


def run_variant(base_cfg_overrides: dict, candles: dict, meta: dict, split: float = 0.6,
                base_dir: str | Path = ".") -> dict:
    cfg = load_config(None, base_cfg_overrides, base_dir=base_dir)
    cfg["alerts"]["console"] = False
    cfg["alerts"]["file"] = None
    n = max(len(c) for c in candles.values())
    warm = cfg["universe"]["min_history_bars"]
    cut = warm + int((n - warm) * split)
    out = {"reglages": cfg["reglages"]["resume"], "timeframe": cfg["strategy"]["timeframe"]}
    for name, (s, e) in (("dev", (0, cut)), ("eval", (cut, None))):
        res = run_backtest(cfg, candles, meta, s, e, base_dir)
        m = metrics(res, cfg)
        w = week_stats(weekly_returns(res["curve"]))
        reg = cfg["strategy"]["regime_symbol"]
        out[name] = m | w | {
            "btc_buy_hold": round(buy_and_hold(cfg, candles, meta, [reg], res["start_ts"], res["end_ts"]), 2),
            "btc_semaines_gagnantes_pct": week_stats(btc_weekly(candles, res["start_ts"], res["end_ts"], reg)).get(
                "semaines_gagnantes_pct"),
            "debut": res["start_ts"], "fin": res["end_ts"]}
    return out
