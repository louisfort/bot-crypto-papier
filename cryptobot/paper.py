"""Paper trading (argent fictif) avec état persistant sur disque.

Deux sources :
  * mock   : rejoue un marché synthétique bougie par bougie. Testé.
             Sert à vérifier alertes, reprise après arrêt, journaux, rapports.
  * public : prix réels publics de la plateforme via ccxt, ordres SIMULÉS.
             Écrit mais NON TESTÉ contre la plateforme (pas d'accès réseau
             pendant le développement). Aucune clé API utilisée.
"""
from __future__ import annotations

import time
from pathlib import Path

from .backtest import SimClock, _quote
from .config import timeframe_minutes
from .data import mock
from .engine import Engine
from .state import Store
from .strategy import build_features
from .universe import load_blocklist, select_universe


class WallClock:
    def now_ms(self) -> int:
        return int(time.time() * 1000)


def _startup_checks(eng: Engine) -> None:
    issues = eng.portfolio.reconcile()
    if issues:
        eng.risk.halt(eng.clock.now_ms(), "Incohérence détectée au redémarrage : " + "; ".join(issues), None, eng.broker)


def run_paper_mock(cfg: dict, base_dir: str | Path, steps: int, seed: int = 42, delay: float = 0.0) -> Store:
    store = Store(Path(base_dir) / cfg["storage"]["db_path"])
    seed = store.get("mock_seed", seed)
    store.set("mock_seed", seed)
    candles, meta = mock.generate(n_bars=3000, seed=seed, bar_minutes=timeframe_minutes(cfg))
    features = {s: build_features(s, c, cfg) for s, c in candles.items()}
    timeline = sorted({c.ts for cs in candles.values() for c in cs})
    bar_ms = timeframe_minutes(cfg) * 60_000
    bars_day = max(1, 1440 // timeframe_minutes(cfg))
    cursor = store.get("mock_cursor", cfg["universe"]["min_history_bars"])
    clock = SimClock(timeline[cursor])
    eng = Engine(cfg, store, meta, clock, base_dir=base_dir, start_ts=timeline[cursor])
    _startup_checks(eng)
    blocklist = load_blocklist(Path(base_dir) / cfg["universe"]["blocklist_file"])
    spreads = {s: meta[s]["spread_pct"] for s in candles}
    universe = store.get("mock_universe", [])
    for k in range(cursor, min(cursor + steps, len(timeline))):
        ts = timeline[k]
        clock.ts = ts
        eng.broker.process(ts, lambda s, ts=ts: (_quote(candles[s][features[s].ts_index[ts]].open, spreads[s], True, ts)
                                                 if ts in features[s].ts_index else None), eng.min_order)
        clock.ts = ts + bar_ms
        idx = {s: f.ts_index.get(ts) for s, f in features.items()}
        quotes = {s: _quote(candles[s][i].close, spreads[s], True, ts + bar_ms) for s, i in idx.items() if i is not None}
        if not universe or (k % bars_day == 0):
            universe, _ = select_universe(features, idx, meta, cfg, eng.portfolio.equity(quotes).equity, blocklist)
            store.set("mock_universe", universe)
        eng.on_bar(ts, features, idx, quotes, universe)
        store.set("mock_cursor", k + 1)   # reprise exacte après interruption
        if delay:
            time.sleep(delay)
    return store


def run_paper_public(cfg: dict, base_dir: str | Path, config_path: str | Path) -> None:  # pragma: no cover
    """Paper trading temps réel sans fin programmée (voir semaine.run_live_paper)."""
    from .semaine import run_live_paper
    run_live_paper(cfg, base_dir, config_path, days=None, db_name=Path(cfg["storage"]["db_path"]).name)
