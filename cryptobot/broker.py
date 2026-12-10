"""Exécution SIMULÉE (paper trading).

Modèle d'exécution volontairement prudent :
  * achat au prix vendeur (ask) + glissement ; vente au prix acheteur (bid) − glissement ;
  * frais « taker » appliqués à chaque exécution ;
  * comportement type « exécute ce qui est disponible, annule le reste » :
    une exécution partielle simulée laisse un reste qui est annulé ;
  * solde insuffisant : la quantité est réduite ; si elle tombe sous le
    minimum de la plateforme, l'ordre est rejeté ;
  * prix absent ou périmé : l'ordre attend ; au-delà d'une bougie il est annulé.

La liquidité réelle d'un carnet d'ordres n'est PAS simulée : sur de très
petits montants (quelques dizaines d'euros) c'est rarement le facteur
limitant, mais sur des actifs peu liquides l'écart réel peut être pire.
"""
from __future__ import annotations

import random
from typing import Callable, Optional

from .config import timeframe_minutes
from .models import Fill, MarketQuote, Order
from .portfolio import Portfolio
from .state import Store


class PaperBroker:
    def __init__(self, cfg: dict, store: Store, portfolio: Portfolio, seed: int = 0):
        self.cfg = cfg
        self.store = store
        self.pf = portfolio
        self.rng = random.Random(seed)
        self.fee = cfg["exchange"]["fees"]["taker"]
        self.slip = cfg["costs"]["slippage_pct"]
        self.ttl_ms = timeframe_minutes(cfg) * 60_000

    def _finish(self, o: Order, status: str, note: str) -> None:
        o.status = status
        o.note = note
        self.store.update_order(o)

    def process(self, now_ms: int, quote_fn: Callable[[str], Optional[MarketQuote]],
                min_order_fn: Callable[[str], float], only: Optional[set] = None) -> list[Fill]:
        fills = []
        for o in self.store.open_orders():
            if only is not None and o.client_id not in only:
                continue
            q = quote_fn(o.symbol)
            if q is None or not q.fresh:
                if now_ms - o.created_ts > self.ttl_ms:
                    self._finish(o, "canceled", "annulé : pas de prix exploitable")
                continue
            remaining = o.qty - o.filled_qty
            mid = (q.bid + q.ask) / 2
            if o.side == "buy":
                price = q.ask * (1 + self.slip)
                affordable = self.pf.cash / (price * (1 + self.fee)) * 0.999
                if remaining > affordable:
                    remaining = affordable
                    o.note = "quantité réduite : solde insuffisant"
                if remaining * price < min_order_fn(o.symbol):
                    self._finish(o, "rejected", "rejeté : solde insuffisant pour le minimum d'ordre")
                    continue
            else:
                price = q.bid * (1 - self.slip)
                pos = self.pf.positions.get(o.symbol)
                held = pos.qty if pos else 0.0
                remaining = min(remaining, held)
                if remaining <= 0:
                    self._finish(o, "canceled", "annulé : plus rien à vendre")
                    continue
            partial = self.rng.random() < self.cfg["paper"]["partial_fill_prob"]
            qty = remaining * self.cfg["paper"]["partial_fill_ratio"] if partial else remaining
            fee = qty * price * self.fee
            if o.side == "buy":
                spread_cost, slip_cost = qty * (q.ask - mid), qty * (price - q.ask)
            else:
                spread_cost, slip_cost = qty * (mid - q.bid), qty * (q.bid - price)
            f = Fill(o.client_id, o.symbol, o.side, qty, price, fee, now_ms, spread_cost, slip_cost)
            meta = self.store.get(f"intent:{o.client_id}", {}) or {}
            self.pf.apply_fill(f, stop_price=meta.get("stop"), atr_value=meta.get("atr"), reason=o.reason)
            fills.append(f)
            new_filled = o.filled_qty + qty
            o.avg_price = (o.avg_price * o.filled_qty + price * qty) / new_filled
            o.filled_qty = new_filled
            o.fee += fee
            if new_filled >= o.qty * (1 - 1e-9):
                self._finish(o, "filled", o.note or "exécuté")
            else:
                self._finish(o, "canceled", "exécution partielle, reste annulé")
        return fills

    def cancel_open(self, side: Optional[str] = None, note: str = "annulé") -> int:
        n = 0
        for o in self.store.open_orders():
            if side is None or o.side == side:
                self._finish(o, "canceled", note)
                n += 1
        return n
