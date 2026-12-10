"""Seuil des 50 € : alerte, arrêt des achats, annulation, pause, pas de vente forcée."""
from cryptobot.backtest import SimClock
from cryptobot.config import load_config
from cryptobot.drills import drill_50, _q
from cryptobot.engine import Engine
from cryptobot.state import Store


def test_drill_full_sequence(cfg, tmp_path):
    res = drill_50(cfg, tmp_path, quiet=True)
    tl = res["timeline"]
    assert res["halted"] is True
    assert all(t["state"] == "ACTIVE" for t in tl if t["equity"] > 50)
    first_halt = next(t for t in tl if t["state"] == "HALTED")
    assert first_halt["equity"] <= 50.0
    assert res["pending_buy_status"] == "canceled"          # achat en attente annulé
    assert res["positions_held_when_halted"] == ["AAA/EUR", "BTC/EUR"]  # l'arrêt ne vend rien
    assert res["positions_after_safety_stop"] == []          # mais le stop de sécurité coupe à −20 %
    assert res["new_buy_allowed_after_halt"] is False
    titles = [t for _, t in res["alerts"]]
    assert "Palier 80% franchi" in titles and "Palier 65% franchi" in titles
    assert sum(1 for lvl, _ in res["alerts"] if lvl == "URGENT") == 1
    assert len(res["halt_events"]) == 1
    assert sum(1 for t in titles if t.startswith("Stop de sécurité")) == 2


def test_failed_delivery_is_queued_and_retried(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTOBOT_NTFY_URL", "https://example.invalid/topic")
    calls = {"n": 0, "fail": True}

    def transport(channel, level, title, body):
        calls["n"] += 1
        if calls["fail"]:
            raise ConnectionError("réseau coupé")

    store = Store(":memory:")
    res = drill_50(cfg, tmp_path, store=store, transport=transport, quiet=True)
    assert res["halted"]
    assert len(store.outbox_items()) >= 1   # l'urgence est en file d'attente
    calls["fail"] = False
    from cryptobot.alerts import Alerter
    al = Alerter(cfg, store, lambda: 0, transport=transport, quiet=True)
    assert al.retry_pending() == 0
    assert store.outbox_items() == []
    assert store.get("halted") is True      # l'échec d'envoi n'a jamais levé la pause


def test_on_halt_liquidate_option(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config(None, {"risk": {"on_halt": "liquidate"}, "alerts": {"console": False, "file": None}})
    store = Store(":memory:")
    drill_50(cfg, tmp_path, store=store, quiet=True)
    liq = [o for o in store.all_orders() if o.reason == "halt_liquidate"]
    assert {o.symbol for o in liq} == {"AAA/EUR", "BTC/EUR"}


def test_absolute_mode_and_deposit_not_counted_as_gain(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config(None, {"alerts": {"console": False, "file": None}})
    store = Store(":memory:")
    clock = SimClock(1_767_225_600_000)
    eng = Engine(cfg, store, {}, clock, base_dir=tmp_path, quiet=True, start_ts=clock.ts)
    eng.portfolio.deposit(clock.ts, 100.0)
    eq = eng.on_tick({})
    assert eq.equity == 200.0 and eq.reference_capital == 200.0
    assert eng.risk.halt_threshold(eq) == 100.0       # relatif : 50 % des apports nets
    eng.portfolio.withdraw(clock.ts, 120.0)           # retrait : pas une perte
    eq = eng.on_tick({})
    assert eq.equity == 80.0 and eq.reference_capital == 80.0
    assert not eng.risk.halted


def test_resume_refused_below_threshold_unless_rebase(cfg, tmp_path):
    store = Store(":memory:")
    drill_50(cfg, tmp_path, store=store, quiet=True)
    clock = SimClock(1_800_000_000_000)
    eng = Engine(cfg, store, {}, clock, base_dir=tmp_path, quiet=True)
    quotes = {"AAA/EUR": _q(10.0, clock.ts), "BTC/EUR": _q(7000.0, clock.ts)}
    eq = eng.portfolio.equity(quotes)
    ok, _ = eng.risk.resume(clock.ts, eq)
    assert not ok and eng.risk.halted
    ok, _ = eng.risk.resume(clock.ts, eq, rebase=True)
    assert ok and not eng.risk.halted


def test_kill_switch_file_halts(cfg, tmp_path):
    (tmp_path / "STOP").write_text("x")
    store = Store(":memory:")
    clock = SimClock(1_767_225_600_000)
    eng = Engine(cfg, store, {}, clock, base_dir=tmp_path, quiet=True)
    eng.on_tick({})
    assert eng.risk.halted
    assert "STOP" in store.get("halt_reason")
