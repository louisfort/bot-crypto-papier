"""Données périmées, actualités, configuration, absence de biais d'anticipation, backtest."""
import pytest

from cryptobot.backtest import SimClock, evaluate, run_backtest
from cryptobot.config import ConfigError, load_config
from cryptobot.data import mock
from cryptobot.engine import Engine
from cryptobot.live import get_live_broker, live_preconditions, LiveBrokerNotAvailable
from cryptobot.models import MarketQuote, Position
from cryptobot.news_gate import NewsGate
from cryptobot.state import Store
from cryptobot.strategy import build_features
from cryptobot.universe import select_universe

T = 1_767_225_600_000


@pytest.fixture(scope="module")
def market():
    return mock.generate(n_bars=1200, seed=3)


def test_stale_regime_blocks_entries(cfg, tmp_path, market):
    candles, meta = market
    feats = {s: build_features(s, c, cfg) for s, c in candles.items()}
    i = 900
    idx = {s: i for s in feats}
    quotes = {s: MarketQuote(c[i].close * 0.999, c[i].close * 1.001, T, True) for s, c in candles.items()}
    quotes["BTC/EUR"].fresh = False
    eng = Engine(cfg, Store(":memory:"), meta, SimClock(T), base_dir=tmp_path, quiet=True)
    eng.on_bar(T, feats, idx, quotes, list(feats))
    assert not [o for o in eng.store.all_orders() if o.side == "buy"]
    assert any("régime BTC périmée" in e["message"] for e in eng.store.events("no_entry"))


def test_stale_position_price_uses_haircut_and_blocks_buys(cfg, tmp_path, market):
    candles, meta = market
    store = Store(":memory:")
    clock = SimClock(T)
    eng = Engine(cfg, store, meta, clock, base_dir=tmp_path, quiet=True)
    eng.portfolio.save(Position("SOL/EUR", 0.2, 150.0, T, 0.1, 140.0, 150.0, 3.0))
    eng.store.set("cash", 70.0)
    eq = eng.portfolio.equity({"SOL/EUR": MarketQuote(149, 151, T, fresh=False)})
    assert eq.uncertain_symbols == ["SOL/EUR"]
    assert eq.conservative_equity < eq.equity
    feats = {s: build_features(s, c, cfg) for s, c in candles.items()}
    quotes = {s: MarketQuote(c[900].close, c[900].close * 1.001, T, True) for s, c in candles.items()}
    quotes["SOL/EUR"].fresh = False
    eng.on_bar(T, feats, {s: 900 for s in feats}, quotes, list(feats))
    assert not [o for o in store.all_orders() if o.side == "buy"]
    # alerte « prix indisponibles » après 30 minutes d'incertitude
    clock.ts += 31 * 60_000
    eng.on_tick(quotes)
    assert any("Prix indisponibles" in t for _, t, _ in eng.alerter.sent)


def test_news_gate(cfg, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "events.csv").write_text(
        "time_utc,impact,label\n2026-01-01T12:00:00Z,high,BCE\n2026-01-02T12:00:00Z,low,mineur\n", encoding="utf-8")
    g = NewsGate(cfg, tmp_path)
    assert g.block_reason(T + 11 * 3_600_000) is not None      # 1 h avant
    assert g.block_reason(T + 36 * 3_600_000) is None          # événement faible ignoré
    g.set_external_risk_off("true")                            # une chaîne n'est pas acceptée
    assert g.block_reason(T) is None
    g.set_external_risk_off(True)
    assert "risk_off" in g.block_reason(T)
    (tmp_path / "PAUSE_NEWS").write_text("")
    assert "manuelle" in g.block_reason(T)


def test_config_ceilings_enforced():
    with pytest.raises(ConfigError):
        load_config(None, {"risk": {"risk_per_trade_pct": 0.10}})
    with pytest.raises(ConfigError):
        load_config(None, {"risk": {"max_positions": 20}})
    with pytest.raises(ConfigError):
        load_config(None, {"risk": {"on_halt": "yolo"}})


def test_live_is_locked(cfg, tmp_path):
    assert len(live_preconditions(cfg, tmp_path)) == 4
    with pytest.raises(LiveBrokerNotAvailable):
        get_live_broker()


def test_no_lookahead_in_features(cfg, market):
    candles, _ = market
    full = build_features("ETH/EUR", candles["ETH/EUR"], cfg)
    cut = build_features("ETH/EUR", candles["ETH/EUR"][:700], cfg)
    for name in ("sma_fast", "sma_slow", "sma_regime", "atr", "prior_high", "vol_eur_24h"):
        assert getattr(full, name)[:700] == getattr(cut, name)


def test_universe_filters(cfg, market):
    candles, meta = market
    feats = {s: build_features(s, c, cfg) for s, c in candles.items()}
    sel, excl = select_universe(feats, {s: 900 for s in feats}, meta, cfg, 100.0)
    assert "USDC/EUR" not in sel and "stablecoin" in excl["USDC/EUR"]
    assert "TINY/EUR" not in sel
    assert "BTC/EUR" in sel and len(sel) <= cfg["universe"]["max_assets"]
    sel2, excl2 = select_universe(feats, {s: 900 for s in feats}, meta, cfg, 100.0, blocklist={"SOL"})
    assert "SOL/EUR" not in sel2 and "blocage" in excl2["SOL/EUR"]


def test_backtest_runs_and_is_deterministic(cfg, tmp_path, market):
    candles, meta = market
    r1 = run_backtest(cfg, candles, meta, base_dir=tmp_path)
    r2 = run_backtest(cfg, candles, meta, base_dir=tmp_path)
    assert r1["final_equity"] == r2["final_equity"]
    assert r1["final_equity"] > 0
    assert r1["engine"].portfolio.reconcile() == []
    ev = evaluate(cfg, candles, meta, base_dir=tmp_path)
    assert ev["benchmarks"]["cash_only"] == 100.0
    # contraintes de risque respectées à chaque achat exécuté
    for f in r1["fills"]:
        if f.side == "buy":
            assert f.qty * f.price <= cfg["risk"]["max_position_pct"] * 200   # borne large (equity ≤ 200 €)
