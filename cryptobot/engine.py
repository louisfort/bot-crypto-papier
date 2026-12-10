"""Cœur décisionnel : un cycle = contrôle de risque, sorties, puis entrées.

Ordre de priorité à chaque bougie clôturée :
  1. Valoriser le compte et appliquer les contrôles de risque (seuils, STOP...).
  2. Évaluer les sorties des positions ouvertes.
  3. Seulement si tout est vert : chercher de nouvelles entrées.

Le même moteur sert au backtest, au paper trading et (phase 3) au réel :
seule la source de prix et l'exécuteur d'ordres changent.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .alerts import Alerter
from .broker import PaperBroker
from .config import spread_for, timeframe_minutes
from .models import EquityInfo, MarketQuote
from .news_gate import NewsGate
from .orders import OrderManager
from .portfolio import Portfolio
from .risk import RiskManager
from .state import Store
from .strategy import Features, Strategy


class Engine:
    def __init__(self, cfg: dict, store: Store, meta: dict, clock, base_dir: str | Path = ".",
                 alerter: Optional[Alerter] = None, quiet: bool = False, start_ts: int = 0):
        self.cfg = cfg
        self.store = store
        self.meta = meta
        self.clock = clock  # objet avec .now_ms()
        self.base = Path(base_dir)
        self.alerter = alerter or Alerter(cfg, store, clock.now_ms, quiet=quiet)
        self.portfolio = Portfolio(cfg, store, start_ts=start_ts)
        self.broker = PaperBroker(cfg, store, self.portfolio)
        self.orders = OrderManager(cfg, store, clock.now_ms)
        self.risk = RiskManager(cfg, store, self.alerter, base_dir)
        self.news = NewsGate(cfg, base_dir)
        self.strategy = Strategy(cfg)
        self.bar_ms = timeframe_minutes(cfg) * 60_000
        self.decisions: list[dict] = []
        self.store.log_event(clock.now_ms(), "INFO", "start", f"config {cfg.get('_hash')} mode={cfg['mode']}")

    # ------------------------------------------------------------------
    def min_order(self, symbol: str) -> float:
        return float(self.meta.get(symbol, {}).get("min_order_eur") or self.cfg["exchange"]["min_order_eur"])

    def spread(self, symbol: str) -> float:
        return float(self.meta.get(symbol, {}).get("spread_pct") or spread_for(self.cfg, symbol))

    def _log(self, kind: str, msg: str, level: str = "INFO") -> None:
        self.store.log_event(self.clock.now_ms(), level, kind, msg)

    # ------------------------------------------------------------------
    def on_tick(self, quotes: dict[str, MarketQuote], record: bool = True) -> EquityInfo:
        """Contrôle fréquent (chaque minute en direct, chaque bougie en backtest)."""
        now = self.clock.now_ms()
        eq = self.portfolio.equity(quotes)
        was_halted = self.risk.halted
        state = self.risk.assess(now, eq, self.broker)
        if self.risk.halted and not was_halted and self.cfg["risk"]["on_halt"] == "liquidate":
            for sym, pos in list(self.portfolio.positions.items()):
                q = quotes.get(sym)
                self.orders.submit(sym, "sell", pos.qty, q.bid if q else pos.entry_price, now, "halt_liquidate")
        self.check_hard_stops(quotes)
        self.alerter.retry_pending()
        if record:
            self.store.record_equity(now, eq.equity, eq.conservative_equity, eq.cash,
                                     self.risk.reference(eq), state)
        return eq

    def check_hard_stops(self, quotes: dict[str, MarketQuote]) -> list[str]:
        """Stop de sécurité : coupe tout trade qui perd plus que max_loss_per_trade_pct.

        Indépendant de la stratégie et des curseurs ; actif même pendant un arrêt de
        sécurité (c'est une limite de perte par trade, pas une liquidation générale).
        Exécuté immédiatement au prix disponible : en cas de trou de prix, la perte
        réelle peut dépasser le seuil.
        """
        lim = self.cfg["risk"]["max_loss_per_trade_pct"]
        now = self.clock.now_ms()
        ids = set()
        hit = []
        for sym, pos in list(self.portfolio.positions.items()):
            q = quotes.get(sym)
            if q is None or not q.fresh or q.bid > pos.entry_price * (1 - lim):
                continue
            o, why = self.orders.submit(sym, "sell", pos.qty, q.bid, now, "stop_securite")
            if o:
                ids.add(o.client_id)
                hit.append(sym)
                loss = q.bid / pos.entry_price - 1
                self.alerter.send("WARNING", f"Stop de sécurité : {sym}",
                                  f"Prix {loss:.1%} sous le prix d'entrée (limite −{lim:.0%}). Vente immédiate.")
            else:
                self._log("hard_stop", f"{sym} : stop de sécurité non soumis ({why})", "WARNING")
        if ids:
            self.broker.process(now, lambda s: quotes.get(s), self.min_order, only=ids)
        return hit

    def on_bar(self, bar_ts: int, features: dict[str, Features], idx: dict[str, Optional[int]],
               quotes: dict[str, MarketQuote], universe: list[str]) -> EquityInfo:
        now = self.clock.now_ms()
        eq = self.on_tick(quotes)
        pf = self.portfolio

        # 1) sorties ------------------------------------------------------
        for sym, pos in list(pf.positions.items()):
            i = idx.get(sym)
            q = quotes.get(sym)
            if i is None or q is None or not q.fresh:
                self._log("data", f"{sym} : données périmées, sortie non évaluée", "WARNING")
                continue
            pos.bars_held += 1
            reason = self.strategy.exit_signal(features[sym], i, pos)
            pf.save(pos)
            if reason and self.risk.can_exit():
                o, why = self.orders.submit(sym, "sell", pos.qty, q.bid, bar_ts, reason)
                self.decisions.append({"ts": bar_ts, "symbol": sym, "action": "sell", "reason": reason, "result": why})
                if o:
                    self.store.set(f"last_exit:{sym}", bar_ts)

        # 2) entrées ------------------------------------------------------
        ok, why = self.risk.can_open_new(now)
        if not ok:
            self._log("no_entry", why)
            return eq
        block = self.news.block_reason(now)
        if block:
            self._log("no_entry", block)
            return eq
        reg_sym = self.cfg["strategy"]["regime_symbol"]
        rq = quotes.get(reg_sym)
        if rq is None or not rq.fresh:
            self._log("no_entry", "donnée du régime BTC périmée : achats suspendus", "WARNING")
            return eq
        if self.cfg["strategy"].get("regime_filter", True) and \
                not self.strategy.regime_ok(features.get(reg_sym), idx.get(reg_sym)):
            self._log("no_entry", "régime défavorable (BTC sous sa moyenne 30 j) : reste en liquidités")
            return eq
        if eq.uncertain_symbols:
            self._log("no_entry", "valorisation incertaine : pas de nouvel achat", "WARNING")
            return eq

        cooldown = self.cfg["strategy"]["cooldown_bars"] * self.bar_ms
        candidates = []
        for sym in universe:
            if sym in pf.positions:
                continue
            last_exit = self.store.get(f"last_exit:{sym}")
            if last_exit is not None and bar_ts - last_exit < cooldown:
                continue
            i, q = idx.get(sym), quotes.get(sym)
            if i is None or q is None or not q.fresh:
                continue
            sig = self.strategy.entry_signal(features[sym], i)
            if sig:
                candidates.append((sig["strength"], sym, sig))
        candidates.sort(reverse=True)

        r = self.cfg["risk"]
        fee = self.cfg["exchange"]["fees"]["taker"]
        for _, sym, sig in candidates:
            q = quotes[sym]
            stop = self.strategy.initial_stop(q.ask, sig["atr"])
            stop_dist = (q.ask - stop) / q.ask
            if stop_dist <= 0:
                continue
            risk_eur = r["risk_per_trade_pct"] * eq.equity
            notional = min(risk_eur / stop_dist, r["max_position_pct"] * eq.equity)
            mo = self.min_order(sym)
            if notional < mo and mo * 1.02 * stop_dist <= 2 * risk_eur:
                notional = mo * 1.02  # on monte au minimum si le risque reste ≤ 2× le budget
            open_buys = [o for o in self.store.open_orders() if o.side == "buy"]
            ok, why = self.risk.check_new_position(
                notional, eq, pf.exposure_value(quotes), sum(o.qty * o.ref_price for o in open_buys),
                len(pf.positions), len(open_buys), (q.ask - q.bid) / ((q.ask + q.bid) / 2), mo,
                pf.cash, fee)
            result = why
            if ok:
                o, result = self.orders.submit(sym, "buy", notional / q.ask, q.ask, bar_ts, "breakout",
                                               meta={"stop": stop, "atr": sig["atr"]})
            self.decisions.append({"ts": bar_ts, "symbol": sym, "action": "buy", "reason": "breakout",
                                   "notional": round(notional, 2), "result": result})
        return eq
