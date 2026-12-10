"""Backtest chronologique, références de comparaison et métriques.

Principes anti-biais :
  * décision à la CLÔTURE de la bougie t, exécution à l'OUVERTURE de t+1 ;
  * indicateurs strictement causaux (voir indicators.py) ;
  * frais, spread et glissement appliqués à chaque exécution ;
  * univers recalculé chaque jour avec les seules données disponibles à ce moment ;
  * paramètres FIXES (aucune optimisation automatique) ; le découpage
    développement / évaluation et le walk-forward servent à vérifier la
    stabilité, pas à chercher les meilleurs réglages.

Biais NON corrigé si tu utilises des données réelles téléchargées aujourd'hui :
les actifs délistés par le passé ne figurent pas dans la liste actuelle de la
plateforme (biais du survivant). Les résultats seront donc optimistes.
"""
from __future__ import annotations

import math
import random
import statistics
from pathlib import Path

from .config import spread_for, timeframe_minutes
from .models import MarketQuote
from .engine import Engine
from .state import Store
from .strategy import build_features
from .universe import load_blocklist, select_universe


class SimClock:
    def __init__(self, ts: int = 0):
        self.ts = ts

    def now_ms(self) -> int:
        return self.ts


def _quote(price: float, spread: float, fresh: bool, ts: int) -> MarketQuote:
    return MarketQuote(bid=price * (1 - spread / 2), ask=price * (1 + spread / 2), ts=ts, fresh=fresh)


def run_backtest(cfg: dict, candles: dict, meta: dict, start: int = 0, end: int | None = None,
                 base_dir: str | Path = ".", quiet: bool = True, store: Store | None = None,
                 on_bar_end=None) -> dict:
    bar_ms = timeframe_minutes(cfg) * 60_000
    bars_day = max(1, 1440 // timeframe_minutes(cfg))
    features = {s: build_features(s, c, cfg) for s, c in candles.items()}
    timeline = sorted({c.ts for cs in candles.values() for c in cs})
    end = len(timeline) if end is None else min(end, len(timeline))
    warmup = cfg["universe"]["min_history_bars"]
    start = max(start, warmup)
    if start >= end - 1:
        raise ValueError("pas assez de données après la période de chauffe")
    clock = SimClock(timeline[start])
    store = store or Store(":memory:")
    eng = Engine(cfg, store, meta, clock, base_dir=base_dir, quiet=quiet, start_ts=timeline[start])
    blocklist = load_blocklist(Path(base_dir) / cfg["universe"]["blocklist_file"])
    spreads = {s: (meta.get(s, {}).get("spread_pct") or spread_for(cfg, s)) for s in candles}
    universe: list[str] = []
    excluded: dict = {}
    curve = []
    for k in range(start, end):
        ts = timeline[k]
        # a) exécution des ordres de la bougie précédente au prix d'ouverture
        clock.ts = ts
        def exec_quote(sym, ts=ts):
            i = features[sym].ts_index.get(ts)
            if i is None:
                return None
            return _quote(candles[sym][i].open, spreads[sym], True, ts)
        eng.broker.process(ts, exec_quote, eng.min_order)
        # a bis) stop de sécurité pendant la bougie : touché si le plus bas l'atteint
        lim = cfg["risk"]["max_loss_per_trade_pct"]
        for sym, pos in list(eng.portfolio.positions.items()):
            i = features[sym].ts_index.get(ts)
            if i is None:
                continue
            c, sp = candles[sym][i], spreads[sym]
            hard = pos.entry_price * (1 - lim)
            if c.low * (1 - sp / 2) <= hard:
                px = min(c.open * (1 - sp / 2), hard)   # trou à l'ouverture = pire prix
                clock.ts = ts + bar_ms // 2
                eng.check_hard_stops({sym: MarketQuote(px, px * (1 + sp), clock.ts, True)})
        # b) décision à la clôture
        clock.ts = ts + bar_ms
        idx = {s: f.ts_index.get(ts) for s, f in features.items()}
        quotes = {s: _quote(candles[s][i].close, spreads[s], True, ts + bar_ms)
                  for s, i in idx.items() if i is not None}
        if (k - start) % bars_day == 0:
            eq_now = eng.portfolio.equity(quotes).equity
            universe, excluded = select_universe(features, idx, meta, cfg, eq_now, blocklist)
        eq = eng.on_bar(ts, features, idx, quotes, universe)
        curve.append((ts + bar_ms, eq.equity))
        if on_bar_end:
            on_bar_end(eng, ts + bar_ms, quotes)
    final_eq = curve[-1][1]
    return {
        "curve": curve, "final_equity": final_eq, "store": store, "engine": eng,
        "trades": store.get("trades", []), "fees": store.get("fees_paid", 0.0),
        "spread_slippage": store.get("spread_slippage_cost", 0.0),
        "fills": store.fills(), "universe_last": universe, "excluded_last": excluded,
        "start_ts": timeline[start], "end_ts": timeline[end - 1] + bar_ms,
        "halted": eng.risk.halted, "halt_reason": store.get("halt_reason"),
        "decisions": eng.decisions, "initial": cfg["capital"]["initial_eur"],
        "start_index": start, "end_index": end,
    }


def buy_and_hold(cfg: dict, candles: dict, meta: dict, symbols: list[str], start_ts: int, end_ts: int) -> float:
    """Référence : achat à parts égales au début, valeur nette de sortie à la fin."""
    initial = cfg["capital"]["initial_eur"]
    fee = cfg["exchange"]["fees"]["taker"]
    slip = cfg["costs"]["slippage_pct"]
    if not symbols:
        return initial
    alloc = initial / len(symbols)
    total = 0.0
    for s in symbols:
        cs = [c for c in candles[s] if start_ts <= c.ts < end_ts]
        if not cs:
            total += alloc
            continue
        sp = meta.get(s, {}).get("spread_pct") or spread_for(cfg, s)
        buy_px = cs[0].open * (1 + sp / 2) * (1 + slip)
        qty = alloc / (buy_px * (1 + fee))
        sell_px = cs[-1].close * (1 - sp / 2) * (1 - slip)
        total += qty * sell_px * (1 - fee)
    return total


def metrics(res: dict, cfg: dict) -> dict:
    initial = res["initial"]
    eqs = [e for _, e in res["curve"]]
    peak, mdd = eqs[0], 0.0
    for e in eqs:
        peak = max(peak, e)
        mdd = min(mdd, e / peak - 1)
    rets = [eqs[i] / eqs[i - 1] - 1 for i in range(1, len(eqs))]
    bars_year = 365 * 1440 / timeframe_minutes(cfg)
    sharpe = None
    if len(rets) > 10 and statistics.pstdev(rets) > 0:
        sharpe = statistics.mean(rets) / statistics.pstdev(rets) * math.sqrt(bars_year)
    trades = res["trades"]
    tr = [t["ret"] for t in trades]
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trades if t["pnl"] <= 0]
    traded = sum(f.qty * f.price for f in res["fills"])
    avg_eq = statistics.mean(eqs) if eqs else initial
    ci = bootstrap_ci(tr) if len(tr) >= 5 else None
    days = (res["end_ts"] - res["start_ts"]) / 86_400_000
    return {
        "days": round(days, 1),
        "final_equity": round(res["final_equity"], 2),
        "net_return_pct": round((res["final_equity"] / initial - 1) * 100, 2),
        "max_drawdown_pct": round(mdd * 100, 2),
        "sharpe_annualized": round(sharpe, 2) if sharpe is not None else None,
        "trades": len(trades),
        "win_rate_pct": round(100 * len(wins) / len(trades), 1) if trades else None,
        "avg_trade_ret_pct": round(100 * statistics.mean(tr), 2) if tr else None,
        "profit_factor": round(sum(wins) / sum(losses), 2) if losses and sum(losses) > 0 else None,
        "fees_eur": round(res["fees"], 2),
        "spread_slippage_eur": round(res["spread_slippage"], 2),
        "turnover_x": round(traded / avg_eq, 1) if avg_eq else None,
        "avg_trade_ret_ci90_pct": [round(100 * ci[0], 2), round(100 * ci[1], 2)] if ci else None,
        "halted": res["halted"],
    }


def bootstrap_ci(values: list[float], n: int = 2000, seed: int = 7) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(n))
    return means[int(0.05 * n)], means[int(0.95 * n) - 1]


def evaluate(cfg: dict, candles: dict, meta: dict, start: int = 0, end: int | None = None,
             base_dir: str | Path = ".") -> dict:
    res = run_backtest(cfg, candles, meta, start, end, base_dir)
    m = metrics(res, cfg)
    reg = cfg["strategy"]["regime_symbol"]
    first_universe = select_universe(
        {s: build_features(s, c, cfg) for s, c in candles.items()},
        {s: next((i for i, c in enumerate(cs) if c.ts == res["start_ts"]), None) for s, cs in candles.items()},
        meta, cfg, cfg["capital"]["initial_eur"])[0]
    bench = {
        "cash_only": cfg["capital"]["initial_eur"],
        "buy_hold_btc": round(buy_and_hold(cfg, candles, meta, [reg], res["start_ts"], res["end_ts"]), 2),
        "buy_hold_equal_weight": round(buy_and_hold(cfg, candles, meta, first_universe[:5],
                                                    res["start_ts"], res["end_ts"]), 2),
    }
    return {"metrics": m, "benchmarks": bench, "result": res}


def walk_forward(cfg: dict, candles: dict, meta: dict, folds: int = 4, base_dir: str | Path = ".") -> list[dict]:
    timeline_len = max(len(c) for c in candles.values())
    warm = cfg["universe"]["min_history_bars"]
    usable = timeline_len - warm
    size = usable // folds
    out = []
    for k in range(folds):
        s = warm + k * size
        e = warm + (k + 1) * size if k < folds - 1 else timeline_len
        out.append(evaluate(cfg, candles, meta, s, e, base_dir))
    return out
