"""Persistance SQLite : ordres, exécutions, positions, état de risque, journal.

Tout ce qui compte est écrit sur disque AVANT d'agir, pour pouvoir redémarrer
après un crash sans dupliquer un ordre ni perdre la trace d'une position.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from .models import Fill, Order, Position

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS orders (
  client_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, qty REAL, ref_price REAL,
  created_ts INTEGER, reason TEXT, status TEXT, filled_qty REAL, avg_price REAL,
  fee REAL, note TEXT);
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT, symbol TEXT, side TEXT,
  qty REAL, price REAL, fee REAL, ts INTEGER, spread_cost REAL, slippage_cost REAL);
CREATE TABLE IF NOT EXISTS positions (symbol TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS cashflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, amount REAL, kind TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS equity (
  ts INTEGER PRIMARY KEY, equity REAL, conservative REAL, cash REAL, ref_capital REAL, state TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS alert_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, level TEXT, title TEXT, body TEXT,
  pending TEXT, attempts INTEGER DEFAULT 0, last_error TEXT);
"""


class Store:
    def __init__(self, db_path: str | Path = ":memory:"):
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(db_path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # --- clé / valeur -------------------------------------------------------
    def get(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (key, json.dumps(value)))
        self.db.commit()

    # --- ordres -------------------------------------------------------------
    def order_exists(self, client_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM orders WHERE client_id=?", (client_id,)).fetchone() is not None

    def insert_order(self, o: Order) -> None:
        # La clé primaire empêche physiquement l'insertion d'un doublon.
        self.db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            o.client_id, o.symbol, o.side, o.qty, o.ref_price, o.created_ts, o.reason,
            o.status, o.filled_qty, o.avg_price, o.fee, o.note))
        self.db.commit()

    def update_order(self, o: Order) -> None:
        self.db.execute("UPDATE orders SET status=?, filled_qty=?, avg_price=?, fee=?, note=? WHERE client_id=?",
                        (o.status, o.filled_qty, o.avg_price, o.fee, o.note, o.client_id))
        self.db.commit()

    def open_orders(self) -> list[Order]:
        rows = self.db.execute(
            "SELECT * FROM orders WHERE status IN ('open','partially_filled') ORDER BY created_ts").fetchall()
        return [Order(**dict(r)) for r in rows]

    def count_orders_since(self, ts_ms: int) -> int:
        return self.db.execute("SELECT COUNT(*) AS n FROM orders WHERE created_ts>=?", (ts_ms,)).fetchone()["n"]

    def all_orders(self) -> list[Order]:
        return [Order(**dict(r)) for r in self.db.execute("SELECT * FROM orders ORDER BY created_ts")]

    # --- exécutions ---------------------------------------------------------
    def insert_fill(self, f: Fill) -> None:
        self.db.execute(
            "INSERT INTO fills(client_id,symbol,side,qty,price,fee,ts,spread_cost,slippage_cost)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (f.client_id, f.symbol, f.side, f.qty, f.price, f.fee, f.ts, f.spread_cost, f.slippage_cost))
        self.db.commit()

    def fills(self) -> list[Fill]:
        rows = self.db.execute("SELECT * FROM fills ORDER BY id").fetchall()
        return [Fill(**{k: r[k] for k in r.keys() if k != "id"}) for r in rows]

    # --- positions ----------------------------------------------------------
    def save_position(self, p: Position) -> None:
        self.db.execute("INSERT OR REPLACE INTO positions VALUES (?,?)", (p.symbol, json.dumps(asdict(p))))
        self.db.commit()

    def delete_position(self, symbol: str) -> None:
        self.db.execute("DELETE FROM positions WHERE symbol=?", (symbol,))
        self.db.commit()

    def positions(self) -> dict[str, Position]:
        return {r["symbol"]: Position(**json.loads(r["data"]))
                for r in self.db.execute("SELECT * FROM positions")}

    # --- flux de trésorerie, equity, journal --------------------------------
    def add_cashflow(self, ts: int, amount: float, kind: str, note: str = "") -> None:
        self.db.execute("INSERT INTO cashflows(ts,amount,kind,note) VALUES (?,?,?,?)", (ts, amount, kind, note))
        self.db.commit()

    def net_contributions(self) -> float:
        row = self.db.execute("SELECT COALESCE(SUM(amount),0) AS s FROM cashflows").fetchone()
        return float(row["s"])

    def record_equity(self, ts: int, equity: float, conservative: float, cash: float, ref: float, state: str):
        self.db.execute("INSERT OR REPLACE INTO equity VALUES (?,?,?,?,?,?)",
                        (ts, equity, conservative, cash, ref, state))
        self.db.commit()

    def equity_curve(self) -> list[tuple]:
        return [tuple(r) for r in self.db.execute("SELECT ts, equity, conservative, ref_capital FROM equity ORDER BY ts")]

    def log_event(self, ts: int, level: str, kind: str, message: str) -> None:
        self.db.execute("INSERT INTO events(ts,level,kind,message) VALUES (?,?,?,?)", (ts, level, kind, message))
        self.db.commit()

    def events(self, kind: str | None = None) -> list[dict]:
        q = "SELECT * FROM events" + (" WHERE kind=?" if kind else "") + " ORDER BY id"
        return [dict(r) for r in self.db.execute(q, (kind,) if kind else ())]

    # --- file d'attente des alertes non délivrées ---------------------------
    def outbox_add(self, ts: int, level: str, title: str, body: str, pending: list[str]) -> None:
        self.db.execute("INSERT INTO alert_outbox(ts,level,title,body,pending) VALUES (?,?,?,?,?)",
                        (ts, level, title, body, json.dumps(pending)))
        self.db.commit()

    def outbox_items(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM alert_outbox WHERE pending != '[]' ORDER BY id").fetchall()
        return [dict(r) | {"pending": json.loads(r["pending"])} for r in rows]

    def outbox_update(self, item_id: int, pending: list[str], error: str | None) -> None:
        self.db.execute("UPDATE alert_outbox SET pending=?, attempts=attempts+1, last_error=? WHERE id=?",
                        (json.dumps(pending), error, item_id))
        self.db.commit()
