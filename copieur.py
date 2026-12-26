#!/usr/bin/env python3
"""Copieur de meme coins Solana, en argent FICTIF.

1. Cherche dans le classement de l'application fomo des traders qui gagnent, et qui revendent
   assez lentement pour qu'on puisse les copier.
2. Lit leurs achats et leurs ventes sur la blockchain.
3. Les copie au prix réel du moment (cotation Jupiter).

Aucune clé privée n'est demandée et aucune transaction n'est envoyée.

Usage : python3 copieur.py [marche | passage | traders [wallet…] | bilan | test]
marche tourne sans arrêt ; passage fait un seul tour, pour une tâche planifiée (GitHub Actions).
"""
import asyncio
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
TRADERS = DOSSIER / "listes" / "traders.json"  # premiers traders suivis, avant la première recherche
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
POSITIONS_MAX = reglage("COPIEUR_POSITIONS_MAX", 30)
PERTE_JOUR_MAX = reglage("COPIEUR_PERTE_JOUR_MAX", 0.5)  # SOL : plus d'achat au-delà
NB_TRADERS = reglage("COPIEUR_NB_TRADERS", 5)
LIQUIDITE_MIN = reglage("COPIEUR_LIQUIDITE_MIN", 4000.0)  # USD
CONCENTRATION_MAX = reglage("COPIEUR_CONCENTRATION_MAX", 40.0)  # % chez les gros wallets
CREATEUR_MAX = reglage("COPIEUR_CREATEUR_MAX", 10.0)  # % encore détenu par le créateur
DUREE_MAX_J = reglage("COPIEUR_DUREE_MAX_J", 30.0)    # jours : au-delà, on vend même s'il garde
RETARD_MAX = reglage("COPIEUR_RETARD_MAX", 90.0)      # minutes après le trader
HAUSSE_MAX = reglage("COPIEUR_HAUSSE_MAX", 0.15)      # prix 15 % au-dessus du sien : trop tard

GLISSEMENT = 0.01        # 1 % perdu en plus de la cotation, à chaque ordre
FRAIS_ORDRE = 0.001      # SOL de frais de réseau par ordre
ALLER_RETOUR_MAX = 0.15  # perte maximale acceptée si on revendait aussitôt
VENTE_MIN = 0.25         # les petites ventes du trader sont regroupées jusqu'à 25 %
RESTE_MIN = 0.20         # on ne garde pas moins de 20 % d'une mise : les frais la mangeraient
ESSAIS_SANS_ROUTE = 40   # revente impossible autant de fois de suite : perte totale
ESSAI_TRADER = 15        # après ce nombre de copies, un trader perdant est écarté
CONTROLE_TRADER = 180    # secondes entre deux contrôles « le trader a-t-il encore ce token ? »
CONNEXION_STABLE = 5     # secondes avant de considérer que l'écoute est bien en place
RELECTURE_MAX = 10       # signatures sans intérêt (souvent du spam) avant de déplacer le repère

# Choix des traders. Le forfait gratuit de Solana Tracker donne 2 500 requêtes par mois.
JOURS_SELECTION = 10
QUOTA_MIN = 250          # requêtes : une recherche en demande environ 200
PAGES_CLASSEMENT = 5     # de 100 traders, pour chaque période
LECTURES_MAX = 50        # traders dont on lit les 1 000 derniers trades (une requête chacun)
# Secondes entre son trade et notre copie : en continu, ou avec un tour de GitHub Actions par heure.
ATTENTE = {"marche": 5, "passage": 25 * 60}
COPIES_MIN = 25          # en dessous, une moyenne ne prouve rien
COUT_ORDRE = 0.03        # frais du pool, prix un peu moins bon et réseau, à chaque ordre
ECART_ACHAT, ECART_VENTE = 0.05, 0.03  # supposés pour le premier tri, puis mesurés
ESSAIS_PRIX = 15         # coins dont on mesure le vrai prix à l'heure de notre copie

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
    raise SansRoute("token inconnu de Jupiter")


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


# ---------------------------------------------------------------- choix des traders

def cle_classement():
    return os.environ.get("SOLANATRACKER_API_KEY", "").strip()


def wallets_manuels():
    return set(re.findall(WALLET, os.environ.get("COPIEUR_WALLETS", "")))


def tracker(chemin, **params):
    time.sleep(0.35)  # trois requêtes par seconde au plus
    params = "?" + urllib.parse.urlencode(params) if params else ""
    return http_json(f"https://data.solanatracker.io{chemin}{params}", {"x-api-key": cle_classement()})


def pseudo(t):
    """Son nom dans l'application fomo, pour qu'on puisse y voir son profil."""
    identite = t.get("identity") or {}
    fomo = (identite.get("platformProfiles") or {}).get("fomo") or {}
    return fomo.get("handle") or identite.get("name") or court(t["wallet"])


def rythme_copiable(t, maintenant):
    """Écarte les robots, les traders trop rapides et ceux qui doivent tout à un seul coup."""
    periode, tokens, nb = t.get("period") or {}, t.get("tokens") or {}, t.get("counts") or {}
    temps, identite = t.get("timing") or {}, t.get("identity") or {}
    dernier, premier = (temps.get("lastTrade") or 0) / 1000, (temps.get("firstTrade") or 0) / 1000
    gain, clos = periode.get("realized") or 0, tokens.get("closed") or 0
    return (gain > 0 and clos >= COPIES_MIN
            and (periode.get("roi") or 0) >= 15
            and (t.get("proceeds") or 0) > 1.1 * (t.get("invested") or 0) > 0
            and (nb.get("trades") or 0) <= 25 * max(1, (dernier - premier) / 86400)
            and (nb.get("sells") or 0) <= 6 * (nb.get("buys") or 0)  # sinon : tokens reçus, pas achetés
            and 0.2 <= (tokens.get("profitable") or 0) / clos <= 0.88
            and ((periode.get("days") or {}).get("maxSinglePnl") or 0) <= 0.5 * gain
            and maintenant - dernier < 7 * 86400
            and not {identite.get("type"), *(identite.get("tags") or [])} & {
                "bot", "exchange", "pool", "developer", "hacker"})


def candidats(maintenant):
    """{wallet: pseudo} : les gagnants de fomo sur 90 et 30 jours, les plus prometteurs d'abord."""
    trouves = {}
    for jours in (90, 30):
        suite = {}
        for _ in range(PAGES_CLASSEMENT):
            r = tracker("/v2/pnl/leaderboard/top", days=jours, sort="realized", direction="desc", limit=100,
                        platform="fomo", excludeArbitrage="true", minTrades=20, minDays=6, minRoi=5,
                        minClosedTokens=10, maxSingleTokenPct=60, **suite)
            for t in r.get("traders") or []:
                if rythme_copiable(t, maintenant):
                    trouves[t["wallet"]] = t
            suite = {"cursor": (r.get("pagination") or {}).get("nextCursor")}
            if not suite["cursor"]:
                break
    # Un bon rendement sur beaucoup de coins vaut mieux qu'un gros gain sur quelques-uns.
    classes = sorted(trouves.values(), reverse=True,
                     key=lambda t: (t["proceeds"] / t["invested"] - 1) * math.sqrt(t["tokens"]["closed"]))
    return {t["wallet"]: pseudo(t) for t in classes[:LECTURES_MAX]}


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
                p = ouvertes[mint] = {"mint": mint, "debut": heure, "prix": dollars / quantite,
                                      "ventes": [], "fin": None, "mise": 0, "garde": 0, "achete": 0}
            p["mise"] += dollars
            p["garde"] += quantite
            p["achete"] += quantite
        elif p:
            p["ventes"].append((heure, min(1.0, quantite / p["garde"]), dollars / quantite))
            p["garde"] -= quantite
            if p["garde"] <= 0.03 * p["achete"]:
                p["fin"] = heure
                finies.append(ouvertes.pop(mint))
    return finies + list(ouvertes.values())


def gain_copie(p, actuel=0.0, hausse=ECART_ACHAT, baisse=ECART_VENTE):
    """Gain (0.1 = +10 %) si on achète `hausse` plus cher que lui, puis qu'on vend chaque fois la
    même part que lui, `baisse` moins cher. `actuel` : prix d'aujourd'hui, s'il n'a pas tout vendu."""
    garde, recu = 1.0, 0.0
    for _, part, prix in p["ventes"]:
        recu += garde * part * min(60, prix / p["prix"])  # au-delà de 60 fois : prix aberrant
        garde *= 1 - part
    if p["fin"] is None:
        recu += garde * min(60, actuel / p["prix"]) / 2   # souvent invendable : compté à moitié
    frais = (1 - COUT_ORDRE) / (1 + COUT_ORDRE)
    return min(10, recu * (1 - baisse) / (1 + hausse) * frais - 1)


def par_paquets(chemin, champ, mints, taille):
    """Demande beaucoup de tokens à Jupiter en peu de requêtes (une par seconde au plus)."""
    mints = list(dict.fromkeys(mints))
    for i in range(0, len(mints), taille):
        time.sleep(1)
        yield jupiter(chemin, **{champ: ",".join(mints[i:i + taille])})


def prix_actuels(mints):
    return {m: (v or {}).get("usdPrice") or 0
            for r in par_paquets("/price/v3", "ids", mints, 50) for m, v in r.items()}


def ecarts_reels(liste, attente):
    """[(hausse avant notre achat, baisse avant notre vente)] : vrais prix, `attente` secondes après lui."""
    def ecart(mint, heure, prix):
        r = tracker("/price/history/timestamp", token=mint, timestamp=int(heure + attente))
        return min(9, r["price"] / prix - 1)

    ecarts = []
    for p in liste[:ESSAIS_PRIX]:
        heure, _, prix = p["ventes"][-1]
        try:
            ecarts.append((ecart(p["mint"], p["debut"], p["prix"]), -ecart(p["mint"], heure, prix)))
        except (ErreurApi, KeyError, TypeError):
            pass  # prix introuvable : ce coin ne prouve rien
    return ecarts


def juger(wallet, maintenant, attente):
    """Aurait-on gagné à le copier ? Renvoie (vrai ou faux, explication, note pour le classement)."""
    trades = tracker(f"/wallet/{wallet}/trades").get("trades") or []
    # On ne peut copier que les coins qu'il garde encore quand on arrive.
    liste = sorted((p for p in lire_positions(trades)
                    if p["mise"] >= 5 and maintenant - p["debut"] > 3600
                    and (not p["ventes"] or p["ventes"][0][0] - p["debut"] > attente)),
                   key=lambda p: p["debut"])
    if len(liste) < COPIES_MIN:
        return False, f"trop peu de coins gardés assez longtemps ({len(liste)})", 0
    actuels = prix_actuels([p["mint"] for p in liste if p["fin"] is None])

    def essai(hausse=ECART_ACHAT, baisse=ECART_VENTE):
        gains = [gain_copie(p, actuels.get(p["mint"], 0), hausse, baisse) for p in liste]
        moyenne, milieu = statistics.mean(gains), len(gains) // 2
        marge = 1.64 * statistics.stdev(gains) / math.sqrt(len(gains))
        # Ni un coup de chance, ni une seule bonne période.
        solide = (moyenne > marge and statistics.mean(sorted(gains)[:-2]) > 0
                  and statistics.mean(gains[:milieu]) > 0 and statistics.mean(gains[milieu:]) > 0)
        return solide, f"{moyenne:+.0%} par copie, à {marge:.0%} près ({len(gains)} coins)", moyenne - marge

    solide, texte, note = essai()
    if not solide:
        return False, texte, note
    crees = sum(t.get("dev") == wallet for r in par_paquets(
        "/tokens/v2/search", "query", [p["mint"] for p in liste], 100) for t in r)
    if crees > 0.1 * len(liste):
        return False, "il crée lui-même une partie de ses coins", note
    # Dernier contrôle : que vaut le coin quand notre copie arrive vraiment ?
    vendus = [p for p in liste if p["ventes"]]
    random.shuffle(vendus)
    ecarts = ecarts_reels(vendus, attente)
    if len(ecarts) < ESSAIS_PRIX / 2:
        raise ErreurApi("prix introuvables pour ses coins")
    hausses = [h for h, _ in ecarts if h <= HAUSSE_MAX]  # au-delà, le bot n'achète pas
    if len(hausses) < len(ecarts) / 2:
        return False, "le prix monte trop vite après lui", note
    return essai(max(0.0, statistics.mean(hausses)), max(0.0, statistics.mean(b for _, b in ecarts)))


def trouver_traders(ecartes=(), wallets=(), suivis=(), attente=ATTENTE["marche"]):
    """Les traders à suivre : [{"wallet", "nom", "resultat"}]. Affiche chaque verdict."""
    if not cle_classement():
        raise ErreurApi("Il manque la clé SOLANATRACKER_API_KEY.")
    if not wallets and tracker("/credits")["credits"] < QUOTA_MIN:
        raise ErreurApi("plus assez de requêtes gratuites ce mois-ci chez Solana Tracker.")
    maintenant = time.time()
    a_juger = {w: court(w) for w in wallets}
    if not a_juger:  # ceux qu'on suit déjà repassent le test avec les nouveaux
        a_juger = {**{t["wallet"]: t["nom"] for t in suivis}, **candidats(maintenant)}
    bons, pannes = [], 0
    for wallet, nom in a_juger.items():
        if wallet in ecartes:
            continue
        try:
            bon, resultat, note = juger(wallet, maintenant, attente)
        except Exception as e:  # des données inattendues sur un wallet ne bloquent pas les autres
            raison = e if isinstance(e, ErreurApi) else repr(e)
            bon, resultat, note, pannes = False, f"non vérifié ({raison})", 0, pannes + 1
        print(f"{'✅' if bon else '❌'} {nom} : {resultat}", flush=True)
        if bon:
            bons.append((note, {"wallet": wallet, "nom": nom, "resultat": resultat}))
    if pannes > len(a_juger) / 2:
        raise ErreurApi("Solana Tracker ne répond plus : quota du mois épuisé, ou panne.")
    return [t for _, t in sorted(bons, key=lambda b: -b[0])[:NB_TRADERS]]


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
    if hausses:  # les applications offrent parfois une poussière d'un autre token avec l'achat
        hausses = {m: e for m, e in hausses.items() if e > max(hausses.values()) / 1000}
    baisses = {m: e for m, e in ecarts.items() if e < 0}
    en_usd = abs(usd) > 0.1
    montant = f"{abs(usd):.0f} $" if en_usd else f"{abs(sol):.2f} SOL"

    if len(hausses) == 1 and not baisses and (sol < -0.01 or usd < -1):
        mint, recu = next(iter(hausses.items()))
        return {"sens": "achat", "mint": mint, "montant": montant,
                "en_usd": en_usd, "prix": (-usd if en_usd else -sol) / recu,  # par unité du token
                "garde": apres[mint]}  # pour savoir ensuite s'il a commencé à revendre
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
        self.fichier, self.neuf = fichier, not fichier.exists()
        try:
            self.e = json.loads(fichier.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.e = {"capital": CAPITAL, "solde": CAPITAL, "positions": {}, "traders": {},
                      "jour": aujourdhui(), "gain_jour": 0.0,
                      "reperes": {},      # dernière transaction traitée de chaque trader
                      "mouvement": False,  # un achat ou une vente depuis le dernier bilan
                      "selection": json.loads(TRADERS.read_text(encoding="utf-8"))}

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
            "ouvert": time.time(), "gain": 0.0,
            "reste": 1.0,    # part que le trader garde depuis notre dernière vente
            "echecs": 0,     # cotations « aucune route » de suite
            "absences": 0}   # contrôles de suite où le trader n'a plus le token
        self.e["mouvement"] = True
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
        self.e["mouvement"] = True
        self.sauver()
        return gain

    def ecartes(self):
        return {w for w, s in self.e["traders"].items()
                if s["copies"] >= ESSAI_TRADER and s["gain"] <= 0}

    def nom(self, wallet):
        return next((t["nom"] for t in self.e["selection"]["traders"] if t["wallet"] == wallet), court(wallet))

    def bilan(self, valeurs):
        """`valeurs` : SOL qu'on recevrait en vendant chaque position maintenant."""
        ouvert = sum(valeurs.values())
        total = self.e["solde"] + ouvert
        lignes = ["📒 <b>Bilan du copieur (argent fictif)</b>",
                  f"Départ : {self.e['capital']:.2f} SOL",
                  f"Aujourd'hui : {total:.2f} SOL ({total / self.e['capital'] - 1:+.1%})",
                  f"Coins gardés en ce moment : {len(valeurs)} (valeur {ouvert:.2f} SOL)"]
        for w, s in sorted(self.e["traders"].items(), key=lambda x: -x[1]["gain"])[:30]:
            lignes.append(f"• {radar.esc(self.nom(w))} : {s['gain']:+.3f} SOL, "
                          f"copies gagnantes : {s['gagnantes']} sur {s['copies']}")
        return "\n".join(lignes)


def aujourdhui():
    return time.strftime("%Y-%m-%d", time.gmtime())


def court(wallet):
    return f"{wallet[:4]}…{wallet[-4:]}"


def milliers(n):
    return f"{n:,.0f}".replace(",", " ")


def duree(secondes):
    for unite, taille in (("j", 86400), ("h", 3600), ("min", 60)):
        if secondes >= 2 * taille:
            return f"{secondes / taille:.0f} {unite}"
    return f"{max(secondes, 0):.0f} s"


def sans_balises(texte):
    return html.unescape(re.sub(r"</?(b|code)>", "", texte))


def net(lamports):
    """SOL reçus après glissement et frais."""
    return max(0.0, lamports / LAMPORTS * (1 - GLISSEMENT) - FRAIS_ORDRE)


# ---------------------------------------------------------------- le bot

class Copieur:
    def __init__(self, portefeuille):
        self.p = portefeuille
        self.attente = ATTENTE["marche"]
        self.traders = set()
        self.vues = OrderedDict()
        self.verrous = {}
        self.controles = {}
        self.valeurs = {}  # {token: SOL qu'on recevrait en le vendant maintenant}
        self.sol_usd = (0, 0)  # (heure, dollars pour un SOL)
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
        """Traite une transaction. Renvoie "ordre", "rien", ou "" si une panne oblige à y revenir."""
        if (wallet, signature) in self.vues:
            return "rien"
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
                del self.vues[(wallet, signature)]
                return ""
            ordre = analyser_tx(tx, wallet)
            if not ordre:
                return "rien"
            heure = tx.get("blockTime") or 0
            if ordre["sens"] == "vente":
                await self.copier_vente(wallet, ordre)
            elif not await self.copier_achat(wallet, ordre, heure):
                del self.vues[(wallet, signature)]
                return ""
            self.p.e["reperes"][wallet] = {"signature": signature, "heure": heure}
            self.p.sauver()
            return "ordre"

    async def rattraper(self, wallet):
        """Traite dans l'ordre tout ce que ce wallet a fait depuis la dernière fois."""
        repere = self.p.e["reperes"].get(wallet)
        try:
            liste = await asyncio.to_thread(rpc, "getSignaturesForAddress", wallet, {
                "commitment": "confirmed",
                **({"until": repere["signature"], "limit": 1000} if repere else {"limit": 1})})
        except ErreurApi as e:
            print(f"Rattrapage de {court(wallet)} impossible : {e}", flush=True)
            return
        if repere:  # un trader tout juste choisi n'a pas de repère : on ne copie que la suite
            for s in reversed(liste):
                heure = s.get("blockTime") or time.time()
                if s.get("err") or heure < repere["heure"]:
                    continue
                try:
                    resultat = await self.sur_signature(wallet, s["signature"])
                except Exception:  # une transaction inattendue ne doit pas bloquer les suivantes
                    traceback.print_exc()
                    continue
                if not resultat and time.time() - heure < RETARD_MAX * 60:
                    return  # on reprendra ici au prochain tour, sans rien sauter
        if liste and (not repere or len(liste) > RELECTURE_MAX):
            self.p.e["reperes"][wallet] = {"signature": liste[0]["signature"],
                                           "heure": liste[0].get("blockTime") or time.time()}
            self.p.sauver()

    async def prix_sol(self):
        """Dollars pour un SOL, demandés une fois par minute au plus : un achat n'attend pas."""
        if time.time() - self.sol_usd[0] > 60:
            self.sol_usd = time.time(), await asyncio.to_thread(coter, SOL, USDC, LAMPORTS) / 1e6
        return self.sol_usd[1]

    async def copier_achat(self, wallet, ordre, heure):
        """Faux si une panne empêche de décider : il faudra réessayer."""
        mint = ordre["mint"]
        if wallet not in self.traders:
            return True
        async with self.verrou(mint):
            retard = time.time() - heure
            raison = self.p.refus_achat(mint)
            if retard > RETARD_MAX * 60:
                raison = f"trop tard ({duree(retard)})"
            if not raison:
                try:
                    prix = ordre["prix"] / (await self.prix_sol() if ordre["en_usd"] else 1)
                    essai = max(1, int(MISE / prix))  # ce qu'il aurait eu pour notre mise
                    # Tout en même temps : chaque seconde compte.
                    infos, recu, retour = await asyncio.gather(
                        asyncio.to_thread(infos_token, mint),
                        asyncio.to_thread(coter, SOL, mint, MISE * LAMPORTS),
                        asyncio.to_thread(coter, mint, SOL, essai))
                    quantite = int(recu * (1 - GLISSEMENT))
                    hausse = MISE / max(quantite, 1) / prix - 1
                    raison = refus_token(infos)
                    if not raison and hausse > HAUSSE_MAX:
                        raison = f"prix déjà {hausse:+.0%} par rapport au trader"
                    if not raison and net(retour * quantite / essai) < MISE * (1 - ALLER_RETOUR_MAX):
                        raison = "revente trop chère"
                    if not raison and retard > 60 and (
                            await asyncio.to_thread(solde_token, wallet, mint) < 0.97 * ordre["garde"]):
                        raison = "le trader a déjà commencé à revendre"
                except SansRoute as e:
                    raison = str(e)
                except ErreurApi as e:
                    print(f"Achat de {mint} à refaire : {e}", flush=True)
                    return False
            # D'autres achats ont pu passer pendant les appels réseau.
            raison = raison or self.p.refus_achat(mint)
            if raison:
                if mint not in self.p.positions:
                    print(f"Achat ignoré {mint} ({court(wallet)}) : {raison}", flush=True)
                return True
            symbole = infos.get("symbol") or court(mint)
            self.p.acheter(mint, symbole, wallet, quantite)
        await self.dire(f"🟢 <b>Achat fictif de {radar.esc(symbole)}</b> : {MISE} SOL\n"
                        f"Comme {radar.esc(self.p.nom(wallet))}, qui a mis {ordre['montant']} "
                        f"il y a {duree(time.time() - heure)}\n"
                        f"Prix : {hausse:+.0%} par rapport au sien. "
                        f"Liquidité : {milliers(infos.get('liquidity') or 0)} $\n<code>{mint}</code>")
        return True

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
                self.valeurs[mint] = net(await asyncio.to_thread(coter, mint, SOL, p["quantite"]))
            except SansRoute:
                self.valeurs[mint] = 0.0
                p["echecs"] += 1
                if p["echecs"] >= ESSAIS_SANS_ROUTE:
                    self._solder(mint, p["quantite"], 0.0, "revente impossible, perte totale")
                return
            except ErreurApi as e:
                print(f"Prix de {p['symbole']} indisponible : {e}", flush=True)
                return  # panne du service : on ne conclut rien
            p["echecs"] = 0
            if time.time() - p["ouvert"] > DUREE_MAX_J * 86400:
                await self._vendre(mint, 1, f"coin gardé depuis plus de {DUREE_MAX_J:g} jours")
            elif await self._trader_parti(mint):
                await self._vendre(mint, 1, "le trader n'a plus ce token")
            else:
                await self._suivre_vente(mint)

    async def bilan_du_jour(self):
        """Une fois par jour s'il s'est passé quelque chose, sinon une fois par semaine."""
        if self.p.nouveau_jour() and (self.p.e["mouvement"] or time.gmtime().tm_wday == 0):
            self.p.e["mouvement"] = False
            self.p.sauver()
            await self.dire(self.bilan())

    def bilan(self):
        return self.p.bilan({m: self.valeurs.get(m, p["cout"]) for m, p in self.p.positions.items()})

    def bilan_actuel(self):
        for mint, p in self.p.positions.items():
            try:
                self.valeurs[mint] = net(coter(mint, SOL, p["quantite"]))
            except SansRoute:
                self.valeurs[mint] = 0.0
            except ErreurApi as e:  # sans prix : compté au prix d'achat
                print(f"Prix de {p['symbole']} indisponible : {e}")
        return self.bilan()

    async def boucle_positions(self):
        while True:
            try:
                await self.prix_sol()
            except ErreurApi:
                pass  # redemandé au moment d'acheter
            await self.surveiller()
            await asyncio.sleep(10)

    async def surveiller(self):
        for mint in list(self.p.positions):
            try:
                await self.surveiller_position(mint)
            except Exception:  # un coin qui pose problème ne doit pas bloquer les autres
                traceback.print_exc()
            await asyncio.sleep(1)  # pour ne pas saturer Jupiter
        await self.bilan_du_jour()

    async def choisir_traders(self):
        """Une recherche tous les dix jours, si la clé est là. Sans clé, on garde la liste actuelle."""
        e, manuels = self.p.e, wallets_manuels()
        a_choisir = (cle_classement() and time.time() > e["selection"]["date"] + JOURS_SELECTION * 86400
                     and time.time() > e.get("prochain_essai", 0))
        # Si Telegram ne marche pas, personne ne lirait la réponse : on garde le quota.
        if a_choisir and (e.get("panne") or await self.dire(
                "🔎 Je cherche de bons traders sur fomo, réponse dans quelques minutes.")):
            try:
                liste = await asyncio.to_thread(
                    trouver_traders, self.p.ecartes(), (), e["selection"]["traders"], self.attente)
                e["selection"], e["panne"] = {"date": time.time(), "traders": liste}, ""
            except Exception as erreur:
                e["prochain_essai"] = time.time() + 6 * 3600  # chaque essai coûte des requêtes
                panne = str(erreur) if isinstance(erreur, ErreurApi) else repr(erreur)
                if panne != e.get("panne"):  # une seule alerte par panne
                    e["panne"] = panne
                    await self.dire(f"⚠️ Recherche de traders impossible : {radar.esc(panne)}")
            self.p.sauver()
        ecartes = self.p.ecartes()
        suivis = [t for t in e["selection"]["traders"] if t["wallet"] not in ecartes]
        self.traders = {t["wallet"] for t in suivis} | manuels
        # Un trader repris plus tard ne doit pas nous faire relire des mois de transactions.
        e["reperes"] = {w: r for w, r in e["reperes"].items() if w in self.wallets()}
        annonce = [e["selection"]["date"], sorted(self.traders)]
        if annonce != e.get("annonce"):
            lignes = [ligne_trader(t) for t in suivis]
            lignes += [f"• <code>{w}</code> (ajouté par vous, non vérifié)" for w in sorted(manuels)[:20]]
            await self.dire("🔎 <b>Traders suivis</b>\n" + "\n".join(lignes) if lignes else AUCUN)
            e["annonce"] = annonce
            self.p.sauver()

    async def boucle_traders(self):
        while True:
            await self.choisir_traders()
            await asyncio.sleep(600)

    async def passage(self):
        """Un seul tour, pour une tâche planifiée : tout ce qui s'est passé depuis le précédent."""
        self.attente = ATTENTE["passage"]
        if self.p.neuf:
            await self.dire(self.bonjour())
        await self.choisir_traders()
        for wallet in sorted(self.wallets()):
            await self.rattraper(wallet)
        await self.surveiller()
        await asyncio.gather(*self.taches)  # messages en cours d'envoi
        self.p.sauver()

    async def boucle_ecoute(self):
        import websockets
        attente = 1
        while True:
            voulus = self.wallets()
            if not voulus:
                await asyncio.sleep(1)
                continue
            debut = time.time()
            try:
                async with websockets.connect(WS_URL, ping_interval=20, max_size=2**23) as ws:
                    await self.ecouter(ws, voulus)
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
                if time.time() - debut > CONNEXION_STABLE:
                    attente = 1  # simple coupure (le serveur public en fait chaque minute)
                else:
                    print(f"Connexion Solana impossible ({type(e).__name__}), "
                          f"nouvel essai dans {attente} s", flush=True)
                await asyncio.sleep(attente)
                attente = min(attente * 2, 60)

    async def ecouter(self, ws, voulus):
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
                    self.lancer(self.rattraper(ids[m["id"]]))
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

    def bonjour(self):
        return (f"🤖 Copieur en marche, argent <b>fictif</b> : {self.p.e['solde']:.2f} SOL disponibles, "
                f"{MISE} SOL par achat.")

    async def marche(self):
        # Assez de place pour que des lectures lentes ne retardent jamais une vente.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(40))
        await self.dire(self.bonjour())
        await asyncio.gather(*(self.sans_fin(b) for b in (
            self.boucle_traders, self.boucle_ecoute, self.boucle_positions)))


def touche_un_token(logs):
    """Écarte sans rien demander au serveur les simples envois de SOL (souvent du spam)."""
    return any("Tokenkeg" in l or "TokenzQd" in l or "truncated" in l for l in logs)


AUCUN = ("🔎 Aucun trader copiable en ce moment : aucun de ceux que j'ai vérifiés sur fomo ne passe "
         "le test. Je n'achète rien et je cherche de nouveau tous les dix jours.")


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

    if cle_classement():
        essai("Solana Tracker (recherche de traders)",
              lambda: f" : {milliers(tracker('/credits')['credits'])} requêtes restantes ce mois-ci")
    else:
        lignes.append("➖ Solana Tracker : pas de clé, donc pas de recherche de nouveaux traders")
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
            bot = Copieur(Portefeuille())
            asyncio.run(bot.dire(bot.bilan_actuel()))
        elif mode == "passage":
            asyncio.run(Copieur(Portefeuille()).passage())
        elif mode == "test":
            sys.exit(0 if verifier() else 1)
        elif mode == "marche":
            asyncio.run(Copieur(Portefeuille()).marche())
        else:
            sys.exit(__doc__)
    except (ErreurApi, radar.ErreurTelegram) as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
