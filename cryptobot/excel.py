"""Récapitulatif Excel : relevé toutes les 4 heures + journal de chaque trade.

Feuilles :
  Trades                 une ligne par trade (ouvert ou clôturé)
  Relevés 4h             un relevé du compte toutes les 4 heures
  Positions par relevé   le détail des positions ouvertes à chaque relevé
  Réglages               curseurs et limites actifs pendant le test

Les gains et pourcentages sont des FORMULES Excel (recalculées à l'ouverture).
Les montants sont ceux d'une simulation : argent fictif.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from .models import MarketQuote
from .state import Store

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/Paris")
    TZ_LABEL = "heure de Paris"
except Exception:  # sous Windows sans le paquet tzdata
    TZ = timezone.utc
    TZ_LABEL = "UTC"

FONT = "Arial"
EUR = '#,##0.00 "€";-#,##0.00 "€";"-"'
PRICE = '#,##0.00##'
PCT = '0.00%;-0.00%;"-"'
DATE = "dd/mm/yyyy hh:mm"

REASONS = {"objectif": "Objectif de gain atteint", "duree_24h": "Fin des 24 h", "duree_max": "Durée max atteinte", "retour_moyenne": "Retour à la moyenne",
           "stop": "Stop (perte limitée ou gain sécurisé)", "stop_securite": "Stop de sécurité", "take_profit": "Objectif atteint",
           "trend_exit": "Fin de tendance", "time_exit": "Durée max atteinte", "halt_liquidate": "Vente sur arrêt",
           "momentum_exit": "Fin du momentum"}


def local_dt(ts_ms: int) -> datetime:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).astimezone(TZ).replace(tzinfo=None)


def take_snapshot(cfg: dict, store: Store, portfolio, quotes: dict[str, MarketQuote], now_ms: int, state: str) -> dict:
    """Enregistre un relevé (appelé toutes les 4 heures)."""
    eq = portfolio.equity(quotes)
    exit_cost = cfg["exchange"]["fees"]["taker"] + cfg["costs"]["slippage_pct"]
    last_bid = store.get("last_bid", {}) or {}
    positions = []
    for sym, p in portfolio.positions.items():
        bid = last_bid.get(sym, p.entry_price)
        positions.append({"id": p.trade_id, "symbol": sym, "entry_ts": p.entry_ts, "entry_price": p.entry_price,
                          "stake": p.entry_price * p.qty + p.entry_fee,
                          "value": p.qty * bid * (1 - exit_cost), "bid": bid, "stop": p.stop_price})
    snap = {"ts": now_ms, "equity": eq.equity, "cash": eq.cash, "invested": eq.positions_value,
            "contrib": store.net_contributions(), "fees": store.get("fees_paid", 0.0),
            "n_pos": len(positions), "positions": positions, "state": state,
            "duree": cfg["reglages"].get("duree"), "risque": cfg["reglages"].get("risque")}
    snaps = store.get("snapshots", []) or []
    snaps.append(snap)
    store.set("snapshots", snaps)
    return snap


def _header(ws, headers: list[str], widths: list[int]):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    ws.append(headers)
    fill = PatternFill("solid", start_color="1F3A5F")
    for i, cell in enumerate(ws[1], 1):
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=Side(style="thin", color="999999"))
        ws.column_dimensions[cell.column_letter].width = widths[i - 1]
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"


def _fmt(ws, row: int, formats: dict[int, str]):
    from openpyxl.styles import Font
    for col, fmt in formats.items():
        ws.cell(row=row, column=col).number_format = fmt
    for cell in ws[row]:
        if cell.font is None or cell.font.name != FONT:
            cell.font = Font(name=FONT, bold=cell.font.bold if cell.font else False)


def write_recap(cfg: dict, store: Store, path: str | Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Font, PatternFill

    snaps = store.get("snapshots", []) or []
    trades = store.get("trades", []) or []
    last = snaps[-1] if snaps else None
    wb = Workbook()

    # ---- Trades -------------------------------------------------------------
    ws = wb.active
    ws.title = "Trades"
    _header(ws, ["N° trade", "Crypto", f"Date d'ouverture ({TZ_LABEL})", "Mise de départ (€)", "Prix d'entrée (€)",
                 f"Date de clôture ({TZ_LABEL})", "Prix de sortie (€)", "Valeur de sortie ou actuelle (€)",
                 "Gain / perte (€)", "Gain / perte (%)", "Statut", "Motif de sortie", "Sens"],
            [9, 12, 20, 14, 14, 20, 14, 18, 14, 13, 22, 22, 22])
    rows = []
    for t in trades:
        rows.append([t.get("id"), t["symbol"], local_dt(t["entry_ts"]), t.get("stake"), t["entry_price"],
                     local_dt(t["exit_ts"]), t["exit_price"], t.get("exit_value"), "Clôturé",
                     REASONS.get(t.get("reason", ""), t.get("reason", "")),
                     "baisse (vente à découvert)" if t.get("side") == "short" else "hausse (achat)"])
    if last:
        for p in last["positions"]:
            rows.append([p["id"], p["symbol"], local_dt(p["entry_ts"]), p["stake"], p["entry_price"],
                         None, None, p["value"], "Ouvert (valeur estimée)", "",
                         "baisse (vente à découvert)" if "baisse" in p["symbol"] else "hausse (achat)"])
    rows.sort(key=lambda r: (r[2], r[0] or 0))
    for r in rows:
        ws.append(r[:8] + [None, None] + r[8:])
        n = ws.max_row
        ws.cell(row=n, column=9, value=f"=H{n}-D{n}")
        ws.cell(row=n, column=10, value=f'=IF(D{n}=0,"",I{n}/D{n})')
        _fmt(ws, n, {3: DATE, 4: EUR, 5: PRICE, 6: DATE, 7: PRICE, 8: EUR, 9: EUR, 10: PCT})
    first, end = 2, ws.max_row
    tot = end + 2
    ws.cell(row=tot, column=1, value="Total")
    ws.cell(row=tot, column=4, value=f"=SUM(D{first}:D{max(end, first)})" if rows else 0)
    ws.cell(row=tot, column=8, value=f"=SUM(H{first}:H{max(end, first)})" if rows else 0)
    ws.cell(row=tot, column=9, value=f"=H{tot}-D{tot}")
    ws.cell(row=tot, column=10, value=f'=IF(D{tot}=0,"",I{tot}/D{tot})')
    _fmt(ws, tot, {4: EUR, 8: EUR, 9: EUR, 10: PCT})
    for c in ws[tot]:
        c.font = Font(name=FONT, bold=True)
    ws.cell(row=tot + 1, column=1,
            value="Note : la mise inclut les frais d'achat ; la valeur de sortie est nette des frais de vente. "
                  "Les mises de trades successifs s'additionnent (le même argent est réinvesti).").font = Font(name=FONT, italic=True, size=9)
    green, red = PatternFill("solid", start_color="E3F4E8"), PatternFill("solid", start_color="FBE5E5")
    rng = f"I2:J{max(end, 2)}"
    ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=green))
    ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=red))

    # ---- Relevés 4h ---------------------------------------------------------
    w2 = wb.create_sheet("Relevés 4h")
    _header(w2, [f"Date du relevé ({TZ_LABEL})", "Valeur du compte (€)", "Liquidités (€)", "Investi (€)",
                 "Positions ouvertes", "Apports nets (€)", "Résultat cumulé (€)", "Résultat cumulé (%)",
                 "Frais cumulés (€)", "Curseur durée", "Curseur risque", "État"],
            [20, 16, 14, 13, 11, 14, 16, 14, 14, 10, 10, 14])
    for s in snaps:
        w2.append([local_dt(s["ts"]), s["equity"], s["cash"], s["invested"], s["n_pos"], s["contrib"],
                   None, None, s["fees"], s.get("duree"), s.get("risque"),
                   {"ACTIVE": "actif", "DAILY_PAUSE": "pause du jour", "HALTED": "ARRÊT"}.get(s["state"], s["state"])])
        n = w2.max_row
        w2.cell(row=n, column=7, value=f"=B{n}-F{n}")
        w2.cell(row=n, column=8, value=f'=IF(F{n}=0,"",G{n}/F{n})')
        _fmt(w2, n, {1: DATE, 2: EUR, 3: EUR, 4: EUR, 6: EUR, 7: EUR, 8: PCT, 9: EUR})
    if snaps:
        w2.conditional_formatting.add(f"G2:H{w2.max_row}", CellIsRule(operator="lessThan", formula=["0"], fill=red))
        w2.conditional_formatting.add(f"G2:H{w2.max_row}", CellIsRule(operator="greaterThan", formula=["0"], fill=green))

    # ---- Positions par relevé ----------------------------------------------
    w3 = wb.create_sheet("Positions par relevé")
    _header(w3, [f"Date du relevé ({TZ_LABEL})", "N° trade", "Crypto", "Mise de départ (€)", "Valeur actuelle (€)",
                 "Gain / perte (€)", "Gain / perte (%)", "Dernier prix (€)", "Stop actuel (€)"],
            [20, 9, 12, 14, 14, 14, 13, 14, 14])
    for s in snaps:
        for p in s["positions"]:
            w3.append([local_dt(s["ts"]), p["id"], p["symbol"], p["stake"], p["value"], None, None, p["bid"], p["stop"]])
            n = w3.max_row
            w3.cell(row=n, column=6, value=f"=E{n}-D{n}")
            w3.cell(row=n, column=7, value=f'=IF(D{n}=0,"",F{n}/D{n})')
            _fmt(w3, n, {1: DATE, 4: EUR, 5: EUR, 6: EUR, 7: PCT, 8: PRICE, 9: PRICE})

    # ---- Réglages -----------------------------------------------------------
    w4 = wb.create_sheet("Réglages")
    _header(w4, ["Paramètre", "Valeur"], [42, 46])
    s_, r_ = cfg["strategy"], cfg["risk"]
    for k, v in [("SIMULATION", "argent fictif, ordres simulés, prix réels ou synthétiques"),
                 ("Curseurs", cfg["reglages"].get("resume", "désactivés")),
                 ("Unité de temps des décisions", s_["timeframe"]),
                 ("Durée max d'un trade (bougies)", s_["max_hold_bars"]),
                 ("Objectif de gain (× perte acceptée)", s_.get("take_profit_r") or "aucun (stop suiveur)"),
                 ("Stop (× ATR)", s_["stop_atr_mult"]),
                 ("Stop de sécurité par trade", f"−{r_['max_loss_per_trade_pct']:.0%} (toujours actif)"),
                 ("Risque par trade", f"{r_['risk_per_trade_pct']:.1%} du compte"),
                 ("Taille max par position", f"{r_['max_position_pct']:.0%} du compte"),
                 ("Positions simultanées max", r_["max_positions"]),
                 ("Exposition totale max", f"{r_['max_total_exposure_pct']:.0%}"),
                 ("Seuil d'arrêt", f"{r_['halt_level']:.0%} des apports nets"),
                 ("Frais taker utilisés", f"{cfg['exchange']['fees']['taker']:.2%} (à confirmer)"),
                 ("Plateforme (prix)", cfg["exchange"]["id"]),
                 ("Fichier généré le", local_dt(int(datetime.now(timezone.utc).timestamp() * 1000)))]:
        w4.append([k, v])
        _fmt(w4, w4.max_row, {2: DATE} if isinstance(v, datetime) else {})

    # ---- écriture sûre (Excel peut verrouiller le fichier ouvert sous Windows)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    try:
        os.replace(tmp, out)
        return out
    except PermissionError:
        alt = out.with_name(f"{out.stem}_{datetime.now():%Y%m%d_%H%M}.xlsx")
        os.replace(tmp, alt)
        store.log_event(int(datetime.now(timezone.utc).timestamp() * 1000), "WARNING", "excel",
                        f"{out.name} ouvert dans Excel : copie écrite dans {alt.name}")
        return alt
