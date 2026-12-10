"""Filtre « actualités » DÉTERMINISTE (phase 1).

Ce module ne prédit rien. Il peut seulement BLOQUER de nouveaux achats :
  * autour d'événements programmés à fort impact (BCE, Fed, CPI US...) listés
    dans config/events.csv ;
  * quand un fichier PAUSE_NEWS existe (pause manuelle, ex. piratage d'une
    plateforme annoncé) ;
  * (phase 2, désactivé) quand un classifieur externe signale « risk_off ».

Sécurité : aucune sortie de ce module ne peut acheter, vendre, modifier les
limites de risque ou lire des secrets. Le contenu externe (articles, flux RSS,
réponses d'un modèle de langage) est traité comme une donnée non fiable : il
ne peut produire qu'un booléen « bloquer les achats », validé par du code.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path


def _parse_utc(s: str) -> int:
    dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class NewsGate:
    def __init__(self, cfg: dict, base_dir: str | Path = "."):
        self.cfg = cfg["news"]
        self.base = Path(base_dir)
        self.events: list[tuple[int, str, str]] = []
        self.external_risk_off: bool = False   # alimenté en phase 2 uniquement
        if self.cfg.get("enabled"):
            self._load_events()

    def _load_events(self) -> None:
        p = self.base / self.cfg["events_file"]
        if not p.exists():
            return
        with p.open("r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    if row.get("impact", "").strip().lower() == "high":
                        self.events.append((_parse_utc(row["time_utc"]), row.get("label", ""), "high"))
                except (KeyError, ValueError):
                    continue  # ligne invalide ignorée (et non interprétée)

    def set_external_risk_off(self, flag: object) -> None:
        """Seule porte d'entrée pour un signal externe : accepte uniquement un vrai booléen."""
        self.external_risk_off = flag is True

    def block_reason(self, now_ms: int) -> str | None:
        if not self.cfg.get("enabled"):
            return None
        if (self.base / self.cfg["manual_pause_file"]).exists():
            return "pause manuelle actualités (fichier PAUSE_NEWS présent)"
        before = self.cfg["block_before_min"] * 60_000
        after = self.cfg["block_after_min"] * 60_000
        for ts, label, _ in self.events:
            if ts - before <= now_ms <= ts + after:
                return f"événement programmé à fort impact : {label}"
        if self.external_risk_off:
            return "signal externe risk_off"
        return None
