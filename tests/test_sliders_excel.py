"""Curseurs, stop de sécurité, objectif de gain, récapitulatif Excel, panneau."""
import json

import pytest
from openpyxl import load_workbook

from cryptobot.backtest import SimClock, run_backtest
from cryptobot.config import apply_in_place, load_config
from cryptobot.engine import Engine
from cryptobot.models import Candle, MarketQuote, Position
from cryptobot.presets import DUREE, RISQUE, write_levels
from cryptobot.semaine import run_week_mock
from cryptobot.state import Store
from cryptobot.strategy import Strategy

T = 1_767_225_600_000


def test_all_25_slider_combinations_valid(tmp_path):
    for d in DUREE:
        for r in RISQUE:
            cfg = load_config(None, {"reglages": {"duree": d, "risque": r}}, base_dir=tmp_path)
            assert cfg["risk"]["max_positions"] <= 5 and cfg["risk"]["risk_per_trade_pct"] <= 0.03
            assert cfg["universe"]["min_history_bars"] > cfg["strategy"]["regime_sma"]


def test_sliders_file_and_hot_reload_keep_references(tmp_path):
    cfg = load_config(None, base_dir=tmp_path)
    risk_ref = cfg["risk"]
    write_levels(cfg, 1, 5, tmp_path)
    new = load_config(None, base_dir=tmp_path)
    assert new["strategy"]["timeframe"] == "1h" and new["risk"]["max_positions"] == 5
    apply_in_place(cfg, new)
    assert risk_ref is cfg["risk"] and risk_ref["max_positions"] == 5   # modules voient la nouvelle valeur
    with pytest.raises(ValueError):
        write_levels(cfg, 9, 1, tmp_path)


def test_higher_risk_means_farther_target(tmp_path):
    lo = load_config(None, {"reglages": {"risque": 1}}, base_dir=tmp_path)
    hi = load_config(None, {"reglages": {"risque": 4}}, base_dir=tmp_path)
    assert lo["strategy"]["take_profit_r"] < hi["strategy"]["take_profit_r"]
    assert lo["risk"]["max_position_pct"] < hi["risk"]["max_position_pct"]


def test_initial_stop_never_beyond_safety_stop(cfg):
    s = Strategy(cfg)
    assert s.initial_stop(100.0, 20.0) == pytest.approx(85.0)   # 2 ATR = −40 % -> plafonné à −15 %
    assert s.initial_stop(100.0, 2.0) == pytest.approx(100 - cfg["strategy"]["stop_atr_mult"] * 2)


def test_take_profit_exit(cfg):
    cfg["strategy"]["take_profit_r"] = 2.0
    s = Strategy(cfg)
    pos = Position("X/EUR", 1, 100, T, 0.1, 95, 100, 2.5, initial_stop=95)

    class F:
        close = [110.5]
        sma_slow = [90.0]
    assert s.exit_signal(F, 0, pos) == "take_profit"           # 100 + 2 × 5 = 110


def test_safety_stop_live_tick(cfg, tmp_path):
    store = Store(":memory:")
    clock = SimClock(T)
    eng = Engine(cfg, store, {}, clock, base_dir=tmp_path, quiet=True)
    eng.orders.submit("X/EUR", "buy", 0.2, 100, T, "x", meta={"stop": 95, "atr": 2})
    eng.broker.process(T, lambda s: MarketQuote(99.9, 100.1, T), eng.min_order)
    clock.ts += 60_000
    eng.on_tick({"X/EUR": MarketQuote(88, 88.2, clock.ts)})      # −12 % : on garde
    assert "X/EUR" in eng.portfolio.positions
    clock.ts += 60_000
    eng.on_tick({"X/EUR": MarketQuote(84, 84.2, clock.ts)})      # −16 % : vente immédiate
    assert "X/EUR" not in eng.portfolio.positions
    assert store.get("trades")[-1]["reason"] == "stop_securite"


def test_safety_stop_intrabar_in_backtest(cfg, tmp_path):
    """Une chute de 35 % en cours de bougie est coupée au stop de sécurité, pas à la clôture."""
    from cryptobot.data import mock
    candles, meta = mock.generate(n_bars=700, seed=5)
    store = Store(":memory:")
    hit = {}

    def cb(eng, ts_close, quotes):
        if not hit and eng.portfolio.positions:
            sym, pos = next(iter(eng.portfolio.positions.items()))
            hit["sym"], hit["entry"] = sym, pos.entry_price
            i = next(k for k, c in enumerate(candles[sym]) if c.ts == ts_close)
            c = candles[sym][i]
            candles[sym][i] = Candle(c.ts, c.open, c.high, pos.entry_price * 0.65, c.close, c.volume)
    run_backtest(cfg, candles, meta, base_dir=tmp_path, store=store, on_bar_end=cb)
    if not hit:
        pytest.skip("aucun trade sur ces données")
    t = next(t for t in store.get("trades") if t["symbol"] == hit["sym"])
    assert t["reason"] == "stop_securite"
    assert t["exit_price"] / hit["entry"] - 1 > -0.17          # coupé vers −15 %, pas −35 %


def test_week_mock_writes_excel(cfg, tmp_path):
    store, path = run_week_mock(cfg, tmp_path, days=7, seed=42)
    wb = load_workbook(path)
    assert wb.sheetnames == ["Trades", "Relevés 4h", "Positions par relevé", "Réglages"]
    head = [c.value for c in wb["Trades"][1]]
    assert head[1] == "Crypto" and head[3] == "Mise de départ (€)" and head[8] == "Gain / perte (€)"
    assert wb["Relevés 4h"].max_row == 1 + 7 * 6                 # un relevé toutes les 4 h pendant 7 jours
    n_closed = len(store.get("trades"))
    assert sum(1 for r in wb["Trades"].iter_rows(min_row=2, values_only=True) if r[10] == "Clôturé") == n_closed


def test_panel_handler_writes_levels_only_from_local(cfg, tmp_path):
    import io
    from cryptobot.panel import PORT, make_handler

    H = make_handler(cfg, tmp_path)

    def call(method, path, body=b"", headers=None):
        h = H.__new__(H)
        h.path, h.command = path, method
        h.headers = {"Host": f"127.0.0.1:{PORT}", "Content-Length": str(len(body)), **(headers or {})}
        h.rfile, h.wfile = io.BytesIO(body), io.BytesIO()
        h.request_version = "HTTP/1.1"
        h.send_response = lambda code: setattr(h, "_code", code)
        h.send_header = lambda *a: None
        h.end_headers = lambda: None
        getattr(h, "do_" + method)()
        return h._code, h.wfile.getvalue()

    body = json.dumps({"duree": 2, "risque": 4}).encode()
    code, out = call("POST", "/api/reglages", body)                       # sans l'en-tête : refusé
    assert code == 403
    code, out = call("POST", "/api/reglages", body, {"X-Cryptobot": "1"})
    assert json.loads(out)["ok"] is True
    assert "duree: 2" in (tmp_path / "config" / "reglages.yaml").read_text(encoding="utf-8")
    code, _ = call("GET", "/", headers={"Host": "evil.example"})
    assert code == 403
    code, html = call("GET", "/")
    assert code == 200 and b"Niveau de risque" in html


def test_let_winners_run_keeps_winning_trade_past_max_hold(cfg):
    s = Strategy(cfg)
    cfg["strategy"]["take_profit_r"] = None
    pos = Position("X/EUR", 1, 100, T, 0.1, 95, 100, 2.0, bars_held=999, initial_stop=95)

    class F:
        close = [112.0]
        sma_slow = [100.0]
        ret_7d = [0.1]
    assert s.exit_signal(F, 0, pos) is None                       # +2,4 R : on garde
    pos2 = Position("Y/EUR", 1, 100, T, 0.1, 95, 100, 2.0, bars_held=999, initial_stop=95)

    class G:
        close = [101.0]
        sma_slow = [100.0]
        ret_7d = [0.1]
    assert s.exit_signal(G, 0, pos2) == "time_exit"               # stagnant : durée max appliquée


def test_three_methods_run_on_mock(tmp_path):
    from cryptobot.data import mock
    candles, meta = mock.generate(n_bars=1200, seed=7)
    for mode in ("cassure", "tendance", "retour"):
        cfg = load_config(None, {"strategy": {"mode": mode}, "alerts": {"console": False, "file": None}}, base_dir=tmp_path)
        res = run_backtest(cfg, candles, meta, base_dir=tmp_path)
        assert res["final_equity"] > 0 and res["engine"].portfolio.reconcile() == []


def test_regime_filter_can_be_disabled(tmp_path):
    cfg = load_config(None, {"strategy": {"regime_filter": False}}, base_dir=tmp_path)
    assert cfg["strategy"]["regime_filter"] is False
    with pytest.raises(Exception):
        load_config(None, {"strategy": {"mode": "magie"}}, base_dir=tmp_path)
