#!/usr/bin/env python3
"""Radar meme coins

Surveille les plus gros meme coins et vous écrit sur Telegram quand l'un d'eux
monte ou chute fortement en 1 heure ou en 24 heures.

Lancé par GitHub Actions toutes les 15 minutes, jour et nuit.
Cours : CoinGecko (API publique, sans clé). Aucun module à installer.
"""

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from canal import decouper, pluriel, pourcent, texte_brut
from radar import ErreurTelegram, envoyer, esc, probleme_secrets


# ======================================================================
# RÉGLAGES : variables GitHub (voir README)
# ======================================================================

def _reglage(nom, defaut):
    m = re.search(r"\d+(?:[.,]\d+)?", os.environ.get(nom) or "")
    return float(m.group().replace(",", ".")) if m else defaut


SEUIL_1H = _reglage("MEMES_SEUIL_1H", 15)     # mouvement en 1 heure, en %
SEUIL_24H = _reglage("MEMES_SEUIL_24H", 40)   # mouvement en 24 heures, en %
VOLUME_MIN = _reglage("MEMES_VOLUME_MIN", 2) * 1e6  # volume sur 24 h, en millions de $

# ======================================================================

NOMBRE = 250         # les plus gros meme coins par capitalisation (maximum de CoinGecko par page)
SILENCE = 12 * 3600  # délai avant de répéter une alerte, sauf si le mouvement s'est amplifié
RETARD_MAX = 3600    # cours plus vieux : ignoré
MAX_ALERTES = 12     # par passage, pour ne pas inonder Telegram
ETAT = Path(__file__).resolve().parent / "etat" / "memes.json"
URL = "https://api.coingecko.com/api/v3/coins/markets?" + urllib.parse.urlencode({
    "vs_currency": "usd", "category": "meme-token", "order": "market_cap_desc",
    "per_page": NOMBRE, "page": 1, "price_change_percentage": "1h,24h"})


def charger_cours():
    """Liste des meme coins, ou None si CoinGecko ne répond pas."""
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    for essai in range(3):
        if essai:
            time.sleep(30)  # la limite de débit de CoinGecko se compte par minute
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                donnees = json.load(r)
            if isinstance(donnees, list) and donnees:
                return donnees
            print("CoinGecko : réponse vide ou inattendue.")
        except (OSError, ValueError) as e:
            print(f"CoinGecko (essai {essai + 1}) : {type(e).__name__}: {e}"[:300])
    return None


def _nombre(x):
    return float(x) if isinstance(x, (int, float)) and math.isfinite(x) else None


def _age(iso, maintenant):
    try:
        return maintenant - time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) + time.timezone
    except (TypeError, ValueError):
        return 0


def lire(donnees, maintenant):
    """Garde les coins assez échangés, avec un cours récent."""
    coins = []
    for d in donnees:
        c = {"id": d.get("id"), "symbole": str(d.get("symbol") or "").upper(), "nom": d.get("name") or "",
             "prix": _nombre(d.get("current_price")), "cap": _nombre(d.get("market_cap")) or 0,
             "volume": _nombre(d.get("total_volume")) or 0,
             "1h": _nombre(d.get("price_change_percentage_1h_in_currency")),
             "24h": _nombre(d.get("price_change_percentage_24h_in_currency"))}
        if c["id"] and c["prix"] and c["volume"] >= VOLUME_MIN and _age(d.get("last_updated"), maintenant) <= RETARD_MAX:
            coins.append(c)
    return coins


def trouver(coins, envoyes, maintenant):
    """Alertes à envoyer : (coin, {clé: variation}), les plus forts mouvements d'abord."""
    alertes = []
    for c in coins:
        nouvelles = {}
        for periode, seuil in (("1h", SEUIL_1H), ("24h", SEUIL_24H)):
            v = c[periode]
            if v is None or seuil <= 0:
                continue
            # Une chute ne peut pas dépasser −100 % : on la compare à la hausse équivalente
            # (−13 % efface une hausse de 15 %).
            force = v if v >= 0 else (100 * (100 / (100 + v) - 1) if v > -100 else math.inf)
            if force < seuil:
                continue
            cle = f"{c['id']}|{periode}|{'hausse' if v >= 0 else 'chute'}"
            avant = envoyes.get(cle)
            if avant and maintenant - avant["t"] < SILENCE and force < 2 * avant["force"]:
                continue
            nouvelles[cle] = min(force, 1e9)
        if nouvelles:
            alertes.append((c, nouvelles))
    alertes.sort(key=lambda a: -max(a[1].values()))
    return alertes


def prix(x):
    """Prix lisible, même avec beaucoup de zéros : 0,00001234 $."""
    decimales = 2 if x >= 1 else min(16, 3 - math.floor(math.log10(x)))
    return f"{x:,.{decimales}f}".replace(",", "\u00a0").replace(".", ",") + "\u00a0$"


def montant(x):
    for unite, nom in ((1e9, "Md"), (1e6, "M")):
        if x >= unite:
            return f"{x / unite:.1f}".replace(".", ",") + f"\u00a0{nom}\u00a0$"
    return f"{x / 1e3:.0f}\u00a0k\u00a0$"


def bloc(c, nouvelles):
    chute = any(k.endswith("chute") for k in nouvelles)
    if len({k.rsplit("|", 1)[1] for k in nouvelles}) == 2:  # hausse et chute à la fois : la dernière heure prime
        chute = c["1h"] < 0
    url = "https://www.coingecko.com/en/coins/" + urllib.parse.quote(c["id"])
    variations = " · ".join(f"{p} : <b>{pourcent(c[p])}</b>" for p in ("1h", "24h") if c[p] is not None)
    return "\n".join([
        f"{'🔻' if chute else '🚀'} <b><a href=\"{esc(url)}\">{esc(c['symbole'])}</a></b> · {esc(c['nom'])}",
        variations.replace("1h :", "1 h :").replace("24h :", "24 h :"),
        f"Prix {prix(c['prix'])}",
        f"Capitalisation {montant(c['cap']) if c['cap'] else 'inconnue'} · volume 24 h {montant(c['volume'])}",
    ])


def charger_etat():
    try:
        return json.loads(ETAT.read_text(encoding="utf-8"))["envoyes"]
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        print("Fichier d'état illisible : on repart de zéro.")
        return None


def sauver_etat(envoyes, maintenant):
    garde = {k: v for k, v in envoyes.items() if maintenant - v["t"] < SILENCE}
    ETAT.parent.mkdir(exist_ok=True)
    ETAT.write_text(json.dumps({"envoyes": garde}, sort_keys=True, indent=0) + "\n", encoding="utf-8")


def main():
    mode = (os.environ.get("MODE") or "normal").strip()
    telegram_pret = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
                         or os.environ.get("TELEGRAM_CHAT_ID", "").strip())
    donnees = charger_cours()
    if donnees is None:
        print("ERREUR : cours illisibles. Le prochain passage réessaiera.")
        return 1
    maintenant = time.time()
    coins = lire(donnees, maintenant)
    seuils = f"{SEUIL_1H:g} % en 1 h ou {SEUIL_24H:g} % en 24 h"
    print(f"{len(donnees)} meme coins lus, {len(coins)} avec au moins {montant(VOLUME_MIN)} de volume. Seuils : {seuils}.")

    envoyes = charger_etat() if mode == "normal" and telegram_pret else {}
    premier = envoyes is None
    envoyes = envoyes or {}
    alertes = trouver(coins, envoyes, maintenant)
    titre = "🐸 <b>Meme coins : mouvements forts</b>\n<i>Très risqué : vérifiez la liquidité avant d'agir.</i>"
    blocs = [bloc(*a) for a in alertes[:MAX_ALERTES]]
    if len(alertes) > MAX_ALERTES:
        blocs.append("Et aussi : " + ", ".join(esc(c["symbole"]) for c, _ in alertes[MAX_ALERTES:][:40]))
    messages = decouper(titre, blocs) if alertes else []
    print(f"{pluriel(len(alertes), 'alerte', 'alertes')}.")

    if mode == "diagnostic" or not telegram_pret:
        print("Rien n'est envoyé ni mémorisé.\n")
        for m in messages:
            print(texte_brut(m) + "\n")
        return 0

    souci = probleme_secrets()
    if souci:
        print("ERREUR : " + souci)
        return 1
    try:
        if mode == "test":
            envoyer(f"🧪 <b>Test du radar meme coins</b>\nLa connexion fonctionne. {len(coins)} meme coins suivis. "
                    f"Seuils : {seuils}. En ce moment : {pluriel(len(alertes), 'alerte', 'alertes')}.")
            if messages:
                envoyer(messages[0])
            print("Message de test envoyé.")
            return 0
        if premier:
            envoyer("✅ <b>Radar meme coins en marche</b>\n"
                    f"Je surveille {len(coins)} meme coins, jour et nuit. Je vous écris quand l'un d'eux bouge "
                    f"d'environ {seuils}.")
        for m in messages:
            envoyer(m)
        for _, nouvelles in alertes:
            for cle, force in nouvelles.items():
                envoyes[cle] = {"t": maintenant, "force": force}
        if premier or alertes:
            sauver_etat(envoyes, maintenant)
        return 0
    except ErreurTelegram as e:
        print(f"ERREUR : {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
