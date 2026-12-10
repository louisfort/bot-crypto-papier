"""Sélecteur des trades « les plus sûrs » : durée de 1 h à 1 semaine selon le gain attendu.

SIMULATION UNIQUEMENT (aucun ordre). Principe, en 3 étapes :

1. CANDIDATS. Chaque heure, sur 66 cryptos, trois familles de signaux, à la hausse
   et à la baisse :
     IMP  impulsion : cassure du plus haut / plus bas 24 h avec pic de volume ;
     REV  retour à la moyenne : mouvement de 4 h anormal (≥ 3 écarts-types), on parie contre ;
     TRD  repli dans une tendance : moyenne 24 h au-dessus de la 7 j, le prix touche la
          moyenne 24 h puis repart (et l'inverse à la baisse).
   Chaque candidat est rangé dans une CATÉGORIE : famille × sens × accord avec le BTC ×
   accord avec la tendance propre de la crypto × intensité du signal.

2. APPRENTISSAGE (période de développement seulement). Pour chaque catégorie et chaque
   durée possible (1, 4, 12, 24, 72, 168 h), on mesure sur le passé le taux de trades
   positifs APRÈS frais et le gain moyen. Une catégorie n'est retenue que si :
     * au moins 30 exemples ;
     * borne basse de l'intervalle de confiance du taux de réussite (Wilson 90 %) ≥ seuil ;
     * gain moyen ≥ 0,5 % par trade après frais (sinon le moindre écart de frais
       efface le gain : vérifié, avec « > 0 » le test perdait 29 %).
   La durée retenue pour la catégorie est celle qui donne le meilleur gain moyen parmi
   les durées qui respectent ces conditions (« la durée dépend du gain potentiel »).

3. TRADING SIMULÉ (période d'évaluation, jamais vue à l'étape 2) : on ne prend que les
   candidats des catégories retenues, avec la durée apprise, sans plafond de trades par
   semaine (seuls la place disponible et le capital limitent).

Sorties de chaque trade : stop initial 3 ATR (jamais plus de 15 %), stop suiveur 4 ATR,
sécurisation au prix d'entrée + frais dès +0,5 R, sortie à la fin de la durée retenue.
Entrée par ordre à prix fixé (prix de clôture du signal), annulé s'il n'est pas touché
dans l'heure suivante.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .court_terme import MAJEURS, Params, Serie

H = 3_600_000
DUREES = (1, 4, 12, 24, 72, 168)


@dataclass
class Regles:
    seuil_wilson: float = 0.55        # borne basse du taux de réussite exigée
    n_min: int = 30
    taux_min: float = 0.60            # taux de réussite mesuré minimum pour une durée
    gain_min: float = 0.005           # gain moyen minimum par trade après frais (0,5 %)
    stop_atr: float = 3.0
    suiveur_atr: float = 4.0
    securiser_r: float = 0.5
    stop_securite: float = 0.15
    risque_pct: float = 0.015
    taille_max_pct: float = 0.30
    positions_max: int = 5
    ordre_min: float = 10.0
    arret_pct: float = 0.50


def couts(sym: str) -> dict:
    return Params(marche="perp").couts(sym)


def wilson_bas(k: int, n: int, z: float = 1.645) -> float:
    if n == 0:
        return 0.0
    ph = k / n
    d = 1 + z * z / n
    c = ph + z * z / (2 * n)
    m = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))
    return (c - m) / d


def btc_direction(series: dict[str, Serie]) -> dict[int, str]:
    b = series.get("BTC")
    out, run = {}, 0.0
    if not b:
        return out
    for i in range(len(b.c)):
        run += b.c[i]
        if i >= 168:
            run -= b.c[i - 168]
        if i >= 167:
            out[b.ts[i]] = "long" if b.c[i] > run / 168 else "short"
    return out


def candidats(series: dict[str, Serie], feats: dict, start: int, end: int, btc_dir: dict,
              volume_min_jour: float = 1_000_000.0) -> list[dict]:
    out = []
    for sym, s in series.items():
        f = feats[sym]
        derniere: dict[str, int] = {}
        for i in range(200, len(s.c) - 1):
            t = s.ts[i]
            if not (start <= t < end):
                continue
            if f["liq"][i] is None or f["liq"][i] < volume_min_jour or f["atr"][i] is None:
                continue
            c, o = s.c[i], s.o[i]
            a24, a168 = f["sma24"][i], f["sma168"][i]
            if a24 is None or a168 is None:
                continue
            trouves = []
            va = f["vavg"][i]
            if va and s.qv[i] >= 5 * va:
                tier = "fort" if s.qv[i] >= 8 * va else "moyen"
                if c > f["hh"][i] and c > o:
                    trouves.append(("IMP", "long", tier))
                elif c < f["ll"][i] and c < o:
                    trouves.append(("IMP", "short", tier))
            r4, sg = f["r4"][i], f["sig4"][i]
            if r4 is not None and sg:
                z = r4 / sg
                if z <= -3:
                    trouves.append(("REV", "long", "fort" if z <= -4 else "moyen"))
                elif z >= 3:
                    trouves.append(("REV", "short", "fort" if z >= 4 else "moyen"))
            if a24 > a168 and s.l[i] <= a24 < c and c > o:
                trouves.append(("TRD", "long", "-"))
            elif a24 < a168 and s.h[i] >= a24 > c and c < o:
                trouves.append(("TRD", "short", "-"))
            for fam, sens, tier in trouves:
                if t - derniere.get(fam + sens, -10**15) < 24 * H:   # un seul candidat par jour et par famille
                    continue
                derniere[fam + sens] = t
                bd = btc_dir.get(t)
                cat = (fam, sens, "BTC_ok" if bd == sens else "BTC_contre",
                       "tendance_ok" if (a24 > a168) == (sens == "long") else "tendance_contre", tier)
                out.append({"sym": sym, "i": i, "t": t, "sens": sens, "cat": cat})
    out.sort(key=lambda e: e["t"])
    return out


def trajectoire(s: Serie, f: dict, ev: dict, regles: Regles, durees=DUREES) -> dict | None:
    """Résultat net (après frais) du trade pour chaque durée. None si l'ordre n'est pas exécuté."""
    i0, sens = ev["i"], ev["sens"]
    j = i0 + 1
    if j >= len(s.c):
        return None
    limite = s.c[i0]
    if (sens == "long" and s.l[j] > limite) or (sens == "short" and s.h[j] < limite):
        return None
    k = couts(s.sym)
    entree = limite
    a = f["atr"][i0]
    dist = min(regles.stop_atr * a / entree, regles.stop_securite)
    r = entree * dist
    stop = entree - r if sens == "long" else entree + r
    meilleur = entree
    sortie_frais = k["frais"] + k["demi_spread"] + k["glissement"]
    be = entree * (1 + 2 * sortie_frais) if sens == "long" else entree * (1 - 2 * sortie_frais)

    def net(px: float, heures: int) -> float:
        brut = (px / entree - 1) if sens == "long" else (1 - px / entree)
        return brut - k["maker"] - sortie_frais - k["financement_8h"] * (heures // 8)

    res, arret = {}, None
    hmax = max(durees)
    for h in range(1, hmax + 1):
        jj = j + h - 1
        if jj >= len(s.c):
            break
        if sens == "long":
            if s.l[jj] <= stop:
                px = min(s.o[jj], stop) if h > 1 else stop
                arret = (h, net(px, h), "stop")
                break
            meilleur = max(meilleur, s.h[jj])
            stop = max(stop, meilleur - regles.suiveur_atr * a)
            if meilleur >= entree + regles.securiser_r * r:
                stop = max(stop, be)
        else:
            if s.h[jj] >= stop:
                px = max(s.o[jj], stop) if h > 1 else stop
                arret = (h, net(px, h), "stop")
                break
            meilleur = min(meilleur, s.l[jj])
            stop = min(stop, meilleur + regles.suiveur_atr * a)
            if meilleur <= entree - regles.securiser_r * r:
                stop = min(stop, be)
        if h in durees:
            res[h] = (h, net(s.c[jj], h), "duree")
    for d in durees:
        if d not in res:
            if arret and arret[0] <= d:
                res[d] = arret
    return {"entree": entree, "r": r, "dist": dist, "par_duree": res}


def apprendre(series: dict[str, Serie], feats: dict, cands: list[dict], regles: Regles) -> dict:
    """Mesure taux de réussite et gain moyen par catégorie et par durée ; garde les catégories fiables."""
    stats: dict = {}
    for ev in cands:
        tr = trajectoire(series[ev["sym"]], feats[ev["sym"]], ev, regles)
        if not tr:
            continue
        for d, (_, ret, _) in tr["par_duree"].items():
            st = stats.setdefault(ev["cat"], {}).setdefault(d, [0, 0, 0.0])
            st[0] += 1
            st[1] += ret > 0
            st[2] += ret
    table, retenues = [], {}
    for cat, par_d in stats.items():
        meilleur = None
        for d, (n, k, somme) in sorted(par_d.items()):
            moy = somme / n
            wb = wilson_bas(k, n)
            ligne = {"categorie": " / ".join(cat), "duree_h": d, "n": n, "taux": k / n, "wilson_bas": wb,
                     "gain_moyen": moy}
            table.append(ligne)
            if n >= regles.n_min and k / n >= regles.taux_min and wb >= regles.seuil_wilson and moy >= regles.gain_min:
                if meilleur is None or moy > meilleur["gain_moyen"]:
                    meilleur = ligne
        if meilleur:
            retenues[cat] = meilleur
    return {"table": table, "retenues": retenues}


def trader(series: dict[str, Serie], feats: dict, cands: list[dict], retenues: dict, regles: Regles,
           start: int, end: int, capital: float = 100.0) -> dict:
    """Simulation de portefeuille : seulement les catégories retenues, durée apprise."""
    cash, ouvertes, trades, courbe, releves = capital, [], [], [], []
    tid, arret_global = 0, False
    par_t: dict[int, list] = {}
    for ev in cands:
        if ev["cat"] in retenues and start <= ev["t"] < end:
            par_t.setdefault(ev["t"], []).append(ev)
    timeline = sorted({t for s in series.values() for t in s.ts if start <= t < end})

    def valeur(o, t) -> float:
        s = series[o["sym"]]
        i = s.idx.get(t)
        px = s.c[i] if i is not None else o["entree"]
        k = couts(o["sym"])
        sortie = k["frais"] + k["demi_spread"] + k["glissement"]
        brut = (px / o["entree"] - 1) if o["sens"] == "long" else (1 - px / o["entree"])
        return o["notion"] * (1 + brut - sortie) - o["fin"]

    for t in timeline:
        # sorties prévues à cette heure (résultat calculé par trajectoire)
        for o in [x for x in ouvertes if x["t_sortie"] <= t]:
            ouvertes.remove(o)
            val = max(o["notion"] * (1 + o["ret"]) + o["frais_entree"], 0.0)  # ret inclut déjà les frais
            cash += val
            pnl = val - o["mise"]
            trades.append({"id": o["id"], "symbol": o["sym"], "side": o["sens"], "entry_ts": o["t_entree"],
                           "exit_ts": o["t_sortie"], "entry_price": o["entree"], "exit_price": o["px_sortie"],
                           "qty": o["notion"] / o["entree"], "stake": o["mise"], "exit_value": val,
                           "exit_fee": 0.0, "pnl": pnl, "ret": pnl / o["mise"],
                           "reason": "duree_max" if o["motif"] == "duree" else "stop",
                           "categorie": " / ".join(o["cat"]), "duree_prevue_h": o["duree"]})
        eq = cash + sum(valeur(o, t) for o in ouvertes)
        courbe.append((t + H, eq))
        if eq <= regles.arret_pct * capital:
            arret_global = True
        if (t + H - start) % (4 * H) == 0:
            releves.append({"ts": t + H, "equity": eq, "cash": cash, "invested": eq - cash, "contrib": capital,
                            "fees": 0.0, "n_pos": len(ouvertes), "state": "HALTED" if arret_global else "ACTIVE",
                            "duree": "1 h - 1 sem.", "risque": f"{regles.risque_pct:.1%}",
                            "positions": [{"id": o["id"], "symbol": f"{o['sym']} ({'hausse' if o['sens'] == 'long' else 'baisse'})",
                                           "entry_ts": o["t_entree"], "entry_price": o["entree"], "stake": o["mise"],
                                           "value": valeur(o, t), "bid": series[o["sym"]].c[series[o["sym"]].idx[t]]
                                           if series[o["sym"]].idx.get(t) is not None else o["entree"],
                                           "stop": 0.0} for o in ouvertes]})
        if arret_global:
            continue
        # nouveaux trades : les plus fiables d'abord (borne basse du taux de réussite)
        evs = sorted(par_t.get(t, []), key=lambda e: -retenues[e["cat"]]["wilson_bas"])
        for ev in evs:
            if len(ouvertes) >= regles.positions_max or any(o["sym"] == ev["sym"] for o in ouvertes):
                continue
            s, f = series[ev["sym"]], feats[ev["sym"]]
            d = retenues[ev["cat"]]["duree_h"]
            tr = trajectoire(s, f, ev, regles, durees=(d,))
            if not tr or d not in tr["par_duree"]:
                continue
            h, ret, motif = tr["par_duree"][d]
            notion = min(regles.risque_pct * eq / tr["dist"], regles.taille_max_pct * eq, cash * 0.995)
            if notion < regles.ordre_min:
                continue
            k = couts(ev["sym"])
            frais_e = notion * k["maker"]
            tid += 1
            jj = ev["i"] + h
            px_sortie = s.c[jj] if motif == "duree" else None
            if px_sortie is None:   # prix de sortie du stop reconstitué à partir du rendement
                brut = ret + k["maker"] + k["frais"] + k["demi_spread"] + k["glissement"] + k["financement_8h"] * (h // 8)
                px_sortie = tr["entree"] * (1 + brut) if ev["sens"] == "long" else tr["entree"] * (1 - brut)
            o = {"id": tid, "sym": ev["sym"], "sens": ev["sens"], "cat": ev["cat"], "duree": d,
                 "entree": tr["entree"], "notion": notion, "frais_entree": frais_e, "mise": notion + frais_e,
                 "ret": ret, "t_entree": t + H, "t_sortie": t + H * (h + 1), "px_sortie": px_sortie,
                 "motif": motif, "fin": 0.0}
            # ret est net de TOUS les frais (entrée comprise) : la valeur finale = notion × (1 + ret) + frais d'entrée
            cash -= o["mise"]
            ouvertes.append(o)
    # trades encore ouverts à la fin : laissés ouverts, valorisés dans la courbe
    return {"trades": trades, "curve": courbe, "snapshots": releves, "final": courbe[-1][1] if courbe else capital,
            "open": {o["sym"]: o for o in ouvertes}, "capital": capital}


def majeur(sym: str) -> bool:
    return sym in MAJEURS
