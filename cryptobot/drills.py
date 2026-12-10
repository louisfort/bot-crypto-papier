"""Exercice du seuil des 50 € sur données SIMULÉES (aucun argent, aucun réseau requis).

Scénario réaliste avec le stop de sécurité actif : une série de journées
perdantes. Chaque jour, deux positions d'environ 30 % du compte sont ouvertes,
baissent de 14 % (sous le stop de sécurité de 15 %), puis sont revendues.
Le compte s'érode jusqu'aux paliers. On vérifie :
  * avertissements à 80 % et 65 % ;
  * à ≤ 50 € : alerte URGENTE, achat en attente annulé, nouveaux achats
    refusés, état HALTED, positions NON vendues par l'arrêt lui-même ;
  * puis, si la baisse continue au-delà de −15 %, le stop de sécurité coupe
    quand même ces positions (règle par trade, active même en pause).
"""
from __future__ import annotations

from pathlib import Path

from .backtest import SimClock
from .engine import Engine
from .models import MarketQuote
from .state import Store

T0 = 1_767_225_600_000  # 2026-01-01 00:00 UTC
DAY = 86_400_000


def _q(px: float, ts: int, spread: float = 0.002, fresh: bool = True) -> MarketQuote:
    return MarketQuote(px * (1 - spread / 2), px * (1 + spread / 2), ts, fresh)


def drill_50(cfg: dict, base_dir: str | Path = ".", store: Store | None = None,
             transport=None, quiet: bool = False) -> dict:
    from .alerts import Alerter
    store = store or Store(":memory:")
    clock = SimClock(T0)
    syms = ("AAA/EUR", "BTC/EUR")
    meta = {s: {"base": s.split("/")[0], "quote": "EUR", "status": "online",
                "spread_pct": 0.002, "min_order_eur": 10.0} for s in (*syms, "CCC/EUR")}
    alerter = Alerter(cfg, store, clock.now_ms, transport=transport, quiet=quiet)
    eng = Engine(cfg, store, meta, clock, base_dir=base_dir, alerter=alerter, start_ts=T0)
    base_px = {"AAA/EUR": 100.0, "BTC/EUR": 70000.0, "CCC/EUR": 5.0}
    timeline, pending, held_at_halt = [], None, None

    for day in range(1, 15):
        t = T0 + day * DAY
        clock.ts = t
        eq0 = eng.portfolio.equity({s: _q(base_px[s], t) for s in syms}).equity
        for s in syms:  # 1) achat d'environ 30 % du compte par position
            notional = max(10.5, 0.3 * eq0)
            eng.orders.submit(s, "buy", notional / base_px[s], base_px[s], t, "drill",
                              meta={"stop": base_px[s] * 0.85, "atr": base_px[s] * 0.02})
        clock.ts = t + 60_000
        eng.broker.process(clock.ts, lambda s: _q(base_px[s], clock.ts) if s in syms else None, eng.min_order)
        if eq0 < 60:  # dernier jour probable : un achat reste en attente
            pending, _ = eng.orders.submit("CCC/EUR", "buy", 10.5 / 5.0, 5.0, t + 2, "drill_pending")
        clock.ts = t + 3_600_000  # 2) baisse de 14 % : sous le stop de sécurité
        quotes = {s: _q(base_px[s] * 0.86, clock.ts) for s in syms} | {"CCC/EUR": _q(5.0, clock.ts)}
        eq = eng.on_tick(quotes)
        timeline.append({"jour": day, "equity": round(eq.equity, 2), "state": eng.risk.state(clock.ts)})
        if eng.risk.halted:
            held_at_halt = sorted(eng.portfolio.positions)
            clock.ts = t + 7_200_000  # 3) la chute continue : −20 % -> stop de sécurité
            eq = eng.on_tick({s: _q(base_px[s] * 0.80, clock.ts) for s in syms})
            timeline.append({"jour": day, "equity": round(eq.equity, 2), "state": eng.risk.state(clock.ts),
                             "note": "baisse à −20 % pendant l'arrêt"})
            break
        for s in syms:  # 4) revente du jour (simule le stop de la stratégie)
            pos = eng.portfolio.positions[s]
            eng.orders.submit(s, "sell", pos.qty, base_px[s] * 0.86, t + 3, "drill_stop")
        clock.ts = t + 3_660_000
        eng.broker.process(clock.ts, lambda s: _q(base_px[s] * 0.86, clock.ts) if s in syms else None, eng.min_order)

    allowed, why = eng.risk.can_open_new(clock.ts)
    orders = {o.client_id: o for o in store.all_orders()}
    return {
        "timeline": timeline,
        "halted": eng.risk.halted,
        "halt_reason": store.get("halt_reason"),
        "pending_buy_status": orders[pending.client_id].status if pending else None,
        "positions_held_when_halted": held_at_halt,
        "positions_after_safety_stop": sorted(eng.portfolio.positions),
        "new_buy_allowed_after_halt": allowed,
        "refusal_reason": why,
        "alerts": [(lvl, title) for lvl, title, _ in alerter.sent],
        "halt_events": [e["message"] for e in store.events("halt")],
    }
