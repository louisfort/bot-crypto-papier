"""Actualité : annonces officielles Binance + flux RSS, classées par RÈGLES FIXES (mots-clés).

Aucune IA dans le classement. Ça évite deux problèmes :
  * le biais de « souvenir » : une IA entraînée après les faits peut connaître la suite ;
  * l'injection : le texte d'un article ne peut ni changer les règles de risque ni passer un ordre.
    Il ne sert qu'à remplir une fiche (type, cryptos citées). Les titres sont des DONNÉES.

Sources (vérifiées accessibles le 10/12/2026) :
  * annonces officielles Binance (catégories 48 nouvelles cotations, 161 retraits, 49 actualités),
    horodatées à la minute, historique depuis mars 2026 ;
  * RSS CoinDesk et Cointelegraph : seulement les derniers articles (pas d'historique), utilisés en direct.
Binance n'est pas agréée MiCA : on lit ses annonces et ses prix publics, on n'y ouvre pas de compte.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

ANNONCES = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId={cat}&pageNo={page}&pageSize=50"
KLINES = "https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1h&startTime={start}&limit={limit}"
RSS = ("https://www.coindesk.com/arc/outboundfeeds/rss/", "https://cointelegraph.com/rss")
H = 3_600_000

# Types d'événements : (type, motif du titre, sens supposé AVANT mesure). Le sens retenu au final vient de la mesure.
TYPES = [
    ("retrait_futures", re.compile(r"futures will delist", re.I)),
    ("retrait", re.compile(r"^binance will delist\b", re.I)),
    ("surveillance", re.compile(r"monitoring tag", re.I)),
    ("cotation_spot", re.compile(r"\bwill list\b|\bwill add\b.*\b(seed tag|spot)\b", re.I)),
    ("ajout_services", re.compile(r"\bwill add\b.*\b(earn|margin|convert|loan|buy crypto)\b", re.I)),
    ("lancement_futures", re.compile(r"futures will launch", re.I)),
]
# RSS (direct uniquement) : événements génériques
TYPES_RSS = [
    ("piratage", re.compile(r"\b(hack|hacked|exploit|exploited|drained|stolen)\b", re.I)),
    ("procès_régulateur", re.compile(r"\b(sec sues|lawsuit|charged|indicted|sanction)\w*", re.I)),
    ("etf", re.compile(r"\betf\b.*\b(approv|launch|inflow)", re.I)),
]
IGNORE = re.compile(r"margin and loans|margin will delist|loans will delist|postponed|bstocks|tokenized|tradfi|index perpetual|alpha will remove|airdrop|competition|"
                    r"tournament|treats|yield arena|stock split|dividend|tick size|margin tiers|funding rate", re.I)
MOTS_VIDES = {"USDT", "USDC", "USD", "BNB", "FDUSD", "TRY", "EUR", "BRL", "JPY", "API", "ETF", "SEC", "VIP", "AI",
              "U", "NFT", "DEX", "CEX", "USDⓈ"}


def _get_json(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cryptobot-papier"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def telecharger_annonces(depuis_ms: int, categories=(48, 161, 49), pages_max: int = 80, pause: float = 0.3) -> list[dict]:
    out = []
    for cat in categories:
        for page in range(1, pages_max + 1):
            arts = _get_json(ANNONCES.format(cat=cat, page=page))["data"]["catalogs"][0]["articles"]
            if not arts:
                break
            out += [{"source": f"binance-{cat}", "ts": a["releaseDate"], "titre": a["title"]} for a in arts]
            if arts[-1]["releaseDate"] < depuis_ms:
                break
            time.sleep(pause)
    return sorted([o for o in out if o["ts"] >= depuis_ms], key=lambda o: o["ts"])


def lire_rss(urls=RSS) -> list[dict]:
    out = []
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 cryptobot-papier"})
            root = ET.fromstring(urllib.request.urlopen(req, timeout=20).read())
        except Exception:      # source indisponible : on continue sans elle
            continue
        for it in root.iter("item"):
            titre, date = (it.findtext("title") or "").strip(), it.findtext("pubDate")
            if titre and date:
                out.append({"source": u.split("/")[2], "ts": int(parsedate_to_datetime(date).timestamp() * 1000),
                            "titre": titre})
    return out


def tickers(titre: str, connus: set[str] | None = None) -> list[str]:
    """Cryptos citées : (TICKER) entre parenthèses, XXXUSDT, listes « Delist A, B, C », ou noms connus."""
    found = re.findall(r"\(([A-Z0-9]{2,12})\)", titre)
    found += re.findall(r"\b([A-Z0-9]{2,12})USDT\b", titre)
    m = re.search(r"delist(?:ing of)?\s+(.+?)(?:\s+on\s+\d|\s+postponed|$)", titre, re.I)
    if m:
        found += [x for x in re.split(r"[,\s&]+|\band\b", m.group(1)) if re.fullmatch(r"[A-Z0-9]{2,12}", x)]
    if connus:
        found += [w for w in re.findall(r"\b[A-Z0-9]{2,12}\b", titre) if w in connus]
    out = []
    for t in found:
        if t.endswith("USDT") or t.endswith("USDC"):
            t = t[:-4]
        if t not in MOTS_VIDES and not t.isdigit() and t not in out:
            out.append(t)
    return out


def classer(ev: dict, connus: set[str] | None = None) -> dict | None:
    """Fiche fixe : type + cryptos citées. None si sans intérêt pour le trading."""
    titre = ev["titre"]
    if IGNORE.search(titre):
        return None
    table = TYPES if ev["source"].startswith("binance") else TYPES_RSS
    for typ, motif in table:
        if motif.search(titre):
            tk = tickers(titre, connus)
            if tk:
                return {**ev, "type": typ, "cryptos": tk}
    return None


def prix_autour(sym: str, t_ms: int, avant_h: int = 48, apres_h: int = 200) -> list[list]:
    """Bougies 1 h [ts, o, h, l, c, quote_volume] de avant_h avant à apres_h après t_ms (prix publics Binance)."""
    start = t_ms - avant_h * H
    try:
        rows = _get_json(KLINES.format(sym=sym, start=start, limit=min(avant_h + apres_h, 1000)))
    except Exception:
        return []
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in rows]


def rendement(bougies: list[list], t_ms: int, sens: str, durees=(1, 4, 24, 72, 168), delai_min: int = 5,
              couts_aller_retour: float = 0.004, stop: float = 0.15) -> dict | None:
    """Entrée à l'ouverture de la 1re bougie qui commence ≥ annonce + délai (le bot n'est pas instantané).

    Rendement net pour chaque durée, avec un stop de sécurité à 15 % vérifié heure par heure.
    couts_aller_retour : 0,4 % par défaut (petites cryptos : écart achat/vente large autour des annonces).
    Renvoie aussi « deja_fait » : le mouvement entre l'annonce et l'entrée (ce que des robots plus rapides ont pris).
    """
    t_in = t_ms + delai_min * 60_000
    avant = next((b for b in reversed(bougies) if b[0] + H <= t_ms), None)   # dernière bougie close AVANT l'annonce
    idx = next((i for i, b in enumerate(bougies) if b[0] >= t_in), None)
    if idx is None:
        return None
    if avant is None or bougies[0][0] > t_ms:
        # crypto pas encore cotée : le 1er prix d'ouverture est un artefact (enchère d'ouverture, chaos),
        # impossible à obtenir en pratique -> on attend la fin de la 1re heure de cotation
        idx = max(idx, 0) + 1
        if idx >= len(bougies):
            return None
    entree = bougies[idx][1]
    signe = 1 if sens == "long" else -1
    res, arret = {}, None
    for h in range(1, max(durees) + 1):
        j = idx + h - 1
        if j >= len(bougies):
            break
        b = bougies[j]
        pire = (b[3] / entree - 1) if sens == "long" else (1 - b[2] / entree)
        if arret is None and pire <= -stop:
            arret = -stop - couts_aller_retour
        if h in durees:
            res[h] = arret if arret is not None else signe * (b[4] / entree - 1) - couts_aller_retour
    if not res:
        return None
    return {"par_duree": res, "deja_fait": (entree / avant[4] - 1) if avant else None,
            "entree_ts": bougies[idx][0], "cotee_avant": avant is not None}


def veto(sym: str, t_ms: int, fiches: list[dict], jours: int = 7, sens: str = "long") -> str | None:
    """Règle fixe : pas d'ACHAT d'une crypto visée par un retrait, une surveillance ou un piratage dans les 7 jours."""
    if sens != "long":
        return None
    for f in fiches:
        if f["type"] in ("retrait", "retrait_futures", "surveillance", "piratage") and sym in f["cryptos"] and 0 <= t_ms - f["ts"] <= jours * 86_400_000:
            return f["type"]
    return None


def fabrique_veto(fiches: list[dict], jours: int = 7):
    """Adaptateur pour court_terme.simulate(veto=...)."""
    return lambda sym, t, sens: veto(sym, t, fiches, jours, sens)
