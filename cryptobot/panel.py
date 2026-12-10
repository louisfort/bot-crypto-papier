"""Panneau local avec les deux curseurs : http://127.0.0.1:8765

Accessible uniquement depuis ton PC (écoute sur 127.0.0.1). Il écrit seulement
config/reglages.yaml (deux nombres de 1 à 5) ; il ne peut ni passer d'ordre,
ni lire les clés, ni modifier le stop de sécurité ou les plafonds.
"""
from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .presets import DUREE, RISQUE, read_levels, write_levels

PORT = 8765

PAGE = """<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Cryptobot — réglages</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--ink:#16181d;--muted:#666b75;--line:#e3e5e8;--acc:#1f3a5f;--bg:#fafafa}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,Segoe UI,Arial,sans-serif;color:var(--ink);background:var(--bg)}
main{max-width:640px;margin:40px auto;padding:0 20px}h1{font-size:20px;margin:0 0 4px}
.sub{color:var(--muted);font-size:13px;margin-bottom:28px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:20px 22px;margin-bottom:16px}
.row{display:flex;justify-content:space-between;align-items:baseline}.name{font-weight:600}
.lvl{font-variant-numeric:tabular-nums;color:var(--acc);font-weight:600}
input[type=range]{width:100%;margin:14px 0 6px;accent-color:var(--acc)}
.ends{display:flex;justify-content:space-between;font-size:12px;color:var(--muted)}
.desc{font-size:14px;margin-top:10px;min-height:40px}
button{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:11px 18px;font-size:14px;cursor:pointer}
.msg{font-size:13px;margin-left:12px;color:var(--muted)}.fixed{font-size:13px;color:var(--muted)}
.stat{display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;font-size:14px}.stat b{font-variant-numeric:tabular-nums}
</style></head><body><main>
<h1>Réglages du bot</h1><div class="sub">Simulation — argent fictif. Les changements s'appliquent au cycle suivant.</div>
<div class="card"><div class="row"><span class="name">Durée des trades</span><span class="lvl" id="dl"></span></div>
<input type="range" id="duree" min="1" max="5" step="1"><div class="ends"><span>quelques heures</span><span>plusieurs semaines</span></div>
<div class="desc" id="dd"></div></div>
<div class="card"><div class="row"><span class="name">Niveau de risque</span><span class="lvl" id="rl"></span></div>
<input type="range" id="risque" min="1" max="5" step="1"><div class="ends"><span>gains modestes, plus souvent atteints</span><span>gains visés plus gros, plus souvent ratés</span></div>
<div class="desc" id="rd"></div></div>
<div class="card fixed">Toujours actif, non réglable ici : stop de sécurité par trade (vente si la perte dépasse STOP_PCT), arrêt et alerte à 50 % du capital.</div>
<p><button id="save">Enregistrer</button><span class="msg" id="msg"></span></p>
<div class="card"><div class="name" style="margin-bottom:10px">État du test</div><div class="stat" id="stat">—</div></div>
</main><script>
const P = PRESETS;
const $ = id => document.getElementById(id);
function show(){ const d=$('duree').value, r=$('risque').value;
  $('dl').textContent = d+'/5 · '+P.duree[d].label; $('dd').textContent = P.duree[d].desc;
  $('rl').textContent = r+'/5 · '+P.risque[r].label; $('rd').textContent = P.risque[r].desc; }
$('duree').value = CUR_D; $('risque').value = CUR_R; show();
$('duree').oninput = show; $('risque').oninput = show;
$('save').onclick = async () => {
  const r = await fetch('/api/reglages', {method:'POST', headers:{'Content-Type':'application/json','X-Cryptobot':'1'},
    body: JSON.stringify({duree:+$('duree').value, risque:+$('risque').value})});
  const j = await r.json(); $('msg').textContent = j.ok ? 'Enregistré.' : ('Refusé : '+j.erreur); };
async function etat(){ try { const j = await (await fetch('/api/etat')).json();
  $('stat').innerHTML = j.disponible ? `<span>Valeur du compte</span><b>${j.equity.toFixed(2)} €</b>
  <span>Liquidités</span><b>${j.cash.toFixed(2)} €</b><span>Positions ouvertes</span><b>${j.positions}</b>
  <span>Résultat</span><b>${(j.equity-j.apports).toFixed(2)} €</b><span>État</span><b>${j.etat}</b>` : 'Aucun test en cours.';
  } catch(e) {} }
etat(); setInterval(etat, 30000);
</script></body></html>"""


def account_state(cfg: dict, base: Path) -> dict:
    from .state import Store
    for name in ("test_semaine.sqlite", Path(cfg["storage"]["db_path"]).name):
        db = base / "state" / name
        if db.exists():
            st = Store(db)
            curve = st.equity_curve()
            if curve:
                return {"disponible": True, "equity": curve[-1][1], "cash": float(st.get("cash", 0.0)),
                        "positions": len(st.positions()), "apports": st.net_contributions(),
                        "etat": "ARRÊT" if st.get("halted") else "actif"}
    return {"disponible": False}


def make_handler(cfg: dict, base: Path):
    class Handler(BaseHTTPRequestHandler):
        def _host_ok(self) -> bool:  # bloque les pages web qui tenteraient d'appeler le panneau
            return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if not self._host_ok():
                return self._send(403, b"interdit", "text/plain")
            if self.path == "/":
                d, r = read_levels(cfg, base)
                presets = {"duree": {k: {"label": v["label"], "desc": v["desc"]} for k, v in DUREE.items()},
                           "risque": {k: {"label": v["label"], "desc": v["desc"]} for k, v in RISQUE.items()}}
                html = (PAGE.replace("PRESETS", json.dumps(presets, ensure_ascii=False))
                        .replace("CUR_D", str(d)).replace("CUR_R", str(r))
                        .replace("STOP_PCT", f"{cfg['risk']['max_loss_per_trade_pct']:.0%}"))
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if self.path == "/api/etat":
                return self._send(200, json.dumps(account_state(cfg, base)).encode(), "application/json")
            return self._send(404, b"introuvable", "text/plain")

        def do_POST(self):  # noqa: N802
            if not self._host_ok() or self.headers.get("X-Cryptobot") != "1" or self.path != "/api/reglages":
                return self._send(403, b'{"ok":false,"erreur":"interdit"}', "application/json")
            try:
                n = min(int(self.headers.get("Content-Length", "0")), 1000)
                data = json.loads(self.rfile.read(n) or b"{}")
                write_levels(cfg, int(data["duree"]), int(data["risque"]), base)
                body = {"ok": True}
            except Exception as exc:  # noqa: BLE001
                body = {"ok": False, "erreur": str(exc)}
            return self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")

        def log_message(self, *args):  # pas de journal HTTP bruyant
            pass
    return Handler


def serve(cfg: dict, base: str | Path, open_browser: bool = True) -> None:  # pragma: no cover
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(cfg, Path(base)))
    url = f"http://127.0.0.1:{PORT}"
    print(f"Panneau ouvert sur {url} — Ctrl+C pour le fermer (le bot continue de tourner).")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
