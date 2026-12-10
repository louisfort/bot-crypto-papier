"""Structures de données simples partagées par tous les modules."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Candle:
    ts: int          # début de la bougie, millisecondes UTC
    open: float
    high: float
    low: float
    close: float
    volume: float    # en unités de l'actif de base


@dataclass
class Position:
    symbol: str
    qty: float
    entry_price: float
    entry_ts: int
    entry_fee: float
    stop_price: float
    highest_close: float
    atr_at_entry: float
    bars_held: int = 0
    initial_stop: float = 0.0
    trade_id: int = 0


@dataclass
class Order:
    client_id: str
    symbol: str
    side: str            # "buy" | "sell"
    qty: float
    ref_price: float     # prix de référence au moment de la décision
    created_ts: int
    reason: str
    status: str = "open"  # open | partially_filled | filled | canceled | rejected
    filled_qty: float = 0.0
    avg_price: float = 0.0
    fee: float = 0.0
    note: str = ""


@dataclass
class Fill:
    client_id: str
    symbol: str
    side: str
    qty: float
    price: float
    fee: float
    ts: int
    spread_cost: float
    slippage_cost: float


@dataclass
class MarketQuote:
    """Prix exploitables pour un symbole à un instant donné."""
    bid: float
    ask: float
    ts: int              # horodatage de la donnée (ms)
    fresh: bool = True


@dataclass
class EquityInfo:
    equity: float                 # estimation centrale (bid - coûts de sortie)
    conservative_equity: float    # avec décote si prix incertains
    cash: float
    positions_value: float
    uncertain_symbols: list = field(default_factory=list)
    reference_capital: float = 0.0  # apports nets (dépôts - retraits)
