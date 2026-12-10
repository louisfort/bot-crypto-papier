"""Chargement et validation de la configuration.

Les limites de risque viennent du fichier YAML, mais elles sont bornées par des
plafonds écrits dans le code (HARD_CEILINGS). Un fichier de config qui dépasse
ces plafonds est refusé : ni toi par erreur, ni un module externe ne peut
relâcher les garde-fous au-delà de ces bornes sans modifier le code source.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import yaml

DEFAULTS: dict = {
    "mode": "paper",
    "exchange": {
        "id": "bitstamp",
        "quote": "EUR",
        # Frais par défaut (palier le plus bas). À CONFIRMER dans ton compte :
        # le bot réel (phase 3) lira les frais réels via l'API.
        "fees": {"maker": 0.0030, "taker": 0.0040},
        "min_order_eur": 10.0,
    },
    "capital": {"initial_eur": 100.0},
    "strategy": {
        "timeframe": "4h",
        "sma_fast": 20,
        "sma_slow": 50,
        "breakout_lookback": 20,
        "atr_period": 14,
        "min_atr_pct": 0.01,
        "max_atr_pct": 0.08,
        "regime_symbol": "BTC/EUR",
        "regime_sma": 180,
        "stop_atr_mult": 2.0,
        "trail_atr_mult": 3.0,
        "max_hold_bars": 60,
        "cooldown_bars": 6,
        "take_profit_r": None,
        "mode": "cassure",            # cassure | tendance | retour
        "regime_filter": True,        # n'acheter que si le BTC est au-dessus de sa moyenne 30 j
        "let_winners_run": True,      # la durée max ne coupe pas un trade gagnant d'au moins 1 R
        "trend_exit": True,
        "reversion_max_bars": 12,
    },
    "reglages": {"actifs": True, "fichier": "config/reglages.yaml", "duree": 3, "risque": 3},
    "universe": {
        "max_assets": 15,
        "min_avg_daily_volume_eur": 2_000_000.0,
        "max_spread_pct": 0.005,
        "min_history_bars": 250,
        "max_gap_bars": 2,
        "max_zero_volume_share": 0.05,
        "max_abs_move_24h": 0.25,
        "max_min_order_share": 0.15,
        "exclude_bases": ["USDC", "USDT", "EURC", "EURT", "DAI", "PYUSD", "EURI", "EUROP", "RLUSD", "EURQ", "EURCV", "USDG", "PAXG", "XAUT"],
        "blocklist_file": "config/blocklist.txt",
    },
    "risk": {
        "risk_per_trade_pct": 0.015,
        "max_position_pct": 0.30,
        "max_total_exposure_pct": 0.80,
        "max_positions": 3,
        "max_daily_loss_pct": 0.06,
        "max_spread_pct": 0.005,
        "max_orders_per_hour": 4,
        "max_orders_per_day": 12,
        "warn_levels": [0.80, 0.65],
        "halt_level": 0.50,
        "halt_mode": "relative",
        "halt_absolute_eur": 50.0,
        "on_halt": "pause_all",
        "stale_candle_grace_min": 20,
        "stale_price_max_sec": 180,
        "uncertain_price_haircut": 0.10,
        "max_uncertain_minutes": 30,
        # Stop de sécurité par trade, indépendant de la stratégie et des curseurs :
        # un trade qui perd plus que ce pourcentage est coupé, même en pause.
        "max_loss_per_trade_pct": 0.15,
    },
    "costs": {
        "slippage_pct": 0.001,
        "default_spread_pct": {"BTC/EUR": 0.0008, "ETH/EUR": 0.0010, "default": 0.0030},
        "monthly_operating_eur": 0.0,
    },
    "paper": {"partial_fill_prob": 0.0, "partial_fill_ratio": 0.5},
    "news": {
        "enabled": True,
        "events_file": "config/events.csv",
        "block_before_min": 120,
        "block_after_min": 120,
        "manual_pause_file": "PAUSE_NEWS",
        "llm": {"enabled": False},
    },
    "wallets": {"enabled": False},
    "alerts": {
        "console": True,
        "file": "logs/alerts.log",
        "ntfy_url_env": "CRYPTOBOT_NTFY_URL",
        "telegram_token_env": "CRYPTOBOT_TELEGRAM_TOKEN",
        "telegram_chat_env": "CRYPTOBOT_TELEGRAM_CHAT_ID",
        "retry_minutes": 2,
    },
    "storage": {"db_path": "state/cryptobot.sqlite"},
    "loop": {"poll_seconds": 60},
    "kill_switch_file": "STOP",
}

# (section, clé) -> (minimum autorisé, maximum autorisé)
HARD_CEILINGS = {
    ("risk", "risk_per_trade_pct"): (0.001, 0.03),
    ("risk", "max_position_pct"): (0.05, 0.50),
    ("risk", "max_total_exposure_pct"): (0.10, 1.00),
    ("risk", "max_positions"): (1, 5),
    ("risk", "max_daily_loss_pct"): (0.01, 0.20),
    ("risk", "max_spread_pct"): (0.0005, 0.02),
    ("risk", "max_orders_per_hour"): (1, 10),
    ("risk", "max_orders_per_day"): (1, 40),
    ("risk", "halt_level"): (0.30, 0.90),
    ("costs", "slippage_pct"): (0.0, 0.05),
    ("risk", "max_loss_per_trade_pct"): (0.02, 0.30),
}

VALID_ON_HALT = {"pause_all", "pause_buys_keep_exits", "liquidate"}
TIMEFRAME_MINUTES = {"1h": 60, "4h": 240, "1d": 1440}


class ConfigError(Exception):
    pass


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def validate(cfg: dict) -> None:
    if cfg["mode"] not in ("paper", "live"):
        raise ConfigError("mode doit valoir 'paper' ou 'live'")
    for (sec, key), (lo, hi) in HARD_CEILINGS.items():
        val = cfg[sec][key]
        if not (lo <= val <= hi):
            raise ConfigError(f"{sec}.{key}={val} hors des bornes autorisées [{lo}, {hi}]")
    r = cfg["risk"]
    if r["on_halt"] not in VALID_ON_HALT:
        raise ConfigError(f"risk.on_halt doit être dans {sorted(VALID_ON_HALT)}")
    if r["halt_mode"] not in ("relative", "absolute"):
        raise ConfigError("risk.halt_mode doit valoir 'relative' ou 'absolute'")
    if any(not (r["halt_level"] < w < 1.0) for w in r["warn_levels"]):
        raise ConfigError("chaque warn_level doit être entre halt_level et 1.0")
    if r["max_position_pct"] > r["max_total_exposure_pct"]:
        raise ConfigError("max_position_pct ne peut pas dépasser max_total_exposure_pct")
    if cfg["strategy"]["timeframe"] not in TIMEFRAME_MINUTES:
        raise ConfigError(f"timeframe doit être dans {list(TIMEFRAME_MINUTES)}")
    if cfg["strategy"]["mode"] not in ("cassure", "tendance", "retour"):
        raise ConfigError("strategy.mode doit valoir cassure, tendance ou retour")
    if cfg["capital"]["initial_eur"] <= 0:
        raise ConfigError("capital.initial_eur doit être positif")
    if cfg["exchange"]["quote"] != "EUR":
        raise ConfigError("Phase 1 : seules les paires en EUR sont prises en charge")


def config_hash(cfg: dict) -> str:
    raw = json.dumps(cfg, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def load_config(path: str | Path | None = None, overrides: dict | None = None,
                base_dir: str | Path = ".") -> dict:
    """Fusion défauts + config.yaml + curseurs (reglages.yaml) + overrides, puis validation."""
    from .presets import apply_presets, read_levels
    user: dict = {}
    if path is not None:
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"Fichier de configuration introuvable : {p}")
        with p.open("r", encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
    cfg = _deep_merge(DEFAULTS, user)
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    if cfg["reglages"].get("actifs", True):
        try:
            duree, risque = read_levels(cfg, base_dir)
        except ValueError as e:
            raise ConfigError(str(e)) from e
        apply_presets(cfg, duree, risque)
        if overrides:  # un override explicite (tests) garde la priorité
            for sec, vals in overrides.items():
                if isinstance(vals, dict) and sec in ("strategy", "risk", "universe"):
                    cfg[sec].update(vals)
    validate(cfg)
    cfg["_hash"] = config_hash(cfg)
    return cfg


def apply_in_place(cfg: dict, new: dict) -> None:
    """Remplace le contenu de cfg sans casser les références des modules qui le lisent."""
    for k, v in new.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            apply_in_place(cfg[k], v)
            for gone in [x for x in cfg[k] if x not in v]:
                del cfg[k][gone]
        else:
            cfg[k] = v


def timeframe_minutes(cfg: dict) -> int:
    return TIMEFRAME_MINUTES[cfg["strategy"]["timeframe"]]


def spread_for(cfg: dict, symbol: str) -> float:
    table = cfg["costs"]["default_spread_pct"]
    return float(table.get(symbol, table.get("default", 0.003)))
