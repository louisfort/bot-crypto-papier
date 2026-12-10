"""Contrôles de risque DÉTERMINISTES, indépendants de la stratégie et de toute IA.

États possibles :
  ACTIVE         fonctionnement normal
  DAILY_PAUSE    achats suspendus jusqu'au jour UTC suivant (perte du jour trop forte)
  HALTED         arrêt de sécurité : seuil des 50 % atteint, arrêt d'urgence (STOP)
                 ou incohérence détectée. Seule une action manuelle le lève.

Le seuil des 50 % est un SEUIL D'ALERTE ET D'ARRÊT, pas une perte maximale
garantie : un krach brutal, une panne de la plateforme ou un trou de prix
peuvent faire tomber le compte bien en dessous avant que l'arrêt n'agisse.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .alerts import Alerter
from .models import EquityInfo
from .state import Store


def utc_day(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


class RiskManager:
    def __init__(self, cfg: dict, store: Store, alerter: Alerter, base_dir: str | Path = "."):
        self.cfg = cfg
        self.r = cfg["risk"]
        self.store = store
        self.alerter = alerter
        self.base = Path(base_dir)

    # --- état -------------------------------------------------------------
    @property
    def halted(self) -> bool:
        return bool(self.store.get("halted", False))

    def state(self, now_ms: int) -> str:
        if self.halted:
            return "HALTED"
        if self.store.get("daily_pause_day") == utc_day(now_ms):
            return "DAILY_PAUSE"
        return "ACTIVE"

    def reference(self, eq: EquityInfo) -> float:
        override = self.store.get("reference_override")
        return float(override) if override else eq.reference_capital

    def halt_threshold(self, eq: EquityInfo) -> float:
        if self.r["halt_mode"] == "absolute":
            return float(self.r["halt_absolute_eur"])
        return self.r["halt_level"] * self.reference(eq)

    def halt(self, now_ms: int, reason: str, eq: Optional[EquityInfo], broker=None) -> None:
        if self.halted:
            return
        self.store.set("halted", True)
        self.store.set("halt_reason", reason)
        self.store.set("halt_ts", now_ms)
        detail = ""
        if eq is not None:
            detail = (f" Equity estimée {eq.equity:.2f} €, prudente {eq.conservative_equity:.2f} €,"
                      f" liquidités {eq.cash:.2f} €, capital de référence {self.reference(eq):.2f} €.")
        self.store.log_event(now_ms, "URGENT", "halt", reason + "." + detail)
        canceled = broker.cancel_open(side="buy", note="annulé : arrêt de sécurité") if broker else 0
        policy = self.r["on_halt"]
        policy_txt = {"pause_all": "Aucune vente automatique : positions conservées en l'état.",
                      "pause_buys_keep_exits": "Les sorties de la stratégie (stops) restent actives.",
                      "liquidate": "Vente de toutes les positions demandée (option choisie)."}[policy]
        self.alerter.send("URGENT", "ARRÊT DE SÉCURITÉ — revue manuelle requise",
                          f"{reason}.{detail} Ordres d'achat en attente annulés : {canceled}. {policy_txt}"
                          " Relance uniquement avec la commande resume après vérification.")

    # --- évaluation à chaque contrôle ------------------------------------
    def assess(self, now_ms: int, eq: EquityInfo, broker=None) -> str:
        kill = self.base / self.cfg["kill_switch_file"]
        if kill.exists() and not self.halted:
            self.halt(now_ms, "Arrêt d'urgence manuel (fichier STOP présent)", eq, broker)

        # Prix incertains trop longtemps -> alerte
        if eq.uncertain_symbols:
            since = self.store.get("uncertain_since") or now_ms
            self.store.set("uncertain_since", since)
            if (now_ms - since) > self.r["max_uncertain_minutes"] * 60_000 and not self.store.get("uncertain_alerted"):
                self.alerter.send("WARNING", "Prix indisponibles",
                                  f"Pas de prix frais depuis {self.r['max_uncertain_minutes']} min pour "
                                  f"{', '.join(eq.uncertain_symbols)}. Valorisation prudente utilisée.")
                self.store.set("uncertain_alerted", True)
        else:
            self.store.set("uncertain_since", None)
            self.store.set("uncertain_alerted", False)

        ref = self.reference(eq)
        level_eq = eq.conservative_equity

        # Seuil principal (50 % par défaut)
        thr = self.halt_threshold(eq)
        if level_eq <= thr and not self.halted:
            self.halt(now_ms, f"Equity prudente {level_eq:.2f} € ≤ seuil {thr:.2f} €", eq, broker)

        # Paliers d'avertissement (80 %, 65 % par défaut)
        warned = set(self.store.get("warned_levels", []))
        for lvl in sorted(self.r["warn_levels"], reverse=True):
            key = f"{lvl:.4f}"
            if level_eq <= lvl * ref and key not in warned:
                warned.add(key)
                self.alerter.send("WARNING", f"Palier {lvl:.0%} franchi",
                                  f"Equity prudente {level_eq:.2f} € ≤ {lvl:.0%} du capital de référence "
                                  f"({lvl * ref:.2f} €). Aucune action automatique supplémentaire.")
            elif level_eq > lvl * ref * 1.02 and key in warned:
                warned.discard(key)  # réarmement après remontée nette
        self.store.set("warned_levels", sorted(warned))

        # Perte journalière maximale
        day = utc_day(now_ms)
        if self.store.get("daily_anchor_day") != day:
            self.store.set("daily_anchor_day", day)
            self.store.set("daily_start_equity", eq.equity)
        start = float(self.store.get("daily_start_equity") or eq.equity)
        if (eq.equity <= start * (1 - self.r["max_daily_loss_pct"])
                and self.store.get("daily_pause_day") != day and not self.halted):
            self.store.set("daily_pause_day", day)
            self.store.log_event(now_ms, "WARNING", "daily_pause", f"perte du jour > {self.r['max_daily_loss_pct']:.0%}")
            if broker:
                broker.cancel_open(side="buy", note="annulé : perte journalière max")
            self.alerter.send("WARNING", "Achats suspendus pour la journée",
                              f"Equity {eq.equity:.2f} € vs {start:.2f} € en début de journée UTC "
                              f"(limite {self.r['max_daily_loss_pct']:.0%}). Reprise automatique demain 00:00 UTC.")
        return self.state(now_ms)

    # --- autorisations ----------------------------------------------------
    def can_open_new(self, now_ms: int) -> tuple[bool, str]:
        st = self.state(now_ms)
        if st == "HALTED":
            return False, f"arrêt de sécurité : {self.store.get('halt_reason')}"
        if st == "DAILY_PAUSE":
            return False, "perte journalière max atteinte"
        return True, "ok"

    def can_exit(self) -> bool:
        return (not self.halted) or self.r["on_halt"] in ("pause_buys_keep_exits", "liquidate")

    def check_new_position(self, notional: float, eq: EquityInfo, current_exposure: float,
                           open_buy_notional: float, n_positions: int, n_open_buys: int,
                           spread_pct: float, min_order: float, cash: float, fee: float) -> tuple[bool, str]:
        if notional < min_order:
            return False, f"montant {notional:.2f} € < minimum {min_order:.2f} €"
        if notional > self.r["max_position_pct"] * eq.equity + 1e-9:
            return False, "dépasse la taille max par position"
        if current_exposure + open_buy_notional + notional > self.r["max_total_exposure_pct"] * eq.equity + 1e-9:
            return False, "dépasse l'exposition totale max"
        if n_positions + n_open_buys >= self.r["max_positions"]:
            return False, "nombre max de positions atteint"
        if spread_pct > self.r["max_spread_pct"]:
            return False, f"spread {spread_pct:.2%} > max"
        if notional * (1 + fee) > cash:
            return False, "liquidités insuffisantes"
        return True, "ok"

    # --- reprise manuelle -------------------------------------------------
    def resume(self, now_ms: int, eq: EquityInfo, rebase: bool = False) -> tuple[bool, str]:
        if not self.halted:
            return True, "le bot n'était pas à l'arrêt"
        if (self.base / self.cfg["kill_switch_file"]).exists():
            return False, "supprime d'abord le fichier STOP"
        if eq.conservative_equity <= self.halt_threshold(eq) and not rebase:
            return False, ("equity toujours sous le seuil : relance refusée. Utilise --rebase pour "
                           "redéfinir consciemment le capital de référence à la valeur actuelle.")
        if rebase:
            self.store.set("reference_override", eq.equity)
            self.store.set("warned_levels", [])
        self.store.set("halted", False)
        self.store.log_event(now_ms, "INFO", "resume", f"relance manuelle (rebase={rebase})")
        self.alerter.send("INFO", "Relance manuelle", f"Bot relancé. Référence : {self.reference(eq):.2f} €")
        return True, "relancé"
