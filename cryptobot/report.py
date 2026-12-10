"""Rapports : état du compte (texte) et rapport HTML autonome."""
from __future__ import annotations

import html
import time
from pathlib import Path

from .state import Store


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts / 1000)) + " UTC"


def account_summary(cfg: dict, store: Store) -> dict:
    curve = store.equity_curve()
    last = curve[-1] if curve else None
    first_ts = curve[0][0] if curve else None
    months = ((last[0] - first_ts) / (30.44 * 86_400_000)) if last and first_ts else 0.0
    op_costs = months * cfg["costs"]["monthly_operating_eur"]
    contrib = store.net_contributions()
    last_bid = store.get("last_bid", {}) or {}
    positions = []
    unrealized = 0.0
    for sym, p in store.positions().items():
        px = last_bid.get(sym, p.entry_price)
        u = (px - p.entry_price) * p.qty - p.entry_fee
        unrealized += u
        positions.append({"symbol": sym, "qty": p.qty, "entry": p.entry_price, "last_bid": px,
                          "value": p.qty * px, "unrealized": u, "stop": p.stop_price, "bars": p.bars_held})
    equity = last[1] if last else contrib
    return {
        "mode": cfg["mode"], "halted": bool(store.get("halted", False)),
        "halt_reason": store.get("halt_reason"), "initial": cfg["capital"]["initial_eur"],
        "net_contributions": contrib, "equity": equity,
        "conservative": last[2] if last else contrib, "cash": store.get("cash", contrib),
        "realized_pnl": store.get("realized_pnl", 0.0), "unrealized_pnl": unrealized,
        "fees_paid": store.get("fees_paid", 0.0), "spread_slippage": store.get("spread_slippage_cost", 0.0),
        "operating_costs_est": op_costs, "net_after_costs": equity - contrib - op_costs,
        "positions": positions, "last_update": last[0] if last else None,
    }


def status_text(cfg: dict, store: Store) -> str:
    s = account_summary(cfg, store)
    lines = [
        f"Mode : {s['mode'].upper()}   |   État : {'ARRÊT DE SÉCURITÉ' if s['halted'] else 'actif'}",
    ]
    if s["halted"]:
        lines.append(f"  Motif : {s['halt_reason']}")
    lines += [
        f"Dernière mise à jour : {_fmt_ts(s['last_update'])}",
        f"Capital initial          : {s['initial']:>9.2f} €",
        f"Apports nets (dépôts-retraits) : {s['net_contributions']:>9.2f} €",
        f"Equity estimée           : {s['equity']:>9.2f} €   (prudente : {s['conservative']:.2f} €)",
        f"Liquidités               : {s['cash']:>9.2f} €",
        f"PnL réalisé              : {s['realized_pnl']:>+9.2f} €",
        f"PnL latent (positions)   : {s['unrealized_pnl']:>+9.2f} €",
        f"Frais de trading payés   : {s['fees_paid']:>9.2f} €",
        f"Coût spread + glissement : {s['spread_slippage']:>9.2f} €  (estimation)",
        f"Coûts d'exploitation     : {s['operating_costs_est']:>9.2f} €  (estimation config)",
        f"Résultat net après coûts : {s['net_after_costs']:>+9.2f} €",
        "Positions :" if s["positions"] else "Positions : aucune (100 % liquidités)",
    ]
    for p in s["positions"]:
        lines.append(f"  {p['symbol']:<10} qté {p['qty']:.6g}  entrée {p['entry']:.6g}  dernier {p['last_bid']:.6g}"
                     f"  valeur {p['value']:.2f} €  latent {p['unrealized']:+.2f} €  stop {p['stop']:.6g}")
    return "\n".join(lines)


def _svg_curve(points: list[tuple[int, float]], ref: float, w: int = 760, h: int = 220) -> str:
    if len(points) < 2:
        return "<p>Pas assez de points.</p>"
    xs = [p[0] for p in points]
    ys = [p[1] for p in points] + [ref, ref * 0.5]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = (y1 - y0) * 0.05 or 1
    y0, y1 = y0 - pad, y1 + pad
    def X(x): return 40 + (x - x0) / (x1 - x0 or 1) * (w - 50)
    def Y(y): return 10 + (y1 - y) / (y1 - y0) * (h - 30)
    path = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in points)
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Courbe d\'equity">'
            f'<line x1="40" x2="{w-10}" y1="{Y(ref):.1f}" y2="{Y(ref):.1f}" stroke="#999" stroke-dasharray="4 4"/>'
            f'<text x="42" y="{Y(ref)-4:.1f}" font-size="11" fill="#777">référence {ref:.0f} €</text>'
            f'<line x1="40" x2="{w-10}" y1="{Y(ref*0.5):.1f}" y2="{Y(ref*0.5):.1f}" stroke="#c0392b" stroke-dasharray="2 3"/>'
            f'<text x="42" y="{Y(ref*0.5)-4:.1f}" font-size="11" fill="#c0392b">seuil 50 %</text>'
            f'<polyline fill="none" stroke="#1f3a5f" stroke-width="1.6" points="{path}"/>'
            f'<text x="2" y="{Y(y1)+12:.1f}" font-size="10" fill="#777">{y1:.0f}</text>'
            f'<text x="2" y="{Y(y0):.1f}" font-size="10" fill="#777">{y0:.0f}</text></svg>')


def html_report(title: str, sections: list[tuple[str, dict]], curve: list[tuple[int, float]],
                ref: float, notes: list[str], out_path: str | Path) -> Path:
    rows = []
    for name, d in sections:
        body = "".join(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>" for k, v in d.items())
        rows.append(f"<h2>{html.escape(name)}</h2><table>{body}</table>")
    note_html = "".join(f"<li>{html.escape(n)}</li>" for n in notes)
    doc = f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,Segoe UI,sans-serif;max-width:820px;margin:32px auto;color:#1d1d1f;padding:0 16px}}
h1{{font-size:22px}}h2{{font-size:16px;margin-top:28px}}table{{border-collapse:collapse;width:100%;font-size:14px}}
td{{border-bottom:1px solid #e5e5e5;padding:6px 4px}}td:first-child{{color:#555;width:45%}}
.warn{{background:#fff7e6;border:1px solid #f0c36d;padding:10px 14px;font-size:13px;border-radius:6px}}</style></head>
<body><h1>{html.escape(title)}</h1>
<p class="warn">Résultats de simulation. Ils ne prédisent pas les résultats futurs et ne constituent pas un conseil en investissement.</p>
{_svg_curve(curve, ref)}{''.join(rows)}<h2>Notes</h2><ul>{note_html}</ul></body></html>"""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(doc, encoding="utf-8")
    return p
