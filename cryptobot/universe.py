"""Sélection dynamique de l'univers d'actifs négociables.

Rafraîchi une fois par jour. Un actif n'est JAMAIS considéré « sûr » parce
qu'il passe les filtres : ils écartent seulement les cas manifestement
inadaptés à un petit compte (illiquide, trop cher à trader, données douteuses,
stablecoin, suspension annoncée...).
"""
from __future__ import annotations

from pathlib import Path

from .config import spread_for, timeframe_minutes
from .data.quality import is_acceptable, quality_report


def load_blocklist(path: str | Path) -> set[str]:
    p = Path(path)
    if not p.exists():
        return set()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip().upper()
        if line:
            out.add(line)
    return out


def select_universe(features: dict, idx: dict, meta: dict, cfg: dict, equity: float,
                    blocklist: set[str] | None = None) -> tuple[list[str], dict[str, str]]:
    u = cfg["universe"]
    blocklist = blocklist or set()
    bar_min = timeframe_minutes(cfg)
    bars_day = max(1, 1440 // bar_min)
    bar_ms = bar_min * 60_000
    kept: list[tuple[float, str]] = []
    excluded: dict[str, str] = {}
    for sym, f in features.items():
        m = meta.get(sym, {})
        base = (m.get("base") or sym.split("/")[0]).upper()
        i = idx.get(sym)
        if m.get("quote", "EUR") != "EUR":
            excluded[sym] = "pas une paire EUR"; continue
        if m.get("status", "online") != "online":
            excluded[sym] = f"statut {m.get('status')}"; continue
        if base in {b.upper() for b in u["exclude_bases"]}:
            excluded[sym] = "stablecoin / monnaie fiduciaire exclue"; continue
        if sym.upper() in blocklist or base in blocklist:
            excluded[sym] = "liste de blocage (délistage, suspension, doute)"; continue
        if i is None:
            excluded[sym] = "pas de donnée à cette date"; continue
        ok, why = is_acceptable(quality_report(f.candles[: i + 1], bar_ms, lookback=u["min_history_bars"]), u)
        if not ok:
            excluded[sym] = why; continue
        lookback = min(30 * bars_day, i + 1)
        vol30 = sum(c.volume * c.close for c in f.candles[i + 1 - lookback: i + 1]) / (lookback / bars_day)
        if vol30 < u["min_avg_daily_volume_eur"]:
            excluded[sym] = f"volume moyen {vol30/1e6:.2f} M€/j < seuil"; continue
        spread = m.get("spread_pct") or spread_for(cfg, sym)
        if spread > u["max_spread_pct"]:
            excluded[sym] = f"spread {spread:.2%} trop large"; continue
        min_order = m.get("min_order_eur") or cfg["exchange"]["min_order_eur"]
        if min_order > u["max_min_order_share"] * max(equity, 1e-9):
            excluded[sym] = f"ordre minimum {min_order:.2f} € trop grand pour le compte"; continue
        recent = [r for r in f.ret_24h[max(0, i - 7 * bars_day): i + 1] if r is not None]
        if recent and max(abs(r) for r in recent) > u["max_abs_move_24h"]:
            excluded[sym] = "mouvement extrême récent (> seuil sur 24 h)"; continue
        kept.append((vol30, sym))
    kept.sort(reverse=True)
    selected = [s for _, s in kept[: u["max_assets"]]]
    for _, s in kept[u["max_assets"]:]:
        excluded[s] = "hors top volume"
    return selected, excluded
