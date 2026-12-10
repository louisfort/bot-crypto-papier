"""Données de marché PUBLIQUES via la bibliothèque ccxt (aucune clé API).

STATUT : écrit mais NON TESTÉ contre la plateforme réelle (l'environnement de
développement n'avait pas accès au réseau des plateformes). À valider chez toi
avec `python -m cryptobot download-data`.

Aucune fonction ici n'utilise de clé API ni ne peut passer d'ordre.
"""
from __future__ import annotations

import time

from ..models import Candle, MarketQuote


def make_public_exchange(exchange_id: str):
    import os

    import ccxt  # import tardif : ccxt n'est pas nécessaire en mode simulation
    cls = getattr(ccxt, exchange_id)
    ex = cls({"enableRateLimit": True, "timeout": 15000})
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:  # ccxt n'utilise pas d'office le proxy système
        ex.httpsProxy = proxy
    return ex


def fetch_eur_markets(ex) -> dict:
    """Liste des paires /EUR au comptant, actives, avec minimums d'ordre."""
    markets = ex.load_markets()
    meta = {}
    for sym, m in markets.items():
        if m.get("spot") and m.get("quote") == "EUR":
            limits = m.get("limits") or {}
            cost_min = (limits.get("cost") or {}).get("min")
            meta[sym] = {
                "base": m.get("base"), "quote": "EUR",
                "status": "online" if m.get("active", True) else "offline",
                "min_order_eur": float(cost_min) if cost_min else None,
                "amount_min": (limits.get("amount") or {}).get("min"),
                "spread_pct": None,
            }
    return meta


def _to_candles(rows) -> list[Candle]:
    return [Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5] or 0.0))
            for r in rows]


def fetch_closed_candles(ex, symbol: str, timeframe: str, limit: int = 300) -> list[Candle]:
    """Bougies récentes, en retirant la bougie en cours (non clôturée)."""
    rows = ex.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    candles = _to_candles(rows)
    tf_ms = ex.parse_timeframe(timeframe) * 1000
    now = ex.milliseconds()
    return [c for c in candles if c.ts + tf_ms <= now]


def download_history(ex, symbol: str, timeframe: str, since_ms: int, max_pages: int = 50) -> list[Candle]:
    out: list[Candle] = []
    since = since_ms
    tf_ms = ex.parse_timeframe(timeframe) * 1000
    for _ in range(max_pages):
        rows = ex.fetch_ohlcv(symbol, timeframe=timeframe, since=since, limit=1000)
        if not rows:
            break
        batch = _to_candles(rows)
        out.extend(c for c in batch if not out or c.ts > out[-1].ts)
        since = batch[-1].ts + tf_ms
        if since > ex.milliseconds():
            break
        time.sleep(ex.rateLimit / 1000)
    now = ex.milliseconds()
    return [c for c in out if c.ts + tf_ms <= now]


def fetch_quote(ex, symbol: str) -> MarketQuote:
    ob = ex.fetch_order_book(symbol, limit=5)
    bid = ob["bids"][0][0] if ob.get("bids") else None
    ask = ob["asks"][0][0] if ob.get("asks") else None
    ts = ob.get("timestamp") or ex.milliseconds()
    if bid is None or ask is None or bid <= 0 or ask < bid:
        raise ValueError(f"carnet d'ordres invalide pour {symbol}")
    return MarketQuote(bid=float(bid), ask=float(ask), ts=int(ts), fresh=True)
