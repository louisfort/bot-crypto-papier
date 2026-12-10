"""Test d'échange sur une semaine (argent fictif) avec récapitulatif Excel toutes les 4 h.

  * source « mock »   : répétition rapide sur marché synthétique (quelques secondes). Testé.
  * source « public » : prix réels de la plateforme en direct, ordres simulés,
                        7 jours en temps réel sur ton PC. Écrit, NON TESTÉ contre la
                        plateforme (pas d'accès réseau pendant le développement).

Plusieurs trades peuvent être ouverts en même temps sur des cryptos différentes
(jusqu'au maximum fixé par le curseur risque). Les curseurs sont relus à chaque
minute en mode public : une modification depuis le panneau s'applique au cycle
suivant (une modification de la durée prend effet à la bougie suivante).
"""
from __future__ import annotations

import time
from pathlib import Path

from .backtest import run_backtest
from .config import apply_in_place, load_config, timeframe_minutes
from .data import mock
from .engine import Engine
from .excel import take_snapshot, write_recap
from .models import MarketQuote
from .state import Store
from .strategy import build_features
from .universe import load_blocklist, select_universe

FOUR_H = 4 * 3_600_000


def run_week_replay(cfg: dict, base_dir: str | Path, candles: dict, meta: dict, days: float = 7,
                    start_index: int | None = None, excel_name: str = "recap_test_semaine_REJOUE.xlsx",
                    db_name: str = "test_semaine_rejoue.sqlite") -> tuple[Store, Path]:
    """Rejoue une semaine bougie par bougie (par défaut : les derniers jours des données)."""
    base = Path(base_dir)
    db = base / "state" / db_name
    if db.exists():
        db.unlink()                      # répétition : on repart de zéro à chaque fois
    tf = timeframe_minutes(cfg)
    n = max(len(c) for c in candles.values())
    steps = int(days * 1440 / tf)
    start = n - steps if start_index is None else start_index
    if start < cfg["universe"]["min_history_bars"]:
        raise ValueError("pas assez d'historique avant la semaine rejouée")
    store = Store(db)
    excel = base / "reports" / excel_name
    t0 = {"ts": None}

    def on_bar_end(eng, ts_close, quotes):
        if t0["ts"] is None:
            t0["ts"] = ts_close - tf * 60_000
        if (ts_close - t0["ts"]) % FOUR_H == 0 or tf >= 240:
            take_snapshot(cfg, store, eng.portfolio, quotes, ts_close, eng.risk.state(ts_close))
            # rejoué : un seul fichier final suffit (en direct, il est réécrit toutes les 4 h)

    res = run_backtest(cfg, candles, meta, start, start + steps, base, quiet=True, store=store, on_bar_end=on_bar_end)
    return res["store"], write_recap(cfg, store, excel)


def run_week_mock(cfg: dict, base_dir: str | Path, days: int = 7, seed: int = 42,
                  start_day: int | None = None) -> tuple[Store, Path]:
    tf = timeframe_minutes(cfg)
    bars_day = 1440 // tf
    warm = cfg["universe"]["min_history_bars"]
    candles, meta = mock.generate(n_bars=warm + (days + 400) * bars_day, seed=seed, bar_minutes=tf)
    start = warm + (start_day if start_day is not None else 120) * bars_day
    return run_week_replay(cfg, base_dir, candles, meta, days, start,
                           "recap_test_semaine_SIMULATION.xlsx", "test_semaine_mock.sqlite")


class WallClock:
    def now_ms(self) -> int:
        return int(time.time() * 1000)


def run_live_paper(cfg: dict, base_dir: str | Path, config_path: str | Path, days: float | None = 7,
                   db_name: str = "test_semaine.sqlite", max_loops: int | None = None) -> Path | None:  # pragma: no cover
    """Boucle temps réel : prix publics, ordres simulés. NON TESTÉE contre la plateforme."""
    from .data.public import fetch_closed_candles, fetch_eur_markets, fetch_quote, make_public_exchange
    base = Path(base_dir)
    ex = make_public_exchange(cfg["exchange"]["id"])
    store = Store(base / "state" / db_name)
    clock = WallClock()
    meta = fetch_eur_markets(ex)
    eng = Engine(cfg, store, meta, clock, base_dir=base, start_ts=clock.now_ms())
    issues = eng.portfolio.reconcile()
    if issues:
        eng.risk.halt(clock.now_ms(), "Incohérence au redémarrage : " + "; ".join(issues), None, eng.broker)
    start = store.get("week_start") or clock.now_ms()
    store.set("week_start", start)
    end = start + int(days * 86_400_000) if days else None
    excel = base / "reports" / "recap_test_semaine.xlsx"
    next_snap = store.get("next_snapshot") or start
    blocklist = load_blocklist(base / cfg["universe"]["blocklist_file"])
    reg = cfg["strategy"]["regime_symbol"]
    reglages_path = base / cfg["reglages"]["fichier"]
    reglages_mtime = reglages_path.stat().st_mtime if reglages_path.exists() else None
    universe: list[str] = store.get("live_universe", []) or []
    last_bar = store.get("last_bar_ts")
    last_meta_day = None
    loops = 0
    eng.alerter.send("INFO", "Test démarré", f"{cfg['reglages'].get('resume', '')} — fin prévue "
                     f"{time.strftime('%d/%m %H:%M', time.localtime(end / 1000)) if end else 'non définie'}")
    while max_loops is None or loops < max_loops:
        loops += 1
        now = clock.now_ms()
        # 1) curseurs modifiés depuis le panneau ?
        m = reglages_path.stat().st_mtime if reglages_path.exists() else None
        if m != reglages_mtime:
            reglages_mtime = m
            try:
                apply_in_place(cfg, load_config(config_path, base_dir=base))
                eng.alerter.send("INFO", "Réglages modifiés", cfg["reglages"].get("resume", ""))
            except Exception as exc:  # noqa: BLE001
                eng.alerter.send("WARNING", "Réglages refusés", str(exc))
        bar_ms = timeframe_minutes(cfg) * 60_000
        max_age = cfg["risk"]["stale_price_max_sec"] * 1000
        # 2) prix du moment
        watch = set(universe) | set(eng.portfolio.positions) | {reg} | {o.symbol for o in store.open_orders()}
        quotes: dict[str, MarketQuote] = {}
        for sym in watch:
            try:
                q = fetch_quote(ex, sym)
                q.fresh = (now - q.ts) <= max_age
                quotes[sym] = q
            except Exception as exc:  # noqa: BLE001
                store.log_event(now, "WARNING", "data", f"{sym}: prix indisponible ({type(exc).__name__})")
        eng.broker.process(now, lambda s: quotes.get(s), eng.min_order)
        # 3) nouvelle bougie clôturée -> décision ; sinon contrôle minute
        closed_bar = (now // bar_ms) * bar_ms - bar_ms
        if closed_bar != last_bar:
            day = now // 86_400_000
            if day != last_meta_day:
                try:
                    meta.update(fetch_eur_markets(ex))
                    last_meta_day = day
                except Exception as exc:  # noqa: BLE001
                    store.log_event(now, "WARNING", "data", f"marchés indisponibles ({type(exc).__name__})")
                candidates = [s for s in meta if meta[s].get("status") == "online"]
            else:
                candidates = list(set(universe))
            features = {}
            need = cfg["universe"]["min_history_bars"] + 10
            for sym in set(candidates) | {reg} | set(eng.portfolio.positions):
                try:
                    cs = fetch_closed_candles(ex, sym, cfg["strategy"]["timeframe"], limit=min(1000, max(300, need)))
                    if cs:
                        features[sym] = build_features(sym, cs, cfg)
                except Exception as exc:  # noqa: BLE001
                    store.log_event(now, "WARNING", "data", f"{sym}: bougies indisponibles ({type(exc).__name__})")
                time.sleep(ex.rateLimit / 1000)
            grace = cfg["risk"]["stale_candle_grace_min"] * 60_000
            idx = {}
            for sym, f in features.items():
                i = f.ts_index.get(closed_bar)
                idx[sym] = i if (i is not None and now - (closed_bar + bar_ms) <= grace + bar_ms) else None
                q = quotes.get(sym)
                if q is not None:
                    meta.setdefault(sym, {})["spread_pct"] = (q.ask - q.bid) / ((q.ask + q.bid) / 2)
            universe, _ = select_universe(features, idx, meta, cfg, eng.portfolio.equity(quotes).equity, blocklist)
            store.set("live_universe", universe)
            # prix des nouveaux actifs de l'univers avant de décider
            for sym in set(universe) - set(quotes):
                try:
                    q = fetch_quote(ex, sym)
                    q.fresh = (now - q.ts) <= max_age
                    quotes[sym] = q
                except Exception:  # noqa: BLE001
                    pass
            eng.on_bar(closed_bar, features, idx, quotes, universe)
            last_bar = closed_bar
            store.set("last_bar_ts", closed_bar)
        else:
            eng.on_tick(quotes)
        # 4) relevé + Excel toutes les 4 h
        if now >= next_snap:
            take_snapshot(cfg, store, eng.portfolio, quotes, now, eng.risk.state(now))
            write_recap(cfg, store, excel)
            next_snap += FOUR_H
            while next_snap <= now:
                next_snap += FOUR_H
            store.set("next_snapshot", next_snap)
        if end and now >= end:
            take_snapshot(cfg, store, eng.portfolio, quotes, now, eng.risk.state(now))
            path = write_recap(cfg, store, excel)
            eng.alerter.send("WARNING", "Test d'une semaine terminé", f"Récapitulatif : {path.name}")
            return path
        time.sleep(cfg["loop"]["poll_seconds"])
    return None

