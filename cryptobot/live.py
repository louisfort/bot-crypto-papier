"""Verrou du mode réel.

PHASE 1 : l'exécution réelle N'EST PAS IMPLÉMENTÉE. Ce module ne contient
aucun code capable d'envoyer un ordre à une plateforme. Il vérifie seulement
les conditions qui seront exigées en phase 3, pour que tu saches déjà ce que
l'activation manuelle demandera.

Conditions exigées (toutes, et toutes manuelles) :
  1. config.yaml : mode: live
  2. variable d'environnement CRYPTOBOT_LIVE_CONFIRM=J-ACCEPTE-LE-RISQUE-REEL
  3. fichier LIVE_ENABLED à la racine du projet contenant l'empreinte de la
     configuration (affichée par `python -m cryptobot check-config`) : toute
     modification ultérieure de la config désactive le réel.
  4. fichier state/paper_validation.json signé par la commande `validate-paper`
     (phase 2) montrant que la période de paper trading a été menée.
Aucune de ces étapes ne peut être réalisée par le bot lui-même.
"""
from __future__ import annotations

import os
from pathlib import Path

LIVE_PHRASE = "J-ACCEPTE-LE-RISQUE-REEL"


def live_preconditions(cfg: dict, base_dir: str | Path = ".") -> list[str]:
    base = Path(base_dir)
    missing = []
    if cfg["mode"] != "live":
        missing.append("config : mode n'est pas 'live'")
    if os.environ.get("CRYPTOBOT_LIVE_CONFIRM") != LIVE_PHRASE:
        missing.append("variable CRYPTOBOT_LIVE_CONFIRM absente ou incorrecte")
    flag = base / "LIVE_ENABLED"
    if not flag.exists() or flag.read_text(encoding="utf-8").strip() != cfg.get("_hash"):
        missing.append("fichier LIVE_ENABLED absent ou ne correspondant pas à la configuration actuelle")
    if not (base / "state" / "paper_validation.json").exists():
        missing.append("validation de la période de paper trading absente")
    return missing


class LiveBrokerNotAvailable(RuntimeError):
    pass


def get_live_broker(*_args, **_kwargs):
    raise LiveBrokerNotAvailable(
        "Exécution réelle non disponible en phase 1. Elle sera ajoutée en phase 3, "
        "après validation du paper trading.")
