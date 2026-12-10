"""Les deux curseurs : DURÉE des trades et niveau de RISQUE (1 à 5 chacun).

Chaque cran remplace un groupe de réglages de la stratégie et du risque.
Les valeurs restent bornées par les plafonds codés dans config.py : aucun
cran ne peut dépasser ces limites.

RISQUE : un cran plus haut vise des gains plus grands par trade (objectif de
prise de bénéfice plus éloigné, positions plus grosses, actifs plus volatils
acceptés) au prix d'une proportion plus faible de trades qui atteignent leur
objectif et de pertes plus fortes quand ça tourne mal.

Le stop de sécurité par trade (risk.max_loss_per_trade_pct) ne dépend PAS des
curseurs : il s'applique toujours.
"""
from __future__ import annotations

from pathlib import Path

import yaml

TF_MINUTES = {"1h": 60, "4h": 240, "1d": 1440}
# bornes d'ATR/prix « normales » par unité de temps (volatilité utile)
ATR_BOUNDS = {"1h": (0.004, 0.04), "4h": (0.01, 0.08), "1d": (0.025, 0.16)}

DUREE = {
    1: {"label": "Très court", "desc": "quelques heures à 12 h ; décisions toutes les heures ; frais plus lourds",
        "timeframe": "1h", "max_hold_bars": 12, "breakout_lookback": 12, "sma_fast": 12, "sma_slow": 36, "cooldown_bars": 4},
    2: {"label": "Court", "desc": "quelques heures à 2 jours ; décisions toutes les heures",
        "timeframe": "1h", "max_hold_bars": 48, "breakout_lookback": 24, "sma_fast": 20, "sma_slow": 50, "cooldown_bars": 6},
    3: {"label": "Court / moyen", "desc": "1 à 5 jours ; décisions toutes les 4 h",
        "timeframe": "4h", "max_hold_bars": 30, "breakout_lookback": 20, "sma_fast": 20, "sma_slow": 50, "cooldown_bars": 6},
    4: {"label": "Moyen", "desc": "1 à 10 jours ; décisions toutes les 4 h",
        "timeframe": "4h", "max_hold_bars": 60, "breakout_lookback": 20, "sma_fast": 20, "sma_slow": 50, "cooldown_bars": 6},
    5: {"label": "Moyen / long", "desc": "quelques jours à 3 semaines ; une décision par jour",
        "timeframe": "1d", "max_hold_bars": 21, "breakout_lookback": 20, "sma_fast": 20, "sma_slow": 50, "cooldown_bars": 3},
}

RISQUE = {
    1: {"label": "Prudent", "desc": "petits objectifs souvent atteints, petites positions, 2 trades max en même temps",
        "risk_per_trade_pct": 0.005, "max_position_pct": 0.20, "max_positions": 2, "max_total_exposure_pct": 0.60,
        "take_profit_r": 1.0, "stop_atr_mult": 1.5, "vol_mult": 0.6},
    2: {"label": "Modéré", "desc": "objectif à 1,5 fois la perte acceptée, 3 trades max",
        "risk_per_trade_pct": 0.010, "max_position_pct": 0.25, "max_positions": 3, "max_total_exposure_pct": 0.70,
        "take_profit_r": 1.5, "stop_atr_mult": 2.0, "vol_mult": 0.8},
    3: {"label": "Équilibré", "desc": "objectif à 2,5 fois la perte acceptée, 3 trades max",
        "risk_per_trade_pct": 0.015, "max_position_pct": 0.30, "max_positions": 3, "max_total_exposure_pct": 0.80,
        "take_profit_r": 2.5, "stop_atr_mult": 2.0, "vol_mult": 1.0},
    4: {"label": "Dynamique", "desc": "objectif à 4 fois la perte acceptée, actifs plus volatils, 4 trades max",
        "risk_per_trade_pct": 0.020, "max_position_pct": 0.35, "max_positions": 4, "max_total_exposure_pct": 0.90,
        "take_profit_r": 4.0, "stop_atr_mult": 2.5, "vol_mult": 1.25},
    5: {"label": "Agressif", "desc": "pas d'objectif fixe (on laisse courir), positions plus grosses, 5 trades max",
        "risk_per_trade_pct": 0.030, "max_position_pct": 0.40, "max_positions": 5, "max_total_exposure_pct": 0.95,
        "take_profit_r": None, "stop_atr_mult": 3.0, "vol_mult": 1.5},
}


METHODES = {
    "cassure": "achète la cassure d'un plus haut récent dans une tendance haussière",
    "tendance": "momentum : achète ce qui monte sur 7 et 30 jours, le plus régulier d'abord",
    "retour": "retour à la moyenne : achète un repli marqué dans une tendance de fond haussière",
}


def read_levels(cfg: dict, base_dir: str | Path = ".") -> tuple[int, int]:
    r = cfg["reglages"]
    duree, risque = int(r["duree"]), int(r["risque"])
    p = Path(base_dir) / r["fichier"]
    if p.exists():
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        duree = int(data.get("duree", duree))
        risque = int(data.get("risque", risque))
        if data.get("methode"):
            cfg["strategy"]["mode"] = str(data["methode"])
    if duree not in DUREE or risque not in RISQUE:
        raise ValueError("les curseurs doivent valoir 1 à 5")
    return duree, risque


def write_levels(cfg: dict, duree: int, risque: int, base_dir: str | Path = ".",
                 methode: str | None = None) -> Path:
    if int(duree) not in DUREE or int(risque) not in RISQUE:
        raise ValueError("les curseurs doivent valoir 1 à 5")
    methode = methode or cfg["strategy"].get("mode", "cassure")
    if methode not in METHODES:
        raise ValueError("méthode inconnue")
    p = Path(base_dir) / cfg["reglages"]["fichier"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# Écrit par le panneau ou la commande reglages\nduree: {int(duree)}\nrisque: {int(risque)}\nmethode: {methode}\n",
                 encoding="utf-8")
    return p


def apply_presets(cfg: dict, duree: int, risque: int) -> None:
    d, r = DUREE[duree], RISQUE[risque]
    s = cfg["strategy"]
    for k in ("timeframe", "max_hold_bars", "breakout_lookback", "sma_fast", "sma_slow", "cooldown_bars"):
        s[k] = d[k]
    tf = d["timeframe"]
    bars_day = 1440 // TF_MINUTES[tf]
    s["regime_sma"] = 30 * bars_day                         # moyenne du BTC sur ≈ 30 jours
    lo, hi = ATR_BOUNDS[tf]
    s["min_atr_pct"] = lo
    s["max_atr_pct"] = round(hi * r["vol_mult"], 4)
    s["stop_atr_mult"] = r["stop_atr_mult"]
    s["take_profit_r"] = r["take_profit_r"]
    cfg["universe"]["min_history_bars"] = s["regime_sma"] + 70
    risk = cfg["risk"]
    for k in ("risk_per_trade_pct", "max_position_pct", "max_positions", "max_total_exposure_pct"):
        risk[k] = r[k]
    cfg["reglages"]["duree"], cfg["reglages"]["risque"] = duree, risque
    cfg["reglages"]["resume"] = (f"Méthode {s.get('mode', 'cassure')} · Durée {duree} ({d['label']}) · "
                                 f"Risque {risque} ({r['label']})")
