"""Comptabilité du compte : liquidités, positions, PnL, frais, flux d'argent.

DÉFINITION DE L'EQUITY (valeur du compte) utilisée partout :
    equity = liquidités EUR
           + Σ quantité × meilleur prix acheteur (bid) × (1 − frais taker − glissement estimé)
C'est une estimation de ce que tu récupérerais en vendant tout maintenant.
L'« equity prudente » applique en plus une décote (10 % par défaut) aux
positions dont le prix est périmé ou manquant ; c'est elle qui sert au seuil.

Les dépôts et retraits sont enregistrés comme « apports nets » : ils changent
le capital de référence, pas la performance.
"""
from __future__ import annotations

from .models import EquityInfo, Fill, MarketQuote, Position
from .state import Store

EPS = 1e-12


class Portfolio:
    def __init__(self, cfg: dict, store: Store, start_ts: int = 0):
        self.cfg = cfg
        self.store = store
        if store.get("cash") is None:
            initial = float(cfg["capital"]["initial_eur"])
            store.add_cashflow(start_ts, initial, "initial", "capital de départ")
            store.set("cash", initial)
            store.set("realized_pnl", 0.0)
            store.set("fees_paid", 0.0)
            store.set("spread_slippage_cost", 0.0)
            store.set("trades", [])
            store.set("last_bid", {})
        self.positions: dict[str, Position] = store.positions()

    # --- propriétés persistées ---------------------------------------------
    @property
    def cash(self) -> float:
        return float(self.store.get("cash"))

    def _add(self, key: str, delta: float) -> None:
        self.store.set(key, float(self.store.get(key, 0.0)) + delta)

    # --- flux de trésorerie -----------------------------------------------
    def deposit(self, ts: int, amount: float, note: str = "") -> None:
        if amount <= 0:
            raise ValueError("montant de dépôt invalide")
        self.store.add_cashflow(ts, amount, "deposit", note)
        self._add("cash", amount)

    def withdraw(self, ts: int, amount: float, note: str = "") -> None:
        if amount <= 0 or amount > self.cash + EPS:
            raise ValueError("montant de retrait invalide ou supérieur aux liquidités")
        self.store.add_cashflow(ts, -amount, "withdrawal", note)
        self._add("cash", -amount)

    # --- exécutions -------------------------------------------------------
    def apply_fill(self, f: Fill, stop_price: float | None = None, atr_value: float | None = None,
                   reason: str = "") -> None:
        self.store.insert_fill(f)
        self._add("fees_paid", f.fee)
        self._add("spread_slippage_cost", f.spread_cost + f.slippage_cost)
        if f.side == "buy":
            self._add("cash", -(f.qty * f.price + f.fee))
            pos = self.positions.get(f.symbol)
            if pos is None:
                seq = int(self.store.get("trade_seq", 0)) + 1
                self.store.set("trade_seq", seq)
                pos = Position(symbol=f.symbol, qty=f.qty, entry_price=f.price, entry_ts=f.ts,
                               entry_fee=f.fee, stop_price=stop_price or 0.0,
                               highest_close=f.price, atr_at_entry=atr_value or 0.0,
                               initial_stop=stop_price or 0.0, trade_id=seq)
            else:  # complément d'un ordre partiellement exécuté
                new_qty = pos.qty + f.qty
                pos.entry_price = (pos.entry_price * pos.qty + f.price * f.qty) / new_qty
                pos.qty = new_qty
                pos.entry_fee += f.fee
            self.positions[f.symbol] = pos
            self.store.save_position(pos)
        else:
            pos = self.positions.get(f.symbol)
            if pos is None or f.qty > pos.qty * (1 + 1e-9):
                raise ValueError(f"vente de {f.qty} {f.symbol} supérieure à la position détenue")
            self._add("cash", f.qty * f.price - f.fee)
            share = f.qty / pos.qty
            entry_fee_part = pos.entry_fee * share
            pnl = (f.price - pos.entry_price) * f.qty - f.fee - entry_fee_part
            self._add("realized_pnl", pnl)
            pos.qty -= f.qty
            pos.entry_fee -= entry_fee_part
            trades = self.store.get("trades", [])
            stake = pos.entry_price * f.qty + entry_fee_part
            trades.append({"id": pos.trade_id, "symbol": f.symbol, "entry_ts": pos.entry_ts, "exit_ts": f.ts,
                           "entry_price": pos.entry_price, "exit_price": f.price, "qty": f.qty,
                           "stake": stake, "exit_value": f.qty * f.price - f.fee, "exit_fee": f.fee,
                           "pnl": pnl, "ret": pnl / stake, "reason": reason})
            self.store.set("trades", trades)
            if pos.qty <= max(EPS, 1e-9 * (pos.qty + f.qty)):
                del self.positions[f.symbol]
                self.store.delete_position(f.symbol)
            else:
                self.store.save_position(pos)

    def save(self, pos: Position) -> None:
        self.positions[pos.symbol] = pos
        self.store.save_position(pos)

    # --- valorisation -----------------------------------------------------
    def equity(self, quotes: dict[str, MarketQuote]) -> EquityInfo:
        r = self.cfg["risk"]
        exit_cost = self.cfg["exchange"]["fees"]["taker"] + self.cfg["costs"]["slippage_pct"]
        last_bid = self.store.get("last_bid", {})
        value = 0.0
        conservative = 0.0
        uncertain = []
        for sym, pos in self.positions.items():
            q = quotes.get(sym)
            if q is not None and q.fresh and q.bid > 0:
                bid = q.bid
                last_bid[sym] = bid
                v = pos.qty * bid * (1 - exit_cost)
                value += v
                conservative += v
            else:
                bid = last_bid.get(sym, pos.entry_price)
                v = pos.qty * bid * (1 - exit_cost)
                value += v
                conservative += v * (1 - r["uncertain_price_haircut"])
                uncertain.append(sym)
        self.store.set("last_bid", last_bid)
        cash = self.cash
        return EquityInfo(equity=cash + value, conservative_equity=cash + conservative, cash=cash,
                          positions_value=value, uncertain_symbols=uncertain,
                          reference_capital=self.store.net_contributions())

    def exposure_value(self, quotes: dict[str, MarketQuote]) -> float:
        last_bid = self.store.get("last_bid", {})
        tot = 0.0
        for sym, pos in self.positions.items():
            q = quotes.get(sym)
            px = q.bid if q is not None and q.bid > 0 else last_bid.get(sym, pos.entry_price)
            tot += pos.qty * px
        return tot

    # --- contrôle de cohérence (reprise après crash) -----------------------
    def reconcile(self) -> list[str]:
        """Recalcule liquidités et quantités à partir du journal des exécutions."""
        issues = []
        cash = self.store.net_contributions()
        qty: dict[str, float] = {}
        for f in self.store.fills():
            if f.side == "buy":
                cash -= f.qty * f.price + f.fee
                qty[f.symbol] = qty.get(f.symbol, 0.0) + f.qty
            else:
                cash += f.qty * f.price - f.fee
                qty[f.symbol] = qty.get(f.symbol, 0.0) - f.qty
        if abs(cash - self.cash) > 1e-6:
            issues.append(f"liquidités incohérentes : journal {cash:.6f} vs état {self.cash:.6f}")
        for sym, q in qty.items():
            held = self.positions.get(sym).qty if sym in self.positions else 0.0
            if abs(q - held) > 1e-9 * max(1.0, abs(q)):
                issues.append(f"quantité {sym} incohérente : journal {q} vs état {held}")
        for sym in self.positions:
            if sym not in qty:
                issues.append(f"position {sym} sans exécution correspondante")
        return issues
