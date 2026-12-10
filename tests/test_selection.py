"""Sélecteur des trades les plus sûrs : borne de Wilson, trajectoire, filtre d'apprentissage, comptabilité."""
from cryptobot.court_terme import Serie, features
from cryptobot.selection import Regles, apprendre, trader, trajectoire, wilson_bas

H = 3_600_000


def make(sym, closes):
    n = len(closes)
    ts = [i * H for i in range(n)]
    o = [closes[0]] + closes[:-1]
    h = [max(a, b) * 1.001 for a, b in zip(o, closes)]
    lo = [min(a, b) * 0.999 for a, b in zip(o, closes)]
    return Serie(sym, ts, o, h, lo, closes, [1e7] * n, {t: i for i, t in enumerate(ts)})


def base(n=420):
    return [100 * (1 + 0.002 * ((i % 7) - 3)) for i in range(n)]


def test_wilson_lower_than_rate_and_grows_with_n():
    assert wilson_bas(6, 10) < 0.6
    assert wilson_bas(60, 100) > wilson_bas(6, 10)
    assert wilson_bas(0, 0) == 0.0


def test_trajectory_stop_caps_loss_and_rise_pays():
    closes = base()
    closes[301:] = [c * 0.5 for c in closes[301:]]          # krach de 50 % après l'entrée
    s = make("AAA", closes)
    f = features(s)
    tr = trajectoire(s, f, {"i": 299, "sens": "long"}, Regles())
    assert tr is not None
    for h, ret, motif in tr["par_duree"].values():
        assert ret > -0.20                                    # plafond 15 % + frais, jamais −50 %
    up = base()
    up[300:] = [up[299] * (1 + 0.004 * k) for k in range(1, len(up) - 299)]
    s2 = make("BBB", up)
    tr2 = trajectoire(s2, features(s2), {"i": 299, "sens": "long"}, Regles())
    assert tr2["par_duree"][72][1] > 0.10
    tr3 = trajectoire(s2, features(s2), {"i": 299, "sens": "short"}, Regles())
    assert all(v[1] < 0 for v in tr3["par_duree"].values())   # la baisse perd quand ça monte


def test_learning_rejects_categories_below_threshold():
    up = base()
    up[300:] = [up[299] * (1 + 0.004 * k) for k in range(1, len(up) - 299)]
    s = make("BBB", up)
    f = features(s)
    bon = [{"sym": "BBB", "i": 299, "sens": "long", "cat": ("X",)}] * 40
    mauvais = [{"sym": "BBB", "i": 299, "sens": "short", "cat": ("Y",)}] * 40
    peu = [{"sym": "BBB", "i": 299, "sens": "long", "cat": ("Z",)}] * 5
    r = apprendre({"BBB": s}, {"BBB": f}, bon + mauvais + peu, Regles())
    assert ("X",) in r["retenues"] and ("Y",) not in r["retenues"] and ("Z",) not in r["retenues"]


def test_portfolio_accounting_matches_trade_return():
    up = base()
    up[300:] = [up[299] * (1 + 0.002 * k) for k in range(1, len(up) - 299)]
    s = make("BBB", up)
    f = features(s)
    ev = {"sym": "BBB", "i": 299, "t": 299 * H, "sens": "long", "cat": ("X",)}
    ret = {("X",): {"duree_h": 24, "wilson_bas": 0.7}}
    r = trader({"BBB": s}, {"BBB": f}, [ev], ret, Regles(), 290 * H, 400 * H)
    assert len(r["trades"]) == 1
    t = r["trades"][0]
    attendu = trajectoire(s, f, ev, Regles(), durees=(24,))["par_duree"][24][1]
    assert abs(t["exit_value"] - t["stake"] - t["pnl"]) < 1e-9
    notion = t["stake"] / (1 + 0.0002)                      # mise = montant placé + frais d'entrée (maker)
    assert abs(t["pnl"] - notion * attendu) < 1e-9          # gain = montant placé × rendement net
    assert abs(r["final"] - (100 + t["pnl"])) < 1e-6
