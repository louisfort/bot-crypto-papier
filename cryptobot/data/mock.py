"""Générateur de marché SYNTHÉTIQUE (aucune donnée réelle).

Sert uniquement à tester la mécanique du bot sans compte ni Internet.
Les résultats obtenus dessus ne disent RIEN sur la rentabilité réelle.

Le marché simulé alterne des régimes (haussier / baissier / sans tendance),
avec des sauts de prix occasionnels, des actifs corrélés au BTC, un stablecoin
(qui doit être exclu), un actif illiquide et un actif ultra-volatil (qui
doivent être filtrés).
"""
from __future__ import annotations

import math
import random

from ..models import Candle

# symbole: (prix initial, beta vs BTC, vol idiosyncratique par bougie, volume EUR/jour moyen, spread)
MOCK_UNIVERSE = {
    "BTC/EUR": (70000.0, 1.0, 0.000, 60e6, 0.0008),
    "ETH/EUR": (3000.0, 1.15, 0.006, 30e6, 0.0010),
    "SOL/EUR": (150.0, 1.4, 0.012, 12e6, 0.0020),
    "XRP/EUR": (0.60, 1.2, 0.011, 10e6, 0.0020),
    "ADA/EUR": (0.45, 1.3, 0.012, 5e6, 0.0025),
    "LINK/EUR": (14.0, 1.3, 0.012, 4e6, 0.0025),
    "LTC/EUR": (80.0, 1.0, 0.009, 4e6, 0.0025),
    "DOT/EUR": (6.0, 1.3, 0.012, 3e6, 0.0030),
    "AVAX/EUR": (30.0, 1.5, 0.014, 3e6, 0.0030),
    "DOGE/EUR": (0.12, 1.5, 0.016, 6e6, 0.0025),
    "XLM/EUR": (0.11, 1.1, 0.011, 2.5e6, 0.0035),
    "UNI/EUR": (8.0, 1.4, 0.013, 2.2e6, 0.0035),
    # Doit être exclu (stablecoin) :
    "USDC/EUR": (0.92, 0.0, 0.0004, 20e6, 0.0005),
    # Doit être exclu (volume trop faible, spread trop large) :
    "TINY/EUR": (0.05, 1.2, 0.020, 0.15e6, 0.0150),
    # Doit être exclu (volatilité extrême) :
    "PUMP/EUR": (0.01, 2.0, 0.060, 3e6, 0.0040),
}

REGIMES = {  # dérive et volatilité du BTC par bougie de 4h
    "bull": (0.0012, 0.010),
    "bear": (-0.0012, 0.013),
    "chop": (0.0, 0.008),
}
TRANSITIONS = {"bull": 0.006, "bear": 0.008, "chop": 0.006}


def generate(n_bars: int = 2400, seed: int = 42, bar_minutes: int = 240,
             start_ts: int = 1_704_067_200_000) -> tuple[dict, dict]:
    """Renvoie (candles_par_symbole, metadonnees_par_symbole)."""
    rng = random.Random(seed)
    regime = "chop"
    btc_rets = []
    for _ in range(n_bars):
        if rng.random() < TRANSITIONS[regime]:
            regime = rng.choice([r for r in REGIMES if r != regime])
        mu, vol = REGIMES[regime]
        r = mu + vol * rng.gauss(0, 1)
        if rng.random() < 0.004:  # saut rare
            r += rng.choice([-1, 1]) * rng.uniform(0.04, 0.10)
        btc_rets.append(r)

    candles: dict[str, list[Candle]] = {}
    meta: dict[str, dict] = {}
    step = bar_minutes * 60_000
    bars_per_day = 1440 // bar_minutes
    for sym, (p0, beta, ivol, vol_eur_day, spread) in MOCK_UNIVERSE.items():
        srng = random.Random(f"{seed}-{sym}")
        price = p0
        out = []
        for i in range(n_bars):
            if sym == "USDC/EUR":
                r = 0.0002 * srng.gauss(0, 1) - (price / p0 - 1) * 0.05
            else:
                r = beta * btc_rets[i] + ivol * srng.gauss(0, 1)
                if sym == "PUMP/EUR" and srng.random() < 0.02:
                    r += srng.choice([-1, 1]) * srng.uniform(0.2, 0.5)
            o = price
            c = max(price * math.exp(r), 1e-9)
            wiggle = abs(srng.gauss(0, 1)) * max(ivol, 0.002) * 0.6 + abs(r) * 0.3
            h = max(o, c) * (1 + wiggle)
            low = min(o, c) * (1 - wiggle)
            eur_vol = vol_eur_day / bars_per_day * math.exp(0.4 * srng.gauss(0, 1)) * (1 + 8 * abs(r))
            out.append(Candle(start_ts + i * step, o, h, low, c, eur_vol / c))
            price = c
        candles[sym] = out
        base = sym.split("/")[0]
        meta[sym] = {"base": base, "quote": "EUR", "status": "online",
                     "spread_pct": spread, "min_order_eur": 10.0}
    return candles, meta
