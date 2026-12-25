#!/usr/bin/env python3
"""Copieur de meme coins Solana, en argent FICTIF.

1. Cherche des traders gagnants, puis rejoue leurs vrais trades avec notre retard et nos
   frais : seuls ceux dont la COPIE aurait rapporté sont suivis (souvent, aucun).
2. Écoute leurs wallets en direct (websocket Solana).
3. Copie leurs achats et leurs ventes au prix réel du moment (cotation Jupiter).

Aucune clé privée n'est demandée et aucune transaction n'est envoyée.

Usage : python3 copieur.py [marche | traders [wallet…] | bilan | test]
"""
import asyncio
import bisect
import html
import json
import math
import os
import random
import re
import statistics
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import radar  # envoi Telegram

DOSSIER = Path(__file__).parent
# STATE_DIRECTORY : dossier donné par systemd quand le bot tourne sur un serveur.
ETAT = Path(os.environ.get("STATE_DIRECTORY") or DOSSIER / "etat") / "copieur.json"
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
STABLES = {USDC, USDT}
LAMPORTS = 1_000_000_000
WALLET = r"[1-9A-HJ-NP-Za-km-z]{32,44}"


def charger_reglages(fichier=DOSSIER / "copieur.env"):
    """Lignes NOM=valeur. Une vraie variable d'environnement passe avant le fichier."""
    try:
        lignes = fichier.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return
    for ligne in lignes:
        nom, egal, valeur = ligne.partition("=")
        if egal and not nom.lstrip().startswith("#"):
            os.environ.setdefault(nom.strip(), valeur.strip().strip("\"'"))


def reglage(nom, defaut):
    brut = os.environ.get(nom, "").strip().replace(",", ".")
    try:
        return type(defaut)(brut) if brut else defaut
    except ValueError:
        sys.exit(f"Réglage {nom} : « {brut} » n'est pas un nombre valable.")


charger_reglages()
CAPITAL = reglage("COPIEUR_CAPITAL", 10.0)            # SOL fictifs au départ
MISE = reglage("COPIEUR_MISE", 0.1)                   # SOL par achat
POSITIONS_MAX = reglage("COPIEUR_POSITIONS_MAX", 10)
PERTE_JOUR_MAX = reglage("COPIEUR_PERTE_JOUR_MAX", 0.5)  # SOL : plus d'achat au-delà
NB_TRADERS = reglage("COPIEUR_NB_TRADERS", 10)
LIQUIDITE_MIN = reglage("COPIEUR_LIQUIDITE_MIN", 30000.0)  # USD
CONCENTRATION_MAX = reglage("COPIEUR_CONCENTRATION_MAX", 40.0)  # % chez les gros wallets
CREATEUR_MAX = reglage("COPIEUR_CREATEUR_MAX", 10.0)  # % encore détenu par le créateur
STOP = reglage("COPIEUR_STOP", 0.30)                  # -30 % : on vend tout
OBJECTIF = reglage("COPIEUR_OBJECTIF", 1.0)           # +100 % : on vend la moitié
DUREE_MAX_H = reglage("COPIEUR_DUREE_MAX_H", 24.0)
RETARD_MAX = reglage("COPIEUR_RETARD_MAX", 15.0)      # secondes après le trader
HAUSSE_MAX = reglage("COPIEUR_HAUSSE_MAX", 0.15)      # prix 15 % au-dessus du sien : trop tard

GLISSEMENT = 0.01        # 1 % perdu en plus de la cotation, à chaque ordre
FRAIS_ORDRE = 0.001      # SOL de frais de réseau par ordre
ALLER_RETOUR_MAX = 0.15  # perte maximale acceptée si on revendait aussitôt
VENTE_MIN = 0.25         # les petites ventes du trader sont regroupées jusqu'à 25 %
RESTE_MIN = 0.20         # on ne garde pas moins de 20 % d'une mise : les frais la mangeraient
ESSAIS_SANS_ROUTE = 40   # revente impossible autant de fois de suite : perte totale
ESSAI_TRADER = 10        # après ce nombre de copies, un trader perdant est écarté
CONTROLE_TRADER = 180    # secondes entre deux contrôles « le trader a-t-il encore ce token ? »
CONNEXION_STABLE = 5     # secondes avant de considérer que l'écoute est bien en place

# Choix des traders. Le forfait gratuit de Solana Tracker donne 2 500 requêtes par mois ;
# on garde donc de la marge.
JOURS_SELECTION = 10     # environ 500 requêtes à chaque fois
PAGES_CLASSEMENT = 10    # de 100 wallets
RETARD_COPIE = 4         # secondes : retard moyen mesuré avec le serveur Solana public
COUT_ORDRE = 0.02        # frais du pool (environ 1 %) et glissement
ESSAI_COURT, ESSAI_LONG = 8, 24  # trades rejoués pour un premier avis, puis pour décider
COPIES_MIN = 12          # en dessous, le deuxième essai ne prouve rien
FENETRE_FINE = 1800      # secondes suivies au prix de chaque seconde, puis de chaque minute
EFFONDRES_MAX = 0.3      # part des tokens tombés à zéro au-delà de laquelle on fuit

RPC_URL = os.environ.get("SOLANA_RPC_URL", "").strip() or "https://api.mainnet-beta.solana.com"
WS_URL = os.environ.get("SOLANA_WS_URL", "").strip() or RPC_URL.replace("http", "ws", 1)


class ErreurApi(Exception):
    """Service injoignable ou en erreur : on ne sait pas."""


class SansRoute(ErreurApi):
    """Jupiter répond qu'il ne peut pas échanger ce token."""


# ---------------------------------------------------------------- réseau

def http_json(url, entetes=None, corps=None):
    # Les messages d'erreur ne citent que l'hôte : l'URL peut contenir une clé.
    hote = urllib.parse.urlsplit(url).hostname
    req = urllib.request.Request(
        url,
        data=json.dumps(corps).encode() if corps is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json",
                 "User-Agent": "copieur/1.0", **(entetes or {})})
    for attente in (0.5, 1, 2, 0):
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attente:  # trop de requêtes : on ralentit
                time.sleep(attente)
                continue
            detail = e.read().decode("utf-8", "replace")[:300]
            if e.code == 400 and ("ROUTE" in detail.upper() or "NOT_TRADABLE" in detail.upper()):
                raise SansRoute(f"{hote} : aucune route") from None
            raise ErreurApi(f"{hote} : code {e.code} {detail[:120].strip()}") from None
        except (OSError, ValueError) as e:
            raise ErreurApi(f"{hote} : {type(e).__name__}") from None


def jupiter(chemin, **params):
    cle = os.environ.get("JUPITER_API_KEY", "").strip()  # facultative
    return http_json(f"https://api.jup.ag{chemin}?{urllib.parse.urlencode(params)}",
                     {"x-api-key": cle} if cle else None)


def coter(entree, sortie, quantite):
    """Quantité reçue (en unités de base) pour `quantite` de `entree`, au prix du moment."""
    r = jupiter("/swap/v1/quote", inputMint=entree, outputMint=sortie,
                amount=int(quantite), slippageBps=300)
    try:
        return int(r["outAmount"])
    except (KeyError, TypeError, ValueError):
        raise ErreurApi("Jupiter : réponse inattendue") from None


def infos_token(mint):
    r = jupiter("/tokens/v2/search", query=mint)
    for t in r if isinstance(r, list) else []:
        if t.get("id") == mint:
            return t
    raise ErreurApi("token inconnu de Jupiter")


def rpc(methode, *params):
    r = http_json(RPC_URL, corps={"jsonrpc": "2.0", "id": 1, "method": methode, "params": params})
    if "result" not in r:
        raise ErreurApi(f"Solana {methode} : {str(r.get('error'))[:120]}")
    return r["result"]


def lire_transaction(signature):
    """Insiste une douzaine de secondes : la transaction peut ne pas être encore lisible."""
    erreur, fin = "introuvable", time.time() + 12
    while time.time() < fin:
        try:
            tx = rpc("getTransaction", signature, {
                "encoding": "jsonParsed", "commitment": "confirmed",
                "maxSupportedTransactionVersion": 1})
            if tx:
                return tx
        except ErreurApi as e:
            erreur = e
        time.sleep(0.4)
    raise ErreurApi(f"transaction {signature[:8]}… non lue ({erreur})")


def solde_token(wallet, mint):
    r = rpc("getTokenAccountsByOwner", wallet, {"mint": mint},
            {"encoding": "jsonParsed", "commitment": "confirmed"})
    try:
        return sum(int(c["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
                   for c in r["value"])
    except (KeyError, TypeError, ValueError):
        raise ErreurApi("Solana : solde illisible") from None


# ---------------------------------------------------------------- meilleurs traders

def cle_classement():
    return os.environ.get("SOLANATRACKER_API_KEY", "").strip()


def wallets_manuels():
    return set(re.findall(WALLET, os.environ.get("COPIEUR_WALLETS", "")))


def tracker(chemin, **params):
    time.sleep(0.35)  # trois requêtes par seconde au plus
    params = "?" + urllib.parse.urlencode(params) if params else ""
    return http_json(f"https://data.solanatracker.io{chemin}{params}", {"x-api-key": cle_classement()})


def rythme_humain(t, maintenant):
    """Écarte du classement les robots et les gains invraisemblables, impossibles à copier."""
    periode, tokens, nb = t.get("period") or {}, t.get("tokens") or {}, t.get("counts") or {}
    jours = periode.get("days") or {}
    gain, clos = periode.get("realized") or 0, tokens.get("closed") or 0
    identite = t.get("identity") or {}
    dernier = ((t.get("timing") or {}).get("lastTrade") or 0) / 1000
    return (gain > 0 and clos > 0
            and (nb.get("trades") or 0) <= 60 * (periode.get("tradingDays") or 0)
            and (nb.get("sells") or 0) <= 6 * (nb.get("buys") or 0)  # sinon : tokens reçus, pas achetés
            and (jours.get("losing") or 0) > 0
            and 0.3 <= (tokens.get("profitable") or 0) / clos <= 0.88
            and (jours.get("maxSinglePnl") or 0) <= 0.5 * gain
            and maintenant - dernier < 4 * 86400
            and not {identite.get("type"), *(identite.get("tags") or [])} & {
                "bot", "exchange", "pool", "developer", "hacker"})


def candidats(maintenant):
    """{wallet: nom} : les traders connus qui gagnent, puis ceux du classement au rythme humain."""
    def nom(t):
        return (t.get("identity") or {}).get("name") or court(t["wallet"])

    trouves = {}
    for t in tracker("/v2/pnl/leaderboard/kols/period", period="30d", limit=100).get("traders") or []:
        p = t["period"]
        if p["tradingDays"] >= 7 and p["realized"] >= max(5000, 0.025 * (p.get("volume") or 0)):
            trouves[t["wallet"]] = nom(t)
    suite = {}
    for _ in range(PAGES_CLASSEMENT):
        r = tracker("/v2/pnl/leaderboard/top", days=30, sort="realized", direction="desc", limit=100,
                    excludeArbitrage="true", minTrades=20, minDays=6, minClosedTokens=12, minRoi=15,
                    maxSingleTokenPct=50, **suite)
        for t in r.get("traders") or []:
            if rythme_humain(t, maintenant):
                trouves.setdefault(t["wallet"], nom(t))
        suite = {"cursor": (r.get("pagination") or {}).get("nextCursor")}
        if not suite["cursor"]:
            break
    return trouves


def lire_positions(trades):
    """Regroupe les trades d'un wallet par token : premier achat, ventes, et fin (None si gardé)."""
    monnaies, ouvertes, finies = {SOL, *STABLES}, {}, []
    for x in sorted(trades, key=lambda x: x["time"]):
        achat = x["from"]["address"] in monnaies
        if achat == (x["to"]["address"] in monnaies):
            continue  # échange entre deux tokens, ou entre deux monnaies
        token, dollars = x["to" if achat else "from"], (x.get("volume") or {}).get("usd") or 0
        mint, quantite, heure = token["address"], token.get("amount") or 0, x["time"] / 1000
        if quantite <= 0 or dollars <= 0:
            continue
        p = ouvertes.get(mint)
        if achat:
            if not p:
                p = ouvertes[mint] = {
                    "mint": mint, "debut": heure, "prix": dollars / quantite, "ventes": [], "fin": None,
                    "capitalisation": token.get("marketCap") or 0, "garde": 0, "achete": 0}
            p["garde"] += quantite
            p["achete"] += quantite
        elif p:
            p["ventes"].append((heure, min(1.0, quantite / p["garde"]), dollars / quantite))
            p["garde"] -= quantite
            if p["garde"] <= 0.03 * p["achete"]:
                p["fin"] = heure
                finies.append(ouvertes.pop(mint))
    return finies + list(ouvertes.values())


def lire_prix(p):
    """[(heure, prix en dollars)] depuis l'achat du trader jusqu'à ce que la copie soit revendue."""
    def bougies(pas, debut, fin):
        r = tracker(f"/chart/{p['mint']}", type=pas, time_from=int(debut), time_to=int(fin),
                    removeOutliers="false").get("oclhv") or []
        fermeture = 59 if pas == "1m" else 0
        return [(b["time"] + fermeture, b["close"]) for b in r
                if p["prix"] / 60 < (b.get("close") or 0) < p["prix"] * 60]  # prix aberrant : ignoré

    fin = min(p["fin"] or math.inf, p["debut"] + DUREE_MAX_H * 3600) + 30
    fine = p["debut"] + FENETRE_FINE
    prix = bougies("1s", p["debut"], min(fin, fine))
    if fin > fine:
        prix += bougies("1m", fine, fin)
    # Sans aucun échange dans les secondes qui suivent, le prix est encore celui du trader.
    return [(int(p["debut"]), p["prix"])] + prix if prix else []


def rejouer(p, prix):
    """Gain d'une copie de cette position (0.1 = +10 %), ou None si le bot aurait refusé."""
    if not prix:
        return None  # token introuvable : rien à mesurer
    heures = [h for h, _ in prix]
    depart = p["debut"] + RETARD_COPIE

    def cours(heure):
        return prix[bisect.bisect_right(heures, heure) - 1][1]

    achat = cours(depart) * (1 + COUT_ORDRE)
    if achat / p["prix"] - 1 > HAUSSE_MAX:
        return None
    garde, recu, ordres, reste, objectif = 1.0, 0.0, 1, 1.0, False

    def vendre(part, a):
        nonlocal garde, recu, ordres
        part = 1 if garde * (1 - part) < RESTE_MIN else part
        recu += garde * part * a * (1 - COUT_ORDRE) / achat
        garde *= 1 - part
        ordres += 1

    fin = min(heures[-1], depart + DUREE_MAX_H * 3600)
    controles = [(depart + s, 0) for s in range(10, max(int(fin - depart), 10), 10)]
    ventes = [(h + RETARD_COPIE, part) for h, part, _ in p["ventes"] if h + RETARD_COPIE <= fin]
    for heure, part in sorted(controles + ventes):
        if garde <= 0:
            break
        if part:
            reste *= 1 - part
            if 1 - reste >= VENTE_MIN:
                vendre(1 - reste, cours(heure))
                reste = 1.0
            continue
        evolution = cours(heure) * (1 - COUT_ORDRE) / achat - 1
        if evolution <= -STOP:
            vendre(1, cours(heure))
        elif evolution >= OBJECTIF and not objectif:
            vendre(0.5, cours(heure))
            objectif = True
    if garde > 0:
        vendre(1, cours(fin))
    return recu - 1 - ordres * FRAIS_ORDRE / MISE


def tokens_effondres(liste):
    """Part des derniers tokens de ce trader qui ne valent plus rien : signe d'arnaques à la chaîne."""
    connus = []
    for mint in list({p["mint"]: 0 for p in sorted(liste, key=lambda p: -p["debut"])})[:10]:
        try:
            connus.append(infos_token(mint).get("liquidity") or 0)
        except ErreurApi:
            pass  # service saturé : ce token ne prouve rien
    if len(connus) < 5:
        raise ErreurApi("Jupiter ne répond pas sur ses tokens")
    return sum(liquidite < 1000 for liquidite in connus) / len(connus)


def juger(wallet, maintenant):
    """Aurait-on gagné à le copier ? Renvoie (vrai ou faux, explication)."""
    trades = tracker(f"/wallet/{wallet}/trades").get("trades") or []
    # Même filtre que pour nos achats : sur ces tokens, la liquidité en dollars vaut
    # environ 59 fois la racine de la capitalisation.
    assez_gros = (LIQUIDITE_MIN / 59) ** 2
    liste = [p for p in lire_positions(trades) if p["capitalisation"] >= assez_gros
             and (p["fin"] or maintenant - p["debut"] > DUREE_MAX_H * 3600)]
    if len(liste) < ESSAI_COURT + COPIES_MIN:
        return False, f"trop peu de trades sur des tokens assez gros ({len(liste)})"
    random.shuffle(liste)

    def essai(positions):
        return [g for p in positions if (g := rejouer(p, lire_prix(p))) is not None]

    premiers = essai(liste[:ESSAI_COURT])
    if len(premiers) < ESSAI_COURT / 2:
        return False, "le prix monte trop vite après lui"
    if statistics.mean(premiers) <= 0:
        return False, f"{statistics.mean(premiers):+.0%} par copie ({len(premiers)} copies)"
    if tokens_effondres(liste) > EFFONDRES_MAX:
        return False, "ses tokens tombent à zéro juste après : arnaques probables"
    # Deuxième essai sur d'autres trades : le premier a pu réussir par chance.
    copies = essai(liste[ESSAI_COURT:ESSAI_COURT + ESSAI_LONG])
    if len(copies) < COPIES_MIN:
        return False, "le prix monte trop vite après lui"
    moyenne = statistics.mean(copies)
    marge = 1.64 * statistics.stdev(copies) / math.sqrt(len(copies))
    texte = f"{moyenne:+.0%} par copie, à {marge:.0%} près ({len(copies)} copies)"
    return moyenne > marge, texte


def trouver_traders(ecartes=(), wallets=()):
    """Les traders à suivre : [{"wallet", "nom", "resultat"}]. Affiche chaque verdict."""
    if not cle_classement():
        raise ErreurApi("Il manque la clé SOLANATRACKER_API_KEY.")
    maintenant = time.time()
    a_juger = {w: court(w) for w in wallets} or candidats(maintenant)
    bons, pannes = [], 0
    for wallet, nom in a_juger.items():
        if wallet in ecartes:
            continue
        try:
            bon, resultat = juger(wallet, maintenant)
        except Exception as e:  # des données inattendues sur un wallet ne bloquent pas les autres
            raison = e if isinstance(e, ErreurApi) else repr(e)
            bon, resultat, pannes = False, f"non vérifié ({raison})", pannes + 1
        print(f"{'✅' if bon else '❌'} {nom} : {resultat}", flush=True)
        if bon:
            bons.append({"wallet": wallet, "nom": nom, "resultat": resultat})
    if pannes > len(a_juger) / 2:
        raise ErreurApi("Solana Tracker ne répond plus : quota du mois épuisé, ou panne.")
    return bons[:NB_TRADERS]


# ---------------------------------------------------------------- lecture d'une transaction

def analyser_tx(tx, wallet):
    """Achat ou vente d'un token par ce wallet ; None pour tout le reste."""
    meta = tx.get("meta") or {}
    if meta.get("err"):
        return None
    comptes = tx["transaction"]["message"]["accountKeys"]
    i = next((k for k, c in enumerate(comptes) if c["pubkey"] == wallet), None)
    if i is None or not comptes[i].get("signer"):
        return None  # un tiers peut envoyer des tokens au wallet pour piéger les copieurs

    lamports = meta["postBalances"][i] - meta["preBalances"][i]
    if i == 0:
        lamports += meta.get("fee", 0)

    def soldes(cle):
        total = {}
        for b in meta.get(cle) or []:
            if b.get("owner") == wallet:
                total[b["mint"]] = total.get(b["mint"], 0) + int(b["uiTokenAmount"]["amount"])
        return total

    avant, apres = soldes("preTokenBalances"), soldes("postTokenBalances")
    ecarts = {m: apres.get(m, 0) - avant.get(m, 0) for m in {*avant, *apres}}
    sol = (lamports + ecarts.pop(SOL, 0)) / LAMPORTS
    usd = sum(ecarts.pop(m, 0) for m in STABLES) / 1e6
    hausses = {m: e for m, e in ecarts.items() if e > 0}
    baisses = {m: e for m, e in ecarts.items() if e < 0}
    en_usd = abs(usd) > 0.1
    montant = f"{abs(usd):.0f} $" if en_usd else f"{abs(sol):.2f} SOL"

    if len(hausses) == 1 and not baisses and (sol < -0.01 or usd < -1):
        mint, recu = next(iter(hausses.items()))
        # Prix en SOL par unité, pour savoir ensuite si on arrive trop tard.
        return {"sens": "achat", "mint": mint, "montant": montant,
                "prix": None if en_usd else -sol / recu}
    if len(baisses) == 1:
        mint, donne = next(iter(baisses.items()))
        # Vendu contre des SOL, des dollars, ou échangé contre un autre token.
        if sol > 0.001 or usd > 0.1 or len(hausses) == 1:
            return {"sens": "vente", "mint": mint, "montant": montant,
                    "part": min(1.0, -donne / avant[mint])}
    return None


# ---------------------------------------------------------------- filtre des tokens

def refus_token(t):
    """Raison de ne pas acheter ce token, ou "" s'il passe. Donnée absente = refus."""
    audit, liquidite = t.get("audit") or {}, t.get("liquidity") or 0
    gros, createur = audit.get("topHoldersPercentage"), audit.get("devBalancePercentage") or 0
    if liquidite < LIQUIDITE_MIN:
        return f"liquidité trop faible ({milliers(liquidite)} $)"
    if audit.get("isSus"):
        return "signalé comme suspect par Jupiter"
    if audit.get("mintAuthorityDisabled") is not True:
        return "le créateur peut encore créer des tokens"
    if audit.get("freezeAuthorityDisabled") is not True:
        return "le créateur peut geler la revente"
    if createur > CREATEUR_MAX:
        return f"le créateur détient encore {createur:.0f} % des tokens"
    if gros is None:
        return "répartition des tokens inconnue"
    if gros > CONCENTRATION_MAX:
        return f"{gros:.0f} % des tokens chez quelques gros wallets"
    return ""


# ---------------------------------------------------------------- portefeuille fictif

class Portefeuille:
    def __init__(self, fichier=ETAT):
        self.fichier = fichier
        try:
            self.e = json.loads(fichier.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.e = {"capital": CAPITAL, "solde": CAPITAL, "positions": {}, "traders": {},
                      "jour": aujourdhui(), "gain_jour": 0.0}

    def sauver(self):
        self.fichier.parent.mkdir(exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.e, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.fichier)

    @property
    def positions(self):
        return self.e["positions"]

    def nouveau_jour(self):
        if self.e["jour"] == aujourdhui():
            return False
        self.e["jour"], self.e["gain_jour"] = aujourdhui(), 0.0
        self.sauver()
        return True

    def refus_achat(self, mint):
        if mint in self.positions:
            return "déjà en portefeuille"
        if len(self.positions) >= POSITIONS_MAX:
            return "trop de positions ouvertes"
        if self.e["solde"] < MISE + FRAIS_ORDRE:
            return "solde insuffisant"
        if self.e["gain_jour"] <= -PERTE_JOUR_MAX:
            return "perte maximale du jour atteinte"
        return ""

    def acheter(self, mint, symbole, trader, quantite):
        cout = MISE + FRAIS_ORDRE
        self.e["solde"] -= cout
        self.positions[mint] = {
            "symbole": symbole, "trader": trader, "quantite": int(quantite), "cout": cout,
            "ouvert": time.time(), "gain": 0.0, "objectif": False,
            "reste": 1.0,    # part que le trader garde depuis notre dernière vente
            "echecs": 0,     # cotations « aucune route » de suite
            "absences": 0}   # contrôles de suite où le trader n'a plus le token
        self.sauver()

    def vendre(self, mint, quantite, recu):
        """Vend `quantite` tokens contre `recu` SOL net. Renvoie le gain de cette vente."""
        p = self.positions[mint]
        cout = p["cout"] * quantite / p["quantite"]
        gain = recu - cout
        self.e["solde"] += recu
        self.e["gain_jour"] += gain
        p["quantite"] -= quantite
        p["cout"] -= cout
        p["gain"] += gain
        if p["quantite"] <= 0:
            s = self.e["traders"].setdefault(p["trader"], {"copies": 0, "gagnantes": 0, "gain": 0.0})
            s["copies"] += 1
            s["gagnantes"] += p["gain"] > 0
            s["gain"] += p["gain"]
            del self.positions[mint]
        self.sauver()
        return gain

    def ecartes(self):
        return {w for w, s in self.e["traders"].items()
                if s["copies"] >= ESSAI_TRADER and s["gain"] <= 0}

    def bilan(self):
        investi = sum(p["cout"] for p in self.positions.values())
        lignes = ["📒 <b>Bilan du copieur (argent fictif)</b>",
                  f"Départ : {self.e['capital']:.2f} SOL",
                  f"Disponible : {self.e['solde']:.3f} SOL",
                  f"Positions ouvertes : {len(self.positions)} ({investi:.3f} SOL au prix d'achat)",
                  f"Gain réalisé : {self.e['solde'] + investi - self.e['capital']:+.3f} SOL"]
        classes = sorted(self.e["traders"].items(), key=lambda x: -x[1]["gain"])
        for w, s in classes[:30]:
            lignes.append(f"• {court(w)} : {s['gain']:+.3f} SOL, "
                          f"{s['gagnantes']}/{s['copies']} copies gagnantes")
        return "\n".join(lignes)


def aujourdhui():
    return time.strftime("%Y-%m-%d", time.gmtime())


def court(wallet):
    return f"{wallet[:4]}…{wallet[-4:]}"


def milliers(n):
    return f"{n:,.0f}".replace(",", " ")


def sans_balises(texte):
    return html.unescape(re.sub(r"</?(b|code)>", "", texte))


def net(lamports):
    """SOL reçus après glissement et frais."""
    return max(0.0, lamports / LAMPORTS * (1 - GLISSEMENT) - FRAIS_ORDRE)


# ---------------------------------------------------------------- le bot

class Copieur:
    def __init__(self, portefeuille):
        self.p = portefeuille
        self.traders = set()
        self.vues = OrderedDict()
        self.verrous = {}
        self.controles = {}
        self.taches = set()

    def verrou(self, adresse):
        # Un seul ordre à la fois par token, un seul trade à la fois par wallet.
        return self.verrous.setdefault(adresse, asyncio.Lock())

    def lancer(self, coro):
        t = asyncio.create_task(coro)
        self.taches.add(t)
        t.add_done_callback(self._finie)

    def _finie(self, t):
        self.taches.discard(t)
        if not t.cancelled() and t.exception():
            print(f"Erreur : {t.exception()!r}", flush=True)

    async def dire(self, texte):
        """Écrit dans le journal et sur Telegram. Faux si Telegram est réglé mais n'a rien reçu."""
        print(sans_balises(texte), flush=True)
        if not (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_CHAT_ID")):
            return True  # Telegram est facultatif sur un ordinateur
        try:
            if radar.probleme_secrets():
                raise radar.ErreurTelegram(radar.probleme_secrets())
            await asyncio.to_thread(radar.envoyer, texte)
            return True
        except (radar.ErreurTelegram, OSError) as e:
            print(f"Telegram : {e}", flush=True)
            return False

    def wallets(self):
        """Les meilleurs traders, plus ceux dont on tient encore une position."""
        return self.traders | {p["trader"] for p in self.p.positions.values()}

    async def sur_signature(self, wallet, signature):
        if (wallet, signature) in self.vues:
            return
        self.vues[(wallet, signature)] = True
        if len(self.vues) > 5000:
            self.vues.popitem(last=False)
        # On lit tout de suite, mais on traite les trades d'un wallet dans l'ordre : une vente
        # lue plus vite que l'achat qui la précède serait ignorée.
        lecture = asyncio.create_task(asyncio.to_thread(lire_transaction, signature))
        async with self.verrou(wallet):
            try:
                tx = await lecture
            except ErreurApi as e:
                print(f"{court(wallet)} : {e}", flush=True)
                return
            ordre = analyser_tx(tx, wallet)
            if ordre and ordre["sens"] == "achat":
                await self.copier_achat(wallet, ordre, tx.get("blockTime") or 0)
            elif ordre:
                await self.copier_vente(wallet, ordre)

    async def rattraper(self, wallet, depuis):
        """Relit les transactions passées pendant une coupure, de la plus ancienne à la plus récente."""
        try:
            liste = await asyncio.to_thread(rpc, "getSignaturesForAddress", wallet,
                                            {"limit": 30, "commitment": "confirmed"})
        except ErreurApi as e:
            print(f"Rattrapage de {court(wallet)} impossible : {e}", flush=True)
            return
        for s in reversed(liste):
            if not s.get("err") and (s.get("blockTime") or 0) >= depuis - 5:
                self.lancer(self.sur_signature(wallet, s["signature"]))

    async def copier_achat(self, wallet, ordre, heure):
        mint = ordre["mint"]
        if wallet not in self.traders:
            return
        async with self.verrou(mint):
            retard = time.time() - heure
            raison = self.p.refus_achat(mint)
            if retard > RETARD_MAX:
                raison = f"trop tard ({retard:.0f} s)"
            hausse = None
            if not raison:
                try:
                    infos, recu = await asyncio.gather(
                        asyncio.to_thread(infos_token, mint),
                        asyncio.to_thread(coter, SOL, mint, MISE * LAMPORTS))
                    quantite = int(recu * (1 - GLISSEMENT))
                    if ordre.get("prix") and quantite:
                        hausse = MISE / quantite / ordre["prix"] - 1
                    raison = refus_token(infos)
                    if not raison and hausse is not None and hausse > HAUSSE_MAX:
                        raison = f"prix déjà {hausse:+.0%} par rapport au trader"
                    if not raison:
                        retour = net(await asyncio.to_thread(coter, mint, SOL, quantite))
                        if retour < MISE * (1 - ALLER_RETOUR_MAX):
                            raison = "revente trop chère"
                except ErreurApi as e:
                    raison = str(e)
            # D'autres achats ont pu passer pendant les appels réseau.
            raison = raison or self.p.refus_achat(mint)
            if raison:
                if mint not in self.p.positions:
                    print(f"Achat ignoré {mint} ({court(wallet)}) : {raison}", flush=True)
                return
            symbole = infos.get("symbol") or court(mint)
            self.p.acheter(mint, symbole, wallet, quantite)
        ecart = "" if hausse is None else f"Prix : {hausse:+.0%} par rapport à lui. "
        await self.dire(f"🟢 <b>Achat fictif de {radar.esc(symbole)}</b> : {MISE} SOL\n"
                        f"Copie de {court(wallet)}, qui a mis {ordre['montant']} "
                        f"il y a {max(time.time() - heure, 0):.0f} s\n"
                        f"{ecart}Liquidité : {milliers(infos['liquidity'])} $\n<code>{mint}</code>")

    async def copier_vente(self, wallet, ordre):
        mint = ordre["mint"]
        async with self.verrou(mint):
            p = self.p.positions.get(mint)
            if not p or p["trader"] != wallet:
                return
            p["reste"] *= 1 - ordre["part"]
            self.p.sauver()
            await self._suivre_vente(mint)

    # Les méthodes qui commencent par _ supposent que le verrou du token est déjà pris.

    async def _suivre_vente(self, mint):
        """Vend la même part que le trader. En cas d'échec, la surveillance réessaie."""
        p = self.p.positions[mint]
        if 1 - p["reste"] >= VENTE_MIN and await self._vendre(mint, 1 - p["reste"], "le trader vend"):
            p["reste"] = 1.0  # sans effet si tout est vendu : la position n'existe plus
            self.p.sauver()

    async def _vendre(self, mint, part, raison):
        p = self.p.positions[mint]
        tout = p["cout"] * (1 - part) < RESTE_MIN * MISE
        quantite = p["quantite"] if tout else int(p["quantite"] * part)
        if quantite <= 0:
            return False
        try:
            recu = net(await asyncio.to_thread(coter, mint, SOL, quantite))
        except ErreurApi as e:
            print(f"Vente de {mint} à refaire : {e}", flush=True)
            return False
        self._solder(mint, quantite, recu, raison)
        return True

    def _solder(self, mint, quantite, recu, raison):
        p = self.p.positions[mint]
        symbole, tout = p["symbole"], quantite == p["quantite"]
        gain = self.p.vendre(mint, quantite, recu)
        self.lancer(self.dire(
            f"{'✅' if gain > 0 else '🔴'} <b>Vente fictive de {radar.esc(symbole)}</b>"
            f"{'' if tout else ' (en partie)'} : {gain:+.4f} SOL\n"
            f"Raison : {raison}. Disponible : {self.p.e['solde']:.3f} SOL"))

    async def _trader_parti(self, mint):
        """Dernier filet si une vente a été manquée : le trader a-t-il encore le token ?"""
        p = self.p.positions[mint]
        if time.time() - max(p["ouvert"], self.controles.get(mint, 0)) < CONTROLE_TRADER:
            return False
        self.controles[mint] = time.time()
        try:
            solde = await asyncio.to_thread(solde_token, p["trader"], mint)
        except ErreurApi:
            return False
        p["absences"] = 0 if solde else p["absences"] + 1
        return p["absences"] >= 2  # deux fois : un serveur en retard peut répondre zéro

    async def surveiller_position(self, mint):
        async with self.verrou(mint):
            p = self.p.positions.get(mint)
            if not p:
                return
            try:
                valeur = net(await asyncio.to_thread(coter, mint, SOL, p["quantite"]))
            except SansRoute:
                p["echecs"] += 1
                if p["echecs"] >= ESSAIS_SANS_ROUTE:
                    self._solder(mint, p["quantite"], 0.0, "revente impossible, perte totale")
                return
            except ErreurApi as e:
                print(f"Prix de {p['symbole']} indisponible : {e}", flush=True)
                return  # panne du service : on ne conclut rien
            p["echecs"] = 0
            evolution = valeur / p["cout"] - 1
            if evolution <= -STOP:
                await self._vendre(mint, 1, f"stop à {evolution:+.0%}")
            elif time.time() - p["ouvert"] > DUREE_MAX_H * 3600:
                await self._vendre(mint, 1, f"position ouverte depuis plus de {DUREE_MAX_H:g} h")
            elif await self._trader_parti(mint):
                await self._vendre(mint, 1, "le trader n'a plus ce token")
            elif evolution >= OBJECTIF and not p["objectif"]:
                if await self._vendre(mint, 0.5, f"objectif atteint ({evolution:+.0%})"):
                    p["objectif"] = True
                    self.p.sauver()
            else:
                await self._suivre_vente(mint)

    async def boucle_positions(self):
        while True:
            if self.p.nouveau_jour():
                await self.dire(self.p.bilan())
            for mint in list(self.p.positions):
                await self.surveiller_position(mint)
                await asyncio.sleep(1)  # pour ne pas saturer Jupiter
            await asyncio.sleep(10)

    async def boucle_traders(self):
        """Choisit les traders tous les dix jours. Le choix est gardé si le bot redémarre."""
        manuels, panne, annonce = wallets_manuels(), "", None
        while True:
            pause, choix = 3600, self.p.e.get("selection") or {"date": 0, "traders": []}
            a_choisir = cle_classement() and time.time() - choix["date"] > JOURS_SELECTION * 86400
            if a_choisir and not panne and not await self.dire(
                    "🔎 Je vérifie les traders, réponse dans une dizaine de minutes."):
                a_choisir, pause = False, 300  # personne ne lirait la réponse : on garde le quota
            if a_choisir:
                try:
                    liste = await asyncio.to_thread(trouver_traders, self.p.ecartes())
                    choix = self.p.e["selection"] = {"date": time.time(), "traders": liste}
                    self.p.sauver()
                    panne = ""
                except Exception as e:
                    pause = 6 * 3600  # chaque essai coûte des requêtes : on n'insiste pas
                    raison = str(e) if isinstance(e, ErreurApi) else repr(e)
                    if raison != panne:  # une seule alerte par panne
                        panne = raison
                        await self.dire(f"⚠️ Choix des traders impossible : {radar.esc(panne)}")
            ecartes = self.p.ecartes()
            suivis = [t for t in choix["traders"] if t["wallet"] not in ecartes]
            self.traders = {t["wallet"] for t in suivis} | manuels
            etat = choix["date"], self.traders
            if etat != annonce and (choix["date"] or manuels):
                annonce = etat
                lignes = [ligne_trader(t) for t in suivis]
                lignes += [f"• <code>{w}</code> (ajouté par vous, non vérifié)" for w in sorted(manuels)[:20]]
                prochain = time.strftime("%d/%m", time.gmtime(choix["date"] + JOURS_SELECTION * 86400))
                await self.dire("🔎 <b>Traders suivis</b>\n" + "\n".join(lignes) if lignes
                                else f"{AUCUN} Prochaine vérification le {prochain}.")
            await asyncio.sleep(pause)

    async def boucle_ecoute(self):
        import websockets
        attente, coupure = 1, None
        while True:
            voulus = self.wallets()
            if not voulus:
                await asyncio.sleep(1)
                continue
            debut = time.time()
            try:
                async with websockets.connect(WS_URL, ping_interval=20, max_size=2**23) as ws:
                    await self.ecouter(ws, voulus, coupure)
                coupure = time.time()
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
                if time.time() - debut > CONNEXION_STABLE:
                    # Simple coupure (le serveur public en fait chaque minute) : on reprend vite.
                    attente, coupure = 1, time.time()
                else:
                    print(f"Connexion Solana impossible ({type(e).__name__}), "
                          f"nouvel essai dans {attente} s", flush=True)
                await asyncio.sleep(attente)
                attente = min(attente * 2, 60)

    async def ecouter(self, ws, voulus, coupure=None):
        """Écoute ces wallets, et rend la main quand la liste change."""
        ids = dict(enumerate(sorted(voulus), 1))
        for n, wallet in ids.items():
            await ws.send(json.dumps({
                "jsonrpc": "2.0", "id": n, "method": "logsSubscribe",
                "params": [{"mentions": [wallet]}, {"commitment": "confirmed"}]}))
        abonnements = {}
        while self.wallets() and self.wallets() <= voulus:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
            except asyncio.TimeoutError:
                continue
            if m.get("id") in ids:
                if "result" in m:
                    abonnements[m["result"]] = ids[m["id"]]
                    if coupure:
                        self.lancer(self.rattraper(ids[m["id"]], coupure))
                else:
                    self.lancer(self.dire(f"⚠️ Le serveur Solana refuse d'écouter "
                                          f"{court(ids[m['id']])} : {radar.esc(str(m.get('error')))}"))
            elif m.get("method") == "logsNotification":
                v = m["params"]["result"]["value"]
                wallet = abonnements.get(m["params"]["subscription"])
                if wallet and not v.get("err") and touche_un_token(v.get("logs") or []):
                    self.lancer(self.sur_signature(wallet, v["signature"]))

    async def sans_fin(self, boucle):
        """Une erreur imprévue dans une boucle ne doit pas arrêter les autres."""
        while True:
            try:
                await boucle()
            except Exception:
                traceback.print_exc()
                await asyncio.sleep(10)

    async def marche(self):
        # Assez de place pour que des lectures lentes ne retardent jamais une vente.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(40))
        await self.dire(f"🤖 Copieur en marche, argent <b>fictif</b> : "
                        f"{self.p.e['solde']:.2f} SOL disponibles, {MISE} SOL par achat.")
        await asyncio.gather(*(self.sans_fin(b) for b in (
            self.boucle_traders, self.boucle_ecoute, self.boucle_positions)))


def touche_un_token(logs):
    """Écarte sans rien demander au serveur les simples envois de SOL (souvent du spam)."""
    return any("Tokenkeg" in l or "TokenzQd" in l or "truncated" in l for l in logs)


AUCUN = ("🔎 Aucun trader copiable en ce moment : parmi ceux que j'ai vérifiés, aucun ne passe "
         "le test. Je n'achète rien.")


def ligne_trader(t):
    return f"• {radar.esc(t['nom'])} : {t['resultat']}\n   <code>{t['wallet']}</code>"


def verifier():
    """Essaie chaque service et donne le résultat sur Telegram. Vrai si tout marche."""
    lignes = []

    def essai(nom, action):
        try:
            lignes.append(f"✅ {nom}{action()}")
        except (ErreurApi, KeyError, TypeError) as e:
            lignes.append(f"❌ {nom} : {radar.esc(str(e))}")

    def quota():
        if not cle_classement():
            raise ErreurApi("la clé SOLANATRACKER_API_KEY est vide")
        return f" : {milliers(tracker('/credits')['credits'])} requêtes restantes ce mois-ci"

    essai("Solana Tracker (choix des traders)", quota)
    essai("Jupiter (prix)", lambda: "" if coter(SOL, USDC, LAMPORTS) else " : prix nul")
    essai("Solana (trades en direct)", lambda: "" if rpc("getSlot") else " : réponse vide")
    texte = "🔧 <b>Vérification du copieur</b> (argent fictif)\n" + "\n".join(lignes)
    print(sans_balises(texte), flush=True)
    if radar.probleme_secrets():
        raise radar.ErreurTelegram(radar.probleme_secrets())
    radar.envoyer(texte)
    print("✅ Telegram")
    return not any(l.startswith("❌") for l in lignes)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "marche"
    try:
        if mode == "traders":
            wallets = [w for w in sys.argv[2:] if re.fullmatch(WALLET, w)]
            if len(wallets) < len(sys.argv) - 2:
                sys.exit("Ce n'est pas une adresse de wallet Solana.")
            liste = trouver_traders(wallets=wallets)
            print("\n" + sans_balises("\n".join(map(ligne_trader, liste)) or AUCUN))
        elif mode == "bilan":
            print(sans_balises(Portefeuille().bilan()))
        elif mode == "test":
            sys.exit(0 if verifier() else 1)
        elif mode == "marche":
            if not cle_classement() and not wallets_manuels():
                sys.exit("Il manque la clé SOLANATRACKER_API_KEY pour trouver les traders "
                         "(ou une liste de wallets dans COPIEUR_WALLETS).")
            asyncio.run(Copieur(Portefeuille()).marche())
        else:
            sys.exit(__doc__)
    except (ErreurApi, radar.ErreurTelegram) as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
