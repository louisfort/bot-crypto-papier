"""Interface en ligne de commande : python -m cryptobot <commande>."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from .config import ConfigError, load_config

ROOT = Path.cwd()


def _load_env() -> None:
    """Charge le fichier .env (secrets) s'il existe, sans jamais l'afficher."""
    p = ROOT / ".env"
    if not p.exists():
        return
    import os
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _cfg(args) -> dict:
    path = ROOT / args.config
    if not path.exists():
        print(f"Config absente ({path}). Lance d'abord : python -m cryptobot init")
        sys.exit(2)
    try:
        return load_config(path, base_dir=ROOT)
    except ConfigError as e:
        print(f"Configuration refusée : {e}")
        sys.exit(2)


def cmd_init(args) -> None:
    for d in ("config", "logs", "state", "reports", "data"):
        (ROOT / d).mkdir(exist_ok=True)
    pkg = Path(__file__).resolve().parent.parent
    for src, dst in (("config/config.example.yaml", "config/config.yaml"),
                     (".env.example", ".env"), ("config/events.example.csv", "config/events.csv"),
                     ("config/blocklist.example.txt", "config/blocklist.txt")):
        s, t = pkg / src, ROOT / dst
        if s.exists() and not t.exists():
            shutil.copy(s, t)
            print(f"créé : {dst}")
    print("Initialisation terminée. Mode par défaut : PAPER (argent fictif).")


def cmd_check_config(args) -> None:
    cfg = _cfg(args)
    print(f"Configuration valide. Mode : {cfg['mode']}. Empreinte : {cfg['_hash']}")
    from .live import live_preconditions
    missing = live_preconditions(cfg, ROOT)
    print("Mode réel : " + ("conditions réunies (mais exécution réelle non disponible en phase 1)"
                            if not missing else "verrouillé — " + " ; ".join(missing)))


def cmd_backtest(args) -> None:
    cfg = _cfg(args)
    from .backtest import evaluate, walk_forward
    from .data import mock
    from .data.store_csv import load_dir
    from .report import html_report
    if args.data_dir:
        candles, meta = load_dir(ROOT / args.data_dir)
        src = f"données CSV ({args.data_dir})"
    else:
        from .config import timeframe_minutes
        candles, meta = mock.generate(n_bars=args.bars, seed=args.seed, bar_minutes=timeframe_minutes(cfg))
        src = f"marché SYNTHÉTIQUE (graine {args.seed})"
    n = max(len(c) for c in candles.values())
    warm = cfg["universe"]["min_history_bars"]
    split = warm + int((n - warm) * args.split)
    print(f"Source : {src} — {n} bougies, chauffe {warm}, coupure développement/évaluation à l'index {split}\n")
    dev = evaluate(cfg, candles, meta, 0, split, ROOT)
    ev = evaluate(cfg, candles, meta, split, None, ROOT)
    for name, r in (("DÉVELOPPEMENT", dev), ("ÉVALUATION (hors échantillon)", ev)):
        print(f"== {name} ==")
        print(json.dumps(r["metrics"], ensure_ascii=False, indent=1))
        print("Références :", json.dumps(r["benchmarks"], ensure_ascii=False))
        print()
    if args.folds > 1:
        print(f"== WALK-FORWARD ({args.folds} périodes, paramètres fixes) ==")
        for k, r in enumerate(walk_forward(cfg, candles, meta, args.folds, ROOT), 1):
            m, b = r["metrics"], r["benchmarks"]
            print(f" période {k}: net {m['net_return_pct']:+.1f} % | DD max {m['max_drawdown_pct']:.1f} % | "
                  f"{m['trades']} trades | B&H BTC {b['buy_hold_btc']:.1f} € | liquidités {b['cash_only']:.0f} €")
    out = html_report(f"Backtest — {src}", [("Développement", dev["metrics"]), ("Références (dév.)", dev["benchmarks"]),
                                             ("Évaluation", ev["metrics"]), ("Références (éval.)", ev["benchmarks"])],
                      ev["result"]["curve"], cfg["capital"]["initial_eur"],
                      ["Décision à la clôture, exécution à l'ouverture suivante.",
                       "Frais, spread et glissement inclus ; liquidité du carnet non simulée.",
                       "Les deux périodes repartent chacune de 100 €.",
                       "Peu de trades = forte incertitude : voir l'intervalle à 90 % du rendement moyen par trade."],
                      ROOT / "reports" / "backtest.html")
    print(f"\nRapport HTML : {out}")


def cmd_paper(args) -> None:
    cfg = _cfg(args)
    _load_env()
    from .paper import run_paper_mock, run_paper_public
    from .report import status_text
    if cfg["mode"] != "paper":
        print("Le paper trading exige mode: paper dans la configuration.")
        sys.exit(2)
    if args.source == "mock":
        store = run_paper_mock(cfg, ROOT, args.steps, seed=args.seed, delay=args.delay)
        print(status_text(cfg, store))
    else:
        print("Source publique : prix réels, ordres simulés. Ctrl+C pour arrêter proprement.")
        try:
            run_paper_public(cfg, ROOT, ROOT / args.config)
        except KeyboardInterrupt:
            print("\nArrêt demandé. L'état est sauvegardé ; relance la même commande pour reprendre.")


def cmd_status(args) -> None:
    cfg = _cfg(args)
    from .report import status_text
    from .state import Store
    db = ROOT / cfg["storage"]["db_path"]
    if not db.exists():
        print("Aucun état enregistré pour l'instant (lance d'abord le paper trading).")
        return
    store = Store(db)
    print(status_text(cfg, store))
    print("\nDerniers événements :")
    for e in store.events()[-args.events:]:
        print(f"  {time.strftime('%m-%d %H:%M', time.gmtime(e['ts']/1000))} {e['level']:<7} {e['kind']:<14} {e['message'][:110]}")


def cmd_drill(args) -> None:
    cfg = _cfg(args)
    _load_env()
    from .drills import drill_50
    from .state import Store
    cfg["alerts"]["file"] = "logs/drill_alerts.log"   # ne pollue pas le vrai journal
    store = Store(":memory:")
    print("EXERCICE sur données simulées — les notifications configurées vont réellement partir.\n")
    res = drill_50(cfg, ROOT, store=store, quiet=False)
    print("\nRésumé de l'exercice (données simulées) :")
    print(json.dumps(res, ensure_ascii=False, indent=1))


def cmd_kill(args) -> None:
    cfg = _cfg(args)
    (ROOT / cfg["kill_switch_file"]).write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    print("Fichier STOP créé : au prochain contrôle (≤ 1 min en direct), le bot passe en ARRÊT DE SÉCURITÉ.")
    print("Pour couper immédiatement : Ctrl+C dans la fenêtre du bot. En réel, révoque aussi la clé API.")


def cmd_resume(args) -> None:
    cfg = _cfg(args)
    from .engine import Engine
    from .paper import WallClock
    from .state import Store
    store = Store(ROOT / cfg["storage"]["db_path"])
    if not args.yes:
        print("Relance après revue manuelle. Tape exactement : JE-RELANCE")
        if input("> ").strip() != "JE-RELANCE":
            print("Annulé.")
            return
    clock = WallClock()
    eng = Engine(cfg, store, {}, clock, base_dir=ROOT, quiet=False)
    eq = eng.portfolio.equity({})
    ok, msg = eng.risk.resume(clock.now_ms(), eq, rebase=args.rebase)
    print(msg)


def cmd_cashflow(args) -> None:
    cfg = _cfg(args)
    from .portfolio import Portfolio
    from .state import Store
    store = Store(ROOT / cfg["storage"]["db_path"])
    pf = Portfolio(cfg, store)
    now = int(time.time() * 1000)
    (pf.deposit if args.kind == "deposit" else pf.withdraw)(now, args.amount, "saisie manuelle")
    print(f"{args.kind} de {args.amount:.2f} € enregistré. Apports nets : {store.net_contributions():.2f} €")


def cmd_download(args) -> None:
    cfg = _cfg(args)
    from .data.public import download_history, fetch_eur_markets, make_public_exchange
    from .data.store_csv import save_candles
    ex = make_public_exchange(cfg["exchange"]["id"])
    meta = fetch_eur_markets(ex)
    since = ex.milliseconds() - args.days * 86_400_000
    syms = args.symbols.split(",") if args.symbols else sorted(meta)
    out = ROOT / args.out
    for s in syms:
        try:
            cs = download_history(ex, s, cfg["strategy"]["timeframe"], since)
            save_candles(out, s, cs)
            print(f"{s}: {len(cs)} bougies")
        except Exception as e:  # noqa: BLE001
            print(f"{s}: échec ({type(e).__name__}: {e})")
    (out / "metadata.json").write_text(json.dumps({s: meta[s] for s in syms if s in meta}, indent=1), encoding="utf-8")
    print(f"Enregistré dans {out}. Rappel : liste actuelle = biais du survivant.")


def cmd_comparer(args) -> None:
    """Compare les 3 méthodes × crans de risque sur des données réelles (dév. puis éval.)."""
    from .data.store_csv import load_dir
    from .experiment import run_variant
    cfg = _cfg(args)
    candles, meta = load_dir(ROOT / args.data_dir)
    candles = {s: c for s, c in candles.items() if len(c) > 50}
    duree = cfg["reglages"]["duree"]
    print(f"Données : {args.data_dir} — durée {duree} (l'unité de temps des données doit correspondre)\n")
    for mode in ("cassure", "tendance", "retour"):
        for risque in (3, 4, 5):
            r = run_variant({"reglages": {"duree": duree, "risque": risque}, "strategy": {"mode": mode}},
                            candles, meta, base_dir=ROOT)
            d, e = r["dev"], r["eval"]
            print(f"{mode:<9} risque {risque} | dév. {d['net_return_pct']:+6.1f} % ({d['trades']} trades) | "
                  f"éval. {e['net_return_pct']:+6.1f} %, baisse max {e['max_drawdown_pct']:.1f} %, "
                  f"semaines gagnantes {e.get('semaines_gagnantes_pct', 0)} % | BTC conservé : {e['btc_buy_hold']:.0f} €")


def cmd_download_binance(args) -> None:
    from .data.binance import download
    res = download(ROOT / args.out, jours=args.jours)
    ok = {k: v for k, v in res.items() if v}
    print(f"{len(ok)} cryptos téléchargées dans {args.out} ({sum(ok.values())} bougies de 1 h).")


def cmd_court_terme(args) -> None:
    """Laboratoire 4-24 h sur données horaires : SIMULATION, aucun ordre."""
    from datetime import datetime, timezone

    from .court_terme import Params, load_binance_dir, resume, simulate, to_store
    from .excel import write_recap
    from .state import Store
    cfg = _cfg(args)
    ms = lambda d: int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    series = load_binance_dir(ROOT / args.donnees)
    if args.ancien:
        p = Params(methode=args.methode, univers=args.univers, marche=args.marche, sens=args.sens,
                   risque_pct=args.risque / 100, stop_atr=3.0 if args.stops_larges else 1.5,
                   suiveur_atr=4.0 if args.stops_larges else 2.0)
    elif args.ameliore:
        p = Params.ameliore(methode=args.methode, univers=args.univers, marche=args.marche, sens=args.sens,
                            risque_pct=min(args.risque, 3.0) / 100)
    else:  # réglage sélectif (par défaut) : ~15 trades/mois, objectif ≥ 60 % de gagnants
        p = Params.selectif(univers=args.univers, marche=args.marche, sens=args.sens,
                            risque_pct=min(args.risque, 3.0) / 100)
    r = simulate(series, p, ms(args.debut), ms(args.fin))
    s = resume(r)
    print("SIMULATION (aucun ordre) —", json.dumps(s, ensure_ascii=False))
    st = Store(":memory:")
    to_store(r, st)
    st.add_cashflow(ms(args.debut), 100.0, "initial")
    nom = "ANCIEN" if args.ancien else ("AMÉLIORÉ" if args.ameliore else "SÉLECTIF")
    cfg["reglages"]["resume"] = (f"Labo 4-24 h {nom} : {p.methode}, univers "
                                 f"{p.univers}, {p.marche}, sens {p.sens}, risque {p.risque_pct:.1%}, "
                                 f"{p.positions_max} positions max, stops {p.stop_atr} ATR, ordres à prix fixé "
                                 f"{'oui' if p.entree_limite else 'non'}, filtre BTC {'oui' if p.filtre_direction else 'non'}"
                                 + (f", objectif {p.objectif_r} R, sécurisation {p.securiser_r} R, "
                                    f"{p.trades_max_jour} trade/jour max" if p.objectif_r else ""))
    cfg["exchange"]["id"] = "prix horaires Binance USDT (approximation)"
    cfg["exchange"]["fees"]["taker"] = p.couts("XXX")["frais"]
    print("Excel :", write_recap(cfg, st, ROOT / "reports" / f"recap_court_terme_{args.debut}_{args.fin}.xlsx"))


def cmd_selection(args) -> None:
    """Trades « les plus sûrs », durée 1 h à 1 semaine : SIMULATION, aucun ordre."""
    from datetime import datetime, timezone

    from .court_terme import features, load_binance_dir, resume, to_store
    from .excel import write_recap
    from .selection import Regles, apprendre, btc_direction, candidats, trader
    from .state import Store
    cfg = _cfg(args)
    ms = lambda d: int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    series = load_binance_dir(ROOT / args.donnees)
    feats = {k: features(v) for k, v in series.items()}
    btc = btc_direction(series)
    regles = Regles(taux_min=args.taux_min / 100, gain_min=args.gain_min / 100)
    appris = apprendre(series, feats, candidats(series, feats, ms(args.appr_debut), ms(args.appr_fin), btc), regles)
    print(f"{len(appris['retenues'])} catégories retenues (apprises du {args.appr_debut} au {args.appr_fin}) :")
    for cat, l in appris["retenues"].items():
        print(f"  {' / '.join(cat)} : durée {l['duree_h']} h, {l['n']} exemples, "
              f"{l['taux']:.0%} gagnants, gain moyen {l['gain_moyen']:.2%}")
    if ms(args.debut) < ms(args.appr_fin):
        print("ATTENTION : la période testée chevauche la période d'apprentissage, résultat trop optimiste.")
    r = trader(series, feats, candidats(series, feats, ms(args.debut), ms(args.fin), btc),
               appris["retenues"], regles, ms(args.debut), ms(args.fin))
    print("SIMULATION (aucun ordre) —", json.dumps(resume(r), ensure_ascii=False))
    st = Store(":memory:")
    to_store(r, st)
    st.add_cashflow(ms(args.debut), 100.0, "initial")
    cfg["reglages"]["resume"] = (f"Trades les plus sûrs : {len(appris['retenues'])} catégories apprises du "
                                 f"{args.appr_debut} au {args.appr_fin} (≥ {regles.taux_min:.0%} gagnants, gain "
                                 f"moyen ≥ {regles.gain_min:.1%}), durée 1 h à 1 semaine selon la catégorie")
    cfg["exchange"]["id"] = "prix horaires Binance USDT (approximation)"
    cfg["exchange"]["fees"]["taker"] = 0.0005
    print("Excel :", write_recap(cfg, st, ROOT / "reports" / f"recap_selection_{args.debut}_{args.fin}.xlsx"))


def cmd_direct(args) -> None:
    """Test en direct en papier (aucun ordre) : réglages sélectif et gros gains, actualité, journal horodaté."""
    from .direct import lancer
    lancer(ROOT, _cfg(args), jours=args.jours)


def cmd_direct_passage(args) -> None:
    """Un seul passage du test en direct (tâche planifiée)."""
    from .direct import un_passage
    un_passage(ROOT, _cfg(args), jours=args.jours)


def cmd_etude_actualite(args) -> None:
    """Mesure du prix après chaque type d'annonce officielle Binance (règles fixes, sans IA)."""
    import statistics
    from datetime import datetime, timezone

    from .actualite import classer, prix_autour, rendement, telecharger_annonces
    ms = lambda d: int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    fiches = [f for f in map(classer, telecharger_annonces(ms(args.debut))) if f]
    vus, lignes = set(), []
    for f in fiches:
        for c in f["cryptos"]:
            if (f["type"], c) in vus:
                continue
            vus.add((f["type"], c))
            b = prix_autour(c, f["ts"])
            for sens in ("long", "short"):
                r = rendement(b, f["ts"], sens)
                if r:
                    lignes.append({"type": f["type"], "sens": sens, **r})
    print("MESURE SUR LE PASSÉ, frais 0,4 % aller-retour, entrée ≥ 5 min après l'annonce, stop 15 %")
    for typ in sorted({x["type"] for x in lignes}):
        for sens in ("long", "short"):
            L = [x for x in lignes if x["type"] == typ and x["sens"] == sens]
            parts = []
            for h in (1, 4, 24, 72, 168):
                v = [x["par_duree"][h] for x in L if h in x["par_duree"]]
                if v:
                    parts.append(f"{h} h : médiane {statistics.median(v):+.1%}, {sum(a > 0 for a in v)}/{len(v)} gagnants")
            print(f"{typ} / {'hausse' if sens == 'long' else 'baisse'} : " + " | ".join(parts))


def cmd_reglages(args) -> None:
    from .presets import DUREE, RISQUE, read_levels, write_levels
    cfg = _cfg(args)
    if args.duree or args.risque or args.methode:
        d, r = read_levels(cfg, ROOT)
        write_levels(cfg, args.duree or d, args.risque or r, ROOT, methode=args.methode)
        cfg = _cfg(args)
    d, r = cfg["reglages"]["duree"], cfg["reglages"]["risque"]
    print(f"Curseurs actuels : {cfg['reglages']['resume']}\n")
    print("DURÉE")
    for k, v in DUREE.items():
        print(f" {'>' if k == d else ' '} {k}  {v['label']:<14} {v['desc']}")
    print("\nRISQUE (plus haut = gains visés plus gros, atteints moins souvent)")
    for k, v in RISQUE.items():
        print(f" {'>' if k == r else ' '} {k}  {v['label']:<14} {v['desc']}")
    from .presets import METHODES
    print("\nMÉTHODE")
    for k, v in METHODES.items():
        print(f" {'>' if k == cfg['strategy']['mode'] else ' '} {k:<9} {v}")
    print(f"\nToujours actif : stop de sécurité à −{cfg['risk']['max_loss_per_trade_pct']:.0%} par trade.")


def cmd_panneau(args) -> None:
    from .panel import serve
    serve(_cfg(args), ROOT)


def cmd_semaine(args) -> None:
    cfg = _cfg(args)
    _load_env()
    if cfg["mode"] != "paper":
        print("Le test exige mode: paper.")
        sys.exit(2)
    if args.source in ("mock", "csv"):
        from .report import status_text
        from .semaine import run_week_mock, run_week_replay
        if args.source == "mock":
            store, path = run_week_mock(cfg, ROOT, days=args.jours, seed=args.seed, start_day=args.debut)
            print("RÉPÉTITION sur marché SYNTHÉTIQUE (aucune donnée réelle)\n")
        else:
            from .data.store_csv import load_dir
            candles, meta = load_dir(ROOT / args.data_dir)
            store, path = run_week_replay(cfg, ROOT, candles, meta, days=args.jours)
            print(f"SEMAINE REJOUÉE sur données réelles ({args.data_dir}), ordres simulés\n")
        print(status_text(cfg, store))
        print(f"\nTrades clôturés : {len(store.get('trades', []))} — récapitulatif Excel : {path}")
    else:
        from .semaine import run_live_paper
        print(f"Test de {args.jours} jours : prix réels, ordres SIMULÉS. {cfg['reglages']['resume']}")
        print("Laisse cette fenêtre ouverte et le PC allumé (veille désactivée). Ctrl+C = pause ; "
              "relancer la même commande reprend le test là où il en était.")
        try:
            path = run_live_paper(cfg, ROOT, ROOT / args.config, days=args.jours)
            print(f"Terminé. Récapitulatif : {path}")
        except KeyboardInterrupt:
            print("\nTest interrompu, état sauvegardé. Relance la même commande pour continuer.")


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):   # évite les erreurs d'accents/symboles sous Windows
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    p = argparse.ArgumentParser(prog="cryptobot", description="Laboratoire de trading crypto — phase 1 (paper)")
    p.add_argument("--config", default="config/config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    sub.add_parser("check-config").set_defaults(fn=cmd_check_config)
    b = sub.add_parser("backtest")
    b.add_argument("--data-dir", default=None)
    b.add_argument("--bars", type=int, default=3000)
    b.add_argument("--seed", type=int, default=42)
    b.add_argument("--split", type=float, default=0.6)
    b.add_argument("--folds", type=int, default=4)
    b.set_defaults(fn=cmd_backtest)
    pp = sub.add_parser("paper")
    pp.add_argument("--source", choices=["mock", "public"], default="mock")
    pp.add_argument("--steps", type=int, default=300)
    pp.add_argument("--seed", type=int, default=42)
    pp.add_argument("--delay", type=float, default=0.0)
    pp.set_defaults(fn=cmd_paper)
    s = sub.add_parser("status")
    s.add_argument("--events", type=int, default=15)
    s.set_defaults(fn=cmd_status)
    sub.add_parser("drill-50").set_defaults(fn=cmd_drill)
    sub.add_parser("kill").set_defaults(fn=cmd_kill)
    r = sub.add_parser("resume")
    r.add_argument("--rebase", action="store_true")
    r.add_argument("--yes", action="store_true")
    r.set_defaults(fn=cmd_resume)
    for kind in ("deposit", "withdraw"):
        c = sub.add_parser(kind)
        c.add_argument("amount", type=float)
        c.set_defaults(fn=cmd_cashflow, kind=kind)
    rg = sub.add_parser("reglages")
    rg.add_argument("--duree", type=int, choices=range(1, 6))
    rg.add_argument("--risque", type=int, choices=range(1, 6))
    rg.add_argument("--methode", choices=["cassure", "tendance", "retour"])
    rg.set_defaults(fn=cmd_reglages)
    sub.add_parser("panneau").set_defaults(fn=cmd_panneau)
    db = sub.add_parser("download-binance")
    db.add_argument("--jours", type=int, default=280)
    db.add_argument("--out", default="data/binance")
    db.set_defaults(fn=cmd_download_binance)
    ct = sub.add_parser("court-terme")
    ct.add_argument("--donnees", default="data/binance")
    ct.add_argument("--debut", required=True, help="AAAA-MM-JJ")
    ct.add_argument("--fin", required=True, help="AAAA-MM-JJ")
    ct.add_argument("--methode", choices=["impulsion", "contre", "mixte"], default="impulsion")
    ct.add_argument("--univers", choices=["tous", "majeurs"], default="tous")
    ct.add_argument("--marche", choices=["perp", "spot"], default="perp")
    ct.add_argument("--sens", choices=["les_deux", "hausse"], default="les_deux")
    ct.add_argument("--risque", type=float, default=1.5, help="%% du compte risqué par trade (max 3)")
    ct.add_argument("--stops-larges", action="store_true", help="avec --ancien seulement")
    ct.add_argument("--ancien", action="store_true", help="réglage d'avant les améliorations")
    ct.add_argument("--ameliore", action="store_true", help="réglage amélioré sans objectifs de gain (plus de trades)")
    ct.set_defaults(fn=cmd_court_terme)
    se = sub.add_parser("selection", help="trades les plus sûrs, 1 h à 1 semaine (simulation)")
    se.add_argument("--donnees", default="data/binance")
    se.add_argument("--appr-debut", default="2026-03-10", help="début de l'apprentissage")
    se.add_argument("--appr-fin", default="2026-09-01", help="fin de l'apprentissage")
    se.add_argument("--debut", required=True, help="début du test, AAAA-MM-JJ (après l'apprentissage)")
    se.add_argument("--fin", required=True, help="fin du test, AAAA-MM-JJ")
    se.add_argument("--taux-min", type=float, default=60, help="%% de gagnants minimum exigé")
    se.add_argument("--gain-min", type=float, default=0.5, help="gain moyen minimum par trade, en %%")
    se.set_defaults(fn=cmd_selection)
    di = sub.add_parser("direct", help="test en direct en papier, sélectif + gros gains (aucun ordre)")
    di.add_argument("--jours", type=int, default=60)
    di.set_defaults(fn=cmd_direct)
    dp = sub.add_parser("direct-passage", help="un seul passage du test en direct (pour GitHub Actions)")
    dp.add_argument("--jours", type=int, default=60)
    dp.set_defaults(fn=cmd_direct_passage)
    ea = sub.add_parser("etude-actualite", help="prix après chaque type d'annonce Binance (mesure)")
    ea.add_argument("--debut", default="2026-03-01")
    ea.set_defaults(fn=cmd_etude_actualite)
    cp = sub.add_parser("comparer")
    cp.add_argument("--data-dir", default="data/ohlcv")
    cp.set_defaults(fn=cmd_comparer)
    ts = sub.add_parser("test-semaine")
    ts.add_argument("--source", choices=["mock", "csv", "public"], default="public")
    ts.add_argument("--data-dir", default="data/ohlcv", help="csv : dossier téléchargé par download-data")
    ts.add_argument("--jours", type=float, default=7)
    ts.add_argument("--seed", type=int, default=42)
    ts.add_argument("--debut", type=int, default=None, help="mock : jour de départ dans le marché synthétique")
    ts.set_defaults(fn=cmd_semaine)
    d = sub.add_parser("download-data")
    d.add_argument("--days", type=int, default=500)
    d.add_argument("--symbols", default=None)
    d.add_argument("--out", default="data/ohlcv")
    d.set_defaults(fn=cmd_download)
    args = p.parse_args(argv)
    args.fn(args)
