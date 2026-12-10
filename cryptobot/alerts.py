"""Alertes : console + fichier toujours ; ntfy et/ou Telegram si configurés.

Les adresses et jetons sont lus dans les variables d'environnement (fichier
.env), jamais dans le code ni dans les logs. Une alerte qui n'a pas pu partir
est mise en file d'attente (SQLite) et renvoyée au cycle suivant. Un échec
d'envoi ne lève jamais le blocage de sécurité : le bot reste en pause.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, Optional

from .state import Store

LEVELS = {"INFO": 0, "WARNING": 1, "URGENT": 2}


class Alerter:
    def __init__(self, cfg: dict, store: Store, now_ms: Callable[[], int],
                 transport: Optional[Callable[[str, str, str, str], None]] = None, quiet: bool = False):
        self.cfg = cfg["alerts"]
        self.store = store
        self.now_ms = now_ms
        self.quiet = quiet
        # transport(channel, level, title, body) : remplaçable pour les tests
        self.transport = transport or self._http_transport
        self.sent: list[tuple[str, str, str]] = []

    def external_channels(self) -> list[str]:
        ch = []
        if os.environ.get(self.cfg["ntfy_url_env"]):
            ch.append("ntfy")
        if os.environ.get(self.cfg["telegram_token_env"]) and os.environ.get(self.cfg["telegram_chat_env"]):
            ch.append("telegram")
        return ch

    def send(self, level: str, title: str, body: str) -> None:
        ts = self.now_ms()
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(ts / 1000))} UTC] {level} | {title} | {body}"
        self.sent.append((level, title, body))
        if self.cfg.get("console", True) and not self.quiet:
            banner = "!" * 70 if level == "URGENT" else ""
            print("\n".join(x for x in (banner, line, banner) if x))
        if self.cfg.get("file"):
            p = Path(self.cfg["file"])
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        self.store.log_event(ts, level, "alert", f"{title} | {body}")
        channels = self.external_channels()
        if LEVELS[level] >= LEVELS["WARNING"] and channels:
            failed = self._deliver(channels, level, title, body)
            if failed:
                self.store.outbox_add(ts, level, title, body, failed)

    def _deliver(self, channels: list[str], level: str, title: str, body: str) -> list[str]:
        failed = []
        for ch in channels:
            try:
                self.transport(ch, level, title, body)
            except Exception as exc:  # noqa: BLE001 - on veut tout capturer ici
                failed.append(ch)
                self.store.log_event(self.now_ms(), "WARNING", "alert_delivery_failed", f"{ch}: {type(exc).__name__}")
        return failed

    def retry_pending(self) -> int:
        """Renvoie les alertes en attente. Retourne le nombre encore en échec."""
        still = 0
        for item in self.store.outbox_items():
            failed = self._deliver(item["pending"], item["level"], item["title"], item["body"])
            self.store.outbox_update(item["id"], failed, "échec" if failed else None)
            still += 1 if failed else 0
        return still

    def _http_transport(self, channel: str, level: str, title: str, body: str) -> None:
        import requests
        if channel == "ntfy":
            url = os.environ[self.cfg["ntfy_url_env"]]
            prio = {"URGENT": "5", "WARNING": "4"}.get(level, "3")
            r = requests.post(url, data=body.encode("utf-8"), timeout=10,
                              headers={"Title": title.encode("utf-8"), "Priority": prio})
            r.raise_for_status()
        elif channel == "telegram":
            token = os.environ[self.cfg["telegram_token_env"]]
            chat = os.environ[self.cfg["telegram_chat_env"]]
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=10,
                              json={"chat_id": chat, "text": f"{level} — {title}\n{body}"})
            r.raise_for_status()
