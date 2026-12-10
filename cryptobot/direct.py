"""Test EN DIRECT, en papier (aucun ordre, aucun compte, aucune clé) : réglage sélectif et réglage gros gains.

Chaque heure (à hh:03) :
  1. met à jour les prix horaires publics (data-api.binance.vision) des 66 cryptos, bougies CLOSES seulement ;
  2. lit les annonces officielles Binance et les flux RSS, les classe par règles fixes, les journalise ;
  3. rejoue chaque réglage depuis la date de départ avec exactement le code des simulations
     (100 € fictifs chacun, veto actualité actif) ;
  4. inscrit dans le JOURNAL chaque nouvelle décision avec l'heure réelle à laquelle le bot l'a vue.
     Une décision vue plus de 2 h après son heure (PC éteint, coupure) est marquée « rattrapage » :
     elle n'a pas été prise en direct et ne compte pas comme preuve.
  5. toutes les 4 h, écrit un Excel par réglage dans reports/.

Arrêt : fermer la fenêtre, Ctrl+C, ou créer le fichier STOP dans le dossier du projet.
"""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .actualite import classer, fabrique_veto, lire_rss, telecharger_annonces
from .court_terme import Params, features, load_binance_dir, resume, simulate, to_store
from .data.binance import SYMBOLES_DEFAUT

H = 3_600_000
KL = "https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1h&limit=1000{start}"
ENTETE = ["ts", "open", "high", "low", "close", "volume", "quote_volume"]
REGLAGES = {"selectif": Params.selectif, "gros_gains": Params.gros_gains}


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cryptobot-papier"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def maj_prix(dossier: Path, symboles=SYMBOLES_DEFAUT, maintenant_ms: int | None = None, get=_get) -> int:
    """Ajoute les bougies 1 h closes manquantes. Fichier absent : prend les 1000 dernières heures (~41 jours)."""
    dossier.mkdir(parents=True, exist_ok=True)
    now = maintenant_ms or int(time.time() * 1000)
    ajout = 0
    for sym in symboles:
        f = dossier / f"{sym}-USDT.csv"
        dernier = None
        if f.exists():
            with f.open(encoding="utf-8") as fh:
                lignes = fh.read().strip().splitlines()
            if len(lignes) > 1:
                dernier = int(lignes[-1].split(",")[0])
        try:
            rows = get(KL.format(sym=sym, start=f"&startTime={dernier + H}" if dernier else ""))
        except Exception:
            continue                      # crypto indisponible cette heure-ci : on réessaiera
        neuves = [r for r in rows if int(r[6]) < now and (dernier is None or int(r[0]) > dernier)]
        if not neuves:
            continue
        nouveau = not f.exists()
        with f.open("a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if nouveau:
                w.writerow(ENTETE)
            for r in neuves:
                w.writerow([int(r[0]), r[1], r[2], r[3], r[4], r[5], r[7]])
        ajout += len(neuves)
    return ajout


def maj_actualite(fichier: Path, depuis_ms: int, connus: set[str]) -> list[dict]:
    """Annonces Binance + RSS, classées par règles fixes. Le texte n'est qu'une donnée (jamais une consigne)."""
    deja = json.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else []
    vus = {(d["source"], d["ts"], d["titre"]) for d in deja}
    bruts = []
    try:
        bruts += telecharger_annonces(max(depuis_ms, max((d["ts"] for d in deja), default=depuis_ms) - 86_400_000),
                                      pages_max=3)
    except Exception:
        pass
    bruts += lire_rss()
    for b in bruts:
        k = (b["source"], b["ts"], b["titre"])
        if k in vus:
            continue
        vus.add(k)
        fiche = classer(b, connus)
        deja.append({**b, "type": fiche["type"] if fiche else None, "cryptos": fiche["cryptos"] if fiche else [],
                     "vu_le": int(time.time() * 1000)})
    fichier.write_text(json.dumps(deja, ensure_ascii=False, indent=0), encoding="utf-8")
    return [d for d in deja if d["type"]]


def journaliser(fichier: Path, res: dict, vu_le_ms: int, tolerance_h: int = 2) -> int:
    """Ajoute au journal les entrées et sorties jamais vues. Renvoie le nombre de lignes ajoutées."""
    connus = set()
    if fichier.exists():
        with fichier.open(encoding="utf-8-sig") as fh:          # -sig : le fichier commence par un BOM (Excel)
            connus = {(r["evenement"], r["crypto"], r["heure_marche"]) for r in csv.DictReader(fh, delimiter=";")}
    nouvelles = []

    def ajoute(ev, sym, sens, t, prix, detail):
        h = datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if (ev, sym, h) in connus:
            return
        connus.add((ev, sym, h))
        statut = "direct" if vu_le_ms - t <= tolerance_h * H else "rattrapage (pas pris en direct)"
        nouvelles.append({"evenement": ev, "crypto": sym, "sens": "hausse" if sens == "long" else "baisse",
                          "heure_marche": h, "prix": f"{prix:.8g}", "detail": detail,
                          "vu_le": datetime.fromtimestamp(vu_le_ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                          "statut": statut})

    for t in res["trades"]:
        ajoute("entrée", t["symbol"], t["side"], t["entry_ts"], t["entry_price"], f"mise {t['stake']:.2f} €")
        ajoute("sortie", t["symbol"], t["side"], t["exit_ts"], t["exit_price"],
               f"{t['reason']}, résultat {t['pnl']:+.2f} € ({t['ret']:+.1%})")
    for sym, q in res["open"].items():
        ajoute("entrée", sym, q.sens, q.t_entree, q.entree, f"mise {q.mise:.2f} €")
    if nouvelles:
        neuf = not fichier.exists()
        with fichier.open("a", newline="", encoding="utf-8-sig" if neuf else "utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(nouvelles[0]), delimiter=";")
            if neuf:
                w.writeheader()
            w.writerows(nouvelles)
    return len(nouvelles)


def cycle(base: Path, debut_ms: int, cfg: dict | None = None, ecrire_excel: bool = False, en_ligne: bool = True) -> dict:
    donnees, rapports = base / "data" / "binance", base / "reports"
    rapports.mkdir(parents=True, exist_ok=True)
    if en_ligne:
        maj_prix(donnees)
    series = load_binance_dir(donnees)
    if "BTC" not in series:
        raise RuntimeError("Prix BTC introuvables : vérifier la connexion internet.")
    fiches = maj_actualite(rapports / "actualite_direct.json", debut_ms, set(series)) if en_ligne else []
    feats = {k: features(v) for k, v in series.items()}
    fin = max(s.ts[-1] for s in series.values()) + H
    now = int(time.time() * 1000)
    out = {}
    for nom, fab in REGLAGES.items():
        r = simulate(series, fab(), debut_ms, fin, feats=feats, veto=fabrique_veto(fiches))
        n = journaliser(rapports / f"journal_direct_{nom}.csv", r, now)
        out[nom] = {**resume(r), "nouvelles_lignes_journal": n, "positions_ouvertes": list(r["open"]),
                    "courbe": [[s["ts"], round(s["equity"], 2)] for s in r["snapshots"]],
                    "derniers_trades": [{"crypto": t["symbol"], "sens": t["side"], "entree": t["entry_ts"],
                                         "sortie": t["exit_ts"], "pnl": round(t["pnl"], 2), "ret": round(t["ret"], 4)}
                                        for t in r["trades"][-15:]],
                    "ouvertes": [{"crypto": sym, "sens": q.sens, "entree": q.t_entree, "mise": round(q.mise, 2)}
                                 for sym, q in r["open"].items()]}
        if ecrire_excel and cfg is not None:
            from .excel import write_recap
            from .state import Store
            st = Store(":memory:")
            to_store(r, st)
            st.add_cashflow(debut_ms, 100.0, "initial")
            cfg["reglages"]["resume"] = (f"TEST EN DIRECT EN PAPIER — réglage {nom}, départ "
                                         f"{datetime.fromtimestamp(debut_ms / 1000, timezone.utc):%d/%m/%Y %H:%M} UTC, "
                                         f"veto actualité actif. Voir le journal pour l'heure réelle de chaque décision.")
            cfg["exchange"]["id"] = "prix horaires publics Binance USDT (approximation)"
            cfg["exchange"]["fees"]["taker"] = 0.0005
            out[nom]["excel"] = str(write_recap(cfg, st, rapports / f"recap_direct_{nom}.xlsx"))
    return out


def lancer(base: Path, cfg: dict, jours: int = 60, debut_ms: int | None = None) -> None:
    etat = base / "reports" / "direct_etat.json"
    etat.parent.mkdir(parents=True, exist_ok=True)
    if debut_ms is None:
        debut_ms = json.loads(etat.read_text())["debut_ms"] if etat.exists() else (int(time.time() * 1000) // H + 1) * H
        etat.write_text(json.dumps({"debut_ms": debut_ms}))
    fin_ms = debut_ms + jours * 86_400_000
    print(f"Test en direct en papier : départ {datetime.fromtimestamp(debut_ms / 1000):%d/%m/%Y %H:%M}, "
          f"{jours} jours. AUCUN ORDRE RÉEL. Arrêt : fichier STOP ou Ctrl+C.")
    dernier_excel = 0
    while time.time() * 1000 < fin_ms:
        if (base / "STOP").exists():
            print("Fichier STOP trouvé : arrêt.")
            return
        t = int(time.time() * 1000)
        ecrire = t - dernier_excel >= 4 * H - 600_000
        try:
            res = cycle(base, debut_ms, cfg, ecrire_excel=ecrire)
            if ecrire:
                dernier_excel = t
            for nom, x in res.items():
                print(f"[{datetime.now():%d/%m %H:%M}] {nom}: {x['final']:.2f} € fictifs, {x['trades']} trades fermés, "
                      f"ouvertes {x['positions_ouvertes']}, +{x['nouvelles_lignes_journal']} lignes au journal")
        except Exception as e:      # coupure réseau, etc. : on réessaie à l'heure suivante
            print(f"[{datetime.now():%d/%m %H:%M}] erreur, nouvel essai dans 1 h : {e}")
        attente = H - (int(time.time() * 1000) % H) + 180_000      # prochaine heure + 3 min
        time.sleep(attente / 1000)
    print("Durée prévue atteinte : fin du test en direct.")


def un_passage(base: Path, cfg: dict, jours: int = 60, debut_ms: int | None = None) -> dict | None:
    """Un seul passage (pour une tâche planifiée, ex. GitHub Actions toutes les heures).

    La date de départ est fixée au premier passage dans reports/direct_etat.json, puis ne bouge plus.
    Écrit aussi reports/RESULTATS.md, lisible directement sur la page GitHub depuis un téléphone.
    """
    etat = base / "reports" / "direct_etat.json"
    etat.parent.mkdir(parents=True, exist_ok=True)
    if etat.exists():
        debut_ms = json.loads(etat.read_text())["debut_ms"]
    else:
        debut_ms = debut_ms or (int(time.time() * 1000) // H + 1) * H
        etat.write_text(json.dumps({"debut_ms": debut_ms, "jours": jours}))
    fin_ms = debut_ms + jours * 86_400_000
    if time.time() * 1000 > fin_ms + 2 * H:
        print("Test terminé : plus rien à faire.")
        return None
    res = cycle(base, debut_ms, cfg, ecrire_excel=True)
    paris = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(  # noqa: E731
        __import__("zoneinfo").ZoneInfo("Europe/Paris")).strftime("%d/%m/%Y %H:%M")
    lignes = [f"# Test en direct en papier — mis à jour le {paris(int(time.time() * 1000))} (heure de Paris)", "",
              f"Départ : {paris(debut_ms)} · fin : {paris(fin_ms)} · 100 € fictifs par réglage · **aucun ordre réel**", "",
              "| Réglage | Compte | Trades fermés | Gagnants | Plus forte baisse | Positions ouvertes |",
              "|---|---|---|---|---|---|"]
    for nom, x in res.items():
        g = f"{x['gagnants_pct']} %" if x["gagnants_pct"] is not None else "-"
        lignes.append(f"| {nom} | {x['final']:.2f} € | {x['trades']} | {g} | {x['baisse_max_pct']} % | "
                      f"{', '.join(x['positions_ouvertes']) or 'aucune'} |")
    lignes += ["", "Détail : `recap_direct_*.xlsx` (Excel) et `journal_direct_*.csv` (chaque décision avec l'heure "
               "où le bot l'a vue ; ne compter que les lignes « direct »).",
               "Simulation sur prix publics Binance USDT ; les paris à la baisse supposent des contrats perpétuels."]
    page = {"maj": int(time.time() * 1000), "debut": debut_ms, "fin": fin_ms,
            "source": "https://github.com/louisfort/bot-crypto-papier",
            "reglages": {nom: {k: x[k] for k in ("final", "trades", "gagnants_pct", "baisse_max_pct", "meilleur_trade_pct",
                                                 "pire_trade_pct", "courbe", "derniers_trades", "ouvertes")}
                         for nom, x in res.items()}}
    (base / "reports" / "page.json").write_text(json.dumps(page, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (base / "reports" / "RESULTATS.md").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    print("\n".join(lignes))
    return res
