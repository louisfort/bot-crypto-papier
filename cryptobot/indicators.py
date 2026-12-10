"""Indicateurs techniques calculés en Python pur (pas de dépendance lourde).

Chaque fonction renvoie une liste de même longueur que l'entrée ; les premières
valeurs sont None tant qu'il n'y a pas assez d'historique. Aucune valeur à
l'indice i n'utilise de donnée postérieure à i (pas de biais d'anticipation).
"""
from __future__ import annotations

from typing import Optional

from .models import Candle


def sma(values: list[float], n: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def atr(candles: list[Candle], n: int) -> list[Optional[float]]:
    """Average True Range, lissage de Wilder."""
    out: list[Optional[float]] = [None] * len(candles)
    trs: list[float] = []
    prev_close = None
    val = None
    for i, c in enumerate(candles):
        tr = c.high - c.low if prev_close is None else max(
            c.high - c.low, abs(c.high - prev_close), abs(c.low - prev_close))
        prev_close = c.close
        if val is None:
            trs.append(tr)
            if len(trs) == n:
                val = sum(trs) / n
                out[i] = val
        else:
            val = (val * (n - 1) + tr) / n
            out[i] = val
    return out


def prior_highest(values: list[float], n: int) -> list[Optional[float]]:
    """Plus haut des n valeurs PRÉCÉDENTES (exclut la bougie courante)."""
    out: list[Optional[float]] = [None] * len(values)
    for i in range(n, len(values)):
        out[i] = max(values[i - n:i])
    return out


def rolling_sum(values: list[float], n: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s
    return out


def rolling_std(values: list[float], n: int) -> list[Optional[float]]:
    """Écart-type (population) sur n valeurs, causal."""
    out: list[Optional[float]] = [None] * len(values)
    s = s2 = 0.0
    for i, v in enumerate(values):
        s += v
        s2 += v * v
        if i >= n:
            old = values[i - n]
            s -= old
            s2 -= old * old
        if i >= n - 1:
            m = s / n
            out[i] = max(s2 / n - m * m, 0.0) ** 0.5
    return out
