"""Historique horaire public de data.binance.vision (paires USDT), pour le laboratoire 4-24 h.

Sert uniquement de SOURCE DE PRIX (marché très liquide, beaucoup de cryptos).
Binance n'est pas agréée MiCA : ne pas y ouvrir de compte depuis la France.
Testé le 10/12/2026.
"""
from __future__ import annotations

import csv
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests

BASE = "https://data.binance.vision/data/spot"
SYMBOLES_DEFAUT = ("BTC ETH SOL XRP DOGE ADA AVAX LINK DOT LTC BCH TRX NEAR APT ARB OP SUI SEI INJ TIA PEPE SHIB "
                   "BONK WIF FLOKI FET RENDER TAO WLD ENA JUP PYTH ONDO HBAR AAVE UNI CRV LDO ETC FIL ATOM ICP ALGO "
                   "XLM TRUMP PENGU VIRTUAL NEIRO PNUT JASMY GALA SAND MANA AXS CHZ IMX STX ORDI NOT BOME TURBO "
                   "PEOPLE ACT 1000SATS WLFI").split()


def _get(url: str) -> list:
    r = requests.get(url, timeout=30)
    if r.status_code != 200:
        return []
    z = zipfile.ZipFile(io.BytesIO(r.content))
    rows = list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8")))
    return [x for x in rows if x and x[0].isdigit()]


def download(out_dir: str | Path, jours: int = 280, symboles=SYMBOLES_DEFAUT, aujourd_hui: date | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    today = aujourd_hui or date.today()
    start = today - timedelta(days=jours)
    months, d = [], date(start.year, start.month, 1)
    while (d.year, d.month) < (today.year, today.month):
        months.append(f"{d:%Y-%m}")
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    days = [f"{today.replace(day=k):%Y-%m-%d}" for k in range(1, today.day)]

    def one(sym: str):
        p = f"{sym}USDT"
        rows = []
        for m in months:
            rows += _get(f"{BASE}/monthly/klines/{p}/1h/{p}-1h-{m}.zip")
        for dd in days:
            rows += _get(f"{BASE}/daily/klines/{p}/1h/{p}-1h-{dd}.zip")
        if rows:
            with (out / f"{sym}-USDT.csv").open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ts", "open", "high", "low", "close", "volume", "quote_volume"])
                for x in rows:
                    ts = int(x[0])
                    w.writerow([ts // 1000 if ts > 10**14 else ts, x[1], x[2], x[3], x[4], x[5], x[7]])
        return sym, len(rows)

    with ThreadPoolExecutor(6) as ex:
        return dict(ex.map(one, symboles))
