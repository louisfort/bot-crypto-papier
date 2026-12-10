"""Laboratoire « court terme » : trades de 4 à 24 h, à la hausse ET à la baisse.

SIMULATION UNIQUEMENT. Ce module ne passe aucun ordre. Il sert à mesurer, sur des
prix réels, ce que donneraient des trades de 4 à 24 h sur un large éventail de
cryptos, y compris les paris à la baisse (vente à découvert).

Points clés du modèle :
  * Vente à découvert = contrats perpétuels (dérivés). En France, depuis la position
    de l'AMF de décembre 2026, ils suivent les règles des CFD pour les particuliers
    (levier limité, protection du solde négatif). Ici : levier 1 (aucun effet de
    levier), donc une position ne peut pas perdre plus que sa mise, hors trou de prix.
  * Deux structures de coûts : « spot » (achat réel, frais 0,40 %, hausse seulement)
    et « perp » (contrat perpétuel, frais supposés 0,05 % + financement 0,01 %/8 h).
    Les frais perp sont une HYPOTHÈSE prudente à vérifier chez la plateforme choisie.
  * Décision à la clôture d'une bougie de 1 h, entrée à l'ouverture suivante ;
    stops testés sur le plus haut / plus bas de chaque bougie (trou de prix = pire prix).
  * Durée : aucune sortie « de stratégie » avant 4 h ; sortie forcée à 24 h.
    Les stops de protection, eux, s'appliquent dès la première heure.
  * Pas d'objectif de gain plafonné : le stop suiveur laisse courir un trade gagnant
    jusqu'à 24 h, ce qui autorise des gains supérieurs à 15 % s'ils se produisent.
"""
from __future__ import annotations

import csv
import statistics
from dataclasses import dataclass, field
from pathlib import Path

MAJEURS = {"BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "DOT", "LTC", "BCH", "TRX"}
H = 3_600_000


@dataclass
class Serie:
    sym: str
    ts: list
    o: list
    h: list
    l: list
    c: list
    qv: list
    idx: dict = field(default_factory=dict)


def load_binance_dir(d: str | Path) -> dict[str, Serie]:
    out = {}
    for p in sorted(Path(d).glob("*.csv")):
        ts, o, h, l, c, qv = [], [], [], [], [], []
        with p.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ts.append(int(r["ts"])); o.append(float(r["open"])); h.append(float(r["high"]))
                l.append(float(r["low"])); c.append(float(r["close"])); qv.append(float(r["quote_volume"]))
        sym = p.stem.split("-")[0]
        out[sym] = Serie(sym, ts, o, h, l, c, qv, {t: i for i, t in enumerate(ts)})
    return out


@dataclass
class Params:
    methode: str = "impulsion"        # impulsion | contre | mixte (les deux)
    univers: str = "tous"             # tous | majeurs
    marche: str = "perp"              # spot (hausse seule) | perp (hausse et/ou baisse)
    sens: str = "les_deux"            # hausse | les_deux
    risque_pct: float = 0.03          # perte visée si le stop est touché, en % du compte
    taille_max_pct: float = 0.30
    positions_max: int = 5
    stop_atr: float = 1.5
    suiveur_atr: float = 2.0
    stop_securite: float = 0.15
    duree_min_h: int = 4
    duree_max_h: int = 24
    volume_min_jour: float = 1_000_000.0  # en USDT
    pic_volume: float = 3.0
    ecart_sigma: float = 3.0
    ordre_min: float = 10.0
    arret_pct: float = 0.50
    entree_limite: bool = False       # entrée par ordre à prix fixé (tarif maker), annulé s'il n'est pas exécuté en 1 h
    filtre_direction: bool = False    # BTC au-dessus de sa moyenne 7 j : hausses seulement ; en dessous : baisses seulement
    # --- réglages « taux de réussite » (tous désactivés par défaut) ---
    objectif_r: float | None = None   # prise de bénéfice à R × la distance du stop initial (ordre à prix fixé, après 4 h)
    securiser_r: float | None = None  # dès +R × distance atteint, le stop remonte au prix d'entrée + frais
    confirmation: bool = False        # la tendance propre de la crypto (moyenne 24 h vs 7 j) doit aller dans le même sens
    trades_max_jour: int | None = None
    pause_crypto_h: int = 0           # délai avant de retrader la même crypto après une sortie
    # --- mode « fusée » (test ultra court et agressif) ---
    objectif_pct: float | None = None  # prise de bénéfice à +X % du prix d'entrée (remplace objectif_r)
    stop_pct: float | None = None      # stop fixe à −X % (remplace le stop en ATR)
    hausse_min_1h: float = 0.05        # fusée : bougie de 1 h d'au moins +5 %

    @classmethod
    def fusee(cls, **kw) -> "Params":
        """TEST : trades ultra courts (≤ 4 h) sur les pics de hausse, visant +60 %."""
        base = dict(methode="fusee", univers="tous", marche="perp", sens="hausse", risque_pct=0.03,
                    taille_max_pct=0.50, positions_max=2, duree_min_h=0, duree_max_h=4, pic_volume=10.0,
                    objectif_pct=0.60, stop_pct=0.08, suiveur_atr=99.0, volume_min_jour=500_000.0)
        base.update(kw)
        return cls(**base)

    @classmethod
    def gros_gains(cls, **kw) -> "Params":
        """G2, déclaré avant test le 10/12/2026 : moins de gagnants, plus gros gains. Cassure avec pic de volume ×8,
        tendance et BTC dans le même sens, pas d'objectif, stop suiveur large (8 ATR), jusqu'à 1 semaine."""
        base = dict(methode="impulsion", confirmation=True, pic_volume=8.0, suiveur_atr=8.0, duree_max_h=168,
                    positions_max=3)
        base.update(kw)
        return cls.ameliore(**base)

    @classmethod
    def selectif(cls, **kw) -> "Params":
        """Réglage « moins de trades, plus de gagnants » : réglage amélioré + objectifs, sécurisation, filtres."""
        base = dict(methode="impulsion", confirmation=True, trades_max_jour=1, pause_crypto_h=24,
                    pic_volume=8.0, objectif_r=0.8, securiser_r=0.5)
        base.update(kw)
        return cls.ameliore(**base)

    @classmethod
    def ameliore(cls, **kw) -> "Params":
        """Réglage « amélioré » (décidé AVANT les tests, pas optimisé) : pistes 1 à 5."""
        base = dict(methode="mixte", risque_pct=0.015, positions_max=2, pic_volume=5.0, stop_atr=3.0,
                    suiveur_atr=4.0, entree_limite=True, filtre_direction=True)
        base.update(kw)
        return cls(**base)

    def couts(self, sym: str) -> dict:
        maj = sym in MAJEURS
        if self.marche == "spot":
            return {"frais": 0.004, "maker": 0.003, "demi_spread": 0.0005 if maj else 0.0015, "glissement": 0.001,
                    "financement_8h": 0.0}
        return {"frais": 0.0005, "maker": 0.0002, "demi_spread": 0.0002 if maj else 0.001, "glissement": 0.0005,
                "financement_8h": 0.0001}


def _atr(s: Serie, n: int = 14) -> list:
    out, val, prev, buf = [None] * len(s.c), None, None, []
    for i in range(len(s.c)):
        tr = s.h[i] - s.l[i] if prev is None else max(s.h[i] - s.l[i], abs(s.h[i] - prev), abs(s.l[i] - prev))
        prev = s.c[i]
        if val is None:
            buf.append(tr)
            if len(buf) == n:
                val = sum(buf) / n
                out[i] = val
        else:
            val = (val * (n - 1) + tr) / n
            out[i] = val
    return out


def features(s: Serie) -> dict:
    n = len(s.c)
    f = {"atr": _atr(s), "hh": [None] * n, "ll": [None] * n, "vavg": [None] * n, "r4": [None] * n,
         "sig4": [None] * n, "sma24": [None] * n, "liq": [None] * n, "sma168": [None] * n}
    for i in range(24, n):
        f["hh"][i] = max(s.h[i - 24:i])
        f["ll"][i] = min(s.l[i - 24:i])
        f["vavg"][i] = sum(s.qv[i - 24:i]) / 24
        f["sma24"][i] = sum(s.c[i - 23:i + 1]) / 24
    for i in range(4, n):
        f["r4"][i] = s.c[i] / s.c[i - 4] - 1
    run = 0.0
    for i in range(n):
        run += s.c[i]
        if i >= 168:
            run -= s.c[i - 168]
        if i >= 167:
            f["sma168"][i] = run / 168
    for i in range(172, n):
        w = [x for x in f["r4"][i - 168:i] if x is not None]
        f["sig4"][i] = statistics.pstdev(w) if len(w) > 20 else None
        f["liq"][i] = sum(s.qv[i - 168:i]) / 7
    return f


def signal(p: Params, s: Serie, f: dict, i: int, direction: str | None = None) -> tuple[str, float, str] | None:
    """Renvoie (sens, force, méthode) ou None. sens = 'long' (hausse) ou 'short' (baisse).

    direction : si fournie ('long' ou 'short'), seuls les signaux dans ce sens sont gardés."""
    if f["liq"][i] is None or f["liq"][i] < p.volume_min_jour or f["atr"][i] is None:
        return None
    if p.univers == "majeurs" and s.sym not in MAJEURS:
        return None
    short_ok = p.marche == "perp" and p.sens == "les_deux"
    long_ok = direction in (None, "long")
    short_ok = short_ok and direction in (None, "short")
    if p.confirmation:
        a, b = f["sma24"][i], f["sma168"][i]
        if a is None or b is None:
            return None
        long_ok = long_ok and a > b
        short_ok = short_ok and a < b
    c = s.c[i]
    if p.methode == "fusee":
        va = f["vavg"][i]
        rng = s.h[i] - s.l[i]
        if long_ok and va and s.qv[i] >= p.pic_volume * va and c / s.o[i] - 1 >= p.hausse_min_1h \
                and rng > 0 and c >= s.h[i] - 0.25 * rng:
            return "long", (c / s.o[i] - 1) * s.qv[i] / va, "fusee"
        return None
    if p.methode in ("impulsion", "mixte"):
        va = f["vavg"][i]
        if va and va > 0 and s.qv[i] >= p.pic_volume * va:
            if long_ok and c > f["hh"][i] and c > s.o[i]:
                return "long", s.qv[i] / va, "impulsion"
            if short_ok and c < f["ll"][i] and c < s.o[i]:
                return "short", s.qv[i] / va, "impulsion"
    if p.methode in ("contre", "mixte"):
        r4, sg = f["r4"][i], f["sig4"][i]
        if r4 is None or not sg:
            return None
        if long_ok and r4 < -p.ecart_sigma * sg:
            return "long", -r4 / sg, "contre"
        if short_ok and r4 > p.ecart_sigma * sg:
            return "short", r4 / sg, "contre"
    return None


@dataclass
class Pos:
    tid: int
    sym: str
    sens: str
    qty: float
    entree: float
    t_entree: int
    i_entree: int
    mise: float          # notionnel + frais d'entrée (argent immobilisé)
    frais: float
    stop: float
    meilleur: float
    atr: float
    financement: float = 0.0
    meth: str = "impulsion"
    r: float = 0.0               # distance du stop initial, en prix


def simulate(series: dict[str, Serie], p: Params, start_ts: int, end_ts: int, capital: float = 100.0,
             feats: dict | None = None, snapshot_every_h: int = 4, veto=None) -> dict:
    """veto(sym, t_ms, sens) -> raison ou None : règle fixe issue de l'actualité (ex. pas d'achat après une
    annonce de retrait). Appelée seulement au moment d'ouvrir ; ne ferme jamais une position."""
    feats = feats or {k: features(v) for k, v in series.items()}
    timeline = sorted({t for s in series.values() for t in s.ts if start_ts <= t < end_ts})
    cash, pos, trades, curve, snaps, pending = capital, {}, [], [], [], []
    tid, halted = 0, False
    stats = {"ordres_non_executes": 0}
    btc = series.get("BTC")
    btc_sma = {}
    if p.filtre_direction and btc:
        for i in range(168, len(btc.c)):
            btc_sma[btc.ts[i]] = sum(btc.c[i - 167:i + 1]) / 168

    def mtm(sym: str, ps: Pos, px: float) -> float:
        k = p.couts(sym)
        out = k["frais"] + k["demi_spread"] + k["glissement"]
        if ps.sens == "long":
            return ps.qty * px * (1 - out)
        return ps.mise - ps.frais + ps.qty * (ps.entree - px) - ps.qty * px * out - ps.financement

    derniere_sortie: dict = {}
    entrees_jour: dict = {}

    def close(sym: str, ps: Pos, px_brut: float, t: int, motif: str, maker: bool = False):
        nonlocal cash
        k = p.couts(sym)
        adj = 0.0 if maker else k["demi_spread"] + k["glissement"]
        px = px_brut * (1 - adj) if ps.sens == "long" else px_brut * (1 + adj)
        fee = ps.qty * px * (k["maker"] if maker else k["frais"])
        derniere_sortie[sym] = t
        if ps.sens == "long":
            valeur = ps.qty * px - fee
        else:
            valeur = ps.mise - ps.frais + ps.qty * (ps.entree - px) - fee - ps.financement
        valeur = max(valeur, 0.0)          # levier 1 + protection du solde négatif
        cash += valeur
        pnl = valeur - ps.mise
        trades.append({"id": ps.tid, "symbol": f"{sym}", "side": ps.sens, "entry_ts": ps.t_entree, "exit_ts": t,
                       "entry_price": ps.entree, "exit_price": px, "qty": ps.qty, "stake": ps.mise,
                       "exit_value": valeur, "exit_fee": fee, "pnl": pnl, "ret": pnl / ps.mise, "reason": motif})
        del pos[sym]

    for t in timeline:
        # 1) exécuter les entrées décidées à la bougie précédente (ouverture)
        for sym, sens, force, meth, limite in pending:
            s, f = series[sym], feats[sym]
            i = s.idx.get(t)
            if i is None or sym in pos or len(pos) >= p.positions_max or halted:
                continue
            jour = t // 86_400_000
            if p.trades_max_jour is not None and entrees_jour.get(jour, 0) >= p.trades_max_jour:
                continue
            k = p.couts(sym)
            if p.entree_limite:
                # ordre à prix fixé = clôture de la bougie de décision ; exécuté seulement si le prix y revient
                touche = s.l[i] <= limite if sens == "long" else s.h[i] >= limite
                if not touche:
                    stats["ordres_non_executes"] += 1
                    continue
                entree, taux = limite, k["maker"]
            else:
                adj = k["demi_spread"] + k["glissement"]
                entree = s.o[i] * (1 + adj) if sens == "long" else s.o[i] * (1 - adj)
                taux = k["frais"]
            a = f["atr"][i - 1]
            dist = min(p.stop_pct if p.stop_pct else p.stop_atr * a / entree, p.stop_securite)
            if dist <= 0:
                continue
            eq = cash + sum(mtm(x, q, series[x].c[series[x].idx[t] - 1]) for x, q in pos.items()
                            if series[x].idx.get(t))
            notion = min(p.risque_pct * eq / dist, p.taille_max_pct * eq, cash / (1 + taux))
            if notion < p.ordre_min:
                continue
            fee = notion * taux
            tid += 1
            stop = entree * (1 - dist) if sens == "long" else entree * (1 + dist)
            ps = Pos(tid, sym, sens, notion / entree, entree, t, i, notion + fee, fee, stop, entree, a, meth=meth,
                     r=abs(entree - stop))
            entrees_jour[jour] = entrees_jour.get(jour, 0) + 1
            cash -= ps.mise
            pos[sym] = ps
        pending = []
        # 2) gestion des positions pendant la bougie
        for sym, ps in list(pos.items()):
            s = series[sym]
            i = s.idx.get(t)
            if i is None:
                continue
            held = i - ps.i_entree + 1
            k = p.couts(sym)
            if held > 1 and (held - 1) % 8 == 0:
                ps.financement += ps.qty * s.c[i] * k["financement_8h"]
            secu = ps.entree * (1 - p.stop_securite) if ps.sens == "long" else ps.entree * (1 + p.stop_securite)
            # objectif de gain : ordre à prix fixé posé à partir de la 4e heure (stop prioritaire si les deux sont touchés)
            if (p.objectif_r or p.objectif_pct) and held >= p.duree_min_h and ps.r > 0:
                ecart = ps.entree * p.objectif_pct if p.objectif_pct else p.objectif_r * ps.r
                cible = ps.entree + ecart if ps.sens == "long" else ps.entree - ecart
                stop_touche = s.l[i] <= max(ps.stop, secu) if ps.sens == "long" else s.h[i] >= min(ps.stop, secu)
                cible_touchee = s.h[i] >= cible if ps.sens == "long" else s.l[i] <= cible
                if cible_touchee and not stop_touche:
                    px = max(s.o[i], cible) if ps.sens == "long" else min(s.o[i], cible)
                    close(sym, ps, px, t + H // 2, "objectif", maker=True)
                    continue
            if ps.sens == "long":
                stop = max(ps.stop, secu)
                if s.l[i] <= stop:
                    close(sym, ps, min(s.o[i], stop) if held > 1 else stop, t + H // 2,
                          "stop_securite" if stop == secu and ps.stop < secu else "stop")
                    continue
                ps.meilleur = max(ps.meilleur, s.h[i])
                ps.stop = max(ps.stop, ps.meilleur - p.suiveur_atr * ps.atr)
                if p.securiser_r and ps.meilleur >= ps.entree + p.securiser_r * ps.r:
                    ps.stop = max(ps.stop, ps.entree * (1 + 2 * (k["frais"] + k["demi_spread"] + k["glissement"])))
            else:
                stop = min(ps.stop, secu)
                if s.h[i] >= stop:
                    close(sym, ps, max(s.o[i], stop) if held > 1 else stop, t + H // 2,
                          "stop_securite" if stop == secu and ps.stop > secu else "stop")
                    continue
                ps.meilleur = min(ps.meilleur, s.l[i])
                ps.stop = min(ps.stop, ps.meilleur + p.suiveur_atr * ps.atr)
                if p.securiser_r and ps.meilleur <= ps.entree - p.securiser_r * ps.r:
                    ps.stop = min(ps.stop, ps.entree * (1 - 2 * (k["frais"] + k["demi_spread"] + k["glissement"])))
            if held >= p.duree_max_h:
                close(sym, ps, s.c[i], t + H, "duree_24h" if p.duree_max_h == 24 else "duree_max")
            elif held >= p.duree_min_h and ps.meth == "contre":
                m = feats[sym]["sma24"][i]
                if m and ((ps.sens == "long" and s.c[i] >= m) or (ps.sens == "short" and s.c[i] <= m)):
                    close(sym, ps, s.c[i], t + H, "retour_moyenne")
        # 3) valeur du compte, seuil d'arrêt, relevés
        eq = cash + sum(mtm(x, q, series[x].c[series[x].idx[t]]) for x, q in pos.items() if series[x].idx.get(t) is not None)
        curve.append((t + H, eq))
        if eq <= p.arret_pct * capital:
            halted = True
        if (t + H - start_ts) % (snapshot_every_h * H) == 0:
            snaps.append({"ts": t + H, "equity": eq, "cash": cash, "invested": eq - cash, "contrib": capital,
                          "fees": sum(tr["exit_fee"] for tr in trades) + sum(q.frais for q in pos.values()),
                          "n_pos": len(pos), "state": "HALTED" if halted else "ACTIVE",
                          "duree": "4-24 h", "risque": f"{p.risque_pct:.0%}",
                          "positions": [{"id": q.tid, "symbol": f"{x} ({'hausse' if q.sens == 'long' else 'baisse'})",
                                         "entry_ts": q.t_entree, "entry_price": q.entree, "stake": q.mise,
                                         "value": mtm(x, q, series[x].c[series[x].idx[t]]),
                                         "bid": series[x].c[series[x].idx[t]], "stop": q.stop}
                                        for x, q in pos.items() if series[x].idx.get(t) is not None]})
        # 4) nouveaux signaux à la clôture
        if not halted:
            direction = None
            if p.filtre_direction:
                bi = btc.idx.get(t) if btc else None
                m = btc_sma.get(t)
                if bi is None or m is None:
                    direction = "aucun"
                else:
                    direction = "long" if btc.c[bi] > m else "short"
            cands = []
            for sym, s in series.items():
                i = s.idx.get(t)
                if i is None or sym in pos or i < 200 or direction == "aucun":
                    continue
                if p.pause_crypto_h and t - derniere_sortie.get(sym, -10**15) < p.pause_crypto_h * H:
                    continue
                sig = signal(p, s, feats[sym], i, direction)
                if sig and veto and veto(sym, t + H, sig[0]):
                    stats["veto_actualite"] = stats.get("veto_actualite", 0) + 1
                    continue
                if sig:
                    cands.append((sig[1], sym, sig[0], sig[2], s.c[i]))
            cands.sort(reverse=True)
            pending = [(sym, sens, force, meth, lim) for force, sym, sens, meth, lim in
                       cands[: max(0, p.positions_max - len(pos))]]
    # positions encore ouvertes : valorisées à la dernière clôture (non vendues)
    return {"trades": trades, "curve": curve, "snapshots": snaps, "final": curve[-1][1] if curve else capital,
            "open": pos, "capital": capital, "stats": stats}


def resume(res: dict) -> dict:
    tr = res["trades"]
    eqs = [e for _, e in res["curve"]] or [res["capital"]]
    peak, mdd = eqs[0], 0.0
    for e in eqs:
        peak = max(peak, e)
        mdd = min(mdd, e / peak - 1)
    weeks, t0, e0 = [], res["curve"][0][0] if res["curve"] else 0, res["capital"]
    for ts, e in res["curve"]:
        if ts - t0 >= 7 * 24 * H:
            weeks.append(e / e0 - 1)
            t0, e0 = ts, e
    rets = [t["ret"] for t in tr]
    return {
        "final": round(res["final"], 2), "trades": len(tr),
        "gagnants_pct": round(100 * sum(r > 0 for r in rets) / len(rets), 1) if rets else None,
        "trades_plus_15pct": sum(r >= 0.15 for r in rets),
        "meilleur_trade_pct": round(100 * max(rets), 1) if rets else None,
        "pire_trade_pct": round(100 * min(rets), 1) if rets else None,
        "baisse_max_pct": round(100 * mdd, 1),
        "trades_baisse": sum(t["side"] == "short" for t in tr),
        "frais_eur": round(sum(t["exit_fee"] for t in tr) + sum(t["stake"] - t["qty"] * t["entry_price"] for t in tr), 2),
        "semaines_gagnantes_pct": round(100 * sum(w > 0 for w in weeks) / len(weeks), 1) if weeks else None,
    }


def to_store(res: dict, store) -> None:
    """Range les résultats dans le format lu par excel.write_recap."""
    store.set("trades", res["trades"])
    store.set("snapshots", res["snapshots"])
