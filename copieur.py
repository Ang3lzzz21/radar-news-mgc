#!/usr/bin/env python3
"""Copieur de meme coins Solana, en argent FICTIF tant qu'on n'allume pas le vrai depuis Telegram.

1. Cherche dans le classement de l'application fomo des traders qui gagnent, et qui revendent
   assez lentement pour qu'on puisse les copier.
2. Lit leurs achats et leurs ventes sur la blockchain.
3. Les copie au prix réel du moment (cotation Jupiter).

Aucune clé privée n'est jamais demandée : pour le vrai argent, le bot crée son propre wallet.

Usage : python3 copieur.py [marche | passage | traders [wallet…] | bilan | test | cle]
marche tourne sans arrêt ; passage fait un seul tour, pour une tâche planifiée (GitHub Actions) ;
cle affiche la clé du wallet créé par le bot, pour en garder une copie.
"""
import asyncio
import base64
import ctypes
import html
import http.client
import io
import json
import math
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import radar  # envoi Telegram

# Lancé directement, ce fichier s'appelle __main__ : les modules ci-dessous doivent retrouver le même.
sys.modules.setdefault("copieur", sys.modules[__name__])
import argent  # noqa: E402
import avis  # noqa: E402
import chercheur  # noqa: E402
import lancements  # noqa: E402
import preuves  # noqa: E402
import telecommande  # noqa: E402

DOSSIER = Path(__file__).parent
# STATE_DIRECTORY : dossier donné par systemd quand le bot tourne sur un serveur.
ETAT = Path(os.environ.get("STATE_DIRECTORY") or DOSSIER / "etat") / "copieur.json"
SUR_SERVEUR = bool(os.environ.get("STATE_DIRECTORY"))
CLE = ETAT.with_name("wallet.pem")  # clé du wallet du bot, créée seulement si on demande le vrai argent
TRADERS = DOSSIER / "listes" / "traders.json"  # traders conseillés : {mode: [{"wallet", "nom", "resultat"}]}
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
STABLES = {USDC, USDT}
PARIS = "prediCtPZCttYMvm2W3PtxmMxLmT1dtN7riU6Cxh6tM"  # programme des paris (« le Bitcoin va-t-il monter ? »)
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
TRADERS_MAX = reglage("COPIEUR_TRADERS_MAX", 10)       # suivis en même temps, essais compris
COINS_COPIES = 300       # derniers achats copiés dont on se souvient
# Secondes. Quand un trader a plusieurs wallets, ceux qui achètent un coin plus tard que ça ne comptent pas à la vente : ils
# le revendent souvent trop tard aussi. Les compter ferait perdre tout ce qu'on gagne à attendre les plus rapides.
RAPIDE = 30
SOUPLES_MAX = 5          # dont tant de « souples » au plus : ils achètent les mêmes coins, et perdent ou s'arrêtent ensemble
LIQUIDITE_MIN = reglage("COPIEUR_LIQUIDITE_SOL", 40.0)  # SOL ; un coin qui vient de naître en a 30
CAP_MAX = reglage("COPIEUR_CAP_MAX", 100_000.0)      # USD : au-delà, même les bons traders ne gagnent plus rien
CAP_SOUPLE = 200         # SOL : la limite pour les « souples ». Leurs coins dépassent rarement 350 : plus on achète bas,
                         # plus on gagne (+25 % sur 407 copies en dessous, −10 % sur 79 au-dessus)
CIBLE_SOUPLE = 280       # SOL : à cette valeur, on les revend sans attendre le trader. En décembre, dix sur dix-sept ont
                         # plafonné entre 300 et 351 : attendre rapporte peu, et ils s'effondrent sans prévenir
# L'équipe qui lance ces coins-là en prend la moitié dès leur naissance, puis la revend petit à petit. Tant qu'elle en a
# encore beaucoup, elle peut tout vendre d'un coup, et le prix s'effondre : un coin sur quatre finit ainsi. Mais quand elle
# n'en a presque plus, il monte presque toujours. On les achète donc en deux fois : peu avec le trader, puis trois fois plus
# à ce moment-là. Ces deuxièmes achats auraient gagné presque neuf fois sur dix.
PREMIER, DEUXIEME = 0.5, 1.5  # ce qu'on met à chaque fois, par rapport à un achat normal
EQUIPE_MIN = 0.05        # part du coin prise dès le début par un même wallet : en dessous, ce n'est pas l'équipe
EQUIPE_ASSEZ = 0.30      # part du coin : quand on en a trouvé autant, l'équipe est au complet
EQUIPE_PARTIE = 0.10     # part qu'il lui reste quand elle n'en a presque plus
PREMIERS_BLOCS = 10      # après celui de la naissance, soit deux secondes : elle achète souvent dans le même, ou deux plus tard
NAISSANCE_MAX = 30       # pages de mille transactions à remonter, au plus, pour retrouver la naissance du coin
EFFONDRE = 0.7           # valeur, par rapport à la plus haute qu'on a vue : en dessous, le coin est déjà en train de tomber
CONCENTRATION_MAX = reglage("COPIEUR_CONCENTRATION_MAX", 40.0)  # % chez les gros wallets
CREATEUR_MAX = reglage("COPIEUR_CREATEUR_MAX", 10.0)  # % encore détenu par le créateur
JEUNE = 900              # secondes : un coin déjà sur le grand marché à cet âge est monté trop vite
DUREE_MAX_J = reglage("COPIEUR_DUREE_MAX_J", 30.0)    # jours : au-delà, on vend même s'il garde
GAIN_MAX = 3             # une copie qui vaut autant de fois sa mise est vendue, sans attendre le trader : sur 3 500
                         # copies arrivées là, attendre n'en laissait que 2,5 en moyenne, à toutes les périodes
RETARD_MAX = reglage("COPIEUR_RETARD_MAX", 90.0)      # minutes après le trader
HAUSSE_MAX = reglage("COPIEUR_HAUSSE_MAX", 0.15)      # prix 15 % au-dessus du sien : trop tard
ACHAT_MIN = 5            # dollars mis par le trader : en dessous il teste, et on gagne 9 % de moins que sur ses vrais achats

GLISSEMENT = 0.01        # 1 % perdu en plus de la cotation, à chaque ordre
FRAIS_ORDRE = 0.001      # SOL de frais de réseau par ordre
FRAIS_POOL = 0.0125      # part gardée par la plateforme de lancement : les cotations l'ont déjà retirée
ALLER_RETOUR_MAX = 0.15  # perte maximale acceptée si on revendait aussitôt
VENTE_MIN = 0.25         # les petites ventes du trader sont regroupées jusqu'à 25 %
RESTE_MIN = 0.20         # on ne garde pas moins de 20 % d'une mise : les frais la mangeraient
ESSAIS_SANS_ROUTE = 40   # revente impossible autant de fois de suite : perte totale
ESSAI_TRADER = 15        # après ce nombre de copies, un trader qui n'a presque plus de chances d'être bon est écarté
SOMMEIL_J = 14           # jours sans trade avant qu'un trader laisse sa place
AVANTAGE = 1.5           # pour prendre la place d'un autre, il faut avoir au moins tant de fois ses chances
ESSAI_J, ESSAI_COPIES = 30, 5  # à l'essai depuis tant de jours avec moins de copies : on ne peut pas le copier
CONTROLE_TRADER = 180    # secondes entre deux contrôles « le trader a-t-il encore ce token ? »
PAUSE_VEILLE = 0.5       # secondes entre deux regards sur les comptes des traders
LIEN_S = 60              # secondes avant de changer de connexion avec Solana : un de ses serveurs peut tomber en panne
LIGNE_S = 3600           # secondes avant de rouvrir la ligne directe, au cas où elle serait devenue sourde
LIGNE_MIN = 60           # quand Solana est débordé, il la coupe bien avant ce temps-là : elle ne compte pas
PAUSES_AVIS = 1, 3, 5, 10  # secondes entre deux essais, si une panne empêche de traiter le trade annoncé
PAUSES_RECHERCHE = 0.5, 1, 1.5, 3, 5, 5, 5, 10, 10, 10  # secondes entre deux recherches du trade d'un compte qui bouge
ATTENTE_BLOCS = 1.5      # secondes sans rien trouver avant de lire les blocs eux-mêmes
BLOCS_MAX = 6            # Solana n'en donne pas plus en dix secondes. D'habitude, il y en a trois à lire
PAUSES_BLOC = 0.5, 1, 2, 4, 5  # secondes entre deux essais, si le serveur qui répond n'a pas encore ce bloc, ou le refuse
REFUS_S = 10             # secondes à attendre quand Solana refuse une de ces questions, dont il accepte peu :
RARES = "getSignaturesForAddress", "getBlock"  # dix listes et six blocs en dix secondes
RELECTURE_S = 30         # secondes entre deux relectures complètes des trades d'un wallet, jusqu'à cinq wallets
ARCHIVES = 60            # secondes laissées à Solana quand il doit fouiller ses archives
SILENCE_MAX = 600        # secondes sans réponse de Solana avant de prévenir sur Telegram
PERIODES = ("24 heures", 1), ("7 jours", 7), ("30 jours", 30)  # du bilan, de la plus courte à la plus longue

# Vrai argent : éteint tant qu'on ne l'allume pas depuis Telegram.
PART_REELLE = 0.10       # part de son argent mise sur chaque achat
MISE_REELLE_MIN = 0.02   # SOL : en dessous, les frais compteraient trop
MISE_REELLE_MAX = 1.0    # SOL
DEPOT_MIN = 0.1          # SOL qu'il faut pour commencer
RESERVE = 0.02           # SOL toujours gardés pour les frais
ESSAI_REEL = 0.01        # SOL du petit échange d'essai, avant le premier achat
PERTE_JOUR_REELLE = 0.2  # part de son argent perdue dans la journée : on attend le lendemain
PERTE_REELLE_MAX = 1 / 3  # part perdue depuis le plus haut : on n'achète plus sans son accord. Si les traders deviennent
                         # mauvais au bout de deux mois, on finit gagnant une fois sur deux, au lieu d'une sur quatre en
                         # attendant d'avoir perdu la moitié du dépôt (simulation)
FRAIS_MAX = 0.05         # frais de réseau acceptés, en part de la mise
ORDRES_RATES = 3         # essais avant d'abandonner un achat
COPIES_REEL, CHANCE_REEL = 10, 2 / 3  # copies fictives, et chances d'être bon, avant de suivre un trader pour de vrai
CARNET = "carnet"        # le nom commun, dans les comptes du vrai argent, des traders que preuves.py trouve sur tout le marché
PART_CARNET, COPIES_CARNET = 0.03, 10  # part de son argent mise sur chacune de ces copies, et combien à la fois au plus : elles
#                          perdent parfois toutes ensemble. Ainsi, de fin novembre à fin décembre, le pire passage aurait coûté
#                          un cinquième de l'argent. Avec des mises d'un vingtième et sans limite, c'était plus de la moitié
MISE_CARNET = 0.05       # SOL, au moins : en dessous, les frais mangeraient leur gain
DEPOT_CARNET = 1         # donc SOL qu'il faut en tout pour ces copies-là

RELECTURE_MAX = 10       # signatures sans intérêt (souvent du spam) avant de déplacer le repère

# Choix des traders. Un beau résultat est presque toujours de la chance : sur 6 200 gros traders de fomo et 330 000
# copies refaites, 95 % font perdre plus de 5 % par copie, et presque aucun n'arrive à zéro. On suppose donc qu'un
# trader sur 2 000 est vraiment bon (+15 % par copie, à 10 % près), et chaque copie connue change ses chances. Vérifié
# en jugeant 1 960 traders sur la moitié de leurs copies : l'autre moitié rapporte ce qui était annoncé.
BONS = 1 / 2000
BONS_EQUIPES = 1 / 100   # pour une équipe dont on achète les lancements : on en a étudié une dizaine, pas des milliers
GAIN_BON = 0.02          # par copie, à la longue : il faut au moins ça pour le dire vraiment bon
CHANCE_ESSAI = 0.01      # chances d'être vraiment bon qu'il faut pour être essayé en argent fictif
CHANCE_MAX = 0.95        # même le meilleur passé ne dit pas si un trader, ou l'équipe dont il achète les coins, va changer
COUT_ORDRE = 0.03        # frais du pool, prix un peu moins bon et réseau, à chaque ordre
ECART_ACHAT, ECART_VENTE = 0.025, 0.02  # moyennes de 93 traders : pour le premier tri, avant de les mesurer

RPC_URL = os.environ.get("SOLANA_RPC_URL", "").strip() or "https://api.mainnet-beta.solana.com"


class ErreurApi(Exception):
    """Service injoignable ou en erreur : on ne sait pas."""


class Refus(ErreurApi):
    """Ce service trouve qu'on lui pose trop de questions."""


class SansRoute(ErreurApi):
    """Jupiter répond qu'il ne peut pas échanger ce token."""


# ---------------------------------------------------------------- réseau

LIENS = deque()  # connexions avec Solana restées ouvertes, et libres en ce moment
REFUS = {}       # {question rare : heure à laquelle Solana l'acceptera de nouveau}
LUES = OrderedDict()  # {signature : transaction trouvée en lisant un bloc}


def connecter(url):
    u, relais = urllib.parse.urlsplit(url), None
    if u.scheme != "https":
        return http.client.HTTPConnection(u.hostname, u.port)
    if not urllib.request.proxy_bypass(u.hostname):
        relais = urllib.request.getproxies().get("https")  # l'ordinateur sort peut-être par là
    if not relais:
        return http.client.HTTPSConnection(u.hostname, u.port)
    r = urllib.parse.urlsplit(relais)
    lien = http.client.HTTPSConnection(r.hostname, r.port)
    lien.set_tunnel(u.hostname, u.port or 443)
    return lien


def demander(req, delai):
    """Comme urlopen, mais la connexion reste ouverte pour la question suivante : c'est trois fois plus rapide, et
    Solana n'accepte que quarante connexions nouvelles toutes les dix secondes."""
    while True:
        try:
            lien = LIENS.popleft()
        except IndexError:
            lien = None
        if lien and time.time() > lien.fin:
            lien.close()
            continue
        neuf = not lien
        try:
            if neuf:
                lien = connecter(req.full_url)
                lien.timeout, lien.fin = delai, time.time() + LIEN_S
            else:
                lien.sock.settimeout(delai)
            lien.request("POST", req.selector, req.data, dict(req.header_items()))
            r = lien.getresponse()
            texte = r.read()
        except (OSError, http.client.HTTPException) as e:
            lien.close()
            if isinstance(e, TimeoutError):  # ce serveur est peut-être en panne, et les autres connexions y mènent
                while LIENS:
                    LIENS.popleft().close()
                raise
            if neuf:
                raise
            continue  # Solana l'avait refermée entre-temps : on en prend une autre
        if r.will_close:
            lien.close()
        else:
            LIENS.append(lien)
        if r.status != 200:
            raise urllib.error.HTTPError(req.full_url, r.status, r.reason, r.headers, io.BytesIO(texte))
        return texte


def http_json(url, entetes=None, corps=None, delai=10, patience=(0.5, 1, 2), lire=json.loads):
    """`patience` : secondes avant chaque nouvel essai, si le service répond qu'on lui en demande trop."""
    # Les messages d'erreur ne citent que l'hôte : l'URL peut contenir une clé.
    hote = urllib.parse.urlsplit(url).hostname
    req = urllib.request.Request(
        url,
        data=json.dumps(corps).encode() if corps is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json",
                 "User-Agent": "copieur/1.0", **(entetes or {})})
    for attente in (*patience, 0):
        try:
            if url == RPC_URL:
                return lire(demander(req, delai))
            with urllib.request.urlopen(req, timeout=delai) as r:
                return lire(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attente:
                time.sleep(attente)
                continue
            detail = e.read().decode("utf-8", "replace")[:300]
            if e.code == 400 and ("ROUTE" in detail.upper() or "NOT_TRADABLE" in detail.upper()):
                raise SansRoute(f"{hote} : aucune route") from None
            raise (Refus if e.code == 429 else ErreurApi)(f"{hote} : code {e.code} {detail[:120].strip()}") from None
        except (OSError, ValueError, http.client.HTTPException) as e:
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


def solana(methode, *params, patience=(0.5, 1, 2), **options):
    """La réponse complète de Solana. Il compte aussi les questions qu'il refuse, et insister prolonge le refus : une
    question rare n'est donc plus posée pendant les dix secondes qui suivent."""
    for attente in (*patience, 0):
        try:
            if time.time() < REFUS.get(methode, 0):
                raise Refus(f"{methode} : code 429 il y a moins de {REFUS_S} s")
            try:
                return http_json(RPC_URL, patience=(), corps={
                    "jsonrpc": "2.0", "id": 1, "method": methode, "params": params}, **options)
            except Refus:
                if methode in RARES:
                    REFUS[methode] = time.time() + REFUS_S
                raise
        except Refus:
            if not attente:
                raise
        time.sleep(attente)


def rpc(methode, *params, **options):
    r = solana(methode, *params, **options)
    if "result" not in r:
        raise ErreurApi(f"Solana {methode} : {str(r.get('error'))[:120]}")
    return r["result"]


def lire_transaction(signature, bloc=0):
    """Insiste une douzaine de secondes : la transaction peut ne pas être encore lisible. Et Solana refuse parfois de la
    montrer. Si on connaît son bloc, on l'y cherche alors : il compte ces deux questions séparément."""
    erreur, fin, pause = "introuvable", time.time() + 12, 0.4
    while time.time() < fin:
        try:
            tx = LUES.get(signature) or rpc("getTransaction", signature, {
                "encoding": "jsonParsed", "commitment": "confirmed",
                "maxSupportedTransactionVersion": 1}, patience=())
            if tx:
                return tx
        except ErreurApi as e:
            erreur, pause = e, min(3, 2 * pause)
            try:
                if bloc and isinstance(e, Refus) and trades_du_bloc(bloc, signature):
                    continue
            except ErreurApi:
                pass
        time.sleep(pause)
    raise ErreurApi(f"transaction {signature[:8]}… non lue ({erreur})")


def lire_bloc(bloc, cherche, patience=()):
    """{signature: transaction} de ce bloc, pour celles qui citent ce compte, ou celle-là si on cherche une signature. Elles
    ont tout ce qu'il faut pour être comprises. Un bloc pèse jusqu'à dix mégaoctets, et on le déplie transaction par
    transaction, car un petit serveur n'a pas assez de mémoire pour l'avoir en entier."""
    texte = solana("getBlock", bloc, {
        "encoding": "json", "transactionDetails": "accounts", "rewards": False, "commitment": "confirmed",
        "maxSupportedTransactionVersion": 1}, delai=15, patience=patience, lire=bytes.decode)
    debut = re.search(r'"transactions"\s*:\s*\[\s*', texte)
    if not debut:
        if "skipped" in texte:
            return {}  # personne n'a écrit ce bloc-là
        raise ErreurApi(f"Solana getBlock : {texte[:150]}")
    trouvees, lecteur, i = {}, json.JSONDecoder(), debut.end()
    if f'"{cherche}"' not in texte:
        return {}
    heure = re.search(r'"blockTime"\s*:\s*(\d+)', texte)
    while texte[i] == "{":
        tx, fin = lecteur.raw_decode(texte, i)
        if texte.find(f'"{cherche}"', i, fin) >= 0:
            contenu = tx["transaction"]
            trouvees[contenu["signatures"][0]] = {
                "slot": bloc, "blockTime": int(heure[1]) if heure else int(time.time()),
                "meta": tx["meta"], "transaction": {"message": contenu}}
        i = re.compile(r"[\s,]*").match(texte, fin).end()
    return trouvees


def trades_du_bloc(bloc, cherche):
    """Les signatures trouvées par lire_bloc. Les transactions vont dans LUES."""
    trouvees = lire_bloc(bloc, cherche)
    LUES.update(trouvees)
    while len(LUES) > 100:
        LUES.popitem(last=False)
    return [*trouvees]


def equipe(mint, offre):
    """Ceux qui ont lancé ce coin : ils en ont pris au moins 5 % dans les tout premiers blocs, et personne d'autre ne peut
    aller aussi vite. Renvoie un de ces blocs, et les comptes où ils gardent leurs tokens (aucun, si ce n'est pas l'équipe).
    Entre deux questions, une pause : la moitié de ce que Solana nous accorde reste là pour voir les trades."""
    blocs, soldes, suite = [], {}, {}
    for _ in range(NAISSANCE_MAX):
        page = rpc("getSignaturesForAddress", mint, {
            "limit": 1000, "commitment": "confirmed", **suite}, patience=(REFUS_S,))
        blocs += [s["slot"] for s in page if not s.get("err")]
        if len(page) < 1000:
            break
        suite = {"before": page[-1]["signature"]}
        time.sleep(2)
    else:
        return 0, []  # une foule comme on n'en a jamais vu : on ne sait pas
    if not blocs:
        raise ErreurApi("naissance du coin introuvable")
    for bloc in sorted({b for b in blocs if b <= blocs[-1] + PREMIERS_BLOCS}):
        for tx in lire_bloc(bloc, mint, patience=(REFUS_S,)).values():
            comptes = tx["transaction"]["message"]["accountKeys"]
            signent = {c["pubkey"] for c in comptes if c["signer"]}  # la réserve de la plateforme de lancement ne signe pas
            for b in [] if tx["meta"].get("err") else tx["meta"].get("postTokenBalances") or []:
                if b["mint"] == mint and b.get("owner") in signent:
                    soldes[comptes[b["accountIndex"]]["pubkey"]] = int(b["uiTokenAmount"]["amount"])
        gros = {compte: n for compte, n in soldes.items() if n >= EQUIPE_MIN * offre}
        if sum(gros.values()) >= EQUIPE_ASSEZ * offre:
            break
        time.sleep(3)
    return bloc, [*gros]


def part_gardee(bloc, comptes, offre):
    """Part du coin encore dans ces comptes. Un compte vidé puis fermé n'existe plus. Pour un serveur en retard sur la
    naissance du coin, il n'existe pas encore : on lui interdit de répondre."""
    r = rpc("getMultipleAccounts", comptes, {
        "encoding": "base64", "commitment": "confirmed", "minContextSlot": bloc,
        "dataSlice": {"offset": 64, "length": 8}}, patience=())
    return sum(int.from_bytes(base64.b64decode(etat["data"][0]), "little") for etat in r["value"] if etat) / offre


def solde_token(wallet, mint, bloc=0):
    """`bloc` : refuse la réponse d'un serveur qui n'en est pas encore là."""
    r = rpc("getTokenAccountsByOwner", wallet, {"mint": mint},
            {"encoding": "jsonParsed", "commitment": "confirmed", **({"minContextSlot": bloc} if bloc else {})})
    try:
        return sum(int(c["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
                   for c in r["value"])
    except (KeyError, TypeError, ValueError):
        raise ErreurApi("Solana : solde illisible") from None


def comptes_dollars(wallet):
    return [x["pubkey"] for x in rpc("getTokenAccountsByOwner", wallet, {"mint": USDC},
                                     {"encoding": "jsonParsed", "commitment": "confirmed"})["value"]]


# ---------------------------------------------------------------- choix des traders

def wallets_manuels():
    return set(re.findall(WALLET, os.environ.get("COPIEUR_WALLETS", "")))


def sans_ses_frais(achat, vente, rapport):
    """Combien de fois son prix d'achat le coin valait à cette vente, sur le marché même. Vu de son portefeuille
    (`rapport`), il manque ses propres frais, 2,8 % en moyenne : or les nôtres sont déjà dans COUT_ORDRE."""
    a, v = achat and achat["prix"], vente and vente["prix"]
    if a and v and a[0] == v[0] and 0.75 < rapport * a[1] / v[1] < 1.33:  # sinon, il a vendu à plusieurs marchés
        return v[1] / a[1]
    return rapport


def lire_positions(trades):
    """Regroupe les trades d'un wallet par token : premier achat, ventes, et fin (None si gardé)."""
    ouvertes, finies = {}, []
    for t in sorted(trades, key=lambda t: t["heure"]):
        mint, quantite, prix = t["mint"], t["quantite"], t["dollars"] / t["quantite"]
        p = ouvertes.get(mint)
        if t["sens"] == "achat":
            if not p:
                p = ouvertes[mint] = {"mint": mint, "debut": t["heure"], "prix": prix, "ventes": [], "fin": None,
                                      "mise": t["dollars"], "garde": 0, "achete": 0,  # la mise : son premier achat
                                      "achat": t.get("repere"), "vente": None}
            p["garde"] += quantite
            p["achete"] += quantite
        elif p:
            p["ventes"].append((t["heure"], min(1.0, quantite / p["garde"]),
                                p["prix"] * sans_ses_frais(p["achat"], t.get("repere"), prix / p["prix"])))
            p["garde"] -= quantite
            p["vente"] = t.get("repere")
            if p["garde"] <= 0.03 * p["achete"]:
                p["fin"] = t["heure"]
                finies.append(ouvertes.pop(mint))
    return finies + list(ouvertes.values())


def gain_copie(p, actuel=0.0, hausse=ECART_ACHAT, baisse=ECART_VENTE):
    """Gain (0.1 = +10 %) si on achète `hausse` plus cher que lui, puis qu'on vend chaque fois la
    même part que lui, `baisse` moins cher. `actuel` : prix d'aujourd'hui, s'il n'a pas tout vendu.
    Comme le bot, on vend tout si la copie vaut GAIN_MAX fois sa mise."""
    frais = (1 - COUT_ORDRE) / (1 + COUT_ORDRE) * (1 - baisse) / (1 + hausse)
    garde, recu = 1.0, 0.0
    for _, part, prix in p["ventes"]:
        valeur = prix / p["prix"] * frais
        if valeur >= GAIN_MAX:
            return recu + garde * GAIN_MAX - 1
        recu += garde * part * valeur
        garde *= 1 - part
    if p["fin"] is None:
        recu += garde * min(GAIN_MAX, actuel / p["prix"] * frais)
    return recu - 1


def niveaux(part_des_bons):
    """{gain moyen par copie : part des gros traders de fomo qui valent vraiment ça}"""
    def cloche(centre, en_dessous, au_dessus):
        parts = {n: math.exp(-((n - centre) / (en_dessous if n < centre else au_dessus)) ** 2 / 2)
                 for n in range(-70, 61)}
        return {n: part / sum(parts.values()) for n, part in parts.items()}
    bons = cloche(15, 10, 10)
    return {n / 100: (1 - part_des_bons) * part + part_des_bons * bons[n] for n, part in cloche(-8, 20, 3).items()}


NIVEAUX, NIVEAUX_EQUIPES = niveaux(BONS), niveaux(BONS_EQUIPES)


def chances(copies, somme, carres, parts=NIVEAUX):
    """Chances qu'un trader soit vraiment bon, c'est-à-dire qu'on gagne en le copiant longtemps, d'après ses copies
    passées : leur nombre, la somme de leurs gains et celle de leurs carrés."""
    moyenne = somme / copies if copies else 0
    # De combien ses gains varient : d'abord supposé d'après sa moyenne, puis mesuré de mieux en mieux.
    variance = (carres - somme * moyenne + 20 * (0.26 + 0.17 * moyenne)) / (copies + 20)
    moyenne = min(max(parts), max(min(parts), moyenne))
    poids = {n: part * math.exp(-copies * (moyenne - n) ** 2 / (2 * variance)) for n, part in parts.items()}
    return sum(p for n, p in poids.items() if n > GAIN_BON) / sum(poids.values())


def lire_resultat(texte):
    """« +27% par copie, à 18% près (55 coins) » : ce que `chances` veut savoir de ces copies."""
    m = re.match(r"([+-]\d+)% par copie, à (\d+)% près \((\d+) coins", texte)
    if not m:
        return 0, 0, 0
    gain, marge, copies = int(m[1]) / 100, int(m[2]) / 100, int(m[3])
    return copies, copies * gain, copies * (copies * (marge / 1.64) ** 2 + gain ** 2)


def par_paquets(chemin, champ, mints, taille):
    """Demande beaucoup de tokens à Jupiter en peu de requêtes (une par seconde au plus)."""
    mints = list(dict.fromkeys(mints))
    for i in range(0, len(mints), taille):
        time.sleep(1)
        yield jupiter(chemin, **{champ: ",".join(mints[i:i + taille])})


# ---------------------------------------------------------------- lecture d'une transaction

def analyser_tx(tx, wallet):
    """Achat ou vente d'un token par ce wallet ; None pour tout le reste."""
    meta = tx.get("meta") or {}
    if meta.get("err"):
        return None
    comptes = tx["transaction"]["message"]["accountKeys"]
    if any(c["pubkey"] == PARIS for c in comptes):
        return None  # un pari n'est pas un coin : il ne se revend pas, il se gagne ou se perd
    # Il ne signe pas toujours : ses ordres automatiques (« vends s'il double »), c'est fomo qui les passe pour lui.
    i = next((k for k, c in enumerate(comptes) if c["pubkey"] == wallet), None)
    signe = i is not None and comptes[i].get("signer")
    lamports = 0 if i is None else meta["postBalances"][i] - meta["preBalances"][i]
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
    # Les applications offrent parfois une poussière d'un autre token avec l'achat. S'il n'a pas signé, c'est peut-être
    # un piège à copieurs : on ne trie pas, et deux tokens reçus à la fois ne comptent pas.
    if hausses and signe:
        hausses = {m: e for m, e in hausses.items() if e > max(hausses.values()) / 1000}
    baisses = {m: e for m, e in ecarts.items() if e < 0}
    en_usd = abs(usd) > 0.1
    montant = f"{abs(usd):.0f} $" if en_usd else f"{abs(sol):.2f} SOL"

    if len(hausses) == 1 and not baisses and (sol < -0.01 or usd < -1):
        mint, recu = next(iter(hausses.items()))
        valeur = -usd if en_usd else -sol
        return {"sens": "achat", "mint": mint, "montant": montant, "quantite": recu,
                "en_usd": en_usd, "valeur": valeur, "prix": valeur / recu,  # par unité du token
                "garde": apres[mint]}  # pour savoir ensuite s'il a commencé à revendre
    if len(baisses) == 1:
        mint, donne = next(iter(baisses.items()))
        # Vendu contre des SOL, des dollars, ou échangé contre un autre token.
        if sol > 0.001 or usd > 0.1 or len(hausses) == 1:
            return {"sens": "vente", "mint": mint, "montant": montant, "quantite": -donne,
                    "en_usd": en_usd, "valeur": max(0.0, usd if en_usd else sol) if not hausses else 0.0,
                    "part": min(1.0, -donne / avant[mint])}
    return None


def partis(tx, wallet):
    """Les tokens dont il ne lui reste rien après cette transaction, quelle que soit la façon dont il s'en est défait."""
    avant, apres = ({b["mint"] for b in (tx.get("meta") or {}).get(cle) or []
                     if b.get("owner") == wallet and int(b["uiTokenAmount"]["amount"])}
                    for cle in ("preTokenBalances", "postTokenBalances"))
    return avant - apres


def destinataire(tx, wallet):
    """À qui ce wallet envoie-t-il des SOL ? À personne si des tokens bougent aussi."""
    meta = tx.get("meta") or {}
    if meta.get("err") or meta.get("postTokenBalances"):
        return ""
    bouge = {compte["pubkey"]: (apres - avant) / LAMPORTS for compte, avant, apres in zip(
        tx["transaction"]["message"]["accountKeys"], meta["preBalances"], meta["postBalances"])}
    vers = max(bouge, key=bouge.get)
    return vers if chercheur.ENVOI_MIN[0] <= bouge[vers] <= -bouge.get(wallet, 0) else ""


# ---------------------------------------------------------------- filtre des tokens

def trop_vite(t, heure):
    """À cette heure-là, le coin avait-il moins d'un quart d'heure et déjà quitté sa plateforme de lancement pour le
    grand marché ? Les copies y perdent le double : -30 % en moyenne contre -15 %, sur 3 490 copies de traders qui
    gagnaient jusque-là. Et deux de ces coins sur cinq n'ont jamais été revendus. Date inconnue : on ne refuse pas."""
    def date(texte):
        try:
            return datetime.fromisoformat(texte).timestamp()
        except (TypeError, ValueError):
            return None
    naissance = [d for d in (date(t.get("createdAt")), date((t.get("firstPool") or {}).get("createdAt"))) if d]
    passage = date(t.get("graduatedAt"))
    return bool(naissance and passage and passage <= heure < min(naissance) + JEUNE)


def offre_totale(t):
    """Combien d'unités de ce token existent. Zéro si Jupiter ne le dit pas."""
    return (t.get("circSupply") or 0) * 10 ** (t.get("decimals") or 0)


def refus_token(t, sol, souple=False, prix=0, plafond=CAP_SOUPLE):
    """Raison de ne pas acheter ce token, ou "" s'il passe. Donnée absente = refus. `sol` : dollars pour un SOL.
    `prix` : celui du trader, en SOL par unité.
    `souple` : le trader gagne sur des coins tout neufs, encore chez quelques wallets ou chez leur créateur. On les
    copie tous, comme son étude les compte : écarter ceux du créateur évitait des pertes en septembre, mais faisait
    rater les plus gros gains ensuite (+31 % en moyenne sur 19 de ces coins, contre +21 % sur 104 autres)."""
    audit, liquidite = t.get("audit") or {}, t.get("liquidity") or 0
    gros, createur = audit.get("topHoldersPercentage"), audit.get("devBalancePercentage") or 0
    if (t.get("mcap") or 0) > CAP_MAX:
        return f"coin déjà trop gros ({milliers(t['mcap'])} $)"
    if liquidite < LIQUIDITE_MIN * sol:
        return f"liquidité trop faible ({milliers(liquidite)} $)"
    if trop_vite(t, time.time()):
        return "monté trop vite : né il y a moins d'un quart d'heure, et déjà sur le grand marché"
    if audit.get("isSus"):
        return "signalé comme suspect par Jupiter"
    if audit.get("mintAuthorityDisabled") is not True:
        return "le créateur peut encore créer des tokens"
    if audit.get("freezeAuthorityDisabled") is not True:
        return "le créateur peut geler la revente"
    if souple:
        valeur = prix * offre_totale(t)
        return f"coin déjà monté ({milliers(valeur * sol)} $)" if valeur > plafond else ""
    if createur > CREATEUR_MAX:
        return f"le créateur détient encore {createur:.0f} % des tokens"
    if gros is None:
        return "répartition des tokens inconnue"
    if gros > CONCENTRATION_MAX:
        return f"{gros:.0f} % des tokens chez quelques gros wallets"
    return ""


def trop_cher(ordre, mise, prix):
    """Raison de ne pas signer ce vrai ordre : au pire, que peut-il nous coûter ?"""
    if not ordre:
        return ""
    pire = mise / max(1, int(ordre.get("otherAmountThreshold") or 0)) / prix - 1
    reseau = (ordre.get("signatureFeeLamports") or 0) + (ordre.get("prioritizationFeeLamports") or 0)
    if pire > 2 * HAUSSE_MAX:
        return f"prix trop instable (jusqu'à {pire:+.0%})"
    return "frais de réseau trop élevés en ce moment" if reseau > FRAIS_MAX * mise * LAMPORTS else ""


# ---------------------------------------------------------------- portefeuille fictif

class Portefeuille:
    def __init__(self, fichier=ETAT, mode="marche"):
        self.fichier, self.neuf = fichier, not fichier.exists()
        try:
            self.e = json.loads(fichier.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.e = {"capital": CAPITAL, "solde": CAPITAL, "positions": {}, "traders": {},
                      "jour": jour(),
                      "reperes": {},      # dernière transaction traitée de chaque trader
                      "mouvement": False}  # un achat ou une vente depuis le dernier bilan
        # Chaque mode a ses traders, car leur retard n'est pas le même. Une liste plus récente que
        # la dernière recherche la remplace.
        self.e.setdefault("trouves", [])  # traders trouvés par le bot, à l'essai ou en attente d'une place
        self.e.setdefault("deja", {})     # {coin et trader : wallet dont l'achat a été copié}, pour les derniers coins
        self.e.setdefault("envois", {})   # {compte : wallets suivis qui lui ont envoyé des SOL}, pour les cent derniers
        self.e.setdefault("reel", {
            "etat": "eteint",    # eteint, attente (d'un dépôt), pret, actif ou pause
            "lamports": 0,       # solde du wallet d'après nos propres transactions
            "bloc": 0,           # bloc de la dernière : un serveur en retard sur elle ne compte pas
            "depose": 0.0,       # SOL envoyés par l'utilisateur, moins ceux qu'il a repris
            "base": 0.0,         # SOL au plus haut : on mesure les pertes à partir de là
            "gain_jour": 0.0, "ordres": {}, "traders": {}})
        for cle, p in list(self.positions.items()):  # notés par une version plus ancienne du bot
            p.setdefault("reel", False)
            p.setdefault("mise", MISE)
            p.setdefault("gardes", {p["trader"]: p.pop("reste", 1.0)})
            if not p["reel"] and cle == jeton(cle):
                self.positions[f"{cle}:{p['trader']}"] = self.positions.pop(cle)
        for s in [*self.e["traders"].values(), *self.e["reel"]["traders"].values()]:
            s.setdefault("parts", s["gain"] / MISE)
            s.setdefault("carres", s["parts"] ** 2)
        for r in self.e["reperes"].values():
            r.setdefault("trade", r["heure"])
        if "ventes" not in self.e:  # [heure, gain, en vrai ou non]. Avant, seuls les totaux étaient gardés : ils comptent
            avant = sum(x["gain"] for x in [*self.e["traders"].values(), *self.positions.values()])  # comme une vente
            self.e["ventes"] = [[time.time(), avant, False]] if avant else []
        liste = json.loads(TRADERS.read_text(encoding="utf-8"))
        self.recales = {*liste.get("recales", [])}  # trouvés par le bot, puis écartés par une vérification plus poussée
        if self.e.get("mode") != mode or liste["date"] > self.e["selection"]["date"]:
            # Les nouveaux wallets que le bot a trouvés à un trader lui restent.
            connus = {t["wallet"]: t["aussi"] for t in self.e.get("selection", {}).get("traders", []) if t.get("aussi")}
            for t in liste[mode]:
                if aussi := {*t.get("aussi", ()), *connus.get(t["wallet"], ())} - self.recales:
                    t["aussi"] = sorted(aussi)
            self.e.update(mode=mode, selection={"date": liste["date"], "traders": liste[mode]}, endormis=[])

    def sauver(self):
        self.fichier.parent.mkdir(exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.e, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    @property
    def positions(self):
        """Une seule vraie par coin, sous l'adresse du coin. Les fictives sont à part, une par trader : l'essai de l'un
        ne dépend pas des coins que les autres ont achetés avant lui, et ne bloque jamais un vrai achat."""
        return self.e["positions"]

    def fiche(self, wallet):
        """Ce qu'on sait du trader à qui est ce wallet. Il en a parfois plusieurs : les autres sont dans `aussi`."""
        return next((t for t in self.e["selection"]["traders"] + self.e["trouves"]
                     if wallet == t["wallet"] or wallet in t.get("aussi", ())), {"wallet": wallet, "nom": court(wallet)})

    def qui(self, wallet):
        """Le wallet sous lequel ce trader est connu : son essai compte tous les autres."""
        return self.fiche(wallet)["wallet"]

    def ses_wallets(self, wallet):
        fiche = self.fiche(wallet)
        return {fiche["wallet"], *fiche.get("aussi", ())}

    def noter_envoi(self, wallet, compte):
        envois = dict(self.e["envois"])
        envois[compte] = sorted({*envois.pop(compte, ()), wallet})
        self.e["envois"] = dict([*envois.items()][-100:])
        self.sauver()

    def depots(self, fiche, wallets):
        """Les autres comptes d'échange de cette personne : ceux de la liste, et ceux où deux de ses wallets envoient des
        SOL. Elle en change parfois, et ses prochains wallets y enverront aussi leur argent."""
        nouveaux = {compte for compte, qui in self.e["envois"].items() if len(wallets & {*qui}) > 1}
        return sorted({*fiche.get("depots", ()), *nouveaux} - wallets - {fiche["echange"]})

    def tenues(self, mint, wallet):
        """Celles que l'on doit à ce trader, pour ce coin."""
        return [cle for cle, p in self.positions.items() if jeton(cle) == mint and self.qui(p["trader"]) == self.qui(wallet)]

    def nouveau_jour(self):
        if self.e["jour"] == jour():
            return False
        self.e["jour"], self.e["reel"]["gain_jour"] = jour(), 0.0
        self.sauver()
        return True

    def argent_reel(self):
        """(SOL libres, SOL en tout avec les coins comptés à leur prix d'achat)"""
        libre = self.e["reel"]["lamports"] / LAMPORTS
        return libre, libre + sum(p["cout"] for p in self.positions.values() if p["reel"])

    def mise_reelle(self, part=1):
        return round(max(MISE_REELLE_MIN, part * min(MISE_REELLE_MAX, PART_REELLE * self.argent_reel()[1])), 4)

    def mise_carnet(self):
        """Zéro s'il y en a déjà assez en cours, ou si une mise assez grosse pour payer ses frais pèserait trop lourd."""
        total = self.argent_reel()[1]
        if sum(p.get("carnet", False) for p in self.positions.values()) >= COPIES_CARNET:
            return 0
        mise = round(min(MISE_REELLE_MAX, max(MISE_CARNET, PART_CARNET * total)), 4)
        return mise if mise <= 2 * PART_CARNET * total else 0

    def part(self, wallet):
        """Ce qu'on met au premier achat, par rapport à une mise normale."""
        return PREMIER if self.souple(wallet) else 1

    def deuxieme_mise(self, reel):
        """Zéro s'il ne reste pas assez d'argent, ou s'il en a déjà trop perdu aujourd'hui."""
        if not reel:
            mise = MISE * DEUXIEME / PREMIER
            return mise if self.e["solde"] >= mise + FRAIS_ORDRE else 0
        libre, total = self.argent_reel()
        mise = min(self.mise_reelle(DEUXIEME), round(libre - RESERVE, 4))
        return mise if mise >= MISE_REELLE_MIN and self.e["reel"]["gain_jour"] > -PERTE_JOUR_REELLE * total else 0

    def refus_achat(self, mint, wallet, reel=False, mise=0):
        if self.tenues(mint, wallet) or reel and mint in self.positions:
            return "déjà en portefeuille"
        if self.e["deja"].get(f"{mint}:{self.qui(wallet)}", wallet) != wallet:
            return "déjà copié, avec un autre de ses wallets"
        if sum(p["reel"] == reel for p in self.positions.values()) >= POSITIONS_MAX:
            return "trop de positions ouvertes"
        libre, total = self.argent_reel() if reel else (self.e["solde"], 0)
        if libre < ((mise or self.mise_reelle(self.part(wallet))) + RESERVE if reel else MISE + FRAIS_ORDRE):
            return "solde insuffisant"
        # En fictif, pas de limite : l'essai doit aussi montrer la suite des mauvais jours.
        if reel and self.e["reel"]["gain_jour"] <= -PERTE_JOUR_REELLE * total:
            return "perte maximale du jour atteinte"
        return ""

    def acheter(self, mint, symbole, trader, quantite, cout=None, offre=0, mise=MISE, carnet=False):
        """`cout` : ce que l'achat a coûté en vrai. Sans lui, l'achat est fictif.
        `offre` : combien d'unités du coin existent, pour un trader « souple ».
        `carnet` : c'est preuves.py qui l'a décidé, et qui dira quand revendre."""
        reel = cout is not None
        if not reel:
            cout = mise + FRAIS_ORDRE
            self.e["solde"] -= cout
        cle = mint if reel else f"{mint}:{trader}"
        if p := self.positions.get(cle):  # le deuxième achat. Il n'y en a jamais de troisième
            p.update(quantite=p["quantite"] + int(quantite), cout=p["cout"] + cout, mise=p["mise"] + cout, equipe=False)
        else:
            self.positions[cle] = {
                "symbole": symbole, "trader": trader, "quantite": int(quantite), "cout": cout,
                "reel": reel, "mise": cout, "ouvert": time.time(), "gain": 0.0,
                "offre": offre, "carnet": carnet,
                # Pour le deuxième achat : [bloc de naissance, comptes de l'équipe], ou faux s'il n'en faut pas.
                "equipe": False if carnet or self.lanceur(trader) else None,
                "gardes": {trader: 1.0},  # part que chacun de ses wallets garde depuis notre dernière vente
                "echecs": 0,     # cotations « aucune route » de suite
                "absences": 0}   # contrôles de suite où le trader n'a plus le token
        self.e["deja"] = dict([*self.e["deja"].items(), (f"{mint}:{self.qui(trader)}", trader)][-COINS_COPIES:])
        self.e["mouvement"] = True
        self.sauver()

    def vendre(self, cle, quantite, recu):
        """Vend `quantite` tokens contre `recu` SOL net. Renvoie le gain de cette vente."""
        p = self.positions[cle]
        cout = p["cout"] * quantite / p["quantite"]
        gain = recu - cout
        compte = self.e["reel"] if p["reel"] else self.e
        if p["reel"]:
            compte["gain_jour"] += gain
        else:
            compte["solde"] += recu
        p["quantite"] -= quantite
        p["cout"] -= cout
        p["gain"] += gain
        self.e["ventes"] = [v for v in self.e["ventes"] if v[0] > time.time() - PERIODES[-1][1] * 86400] + [
            [time.time(), gain, p["reel"]]]
        if p["quantite"] <= 0:
            s = compte["traders"].setdefault(CARNET if p.get("carnet") else self.qui(p["trader"]), {
                "copies": 0, "gagnantes": 0, "gain": 0.0, "parts": 0.0, "carres": 0.0})
            s["copies"] += 1
            s["gagnantes"] += p["gain"] > 0
            s["gain"] += p["gain"]
            s["parts"] += p["gain"] / p["mise"]  # en nombre de mises
            s["carres"] += (p["gain"] / p["mise"]) ** 2
            del self.positions[cle]
        self.e["mouvement"] = True
        self.sauver()
        return gain

    def copies(self, wallet):
        """Ses copies, fictives et vraies : leur nombre, la somme de leurs gains (en mises) et celle de leurs carrés."""
        comptes = [compte["traders"].get(self.qui(wallet), {}) for compte in (self.e, self.e["reel"])]
        return [sum(s.get(cle, 0) for s in comptes) for cle in ("copies", "parts", "carres")]

    def chances(self, wallet):
        """Chances qu'il soit vraiment bon, d'après son passé, étudié avant de le suivre, et ses copies."""
        passe = lire_resultat(self.fiche(wallet).get("resultat", ""))
        return min(CHANCE_MAX, chances(*map(sum, zip(passe, self.copies(wallet))),
                                       parts=NIVEAUX_EQUIPES if self.lanceur(wallet) else NIVEAUX))

    def ecartes(self):
        """Ceux qui n'ont presque plus de chances d'être bons, ou dont les vraies copies perdent."""
        def fini(wallet):
            copies, reel = self.copies(wallet)[0], self.e["reel"]["traders"].get(wallet, {"copies": 0})
            return (copies >= ESSAI_TRADER and self.chances(wallet) < CHANCE_ESSAI
                    or reel["copies"] >= ESSAI_TRADER and reel["parts"] <= 0)
        return {w for w in {*self.e["traders"], *self.e["reel"]["traders"]} if fini(w)}

    def approuve(self, wallet):
        """Assez sûr pour du vrai argent : étudié à fond, ou son essai confirme ce que son passé laissait espérer."""
        fiche = self.fiche(wallet)
        if fiche.get("verifie"):
            return True
        # Une fois approuvé, il le reste tant que ses chances ne baissent pas trop : sinon, le bot changerait sans
        # cesse d'avis.
        deja = any(fiche["wallet"] in prouves for prouves in (self.e.get("annonce") or [])[2:])
        copies, somme, _ = self.copies(wallet)
        return copies >= COPIES_REEL and somme > 0 and self.chances(wallet) >= CHANCE_REEL * (0.7 if deja else 1)

    def souple(self, wallet):
        return bool(self.fiche(wallet).get("souple"))

    def lanceur(self, wallet):
        """Pas un trader, mais une équipe dont on repère les coins dès leur lancement."""
        return bool(self.fiche(wallet).get("lanceur"))

    def fiches(self):
        """Les traders conseillés, puis ceux que le bot essaie."""
        return self.e["selection"]["traders"] + [t for t in self.e["trouves"] if t.get("essai")]

    def nom(self, wallet):
        return "🧪 Trouvés sur tout le marché" if wallet == CARNET else self.fiche(wallet)["nom"]

    def ajouter(self, fiche):
        """Un trader trouvé par la recherche, ou un nouveau wallet d'un trader déjà connu, dont l'essai continue. Vrai si
        c'est un nouveau wallet."""
        connu = next((t for t in self.e["selection"]["traders"] + self.e["trouves"]
                      if fiche.get("echange") and t.get("echange") == fiche["echange"]), None)
        if connu:
            vieux = time.time() - DUREE_MAX_J * 86400  # abandonnés depuis si longtemps, ses anciens wallets ne servent plus
            aussi = {w for w in connu.get("aussi", ()) if self.e["reperes"].get(w, {}).get("trade", vieux) >= vieux}
            connu.update(aussi=sorted({*aussi, fiche["wallet"]}), depuis=time.time())
            self.e["endormis"] = [w for w in self.e.get("endormis", []) if w != connu["wallet"]]
        else:
            self.e["trouves"] = [t for t in self.e["trouves"] if t["wallet"] != fiche["wallet"]] + [fiche]
        self.sauver()
        return bool(connu)

    def bilan(self, valeurs, reel=False, sol=0):
        """`valeurs` : SOL qu'on recevrait en vendant chaque position maintenant. `sol` : dollars pour un SOL."""
        valeurs = {cle: v for cle, v in valeurs.items() if self.positions[cle]["reel"] == reel}
        ouvert = sum(valeurs.values())
        if reel:
            compte, depart, libre = self.e["reel"], self.e["reel"]["depose"], self.argent_reel()[0]
        else:
            compte, depart, libre = self.e, self.e["capital"], self.e["solde"]
        total = libre + ouvert
        lignes = ["💰 <b>Vrai argent</b>" if reel else "📒 <b>Bilan du copieur (argent fictif)</b>",
                  f"{'Déposé' if reel else 'Départ'} : {depart:.2f} SOL",
                  f"Maintenant : {total:.2f} SOL{dollars(total, sol)}"
                  + (f", soit {total / depart - 1:+.1%}" if depart else ""),
                  f"Copies en cours : {len(valeurs)} (valeur {ouvert:.2f} SOL)"]
        ventes = [(time.time() - heure, gain) for heure, gain, vrai in self.e["ventes"] if vrai == reel]
        if ventes:
            lignes.append("\n<b>Gagné ou perdu en vendant</b>")
            for nom, jours in PERIODES:
                gains = [gain for age, gain in ventes if age < jours * 86400]
                lignes.append(f"• {nom} : " + (
                    f"{sum(gains):+.3f} SOL{dollars(sum(gains), sol, '+')}" if gains else "aucune vente"))
        if compte["traders"]:
            lignes.append("\n<b>Trader par trader</b>")
        for w, s in sorted(compte["traders"].items(), key=lambda x: -x[1]["gain"])[:30]:
            lignes.append(f"• {radar.esc(self.nom(w))} : {s['gain']:+.3f} SOL{dollars(s['gain'], sol, '+')}, "
                          f"copies gagnantes : {s['gagnantes']} sur {s['copies']}")
        return "\n".join(lignes)


def empreinte():
    """Change quand une mise à jour remplace un des fichiers du bot."""
    return [(f.name, f.stat().st_mtime_ns) for f in sorted(DOSSIER.glob("*.py")) + [TRADERS]]


def jour(decalage=0):
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + decalage * 86400))


def court(wallet):
    return f"{wallet[:4]}…{wallet[-4:]}"


def jeton(cle):
    """L'adresse du coin, d'après le nom d'une position."""
    return cle.partition(":")[0]


def milliers(n):
    return f"{n:,.0f}".replace(",", " ")


def dollars(sol, prix, signe=""):
    """« (6 $) » après une somme en SOL, ou rien si on ne connaît pas encore le prix du SOL."""
    usd = round(sol * prix, 2) + 0.0  # + 0.0 : jamais « -0.00 »
    return f" ({usd:{signe}.{0 if abs(usd) >= 10 else 2}f} $)" if prix else ""


def duree(secondes):
    for unite, taille in (("j", 86400), ("h", 3600), ("min", 60)):
        if secondes >= 2 * taille:
            return f"{secondes / taille:.0f} {unite}"
    return f"{max(secondes, 0):.0f} s"


def sans_balises(texte):
    return html.unescape(re.sub(r"</?(b|code|a)( [^>]*)?>", "", texte))


def net(lamports, frais=FRAIS_ORDRE):
    """SOL reçus après glissement et frais."""
    return max(0.0, lamports / LAMPORTS * (1 - GLISSEMENT) - frais)


# ---------------------------------------------------------------- le bot

class Copieur:
    def __init__(self, portefeuille):
        self.p = portefeuille
        self.version, self.depart = empreinte(), time.time()
        self.traders = set()
        self.vues = OrderedDict()  # {(wallet, signature): tâche en cours, puis son résultat}
        self.comptes = {}   # {wallet: (heure, ses comptes en dollars)}
        self.relecture = None  # recherche de ces comptes, en cours
        self.soldes = {}    # {wallet: (bloc, ce qu'on y a vu à ce moment-là)}
        self.bloc = 0, 0    # (heure, bloc) de la dernière réponse prise en compte
        self.verrous = {}
        self.controles = {}
        self.valeurs = {}  # {position: SOL qu'on recevrait en la vendant maintenant}
        self.sol_usd = (0, 0)  # (heure, dollars pour un SOL)
        self.muets = set()  # traders dont la liste de trades est illisible en ce moment
        self.en_ligne = 0   # dernière fois que la ligne directe avec Solana marchait bien
        self.annonces = {}  # {wallet: bloc de sa dernière transaction annoncée par Solana}
        self.taches = set()
        self.courrier = asyncio.Lock()  # les messages partent un par un, dans l'ordre
        self.telecommande = telecommande.Telecommande(self)
        self.chercheur = None
        self.preuves = None  # les traders trouvés sur tout le marché, avec leur propre argent fictif
        self.priorite = 0   # heure jusqu'à laquelle la recherche laisse la place au bot
        self.wallet = None  # wallet du bot, pour le vrai argent
        self.ordres = 0     # vrais ordres en cours
        self.rates = {}     # {token: vrais ordres refusés de suite}

    def verrou(self, adresse):
        # Un seul ordre à la fois par token, un seul trade à la fois par wallet.
        return self.verrous.setdefault(adresse, asyncio.Lock())

    def lancer(self, coro):
        t = asyncio.create_task(coro)
        self.taches.add(t)
        t.add_done_callback(self._finie)
        return t

    def _finie(self, t):
        self.taches.discard(t)
        if not t.cancelled() and t.exception():
            print(f"Erreur : {t.exception()!r}", flush=True)

    async def dire(self, texte, silence=False):
        """Écrit dans le journal et sur Telegram, sans faire sonner le téléphone si `silence`. Faux si Telegram est réglé
        mais n'a rien reçu."""
        print(sans_balises(texte), flush=True)
        if not (os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_CHAT_ID")):
            return True  # Telegram est facultatif sur un ordinateur
        try:
            if radar.probleme_secrets():
                raise radar.ErreurTelegram(radar.probleme_secrets())
            async with self.courrier:
                await asyncio.to_thread(radar.envoyer, texte, silence)
            return True
        except (radar.ErreurTelegram, OSError) as e:
            print(f"Telegram : {e}", flush=True)
            return False

    def wallets(self):
        """Tous ceux des traders suivis, plus ceux dont on tient encore une position."""
        suivis = {w for t in self.traders for w in self.p.ses_wallets(t)}
        return (suivis | {w for p in self.p.positions.values() for w in p["gardes"]}) - {lancements.OUTIL}

    def retenir(self, cle, resultat):
        self.vues[cle] = resultat
        while len(self.vues) > 5000:
            self.vues.popitem(last=False)

    async def sur_signature(self, wallet, signature, bloc=0):
        """Traite une transaction, une seule fois. Renvoie "ordre", "rien", ou "" si une panne oblige à y revenir."""
        if signature in self.p.e["reperes"].get(wallet, {}).get("faits", ()):
            return "ordre"  # copié avant un redémarrage
        cle = wallet, signature
        if cle not in self.vues:
            self.retenir(cle, asyncio.ensure_future(self._traiter(wallet, signature, bloc)))
        resultat = self.vues[cle]
        if not isinstance(resultat, str):
            try:
                resultat = await resultat
            except Exception:  # une transaction inattendue : inutile d'y revenir
                self.vues[cle] = "rien"
                raise
            self.vues[cle] = resultat
        if not resultat:
            self.vues.pop(cle, None)
        return resultat

    async def _traiter(self, wallet, signature, bloc=0):
        self.priorite = time.time() + 15
        # On lit tout de suite, mais on traite les trades d'un wallet dans l'ordre : une vente
        # lue plus vite que l'achat qui la précède serait ignorée.
        lecture = asyncio.create_task(asyncio.to_thread(lire_transaction, signature, bloc))
        async with self.verrou(wallet):
            try:
                tx = await lecture
            except ErreurApi as e:
                print(f"{court(wallet)} : {e}", flush=True)
                return ""
            if signature in self.repere(wallet).get("faits", ()):
                return "ordre"  # quoi qu'il arrive, jamais deux fois
            ordre = analyser_tx(tx, wallet)
            bloc, dernier = tx.get("slot") or 0, self.repere(wallet).get("bloc", 0)
            if not ordre:
                # On n'y reconnaît pas une vente, mais il n'a plus le coin : on vend sans attendre `_trader_parti`.
                for mint in partis(tx, wallet) if bloc >= dernier else ():
                    await self.copier_vente(wallet, {"mint": mint, "part": 1.0}, "le trader n'a plus ce token")
                if vers := destinataire(tx, wallet):
                    self.p.noter_envoi(wallet, vers)
                return "rien"
            if ordre["sens"] == "vente":
                await self.copier_vente(wallet, ordre)
            elif not await self.copier_achat(wallet, ordre, tx.get("blockTime") or 0, bloc < dernier):
                return ""
            elif self.chercheur and self.p.qui(wallet) in self.traders:
                self.chercheur.noter_achat(wallet, ordre["mint"], signature, self.p.souple(wallet))
            repere = self.repere(wallet)
            repere.update(bloc=max(bloc, dernier), faits=[*repere.get("faits", []), signature][-100:],
                          trade=max(repere.get("trade", 0), tx.get("blockTime") or 0))
            self.p.sauver()
            return "ordre"

    def repere(self, wallet):
        """Jusqu'où ses trades sont traités. Tout ce qui précède `signature` est réglé ; `faits` contient ceux qu'on
        a déjà traités depuis, et `bloc` le plus récent. D'un trader tout juste choisi, on ne copie que la suite.
        `trade` : l'heure de son dernier trade. Un wallet reçoit aussi des publicités, même s'il ne sert plus."""
        return self.p.e["reperes"].setdefault(wallet, {"signature": "", "heure": time.time(), "trade": time.time()})

    def dernier_trade(self, wallet):
        """L'heure du dernier trade de ce trader, avec n'importe lequel de ses wallets."""
        return max(self.p.e["reperes"].get(w, {}).get("trade", 0) for w in self.p.ses_wallets(wallet))

    def personnes(self):
        """Ceux dont on connaît un compte d'échange : [(fiche, heure du dernier trade, wallets connus ou écartés)].
        Une même personne peut avoir plusieurs fiches : elle se tait quand elles se taisent toutes."""
        e, personnes, ecartes = self.p.e, {}, self.p.ecartes() | self.p.recales
        for t in e["selection"]["traders"] + e["trouves"]:
            if t.get("echange"):
                # On ne suit plus celui qui dort, mais on cherche toujours : la personne peut revenir bien plus tard.
                heure = max(t.get("depuis", 0), self.dernier_trade(t["wallet"]),
                            time.time() - SOMMEIL_J * 86400 if t["wallet"] in e.get("endormis", []) else 0)
                personnes.setdefault(t["echange"], []).append((heure, t))
        derniers = [(*max(p, key=lambda x: x[0]), {w for _, t in p for w in self.p.ses_wallets(t["wallet"])})
                    for p in personnes.values()]
        return [({**t, "depots": self.p.depots(t, wallets)}, heure, wallets | ecartes)
                for heure, t, wallets in derniers if heure]  # sinon, pas encore suivi

    def avancer(self, wallet, liste):
        """Toutes les transactions de `liste` (la plus récente d'abord) sont réglées, et celles d'avant aussi."""
        repere, reglees = self.repere(wallet), {s["signature"] for s in liste}
        repere.update(signature=liste[0]["signature"], heure=liste[0]["blockTime"],
                      faits=[s for s in repere.get("faits", []) if s not in reglees])
        self.p.sauver()

    async def signatures(self, wallet, limite, **options):
        """Ses transactions depuis le repère, la plus récente d'abord, et parmi elles celles qui sont nouvelles."""
        repere = self.repere(wallet)
        liste = await asyncio.to_thread(rpc, "getSignaturesForAddress", wallet, {
            "commitment": "confirmed", "limit": limite,
            **({"until": repere["signature"]} if repere["signature"] else {})}, **options)
        for s in liste:
            s["blockTime"] = s.get("blockTime") or time.time()
        # Des trades plus vieux que le repère ? Ce serveur ne le connaît pas (il est en retard
        # sur les autres, par exemple) : on ne garde que ce qui est plus récent.
        perdu = any(s["blockTime"] < repere["heure"] for s in liste)
        return liste, [s for s in liste if s["blockTime"] >= repere["heure"] + perdu]

    async def regarder(self, wallet, bloc, compte, fin=0):
        """Ce compte à lui a bougé après ce bloc, et au plus tard au bloc `fin` : trouve tout de suite pourquoi. Ses
        dernières transactions sont sous la main de Solana, mais en demander une de trop l'envoie fouiller ses archives,
        et il met parfois dix secondes ou davantage. On demande donc en même temps la dernière et les deux dernières."""
        self.priorite = time.time() + 15  # la recherche de traders se sert des mêmes listes
        trouve, refus = asyncio.Event(), asyncio.Event()

        async def demander(limite):
            try:
                if compte == wallet:
                    _, nouvelles = await self.signatures(wallet, limite, patience=())
                else:  # des dollars reçus n'apparaissent que dans la liste de son compte en dollars, pas dans la sienne
                    nouvelles = [s for s in await asyncio.to_thread(
                        rpc, "getSignaturesForAddress", compte, {"commitment": "confirmed", "limit": limite},
                        patience=()) if s["slot"] > bloc]
            except ErreurApi:
                refus.set()
                return
            if any(s["slot"] > bloc for s in nouvelles):
                trouve.set()
            if 1 < limite == len(nouvelles) < 20:  # il y en a peut-être encore d'autres
                self.lancer(demander(2 * limite))
            await asyncio.gather(*(self.prevenu(wallet, s["signature"], s["slot"])
                                   for s in reversed(nouvelles) if not s.get("err")))

        async def fouiller():
            """Solana refuse ses listes, ou elles ne montrent encore rien. Mais le trade est dans l'un de ces blocs."""
            try:
                await asyncio.wait_for(refus.wait(), ATTENTE_BLOCS)
            except TimeoutError:
                pass
            vues = 0
            for n in range(bloc + 1, fin + 1):  # tous : après un dépôt, il y a peut-être l'achat
                signatures = []
                for pause in (*PAUSES_BLOC, 0):
                    try:
                        signatures = await asyncio.to_thread(trades_du_bloc, n, compte)
                        break
                    except ErreurApi:
                        await asyncio.sleep(pause)
                for s in signatures:
                    self.lancer(self.prevenu(wallet, s, n))
                vues += len(signatures)
            if vues:
                trouve.set()

        blocs = self.lancer(fouiller()) if 0 < fin - bloc <= BLOCS_MAX else None
        try:
            for pause in PAUSES_RECHERCHE:
                # Solana l'a déjà annoncé lui-même ? Un dernier regard suffit, au cas où il y aurait eu deux trades.
                annonce = self.annonces.get(wallet, 0) > bloc
                for limite in (4,) if annonce else (1, 2):
                    self.lancer(demander(limite))
                if annonce:
                    return
                try:
                    return await asyncio.wait_for(trouve.wait(), pause)
                except TimeoutError:
                    pass
        finally:
            if blocs:
                blocs.cancel()

    async def rattraper(self, wallet):
        """Relit la liste complète de ce que ce wallet a fait depuis le repère, dans l'ordre. C'est sûr, mais
        parfois lent."""
        neuf = not self.repere(wallet)["signature"]
        try:
            liste, nouvelles = await self.signatures(
                wallet, 20 if neuf else 1000, delai=ARCHIVES, patience=(REFUS_S, REFUS_S))
        except ErreurApi as e:
            if wallet not in self.muets:  # une seule ligne par panne
                self.muets.add(wallet)
                print(f"Trades de {court(wallet)} illisibles : {e}", flush=True)
            return
        self.muets.discard(wallet)
        for i in reversed(range(len(nouvelles))):
            s = nouvelles[i]
            if s.get("err"):
                continue
            try:
                resultat = await self.sur_signature(wallet, s["signature"], s["slot"])
            except Exception:  # une transaction inattendue ne doit pas bloquer les suivantes
                traceback.print_exc()
                continue
            if resultat == "ordre":
                self.avancer(wallet, nouvelles[i:])
            if not resultat and time.time() - s["blockTime"] < RETARD_MAX * 60:
                return  # on reprendra ici au prochain tour, sans rien sauter
        if liste and (neuf or len(nouvelles) > RELECTURE_MAX):
            self.avancer(wallet, liste)

    async def prix_sol(self):
        """Dollars pour un SOL, demandés une fois par minute au plus : un achat n'attend pas."""
        if time.time() - self.sol_usd[0] > 60:
            self.sol_usd = time.time(), await asyncio.to_thread(coter, SOL, USDC, LAMPORTS) / 1e6
        return self.sol_usd[1]

    def en_reel(self, wallet):
        return self.p.e["reel"]["etat"] == "actif" and self.wallet and self.p.approuve(wallet)

    def devis_achat(self, mint, mise, reel):
        """(quantité annoncée, vrai ordre prêt à signer). Rien n'est encore acheté."""
        if not reel:
            return coter(SOL, mint, mise * LAMPORTS), None
        ordre = argent.commander_suivi(self.wallet, SOL, mint, mise * LAMPORTS, **argent.plafond(mise))
        return int(ordre["outAmount"]), ordre

    async def copier_achat(self, wallet, ordre, heure, tardif=False):
        """Faux si une panne empêche de décider : il faudra réessayer.
        `tardif` : on connaît déjà un trade plus récent de ce wallet, peut-être la revente."""
        mint = ordre["mint"]
        if self.p.qui(wallet) not in self.traders:
            return True
        async with self.verrou(mint):
            for cle in self.p.tenues(mint, wallet):
                p = self.p.positions[cle]
                # On le tient grâce à un autre de ses wallets : à la vente, on regardera les deux.
                if any(p["gardes"].values()) and heure - p["ouvert"] <= RAPIDE and not p.get("carnet"):
                    p["gardes"].setdefault(wallet, 1.0)
            reel, lanceur = self.en_reel(wallet), self.p.lanceur(wallet)
            neuf = lanceur or self.p.souple(wallet)
            retard = time.time() - heure
            raison = self.p.refus_achat(mint, wallet, reel)
            if retard > RETARD_MAX * 60:
                raison = f"trop tard ({duree(retard)})"
            # Copier un ajout rapporte moins qu'un premier achat, et on a peut-être déjà vendu ce coin au plus haut.
            if ordre["garde"] > 1.05 * ordre["quantite"]:
                raison = raison or "il en avait déjà"
            if not raison:
                try:
                    prix = ordre["prix"] / (await self.prix_sol() if ordre["en_usd"] else 1)
                    sol = self.sol_usd[1] or await self.prix_sol()  # le dernier connu suffit pour la liquidité
                    mise = self.p.mise_reelle(self.p.part(wallet)) if reel else MISE
                    frais = FRAIS_ORDRE * min(1, mise / MISE)
                    essai = max(1, int(mise / prix))  # ce qu'il aurait eu pour notre mise
                    # Tout en même temps : chaque seconde compte.
                    infos, (recu, pret), retour = await asyncio.gather(
                        asyncio.to_thread(infos_token, mint),
                        asyncio.to_thread(self.devis_achat, mint, mise, reel),
                        asyncio.to_thread(coter, mint, SOL, essai))
                    quantite = int(recu * (1 - GLISSEMENT))
                    hausse = mise / max(quantite, 1) / prix - 1
                    raison = refus_token(infos, sol, neuf, prix, lancements.PLAFOND if lanceur else CAP_SOUPLE)
                    if not raison and ordre["valeur"] * (1 if ordre["en_usd"] else sol) < ACHAT_MIN:
                        raison = f"il n'a mis que {ordre['montant']}"
                    if not raison and hausse > HAUSSE_MAX:
                        raison = f"prix déjà {hausse:+.0%} par rapport au trader"
                    if not raison and net(retour * quantite / essai, frais) < mise * (1 - ALLER_RETOUR_MAX):
                        raison = "revente trop chère"
                    raison = raison or trop_cher(pret, mise, prix)
                    if not raison and not lanceur and (tardif or retard > 60) and (
                            await asyncio.to_thread(solde_token, wallet, mint) < 0.97 * ordre["garde"]):
                        raison = "le trader a déjà commencé à revendre"
                except SansRoute as e:
                    raison = str(e)
                except ErreurApi as e:
                    print(f"Achat de {mint} à refaire : {e}", flush=True)
                    return False
            # D'autres achats ont pu passer pendant les appels réseau, ou l'utilisateur tout arrêter.
            raison = raison or self.p.refus_achat(mint, wallet, reel)
            if reel and not self.en_reel(wallet):
                raison = "achats arrêtés"
            if raison:
                if not self.p.tenues(mint, wallet):
                    print(f"Achat ignoré {mint} ({court(wallet)}) : {raison}", flush=True)
                return True
            symbole = infos.get("symbol") or court(mint)
            offre = offre_totale(infos) if neuf else 0
            if not reel:
                self.p.acheter(mint, symbole, wallet, quantite, offre=offre)
            elif await self.ordre_reel(mint, pret, sens="achat", symbole=symbole, trader=wallet, offre=offre):
                p = self.p.positions[mint]
                mise, hausse = p["cout"], p["cout"] / p["quantite"] / prix - 1  # ce qu'on a vraiment payé
            else:
                return await self._achat_rate(mint, symbole)
        # Sans attendre Telegram : le trader a peut-être déjà revendu.
        nom, il_y_a = radar.esc(self.p.nom(wallet)), duree(time.time() - heure)
        self.lancer(self.dire(
            f"🟢 <b>Achat {'en vrai' if reel else 'fictif'} de {radar.esc(symbole)}</b> : {mise:.4g} SOL"
            f"{dollars(mise, self.sol_usd[1])}\n" + (
                f"Lancé il y a {il_y_a} par {nom}\n"
                f"Prix : {prix * (1 + hausse) * offre / lancements.NEUF:.0f} fois celui de sa naissance. " if lanceur else
                f"Comme {nom}, qui a mis {ordre['montant']} il y a {il_y_a}\n"
                f"Prix : {hausse:+.0%} par rapport au sien. ")
            + f"Liquidité : {milliers(infos.get('liquidity') or 0)} $\n<code>{mint}</code>", silence=not reel))
        return True

    async def _achat_rate(self, mint, symbole, quoi="Achat"):
        """Le vrai ordre n'est pas passé. Faux pour réessayer au prix du moment, vrai pour abandonner."""
        self.rates[mint] = self.rates.get(mint, 0) + 1
        if self.rates[mint] < ORDRES_RATES:
            return False
        del self.rates[mint]
        self.lancer(self.dire(f"❌ {quoi} de {radar.esc(symbole)} abandonné : l'ordre n'est pas passé, "
                              "le prix bouge trop vite. Ton argent n'a pas bougé."))
        return True

    async def copier_vente(self, wallet, ordre, raison="le trader vend", carnet=False):
        """`carnet` : vu par preuves.py, qui suit lui-même les coins qu'il a achetés."""
        mint = ordre["mint"]
        async with self.verrou(mint):
            for cle in self.p.tenues(mint, wallet):
                p = self.p.positions[cle]
                if wallet in p["gardes"] and p.get("carnet", False) == carnet:
                    p["gardes"][wallet] *= 1 - ordre["part"]
                    self.p.sauver()
                    await self.suivre_vente(cle, raison)

    # Les méthodes ci-dessous, jusqu'à _controler, supposent que le verrou du token est déjà pris.

    async def suivre_vente(self, cle, raison="le trader vend"):
        """Vend la même part que le trader. En cas d'échec, la surveillance réessaie.
        S'il a plusieurs wallets, on fait comme celui qui garde le plus, sans compter ceux qui ont acheté trop tard : sur
        122 coins, cela a rapporté 7 % de plus par coin (à 5 % près) que suivre celui qui avait acheté le premier."""
        p = self.p.positions[cle]
        garde = max(p["gardes"].values())
        if 1 - garde >= VENTE_MIN and await self._vendre(cle, 1 - garde, raison) and garde:
            p["gardes"] = {w: g / garde for w, g in p["gardes"].items()}  # sans effet si tout est vendu
            self.p.sauver()

    async def _vendre(self, cle, part, raison):
        p = self.p.positions[cle]
        tout = p["cout"] * (1 - part) < RESTE_MIN * p["mise"]
        quantite = p["quantite"] if tout else int(p["quantite"] * part)
        if quantite <= 0:
            return False
        if p["reel"]:
            return await self._vendre_reel(cle, quantite, raison)
        try:
            recu = net(await asyncio.to_thread(coter, jeton(cle), SOL, quantite))
        except ErreurApi as e:
            print(f"Vente de {jeton(cle)} à refaire : {e}", flush=True)
            return False
        self._solder(cle, quantite, recu, raison)
        return True

    async def revendre(self, cle, raison):
        """Tout vendre, s'il n'est pas déjà vendu."""
        async with self.verrou(jeton(cle)):
            return cle in self.p.positions and await self._vendre(cle, 1, raison)

    async def _vendre_reel(self, mint, quantite, raison):
        """Trois essais de suite, car le prix peut s'effondrer. Ensuite, la surveillance recommence."""
        p = self.p.positions[mint]
        for _ in range(3):
            # Après plusieurs échecs, on accepte un prix de moins en moins bon : il faut sortir.
            rates = self.rates.get(mint, 0)
            options = {"slippageBps": 2500 if rates < 6 else 5000} if rates >= 3 else argent.plafond(p["mise"])
            try:
                if rates >= 3:  # l'utilisateur l'a peut-être vendu lui-même, avec la clé du wallet
                    reste = await asyncio.to_thread(
                        solde_token, self.wallet.adresse, mint, self.p.e["reel"]["bloc"])
                    if not reste:
                        self._solder(mint, p["quantite"], 0.0, "ce coin n'est plus dans le wallet")
                        return True
                    p["quantite"], quantite = min(p["quantite"], reste), min(quantite, reste)
                ordre = await asyncio.to_thread(argent.commander_suivi, self.wallet, mint, SOL, quantite, **options)
                if await self.ordre_reel(mint, ordre, sens="vente", quantite=quantite, raison=raison):
                    self.rates.pop(mint, None)
                    return True
            except ErreurApi as e:
                print(f"Vente de {mint} à refaire : {e}", flush=True)
            self.rates[mint] = rates + 1
            if rates + 1 == 6:
                self.lancer(self.dire(
                    f"⚠️ Je n'arrive pas à revendre {radar.esc(p['symbole'])}. Je continue d'essayer."))
            await asyncio.sleep(1)
        return False

    async def ordre_reel(self, cle, ordre, **suite):
        """Signe et envoie un vrai ordre, puis met les comptes à jour. Renvoie (SOL reçus, unités du token
        reçues), négatifs pour ce qui est donné, ou None si l'ordre n'est pas passé."""
        en_attente = self.p.e["reel"]["ordres"]
        if cle in en_attente:
            return None  # un ordre d'avant l'arrêt n'est pas encore tranché
        self.ordres += 1
        try:
            signee, signature, bloc = await asyncio.to_thread(argent.signer_ordre, self.wallet, ordre)
            # Noté avant l'envoi : si le serveur s'arrête en plein milieu, on saura quoi vérifier.
            en_attente[cle] = {"signature": signature, "bloc": bloc, **suite}
            self.p.sauver()
            passe = await asyncio.to_thread(argent.passer_ordre, signee, ordre["requestId"], signature, bloc)
            return await self._terminer(cle, passe)
        except (argent.ErreurOrdre, ErreurApi) as e:  # avant l'envoi : rien n'est parti
            print(f"Ordre refusé : {e}", flush=True)
            return None
        finally:
            self.ordres -= 1

    async def _terminer(self, cle, passe):
        """Inscrit le résultat d'un ordre envoyé, d'après ce que la blockchain a enregistré."""
        reel = self.p.e["reel"]
        o = reel["ordres"][cle]
        if not passe:
            del reel["ordres"][cle]
            self.p.sauver()
            return None
        recu, unites = await self.constater(o["signature"], cle)
        del reel["ordres"][cle]
        if o["sens"] == "achat":
            self.rates.pop(cle, None)
            self.p.acheter(cle, o["symbole"], o["trader"], unites, cout=-recu, offre=o.get("offre", 0),
                           carnet=o.get("carnet", False))
        elif o["sens"] == "vente":
            self._solder(cle, o["quantite"], recu, o["raison"])
        self.p.sauver()
        return recu, unites

    async def constater(self, signature, mint=None):
        """Lit une de nos transactions et corrige le solde. Renvoie (SOL reçus, unités du token reçues)."""
        reel = self.p.e["reel"]
        tx = await asyncio.to_thread(argent.lire_passee, signature)
        lamports, unites = argent.ecart(tx, self.wallet.adresse, mint)
        reel["lamports"] += lamports
        reel["bloc"] = max(reel["bloc"], tx["slot"])
        return lamports / LAMPORTS, unites

    async def reprendre(self):
        """Au démarrage : que sont devenus les ordres envoyés juste avant l'arrêt ?"""
        for cle, o in list(self.p.e["reel"]["ordres"].items()):
            self.ordres += 1
            try:
                async with self.verrou(cle):
                    passe = await asyncio.to_thread(argent.issue, o["signature"], o["bloc"], True)
                    await self._terminer(cle, passe)
                    print(f"Ordre repris ({o['sens']} de {cle}) : {'passé' if passe else 'pas passé'}", flush=True)
            finally:
                self.ordres -= 1

    async def synchroniser(self):
        """Un écart entre le wallet et nos comptes vient de l'utilisateur : dépôt, ou retrait avec la clé."""
        reel = self.p.e["reel"]
        if not self.wallet:
            return
        if reel["ordres"] and not self.ordres:  # un ordre dont on a perdu le fil
            await self.reprendre()
        bloc = reel["bloc"]
        if self.ordres:
            return
        try:
            await asyncio.to_thread(argent.convertir_dollars, self.wallet)
            lamports = (await asyncio.to_thread(rpc, "getBalance", self.wallet.adresse, {
                "commitment": "confirmed", "minContextSlot": bloc}))["value"]
        except ErreurApi:
            return  # panne, ou serveur en retard sur notre dernière transaction : au prochain tour
        if self.ordres or reel["bloc"] != bloc:
            return  # un ordre est passé pendant la question
        ecart = (lamports - reel["lamports"]) / LAMPORTS
        if not ecart:
            return
        reel["lamports"] = lamports
        if abs(ecart) >= 0.002:  # en dessous : des frais ou des poussières
            for cle in ("depose", "base"):
                reel[cle] = max(0.0, reel[cle] + ecart)
        self.p.sauver()
        if ecart >= 0.002:
            await self.telecommande.recu(ecart)

    async def recuperer_cautions(self):
        """Ferme les comptes de tokens vides : chacun retient une petite caution."""
        if not self.wallet:
            return
        self.ordres += 1
        try:
            for signature in await asyncio.to_thread(argent.fermer_vides, self.wallet):
                await self.constater(signature)
            self.p.sauver()
        except ErreurApi as e:
            print(f"Cautions non récupérées : {e}", flush=True)
        finally:
            self.ordres -= 1

    def total_reel(self):
        """Tout le vrai argent, en SOL, avec les coins au prix du moment."""
        return self.p.argent_reel()[0] + sum(
            self.valeurs.get(m, p["cout"]) for m, p in self.p.positions.items() if p["reel"])

    async def limiter_pertes(self):
        reel, total = self.p.e["reel"], self.total_reel()
        if reel["etat"] != "actif":
            return
        # Au plus haut, les gains encaissés comptent. Ceux des coins encore en cours, pas encore : ils peuvent s'envoler.
        reel["base"] = max(reel["base"], self.p.argent_reel()[0] + sum(
            min(p["cout"], self.valeurs.get(m, 0)) for m, p in self.p.positions.items() if p["reel"]))
        if total < (1 - PERTE_REELLE_MAX) * reel["base"]:
            reel["etat"] = "pause"
            self.p.sauver()
            await self.dire("🛑 <b>J'arrête d'acheter avec ton argent : un tiers est perdu.</b>\n"
                            f"Il reste {total:.3g} SOL, contre {reel['base']:.3g} au plus haut. Je continue les ventes.\n"
                            "/retirer pour récupérer le reste, ou <b>OUI</b> pour continuer quand même.")

    def _solder(self, cle, quantite, recu, raison):
        p = self.p.positions[cle]
        symbole, tout, cout = p["symbole"], quantite == p["quantite"], p["cout"] * quantite / p["quantite"]
        gain = self.p.vendre(cle, quantite, recu)
        if tout:
            self.valeurs.pop(cle, None)
        libre = self.p.argent_reel()[0] if p["reel"] else self.p.e["solde"]
        if p.get("carnet"):  # il y en a des dizaines par jour : un seul message par copie, et sans sonner
            if tout:
                self.lancer(self.dire(
                    f"{'✅' if p['gain'] > 0 else '🔴'} <b>Copie en vrai finie</b> : {p['gain']:+.4f} SOL"
                    f"{dollars(p['gain'], self.sol_usd[1], '+')}, soit {p['gain'] / p['mise']:+.0%}\n"
                    f"🧪 {radar.esc(symbole)}, gardé {duree(time.time() - p['ouvert'])}, comme {court(p['trader'])}. "
                    f"Disponible : {libre:.3f} SOL", silence=True))
            return
        self.lancer(self.dire(
            f"{'✅' if gain > 0 else '🔴'} <b>Vente {'en vrai' if p.get('reel') else 'fictive'} de "
            f"{radar.esc(symbole)}</b>{'' if tout else ' (en partie)'} : {gain:+.4f} SOL"
            f"{dollars(gain, self.sol_usd[1], '+')}{f', soit {gain / cout:+.0%}' if cout > 0 else ''}\n"
            f"Acheté comme {radar.esc(self.p.nom(p['trader']))}. Raison : {raison}.\n"
            f"Disponible : {libre:.3f} SOL", silence=not p["reel"]))

    async def _trader_parti(self, cle):
        """Dernier filet si une vente a été manquée : le trader a-t-il encore le token ?"""
        p = self.p.positions[cle]
        if time.time() - max(p["ouvert"], self.controles.get(cle, 0)) < CONTROLE_TRADER:
            return False
        self.controles[cle] = time.time()
        try:
            for w in [w for w, garde in p["gardes"].items() if garde]:
                if await asyncio.to_thread(solde_token, w, jeton(cle)):
                    p["absences"] = 0
                    return False
        except ErreurApi:
            return False
        p["absences"] += 1
        return p["absences"] >= 2  # deux fois : un serveur en retard peut répondre zéro

    async def _controler(self, cle):
        """Faut-il vendre maintenant ? Si on le garde, renvoie la valeur du coin entier, en SOL (zéro : on n'en a pas besoin)."""
        mint, p = jeton(cle), self.p.positions.get(cle)
        if not p:
            return 0
        try:
            cotation = await asyncio.to_thread(coter, mint, SOL, p["quantite"])
            self.valeurs[cle] = net(cotation)
        except SansRoute:
            self.valeurs[cle] = 0.0
            p["echecs"] += 1
            if p["echecs"] >= ESSAIS_SANS_ROUTE:
                self._solder(cle, p["quantite"], 0.0, "revente impossible, perte totale")
            return 0
        except ErreurApi as e:
            print(f"Prix de {p['symbole']} indisponible : {e}", flush=True)
            return 0  # panne du service : on ne conclut rien
        p["echecs"] = 0
        valeur = cotation / LAMPORTS / (1 - FRAIS_POOL) / p["quantite"] * p.get("offre", 0)
        lanceur, age = self.p.lanceur(p["trader"]), time.time() - p["ouvert"]
        raison = lancements.sortir(valeur, age) if lanceur else (
            f"le coin vaut {CIBLE_SOUPLE} SOL, et ceux-là montent rarement plus haut" if valeur >= CIBLE_SOUPLE else "")
        if age > DUREE_MAX_J * 86400:
            await self._vendre(cle, 1, f"coin gardé depuis plus de {DUREE_MAX_J:g} jours")
        elif self.valeurs[cle] >= GAIN_MAX * p["cout"]:
            await self._vendre(cle, 1, f"il vaut {GAIN_MAX} fois ce qu'il a coûté, je prends le gain")
        elif raison:
            await self._vendre(cle, 1, raison)
        elif not lanceur and await self._trader_parti(cle):
            await self._vendre(cle, 1, "le trader n'a plus ce token")
        else:
            await self.suivre_vente(cle)
            return valeur
        return 0

    async def surveiller_position(self, cle):
        async with self.verrou(jeton(cle)):
            valeur = await self._controler(cle)
        if valeur and cle in self.p.positions:
            await self.renforcer(cle, valeur)

    async def renforcer(self, cle, valeur):
        """Le deuxième achat, quand l'équipe qui a lancé le coin n'en a presque plus. `valeur` : du coin entier, en SOL.
        On ne prend le verrou que pour acheter : une question à Solana ne doit jamais faire attendre une vente."""
        p, mint = self.p.positions[cle], jeton(cle)
        p["haut"] = max(valeur, p.get("haut") or p["cout"] / p["quantite"] * p["offre"])
        # La première minute, les listes et les blocs que Solana nous accorde servent à voir les trades.
        if p.get("equipe") is False or time.time() - p["ouvert"] < 60:
            return
        try:
            if not p.get("equipe"):
                bloc, comptes = await asyncio.to_thread(equipe, mint, p["offre"])
                p["equipe"] = [bloc, comptes] if comptes else False
            elif not p.get("partie"):
                if await asyncio.to_thread(part_gardee, *p["equipe"], p["offre"]) >= EQUIPE_PARTIE:
                    return
                p["partie"] = True  # on achètera au tour suivant : le prix dira alors si elle vient de tout vendre d'un coup
            elif valeur < EFFONDRE * p["haut"]:
                p["equipe"] = False
            else:
                async with self.verrou(mint):
                    if valeur < CAP_SOUPLE and self.p.positions.get(cle) is p:
                        await self._deuxieme_achat(cle, valeur / p["offre"])
                return
        except ErreurApi as e:
            print(f"Deuxième achat de {mint} à refaire : {e}", flush=True)
        self.p.sauver()

    async def _deuxieme_achat(self, cle, prix):
        """S'il n'a pas lieu, on réessaie au tour suivant. `prix` : d'une unité, en SOL. Le verrou du token est déjà pris."""
        p, mint = self.p.positions[cle], jeton(cle)
        reel, avant = p["reel"], (p["cout"], p["quantite"])
        mise = self.p.deuxieme_mise(reel)
        if not mise or 1 - max(p["gardes"].values()) >= VENTE_MIN:
            return  # pas d'argent, ou une vente qui n'est pas encore passée
        annonce, ordre = await asyncio.to_thread(self.devis_achat, mint, mise, reel)
        quantite = int(annonce * (1 - GLISSEMENT))
        # D'autres achats ont pu passer pendant ce temps, ou l'utilisateur tout arrêter.
        if (self.p.deuxieme_mise(reel) < mise or reel and not self.en_reel(p["trader"])
                or mise / max(quantite, 1) > (1 + HAUSSE_MAX) * prix or trop_cher(ordre, mise, prix)):
            return
        if not reel:
            self.p.acheter(mint, p["symbole"], p["trader"], quantite, mise=mise)
        elif await self.ordre_reel(mint, ordre, sens="achat", symbole=p["symbole"], trader=p["trader"], offre=p["offre"]):
            mise, quantite = p["cout"] - avant[0], p["quantite"] - avant[1]  # ce qu'on a vraiment payé
        else:
            if await self._achat_rate(f"{mint} 2", p["symbole"], "Deuxième achat"):
                p["equipe"] = False
                self.p.sauver()
            return
        self.lancer(self.dire(
            f"🟢 <b>Deuxième achat {'en vrai' if reel else 'fictif'} de {radar.esc(p['symbole'])}</b> : {mise:.4g} SOL"
            f"{dollars(mise, self.sol_usd[1])}\n"
            "Ceux qui ont lancé ce coin n'en ont presque plus : ils ne peuvent plus le faire s'effondrer d'un coup.\n"
            f"Prix : {mise / quantite / (avant[0] / avant[1]) - 1:+.0%} par rapport au premier achat.\n<code>{mint}</code>",
            silence=not reel))

    async def bilan_du_jour(self):
        """Une fois par jour s'il s'est passé quelque chose, sinon une fois par semaine."""
        if self.p.nouveau_jour() and (self.p.e["mouvement"] or time.gmtime().tm_wday == 0):
            self.p.e["mouvement"] = False
            self.p.sauver()
            await self.recuperer_cautions()
            await self.dire(self.bilan())

    def bilan(self):
        reel, sol = self.p.e["reel"], self.sol_usd[1]
        return "\n\n\n".join(x for x in (
            self.bilan_reel() if reel["lamports"] or reel["traders"] else "",
            self.p.bilan(self._valeurs(), sol=sol),
            self.preuves.bilan(sol) if self.preuves else "") if x)

    def bilan_reel(self):
        return self.p.bilan(self._valeurs(), reel=True, sol=self.sol_usd[1])

    def _valeurs(self):
        return {cle: self.valeurs.get(cle, p["cout"]) for cle, p in self.p.positions.items()}

    def bilan_actuel(self):
        try:
            self.sol_usd = time.time(), coter(SOL, USDC, LAMPORTS) / 1e6
        except ErreurApi:
            pass  # sans les dollars
        for cle, p in self.p.positions.items():
            try:
                self.valeurs[cle] = net(coter(jeton(cle), SOL, p["quantite"]))
            except SansRoute:
                self.valeurs[cle] = 0.0
            except ErreurApi as e:  # sans prix : compté au prix d'achat
                print(f"Prix de {p['symbole']} indisponible : {e}")
        return self.bilan()

    async def boucle_positions(self):
        await self.reprendre()
        while True:
            try:
                await self.prix_sol()
            except ErreurApi:
                pass  # redemandé au moment d'acheter
            await self.surveiller()
            await self.synchroniser()
            await self.limiter_pertes()
            await asyncio.sleep(10)

    async def surveiller(self):
        for cle in list(self.p.positions):
            try:
                await self.surveiller_position(cle)
            except Exception:  # un coin qui pose problème ne doit pas bloquer les autres
                traceback.print_exc()
            await asyncio.sleep(3)  # Jupiter accepte une question toutes les deux secondes, et un achat en pose trois
        await self.bilan_du_jour()

    async def choisir_traders(self):
        """Ceux qui ont le plus de chances d'être bons, parmi les conseillés et ceux que le bot a trouvés lui-même."""
        e, manuels, avant = self.p.e, wallets_manuels(), self.p.e.get("annonce") or []
        suivis = avant[1] if avant else []
        conseilles = {t["wallet"] for t in e["selection"]["traders"]}
        ecartes = self.p.ecartes()

        def dort(w):
            """Plus un seul trade depuis longtemps. Au démarrage, on l'ignore encore : il a pu trader pendant l'arrêt."""
            dernier = max(self.p.fiche(w).get("depuis", 0), self.dernier_trade(w))
            return bool(dernier) and time.time() - self.depart > 3600 and time.time() - dernier > SOMMEIL_J * 86400

        def garde(t):
            w = t["wallet"]
            if w in ecartes | conseilles | self.p.recales or self.p.qui(w) != w:  # ou c'est un trader conseillé
                return False
            if t.get("essai") and self.p.copies(w)[0] < ESSAI_COPIES and time.time() - t["depuis"] > ESSAI_J * 86400:
                return False
            return not dort(w)

        e["trouves"] = [t for t in e["trouves"] if garde(t)]
        e["endormis"] = sorted(w for w in conseilles if w in e.get("endormis", []) or dort(w))

        def rang(w):
            return self.p.approuve(w), self.p.chances(w) * (AVANTAGE if w in suivis else 1)
        possibles = conseilles - ecartes - {*e["endormis"]} | {t["wallet"] for t in e["trouves"]}
        lanceurs = {w for w in possibles if self.p.lanceur(w)}  # en plus des autres : il n'y a pas de wallet à surveiller
        classement = sorted(sorted(possibles - lanceurs), key=rang, reverse=True)
        de_trop = [w for w in classement if self.p.souple(w)][SOUPLES_MAX:]  # seulement s'il reste des places
        choisis = set(([w for w in classement if w not in de_trop] + de_trop)[:TRADERS_MAX])
        for t in e["trouves"]:
            if t.get("essai", False) != (t["wallet"] in choisis):
                t.update(essai=t["wallet"] in choisis, depuis=time.time())
        self.traders = {*choisis, *manuels, *lanceurs}
        # Un trader repris plus tard ne doit pas nous faire relire des mois de transactions.
        e["reperes"] = {w: r for w, r in e["reperes"].items() if w in self.wallets()}
        prouves = sorted(filter(self.p.approuve, self.traders))
        annonce = [e["selection"]["date"], sorted(self.traders), prouves]
        if annonce != avant:
            # La première version du bot n'écrivait pas la liste de ceux qui ont fait leurs preuves.
            deja = avant[2] if len(avant) > 2 else []
            if annonce[0] != (avant or [None])[0] or not self.traders:
                await self.dire(self.annonce_traders())
            elif annonce[1] != suivis:
                await self.dire(self.annonce_changement(suivis), silence=True)
            for w in prouves:
                if w in e["traders"] and w not in deja:
                    await self.dire(self.annonce_reussite(w))
            for w in {*deja} & self.traders - {*prouves}:
                await self.dire(f"⚠️ <b>{radar.esc(self.p.nom(w))}</b> n'a plus que {self.p.chances(w):.0%} de chances d'être "
                                "vraiment bon : il repasse à l'essai, en argent fictif.")
            e["annonce"] = annonce
            self.p.sauver()

    def annonce_reussite(self, wallet):
        copies, somme, _ = self.p.copies(wallet)
        return (f"✅ <b>{radar.esc(self.p.nom(wallet))} a réussi son essai</b> : {somme / copies:+.0%} par copie "
                f"en moyenne, sur {copies} copies fictives. Il a maintenant {self.p.chances(wallet):.0%} de chances "
                "d'être vraiment bon.\n" + (
                    "Je le copie maintenant avec ton argent. /stop pour arrêter."
                    if self.p.e["reel"]["etat"] == "actif" else
                    "C'est bon signe, pas une garantie : la suite est souvent moins bonne que l'essai.\n"
                    "Pour mettre de l'argent, si tu le veux, commence petit : /argent"))

    def ligne(self, wallet):
        """« 🧪 Toto : 56% (3 copies) », avec un lien vers ses trades."""
        if wallet not in {t["wallet"] for t in self.p.fiches()}:
            return f"• <code>{wallet}</code> (ajouté par toi, non vérifié)"
        copies, wallets = self.p.copies(wallet)[0], len(self.p.ses_wallets(wallet))
        icone = "🧪" if not self.p.approuve(wallet) else "💰" if self.p.e["reel"]["etat"] == "actif" else "✅"
        return (f'{icone} <a href="https://solscan.io/account/{wallet}">{radar.esc(self.p.nom(wallet))}</a>'
                f"{f' ({wallets} wallets)' if wallets > 1 else ''} : "
                f"{self.p.chances(wallet):.0%} ({copies} copie{'s' * (copies > 1)})")

    def annonce_traders(self):
        """Toute la liste, du meilleur au moins bon."""
        lignes = [self.ligne(w) for w in sorted(sorted(self.traders), key=lambda w: -self.p.chances(w))[:30]]
        if any(ligne[0] == "🧪" for ligne in lignes):
            lignes.append(f"🧪 = à l'essai, en argent fictif. L'essai est réussi à {CHANCE_REEL:.0%}, après {COPIES_REEL} "
                          "copies au moins.")
        if lignes:
            lignes.append("« Vraiment bon » : on gagnerait en le copiant longtemps. Un beau début est souvent de la chance.")
        etudies = f"déjà étudiés : {milliers(self.chercheur.e['etudies'])}" if self.chercheur else ""
        if self.chercheur and self.chercheur.e["espoirs"]:
            etudies += f", prometteurs à revoir : {len(self.chercheur.e['espoirs'])}"
        return ("🔎 <b>Traders suivis, et leurs chances d'être vraiment bons</b>\n" + "\n".join(lignes)
                if lignes else AUCUN) + (f"\nJ'en cherche d'autres jour et nuit ({etudies})." if self.chercheur else "")

    def annonce_changement(self, avant):
        """Seulement ce qui change depuis la dernière annonce."""
        return "\n".join(
            ["🔄 <b>Les traders suivis changent</b>"]
            + [f"Arrive : {self.ligne(w)}" for w in sorted(self.traders - {*avant})]
            + [f"Laisse sa place : {radar.esc(self.p.nom(w))}" for w in sorted({*avant} - self.traders)]
            + ["/traders pour voir toute la liste."])

    async def boucle_recherche(self):
        """Étudie un trader après l'autre, sans fin et sans gêner la copie."""
        while True:
            try:
                fiche = await asyncio.to_thread(self.chercheur.tour)
            except ErreurApi as e:
                print(f"Recherche en pause : {e}", flush=True)
                await asyncio.sleep(300)
                continue
            if fiche and self.p.ajouter(fiche):  # sinon, il sera essayé dès qu'une place se libère
                await self.dire(f"🔄 <b>{radar.esc(self.p.nom(fiche['wallet']))} a un nouveau wallet.</b> Je le copie aussi, "
                                "et son essai garde toutes ses copies.", silence=True)

    async def boucle_traders(self):
        while True:
            await self.choisir_traders()
            await asyncio.sleep(600)
            if empreinte() != self.version and not (self.ordres or self.telecommande.occupee):
                print("Nouvelle version : je redémarre.", flush=True)
                os.execv(sys.executable, [sys.executable, "-u", *sys.argv])

    async def passage(self):
        """Un seul tour, pour une tâche planifiée : tout ce qui s'est passé depuis le précédent."""
        if self.p.neuf:
            await self.dire(self.bonjour())
        await self.choisir_traders()
        for wallet in sorted(self.wallets()):
            await self.rattraper(wallet)
        await self.surveiller()
        await asyncio.gather(*self.taches)  # messages en cours d'envoi
        self.p.sauver()

    async def relire_comptes(self, wallets):
        """Cherche leurs comptes en dollars. Pendant une panne, ceux qu'on connaît suffisent : on redemandera."""
        for w in wallets:
            try:
                self.comptes[w] = time.time(), await asyncio.to_thread(comptes_dollars, w)
            except ErreurApi:
                self.comptes[w] = time.time() - 3300, self.comptes.get(w, (0, []))[1]

    async def bouges(self, wallets):
        """{wallet: (dernier bloc où il n'avait pas bougé, ce qui a bougé, bloc où on l'a vu)}, si ses SOL ou ses
        dollars viennent de changer.
        Une seule question pour tous, et Solana y répond toujours vite."""
        await self.relire_comptes([w for w in wallets if w not in self.comptes])
        vieux = [w for w in wallets if time.time() - self.comptes[w][0] > 3600]
        if vieux and (not self.relecture or self.relecture.done()):  # sans arrêter la veille pendant ce temps
            self.relecture = self.lancer(self.relire_comptes(vieux))
        questions = [(w, compte) for w in wallets for compte in (w, *self.comptes[w][1])]
        soldes = {}
        for i in range(0, len(questions), 100):
            r = await asyncio.to_thread(
                rpc, "getMultipleAccounts", [compte for _, compte in questions[i:i + 100]],
                {"encoding": "base64", "commitment": "confirmed", "dataSlice": {"offset": 64, "length": 8}}, delai=4)
            bloc = r["context"]["slot"]
            if bloc < self.bloc[1] and time.time() - self.bloc[0] < 60:
                return {}  # serveur en retard sur un autre
            self.bloc = time.time(), bloc
            for (w, compte), etat in zip(questions[i:], r["value"]):
                soldes.setdefault(w, (bloc, {}))[1][compte] = etat and (etat["lamports"], etat["data"][0])
        avant, self.soldes, bouges = self.soldes, soldes, {}
        for w in wallets:
            for compte, etat in soldes[w][1].items():
                if w in avant and avant[w][1].get(compte, etat) != etat:
                    # ses dollars plutôt que ses SOL, si les deux ont bougé
                    bouges[w] = avant[w][0], compte, soldes[w][0]
        return bouges

    async def boucle_veille(self):
        """Regarde sans cesse si le compte d'un trader vient de bouger. Relit aussi leurs trades de temps en
        temps, pour ceux qui ne passent ni par les SOL ni par les dollars, ou qu'une panne aurait cachés."""
        relectures, relus, depuis, prevenu = {}, {}, 0, False
        while True:
            wallets = sorted(self.wallets())
            try:
                for w, trouve in (await self.bouges(wallets)).items():
                    self.lancer(self.regarder(w, *trouve))
                depuis = 0
            except ErreurApi as e:
                if not depuis:  # une seule ligne par panne
                    print(f"Comptes des traders illisibles : {e}", flush=True)
                depuis = depuis or time.time()
            # Une relecture à la fois : ensemble, elles prendraient toutes les listes que Solana accepte, et un trade
            # fait à ce moment-là attendrait derrière. Au démarrage, une par seconde, pour les voir tous.
            libres = [w for w in wallets if w not in relectures or relectures[w].done()]
            w = min(libres, key=lambda w: relus.get(w, 0), default=None)
            ecart = RELECTURE_S / (min(5, len(wallets)) if w in relus else 30)
            if w and time.time() - max(relus.values(), default=0) > ecart:
                relus[w], relectures[w] = time.time(), self.lancer(self.rattraper(w))
            # Tant que la ligne directe marche, on voit quand même les trades.
            silence = time.time() - max(depuis, self.en_ligne) if depuis else 0
            if prevenu != (silence > SILENCE_MAX):
                prevenu = not prevenu
                self.lancer(self.dire("⚠️ Solana ne répond plus : je ne vois plus les trades. Je continue d'essayer."
                                      if prevenu else "✅ Solana répond de nouveau."))
            await asyncio.sleep(PAUSE_VEILLE)

    async def boucle_avis(self):
        """Solana nous prévient aussi tout seul, souvent en une à trois secondes, même s'il refuse de donner leurs
        comptes et leurs listes. Quand il est débordé, il prend du retard puis coupe : la veille ne compte pas dessus."""
        pause = 0
        while True:
            wallets, debut = self.wallets(), time.time()

            def continuer():
                duree = time.time() - debut
                if duree > LIGNE_MIN:
                    self.en_ligne = time.time()
                return self.wallets() == wallets and duree < LIGNE_S

            try:
                if wallets:
                    await avis.ecouter(RPC_URL, wallets, self.annoncer, continuer)
                pause = 0
            except avis.Coupee as e:
                pause = 0 if time.time() - debut > LIGNE_MIN else min(300, 2 * pause or 5)
                print(f"Ligne directe avec Solana coupée : {e}", flush=True)
            await asyncio.sleep(pause or 1)

    def annoncer(self, wallet, signature, bloc, inutile=False):
        if inutile:  # un robot cite parfois un wallet cent fois en dix secondes : tout lire retarderait les vrais trades
            if (wallet, signature) not in self.vues:
                self.retenir((wallet, signature), "rien")
            return
        self.annonces[wallet] = max(bloc, self.annonces.get(wallet, 0))
        self.lancer(self.prevenu(wallet, signature, bloc))

    async def prevenu(self, wallet, signature, bloc):
        """Traite le trade annoncé. On insiste : une panne d'un instant ferait attendre la relecture suivante."""
        for pause in PAUSES_AVIS:
            if await self.sur_signature(wallet, signature, bloc):
                return
            await asyncio.sleep(pause)

    async def sans_fin(self, boucle):
        """Une erreur imprévue dans une boucle ne doit pas arrêter les autres."""
        while True:
            try:
                await boucle()
            except Exception:
                traceback.print_exc()
                await asyncio.sleep(10)

    def bonjour(self):
        if self.p.e["reel"]["etat"] == "actif":
            return (f"🤖 Copieur en marche, <b>avec ton argent</b> : {self.p.argent_reel()[0]:.3g} SOL disponibles, "
                    f"{self.p.mise_reelle(PREMIER):.3g} à {self.p.mise_reelle(PREMIER + DEUXIEME):.3g} SOL par coin.")
        return (f"🤖 Copieur en marche, argent <b>fictif</b> : {self.p.e['solde']:.2f} SOL disponibles, "
                f"{MISE:g} à {MISE * (1 + DEUXIEME / PREMIER):g} SOL par coin.")

    async def marche(self):
        rendre_la_memoire()
        # Assez de place pour que des lectures lentes ne retardent jamais une vente.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(40))
        if CLE.exists():
            self.wallet = await asyncio.to_thread(argent.Wallet, CLE)
        self.chercheur = chercheur.Chercheur(
            ETAT.with_name("recherche.json"), occupe=lambda: self.ordres or time.time() < self.priorite,
            personnes=self.personnes,
            suivis=lambda: {w for t in [*self.traders, *(t["wallet"] for t in self.p.e["selection"]["traders"]
                                                         + self.p.e["trouves"])] for w in self.p.ses_wallets(t)})
        guetteur, self.preuves = lancements.Guetteur(self), preuves.Preuves(self)
        await self.dire(self.bonjour())
        await asyncio.gather(*(self.sans_fin(b) for b in (
            self.boucle_traders, self.boucle_veille, self.boucle_avis, self.boucle_positions, guetteur.boucle_naissances,
            guetteur.boucle_coins, self.telecommande.ecouter, self.boucle_recherche, self.preuves.boucle_carnet,
            self.preuves.boucle_debuts, self.preuves.boucle_veille)))


def rendre_la_memoire():
    """Un bloc de Solana pèse plusieurs mégaoctets. Sans ce réglage, chacun des quarante fils garderait pour lui la place du
    dernier qu'il a lu : 280 Mo en une heure, et le petit serveur n'en a que 512."""
    try:
        regler = ctypes.CDLL(None).mallopt
        regler(-3, 1 << 18)  # au-delà de 256 ko, tout est rendu au système dès que c'est lu
        regler(-8, 2)        # et pour le reste, deux réserves pour tous les fils, au lieu d'une chacun
    except (AttributeError, OSError, TypeError):
        pass  # ce n'est pas Linux


AUCUN = "🔎 Aucun trader à copier en ce moment : je n'achète rien."


def verifier():
    """Essaie chaque service et donne le résultat sur Telegram. Vrai si tout marche."""
    lignes = []

    def essai(nom, action):
        try:
            lignes.append(f"✅ {nom}{action()}")
        except (ErreurApi, IndexError, KeyError, TypeError) as e:
            lignes.append(f"❌ {nom} : {radar.esc(str(e))}")

    essai("Jupiter (prix)", lambda: "" if coter(SOL, USDC, LAMPORTS) else " : prix nul")
    essai("Solana (trades en direct)",
          lambda: "" if rpc("getSignaturesForAddress", USDC, {"limit": 1}) else " : réponse vide")
    essai("fomo (recherche de traders)", lambda: "" if time.time() - rpc(
        "getSignaturesForAddress", chercheur.PAYEUR, {"limit": 1})[0]["blockTime"] < 3600 else " : rien depuis une heure")
    texte = "🔧 <b>Vérification du copieur</b>\n" + "\n".join(lignes)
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
            recherche = chercheur.Chercheur(ETAT.with_name("recherche.json"))
            for w in wallets:
                bon, resultat, _ = recherche.etudier(w)
                print(f"{'✅' if bon else '❌'} {court(w)} : {resultat}", flush=True)
            if not wallets:
                print(f"Traders étudiés jusqu'ici : {recherche.e['etudies']}. Pour en vérifier un : traders <adresse>")
        elif mode == "bilan":
            bot = Copieur(Portefeuille())
            asyncio.run(bot.dire(bot.bilan_actuel()))
        elif mode == "passage":
            asyncio.run(Copieur(Portefeuille(mode=mode)).passage())
        elif mode == "test":
            sys.exit(0 if verifier() else 1)
        elif mode == "cle":
            cle = CLE if CLE.exists() else Path("/var/lib/copieur/wallet.pem")
            if not cle.exists():
                sys.exit("Le bot n'a pas encore de wallet : écrivez-lui /argent sur Telegram.")
            print("Clé du wallet du bot, à importer dans Phantom. Qui la voit peut prendre l'argent :\n"
                  + argent.Wallet(cle).cle_secrete())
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
