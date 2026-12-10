"""Laboratoire 4-24 h : sens hausse/baisse, stops, durée max, coûts."""
from cryptobot.court_terme import Params, Serie, features, resume, simulate

H = 3_600_000


def make(sym, closes, highs=None, lows=None, vol=1e7):
    n = len(closes)
    ts = [i * H for i in range(n)]
    o = [closes[0]] + closes[:-1]
    h = highs or [max(a, b) * 1.001 for a, b in zip(o, closes)]
    lo = lows or [min(a, b) * 0.999 for a, b in zip(o, closes)]
    s = Serie(sym, ts, o, h, lo, closes, [vol] * n, {t: i for i, t in enumerate(ts)})
    return s


def run(series, p, start=210, end=None):
    n = len(next(iter(series.values())).c)
    return simulate(series, p, start * H, (end or n) * H)


def flat_then(sym, after, n=260, spike_at=220, base=100.0):
    closes = [base * (1 + 0.001 * ((i % 7) - 3)) for i in range(spike_at)]
    closes += after
    closes += [closes[-1]] * (n - len(closes))
    s = make(sym, closes)
    s.qv[spike_at] = 1e9              # pic de volume = signal d'impulsion
    return s


class NoCost(Params):
    def couts(self, sym):
        return {"frais": 0, "demi_spread": 0, "glissement": 0, "financement_8h": 0}


def test_short_profits_when_price_falls():
    after = [95.0] + [95 - i * 0.8 for i in range(1, 30)]      # cassure du plus bas puis baisse
    s = flat_then("AAA", after)
    r = run({"AAA": s}, NoCost(methode="impulsion", univers="tous", sens="les_deux", volume_min_jour=0))
    shorts = [t for t in r["trades"] if t["side"] == "short"]
    assert shorts and shorts[0]["pnl"] > 0


def test_spot_never_shorts():
    after = [95.0] + [95 - i * 0.8 for i in range(1, 30)]
    s = flat_then("AAA", after)
    r = run({"AAA": s}, Params(methode="impulsion", univers="tous", marche="spot", sens="les_deux", volume_min_jour=0))
    assert all(t["side"] == "long" for t in r["trades"])


def test_max_24h_and_big_winner_kept():
    after = [101.5] + [101.5 * (1.012 ** i) for i in range(1, 40)]   # +~30 % en 24 h, sans repli
    s = flat_then("BBB", after)
    r = run({"BBB": s}, NoCost(methode="impulsion", univers="tous", volume_min_jour=0))
    t = r["trades"][0]
    assert t["reason"] == "duree_24h"
    assert (t["exit_ts"] - t["entry_ts"]) <= 24 * H
    assert t["ret"] > 0.15                                           # gain > 15 % conservé


def test_gap_through_stop_fills_at_open_and_loss_bounded_by_stake():
    after = [101.5, 101.8, 60.0, 60.0]
    s = flat_then("CCC", after)
    s.o[222], s.h[222], s.l[222] = 60.0, 60.5, 59.5                  # ouverture en trou de prix de −40 %
    r = run({"CCC": s}, Params(methode="impulsion", univers="tous", volume_min_jour=0))
    t = r["trades"][0]
    assert t["reason"].startswith("stop") and t["exit_price"] <= 61
    assert t["exit_value"] >= 0                                       # jamais de solde négatif


def test_summary_counts_big_trades():
    r = {"trades": [{"ret": 0.2, "side": "long", "exit_fee": 0, "stake": 10, "qty": 1, "entry_price": 10},
                    {"ret": -0.05, "side": "short", "exit_fee": 0, "stake": 10, "qty": 1, "entry_price": 10}],
         "curve": [(0, 100), (H, 101)], "final": 101, "capital": 100}
    s = resume(r)
    assert s["trades_plus_15pct"] == 1 and s["trades_baisse"] == 1
    _ = features


def test_limit_entry_cancelled_if_price_never_comes_back():
    after = [101.5] + [101.5 * (1.02 ** i) for i in range(1, 30)]     # file sans jamais revenir
    s = flat_then("DDD", after)
    s.l[221] = s.o[221] * 1.001                                          # la bougie suivante ne revient pas au prix fixé
    p = Params.ameliore(univers="tous", volume_min_jour=0, filtre_direction=False)
    r = run({"DDD": s}, p)
    assert r["stats"]["ordres_non_executes"] >= 1


def test_direction_filter_blocks_longs_when_btc_falls():
    n = 260
    btc = make("BTC", [100 - i * 0.1 for i in range(n)])                # BTC sous sa moyenne 7 j
    after = [101.5] + [101.5 * (1.012 ** i) for i in range(1, 40)]
    s = flat_then("EEE", after, n=n)
    p = Params.ameliore(univers="tous", volume_min_jour=0, entree_limite=False)
    r = run({"BTC": btc, "EEE": s}, p)
    assert all(t["side"] == "short" for t in r["trades"])


def test_take_profit_hit_after_4h_counts_as_win_and_one_trade_per_day():
    after = [101.5] + [101.5 * (1.006 ** i) for i in range(1, 40)]
    s1 = flat_then("FFF", after)
    s2 = flat_then("GGG", after)
    p = Params.selectif(univers="tous", volume_min_jour=0, filtre_direction=False, confirmation=False,
                        entree_limite=False)
    r = run({"FFF": s1, "GGG": s2}, p)
    assert len(r["trades"]) == 1                                         # 1 trade par jour maximum
    t = r["trades"][0]
    assert t["reason"] == "objectif" and t["pnl"] > 0
    assert t["exit_ts"] - t["entry_ts"] >= 3 * H                         # pas de prise de bénéfice avant la 4e heure
