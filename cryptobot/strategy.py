"""Stratégie de base : cassure de tendance filtrée par le régime du BTC.

Règles (toutes mesurées à la CLÔTURE d'une bougie de 4h, exécution à la
bougie suivante) :

Entrée sur un actif X si TOUT est vrai :
  1. Régime : clôture BTC/EUR > moyenne mobile 180 bougies (≈ 30 jours).
  2. Tendance : SMA20(X) > SMA50(X) et clôture(X) > SMA50(X).
  3. Cassure : clôture(X) > plus haut des 20 bougies précédentes (≈ 3,3 jours).
  4. Volatilité utile : 1 % ≤ ATR14 / clôture ≤ 8 %.
Sortie si UNE condition est vraie :
  a. Stop : clôture ≤ max(stop initial, stop suiveur).
     stop initial = prix d'entrée − 2 × ATR ; suiveur = plus haute clôture − 3 × ATR.
  b. Tendance cassée : clôture < SMA50.
  c. Durée max : 60 bougies (10 jours).
  d. Objectif atteint (selon le curseur risque) : clôture ≥ entrée + R × (entrée − stop initial).
Le stop initial n'est jamais plus loin que le stop de sécurité (15 % par défaut).
Les valeurs ci-dessus sont celles du cran 3/4 ; presets.py les ajuste selon les curseurs.
Après une sortie : pas de nouvelle entrée sur le même actif pendant 6 bougies.

Ces règles sont des choix de départ raisonnables, PAS des paramètres optimisés
ni une promesse de gain.

Trois MÉTHODES d'entrée sont disponibles (strategy.mode), issues de la synthèse
des recherches (voir le document, section 14) :
  * "cassure"  : la règle ci-dessus (cassure d'un plus haut, filtre de tendance) ;
  * "tendance" : momentum « série temporelle » : rendement 7 j > 0 ET 30 j > 0,
                 prix > SMA50 ; classement par rendement 7 j / volatilité ;
  * "retour"   : retour à la moyenne à court terme : dans une tendance de fond
                 haussière, achat d'un repli sous la bande basse (SMA20 − 2 écarts-types),
                 revente au retour sur la SMA20 ou après 12 bougies.
Règle « laisser courir » (strategy.let_winners_run) : la durée max ne coupe PAS un
trade gagnant d'au moins 1 R ; seul le stop suiveur le fait sortir.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .config import timeframe_minutes
import math

from .indicators import atr, prior_highest, rolling_sum, rolling_std, sma
from .models import Candle, Position


@dataclass
class Features:
    symbol: str
    candles: list[Candle]
    close: list[float]
    sma_fast: list
    sma_slow: list
    sma_regime: list
    atr: list
    prior_high: list
    vol_eur_24h: list
    ret_24h: list
    ret_7d: list
    ret_30d: list
    vol_7d: list
    std_fast: list
    ts_index: dict = field(default_factory=dict)


def _ret(closes: list[float], n: int) -> list:
    out = [None] * len(closes)
    for i in range(n, len(closes)):
        out[i] = closes[i] / closes[i - n] - 1
    return out


def build_features(symbol: str, candles: list[Candle], cfg: dict) -> Features:
    s = cfg["strategy"]
    closes = [c.close for c in candles]
    highs = [c.high for c in candles]
    bars_day = max(1, 1440 // timeframe_minutes(cfg))
    eur_vol = [c.volume * c.close for c in candles]
    logret = [0.0] + [math.log(closes[i] / closes[i - 1]) if closes[i - 1] > 0 and closes[i] > 0 else 0.0
                      for i in range(1, len(closes))]
    return Features(
        symbol=symbol, candles=candles, close=closes,
        sma_fast=sma(closes, s["sma_fast"]), sma_slow=sma(closes, s["sma_slow"]),
        sma_regime=sma(closes, s["regime_sma"]), atr=atr(candles, s["atr_period"]),
        prior_high=prior_highest(highs, s["breakout_lookback"]),
        vol_eur_24h=rolling_sum(eur_vol, bars_day), ret_24h=_ret(closes, bars_day),
        ret_7d=_ret(closes, 7 * bars_day), ret_30d=_ret(closes, 30 * bars_day),
        vol_7d=rolling_std(logret, 7 * bars_day), std_fast=rolling_std(closes, s["sma_fast"]),
        ts_index={c.ts: i for i, c in enumerate(candles)},
    )


class Strategy:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.s = cfg["strategy"]

    @property
    def mode(self) -> str:
        return self.s.get("mode", "cassure")

    def regime_ok(self, f: Optional[Features], i: Optional[int]) -> bool:
        if f is None or i is None:
            return False
        r = f.sma_regime[i]
        return r is not None and f.close[i] > r

    def entry_signal(self, f: Features, i: int) -> Optional[dict]:
        c = f.close[i]
        sf, ss, a = f.sma_fast[i], f.sma_slow[i], f.atr[i]
        if None in (sf, ss, a) or c <= 0:
            return None
        atr_pct = a / c
        if not (self.s["min_atr_pct"] <= atr_pct <= self.s["max_atr_pct"]):
            return None
        base = {"atr": a, "atr_pct": atr_pct, "close": c}
        if self.mode == "tendance":
            r7, r30, v = f.ret_7d[i], f.ret_30d[i], f.vol_7d[i]
            if None in (r7, r30, v) or v <= 0:
                return None
            if r7 > 0 and r30 > 0 and c > ss and sf > ss:
                return base | {"strength": r7 / (v * math.sqrt(7 * 1440 / timeframe_minutes(self.cfg)))}
            return None
        if self.mode == "retour":
            sd = f.std_fast[i]
            if sd is None or sd <= 0 or f.sma_regime[i] is None:
                return None
            lower = sf - 2 * sd
            if c > f.sma_regime[i] and c < lower:
                return base | {"strength": (lower - c) / sd}
            return None
        ph = f.prior_high[i]
        if ph is None or not (sf > ss and c > ss and c > ph):
            return None
        # Force du signal : ampleur de la cassure rapportée à la volatilité
        return base | {"strength": (c / ph - 1) / atr_pct}

    def initial_stop(self, entry_price: float, atr_value: float) -> float:
        """Stop = k ATR sous l'entrée (selon le curseur), jamais plus loin que le stop de sécurité."""
        atr_stop = entry_price - self.s["stop_atr_mult"] * atr_value
        hard_stop = entry_price * (1 - self.cfg["risk"]["max_loss_per_trade_pct"])
        return max(atr_stop, hard_stop)

    def exit_signal(self, f: Features, i: int, pos: Position) -> Optional[str]:
        """Met à jour le stop suiveur de la position et renvoie un motif de sortie."""
        c = f.close[i]
        pos.highest_close = max(pos.highest_close, c)
        trail = pos.highest_close - self.s["trail_atr_mult"] * pos.atr_at_entry
        pos.stop_price = max(pos.stop_price, trail)
        if c <= pos.stop_price:
            return "stop"
        risk_unit = pos.entry_price - pos.initial_stop if pos.initial_stop > 0 else 0.0
        if self.mode == "retour":
            sf = f.sma_fast[i]
            if sf is not None and c >= sf:
                return "retour_moyenne"
            if pos.bars_held >= self.s.get("reversion_max_bars", 12):
                return "time_exit"
            return None
        tp = self.s.get("take_profit_r")
        if tp and risk_unit > 0 and c >= pos.entry_price + tp * risk_unit:
            return "take_profit"
        ss = f.sma_slow[i]
        if self.s.get("trend_exit", True) and ss is not None and c < ss:
            return "trend_exit"
        if self.mode == "tendance":
            r7 = f.ret_7d[i]
            if r7 is not None and r7 < 0:
                return "momentum_exit"
        if pos.bars_held >= self.s["max_hold_bars"]:
            winning = risk_unit > 0 and c >= pos.entry_price + risk_unit
            if not (self.s.get("let_winners_run", True) and winning):
                return "time_exit"
        return None
