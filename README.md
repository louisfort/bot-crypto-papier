# Bot crypto — test en direct EN PAPIER

**Aucun ordre réel, aucun compte, aucune clé.** Deux réglages (sélectif, gros gains) tournent avec 100 € fictifs chacun,
du 10/12/2026 17:00 au 08/02/2027 17:00 (heure de Paris). GitHub Actions lance un passage chaque heure.

**Résultats : [reports/RESULTATS.md](reports/RESULTATS.md)** — Excel et journal horodaté dans [reports/](reports/).
L'historique des commits date chaque passage : les réglages ne peuvent pas être changés en douce.

---

# Laboratoire de trading crypto — Phase 1

Backtest + paper trading (argent fictif). **Aucun ordre réel ne peut être envoyé
dans cette phase** : le code d'exécution réelle n'existe pas encore (voir `cryptobot/live.py`).

## Installation (Windows, PowerShell)

```powershell
cd $HOME\Documents
# décompresse cryptobot_lab.zip ici, puis :
cd cryptobot_lab
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q            # doit afficher : 43 passed
python -m cryptobot init       # crée config\config.yaml, .env, dossiers
```

Si PowerShell refuse l'activation : `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Démarrage rapide du test d'une semaine

1. `python -m cryptobot reglages --duree 3 --risque 3` (ou double-clic sur `ouvrir_panneau.bat` pour les curseurs)
2. `python -m cryptobot test-semaine --source mock` : répétition en quelques secondes sur marché synthétique
3. Double-clic sur `lancer_test_semaine.bat` : 7 jours avec les prix réels, ordres simulés,
   Excel mis à jour toutes les 4 h dans `reports\recap_test_semaine.xlsx`

Stop de sécurité toujours actif : tout trade qui perd plus de 15 % est vendu, même pendant un arrêt
(réglable de 2 % à 30 % via `risk.max_loss_per_trade_pct`).

## Commandes

| Commande | Rôle | Statut |
|---|---|---|
| `python -m cryptobot check-config` | valide la config, affiche son empreinte et l'état du verrou réel | testé |
| `python -m cryptobot backtest` | backtest sur marché synthétique (dév./éval. + walk-forward), rapport `reports\backtest.html` | testé |
| `python -m cryptobot backtest --data-dir data/ohlcv` | backtest sur tes CSV réels | testé avec CSV ; données réelles non testées |
| `python -m cryptobot drill-50` | exercice du seuil des 50 € sur données simulées | testé |
| `python -m cryptobot paper --steps 300` | paper trading sur marché synthétique, état persistant | testé |
| `python -m cryptobot paper --source public` | prix publics réels, ordres simulés | **écrit, non testé** (pas d'accès réseau pendant le développement) |
| `python -m cryptobot download-data --days 500` | télécharge l'historique public | testé (Bitstamp, 10/12/2026) |
| `python -m cryptobot status` | état du compte, coûts, événements | testé |
| `python -m cryptobot kill` | arrêt d'urgence (fichier STOP) | testé |
| `python -m cryptobot resume` | relance manuelle après revue | testé |
| `python -m cryptobot reglages --duree N --risque N` | lit / règle les deux curseurs (1 à 5) | testé |
| `python -m cryptobot panneau` | panneau local avec les curseurs (http://127.0.0.1:8765) | testé (requêtes simulées) ; navigateur Windows non testé |
| `python -m cryptobot reglages --methode tendance` | choisit la méthode : cassure, tendance ou retour | testé |
| `python -m cryptobot comparer --data-dir data/ohlcv` | compare les 3 méthodes × risque 3/4/5 sur données réelles (dév. puis éval.) | testé sur données Bitstamp réelles |
| `python -m cryptobot test-semaine --source csv --data-dir data/ohlcv` | rejoue la dernière semaine réelle téléchargée + Excel | testé sur données Bitstamp réelles |
| `python -m cryptobot download-binance --jours 280` | historique horaire de 66 cryptos (source de prix uniquement) | testé |
| `python -m cryptobot court-terme --debut AAAA-MM-JJ --fin AAAA-MM-JJ` | laboratoire 4-24 h, réglage SÉLECTIF par défaut (1 trade/jour max, objectif 0,8 R, sécurisation 0,5 R, ordres à prix fixé, filtre BTC), hausse et baisse, 66 cryptos, Excel ; `--ameliore` ou `--ancien` pour les réglages précédents | testé, **simulation uniquement** |
| `python -m cryptobot selection --debut AAAA-MM-JJ --fin AAAA-MM-JJ` | trades « les plus sûrs » : apprend sur mars-août quelles catégories de signaux (hausse et baisse) gagnent ≥ 60 % du temps avec ≥ 0,5 % de gain moyen, et la durée (1 h à 1 semaine) qui rapporte le plus pour chacune ; puis simule la période demandée, Excel. **Résultat : perdant sur sept.-déc.** (voir guide, section 18) | testé, **simulation uniquement** |
| `python -m cryptobot direct --jours 60` (ou double-clic sur `lancer_test_direct.bat`) | **test en direct en papier** des réglages sélectif et gros gains, 100 € fictifs chacun : prix publics mis à jour chaque heure, annonces Binance + RSS classées par règles fixes (veto : pas d'achat d'une crypto annoncée en retrait), journal `reports/journal_direct_*.csv` avec l'heure réelle de chaque décision (« direct » ou « rattrapage »), Excel toutes les 4 h. Laisser le PC allumé. Arrêt : fichier `STOP` | testé sur 2 cycles réels le 10/12/2026 ; jamais lancé 60 jours |
| `python -m cryptobot etude-actualite --debut 2026-03-01` | mesure du prix après chaque type d'annonce officielle Binance (retrait, cotation, lancement de contrats…) | testé |
| `python -m cryptobot court-terme ... ` avec `Params.gros_gains()` (via `direct`) | réglage « moins de gagnants, plus gros gains » (G2) | testé, simulation |
| `python -m cryptobot test-semaine --source mock` | répétition d'une semaine + Excel | testé |
| `python -m cryptobot test-semaine --source public` | 7 jours en direct, prix réels, ordres simulés, Excel toutes les 4 h | **écrit, non testé** contre la plateforme |
| `python -m cryptobot deposit 20` / `withdraw 5` | enregistre un apport / retrait (paper) | testé |

## Ce que les tests couvrent (43 tests)

Seuil des 50 € (alerte, annulation des achats en attente, pause, pas de vente forcée,
une seule alerte urgente), file d'attente des alertes en cas d'échec réseau, option
de liquidation, dépôts/retraits sans faux gain, relance refusée sous le seuil,
fichier STOP, anti-doublon (y compris après redémarrage), un ordre par actif,
cadence max, exécution partielle, solde insuffisant, ordre sans prix, détection
d'incohérence, données périmées (régime et positions), filtre actualités,
plafonds de configuration, verrou du mode réel, absence de biais d'anticipation,
filtres d'univers, backtest déterministe, 25 combinaisons de curseurs, rechargement des curseurs à chaud, objectif de gain, stop de sécurité (en direct et en cours de bougie), récapitulatif Excel, panneau (refus des requêtes non locales).

Les résultats sur marché synthétique ne disent rien de la rentabilité réelle.

Note : la boucle temps réel (`paper --source public`, `test-semaine --source public`) utilise les
mêmes appels de données que `download-data`, testés le 10/12/2026 ; la boucle elle-même n'a pas
tourné en continu pendant 7 jours.

Le laboratoire 4-24 h (`court_terme.py`) est une SIMULATION : la vente à découvert exige un compte
de contrats perpétuels (dérivés réglementés MiFID, règles CFD pour les particuliers en France) que le
bot ne sait pas piloter. Les prix horaires viennent de Binance (USDT), utilisés comme approximation.
