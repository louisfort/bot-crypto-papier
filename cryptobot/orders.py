"""Gestion des ordres : anti-doublon, un seul ordre actif par actif, cadence max.

Chaque ordre reçoit un identifiant client DÉTERMINISTE calculé à partir de
(actif, sens, bougie de décision, motif). Si le bot redémarre et rejoue la
même décision, il produit le même identifiant : la base SQLite (clé primaire)
et, en réel, la plateforme (paramètre d'identifiant client) refusent le doublon.
"""
from __future__ import annotations

import hashlib
from typing import Callable, Optional

from .models import Order
from .state import Store


def make_client_id(symbol: str, side: str, bar_ts: int, reason: str) -> str:
    raw = f"{symbol}|{side}|{bar_ts}|{reason}".encode()
    return "cb" + hashlib.sha1(raw).hexdigest()[:20]


class OrderManager:
    def __init__(self, cfg: dict, store: Store, now_ms: Callable[[], int]):
        self.cfg = cfg
        self.store = store
        self.now_ms = now_ms

    def submit(self, symbol: str, side: str, qty: float, ref_price: float, bar_ts: int,
               reason: str, meta: Optional[dict] = None) -> tuple[Optional[Order], str]:
        if qty <= 0 or ref_price <= 0:
            return None, "quantité ou prix invalide"
        cid = make_client_id(symbol, side, bar_ts, reason)
        if self.store.order_exists(cid):
            return None, "doublon refusé (même décision déjà enregistrée)"
        if any(o.symbol == symbol for o in self.store.open_orders()):
            return None, "un ordre est déjà en cours sur cet actif"
        now = self.now_ms()
        r = self.cfg["risk"]
        recent_hour = self._count(now - 3_600_000, side)
        recent_day = self._count(now - 86_400_000, side)
        if side == "buy":
            if recent_hour >= r["max_orders_per_hour"]:
                return None, "cadence max d'achats par heure atteinte"
            if recent_day >= r["max_orders_per_day"]:
                return None, "cadence max d'achats par jour atteinte"
        else:  # plafond séparé et plus large pour ne pas bloquer les sorties
            if recent_hour >= 2 * r["max_orders_per_hour"] + r["max_positions"]:
                return None, "cadence anormale de ventes : bloqué par sécurité"
        o = Order(client_id=cid, symbol=symbol, side=side, qty=qty, ref_price=ref_price,
                  created_ts=now, reason=reason)
        self.store.insert_order(o)   # écrit AVANT tout envoi
        if meta:
            self.store.set(f"intent:{cid}", meta)
        return o, "ok"

    def _count(self, since_ms: int, side: str) -> int:
        row = self.store.db.execute(
            "SELECT COUNT(*) AS n FROM orders WHERE created_ts>=? AND side=?", (since_ms, side)).fetchone()
        return int(row["n"])
