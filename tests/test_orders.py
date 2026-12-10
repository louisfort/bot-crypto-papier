"""Prévention des doublons, cadence maximale, exécutions partielles, soldes."""
from cryptobot.backtest import SimClock
from cryptobot.engine import Engine
from cryptobot.models import MarketQuote
from cryptobot.orders import make_client_id
from cryptobot.state import Store

T = 1_767_225_600_000


def _engine(cfg, tmp_path, store=None, ts=T):
    clock = SimClock(ts)
    return Engine(cfg, store or Store(":memory:"), {}, clock, base_dir=tmp_path, quiet=True, start_ts=ts), clock


def test_same_decision_twice_is_rejected(cfg, tmp_path):
    eng, _ = _engine(cfg, tmp_path)
    o1, why1 = eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "breakout")
    o2, why2 = eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "breakout")
    assert o1 is not None and o2 is None and "doublon" in why2


def test_duplicate_rejected_after_restart(cfg, tmp_path):
    db = tmp_path / "s.sqlite"
    eng, _ = _engine(cfg, tmp_path, Store(db))
    assert eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "breakout")[0] is not None
    eng.broker.cancel_open()            # même après annulation, la décision reste « consommée »
    eng2, _ = _engine(cfg, tmp_path, Store(db))   # « redémarrage »
    o, why = eng2.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "breakout")
    assert o is None and "doublon" in why


def test_one_open_order_per_symbol(cfg, tmp_path):
    eng, _ = _engine(cfg, tmp_path)
    assert eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "a")[0]
    o, why = eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T + 1, "b")
    assert o is None and "déjà en cours" in why


def test_hourly_buy_rate_limit(cfg, tmp_path):
    eng, clock = _engine(cfg, tmp_path)
    ok = 0
    for k in range(10):
        o, _ = eng.orders.submit(f"S{k}/EUR", "buy", 1, 10, T + k, "x")
        ok += o is not None
    assert ok == cfg["risk"]["max_orders_per_hour"]
    clock.ts += 3_600_001
    assert eng.orders.submit("Z/EUR", "buy", 1, 10, T + 99, "x")[0] is not None


def test_client_id_deterministic():
    assert make_client_id("A/EUR", "buy", 1, "r") == make_client_id("A/EUR", "buy", 1, "r")
    assert make_client_id("A/EUR", "buy", 1, "r") != make_client_id("A/EUR", "buy", 2, "r")


def test_partial_fill_remainder_canceled_and_position_matches(cfg, tmp_path):
    cfg["paper"]["partial_fill_prob"] = 1.0
    eng, clock = _engine(cfg, tmp_path)
    o, _ = eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "x", meta={"stop": 2800, "atr": 50})
    clock.ts += 60_000
    eng.broker.process(clock.ts, lambda s: MarketQuote(2999, 3001, clock.ts), eng.min_order)
    stored = [x for x in eng.store.all_orders() if x.client_id == o.client_id][0]
    assert stored.status == "canceled" and abs(stored.filled_qty - 0.005) < 1e-12
    assert abs(eng.portfolio.positions["ETH/EUR"].qty - 0.005) < 1e-12
    assert eng.portfolio.reconcile() == []


def test_insufficient_balance_reduces_or_rejects(cfg, tmp_path):
    eng, clock = _engine(cfg, tmp_path)
    eng.orders.submit("ETH/EUR", "buy", 1.0, 3000, T, "x")          # 3000 € demandés pour 100 €
    clock.ts += 60_000
    eng.broker.process(clock.ts, lambda s: MarketQuote(2999, 3001, clock.ts), eng.min_order)
    assert eng.portfolio.cash >= 0
    assert eng.portfolio.positions["ETH/EUR"].qty * 3001 < 100
    eng.portfolio.withdraw(clock.ts, eng.portfolio.cash)            # plus de liquidités
    eng.orders.submit("BTC/EUR", "buy", 0.001, 70000, T + 1, "x")
    eng.broker.process(clock.ts, lambda s: MarketQuote(69990, 70010, clock.ts), eng.min_order)
    assert eng.store.all_orders()[-1].status == "rejected"


def test_unfilled_order_canceled_when_no_price(cfg, tmp_path):
    eng, clock = _engine(cfg, tmp_path)
    eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "x")
    clock.ts += 5 * 3_600_000
    eng.broker.process(clock.ts, lambda s: None, eng.min_order)
    assert eng.store.all_orders()[-1].status == "canceled"


def test_reconcile_detects_tampering(cfg, tmp_path):
    eng, clock = _engine(cfg, tmp_path)
    eng.orders.submit("ETH/EUR", "buy", 0.01, 3000, T, "x")
    eng.broker.process(clock.ts, lambda s: MarketQuote(2999, 3001, clock.ts), eng.min_order)
    assert eng.portfolio.reconcile() == []
    eng.store.set("cash", 999.0)
    assert any("liquidités" in i for i in eng.portfolio.reconcile())
