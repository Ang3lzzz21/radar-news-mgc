#!/usr/bin/env python3
"""Copieur de meme coins Solana, en argent FICTIF.

1. Cherche les meilleurs traders (classement PnL de Solana Tracker).
2. Écoute leurs wallets en direct (websocket Solana).
3. Copie leurs achats et leurs ventes au prix réel du moment (cotation Jupiter).

Aucune clé privée n'est demandée et aucune transaction n'est envoyée.

Usage : python3 copieur.py [marche | traders | bilan | test]
"""
import asyncio
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

import radar  # envoi Telegram

ETAT = Path(__file__).parent / "etat" / "copieur.json"
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGkZwyTDt1v"
USDT = "Es9vMFrzaCermJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
STABLES = {USDC, USDT}
LAMPORTS = 1_000_000_000


def reglage(nom, defaut):
    brut = os.environ.get(nom, "").strip()
    return type(defaut)(brut) if brut else defaut


CAPITAL = reglage("COPIEUR_CAPITAL", 10.0)            # SOL fictifs au départ
MISE = reglage("COPIEUR_MISE", 0.1)                   # SOL par achat
POSITIONS_MAX = reglage("COPIEUR_POSITIONS_MAX", 10)
PERTE_JOUR_MAX = reglage("COPIEUR_PERTE_JOUR_MAX", 0.5)  # SOL : plus d'achat au-delà
NB_TRADERS = reglage("COPIEUR_NB_TRADERS", 10)
LIQUIDITE_MIN = reglage("COPIEUR_LIQUIDITE_MIN", 30000.0)  # USD
TOP10_MAX = reglage("COPIEUR_TOP10_MAX", 40.0)        # % détenu par les 10 premiers
STOP = reglage("COPIEUR_STOP", 0.30)                  # -30 % : on vend tout
OBJECTIF = reglage("COPIEUR_OBJECTIF", 1.0)           # +100 % : on vend la moitié
DUREE_MAX_H = reglage("COPIEUR_DUREE_MAX_H", 24.0)
RETARD_MAX = reglage("COPIEUR_RETARD_MAX", 15.0)      # secondes après le trader

GLISSEMENT = 0.01        # 1 % perdu en plus de la cotation, à chaque ordre
FRAIS_ORDRE = 0.001      # SOL de frais de réseau par ordre
ALLER_RETOUR_MAX = 0.15  # perte maximale acceptée si on revendait aussitôt
ESSAIS_SANS_ROUTE = 40   # revente impossible autant de fois de suite : perte totale
ESSAI_TRADER = 10        # après ce nombre de copies, un trader perdant est écarté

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
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 400 and ("ROUTE" in detail.upper() or "NOT_TRADABLE" in detail.upper()):
            raise SansRoute(f"{hote} : aucune route") from None
        raise ErreurApi(f"{hote} : code {e.code} {detail[:120]}") from None
    except (OSError, ValueError) as e:
        raise ErreurApi(f"{hote} : {type(e).__name__}") from None


def solana_tracker(chemin, **params):
    cle = os.environ.get("SOLANATRACKER_API_KEY", "").strip()
    if not cle:
        raise ErreurApi("Il manque la clé SOLANATRACKER_API_KEY.")
    qs = "?" + urllib.parse.urlencode(params) if params else ""
    return http_json("https://data.solanatracker.io" + chemin + qs, {"x-api-key": cle})


def coter(entree, sortie, quantite):
    """Quantité reçue (en unités de base) pour `quantite` de `entree`, au prix du moment."""
    cle = os.environ.get("JUPITER_API_KEY", "").strip()
    base = "https://api.jup.ag" if cle else "https://lite-api.jup.ag"
    qs = urllib.parse.urlencode({"inputMint": entree, "outputMint": sortie,
                                 "amount": int(quantite), "slippageBps": 300})
    r = http_json(f"{base}/swap/v1/quote?{qs}", {"x-api-key": cle} if cle else None)
    try:
        return int(r["outAmount"])
    except (KeyError, TypeError, ValueError):
        raise ErreurApi("Jupiter : réponse inattendue") from None


def lire_transaction(signature):
    """La transaction peut mettre un instant à être lisible après la notification."""
    for _ in range(8):
        r = http_json(RPC_URL, corps={
            "jsonrpc": "2.0", "id": 1, "method": "getTransaction",
            "params": [signature, {"encoding": "jsonParsed", "commitment": "confirmed",
                                   "maxSupportedTransactionVersion": 0}]})
        if r.get("result"):
            return r["result"]
        time.sleep(0.4)
    return None


# ---------------------------------------------------------------- meilleurs traders

def noter_trader(t, maintenant):
    """Note d'un trader du classement, ou None s'il ne faut pas le copier."""
    periode, tokens, nb = t.get("period") or {}, t.get("tokens") or {}, t.get("counts") or {}
    gain, investi = periode.get("realized") or 0, t.get("invested") or 0
    clos, jours = tokens.get("closed") or 0, periode.get("tradingDays") or 0
    if gain <= 0 or investi <= 0 or clos < 20 or jours < 7:
        return None  # trop peu de trades : peut-être juste de la chance
    if (nb.get("trades") or 0) / jours > 150:
        return None  # robot trop rapide pour être copié
    if ((periode.get("days") or {}).get("maxSinglePnl") or 0) > 0.5 * gain:
        return None  # plus de la moitié du gain vient d'une seule journée
    dernier = (t.get("timing") or {}).get("lastTrade") or 0
    if maintenant - dernier / 1000 > 3 * 86400:
        return None  # plus actif
    identite = t.get("identity") or {}
    if {identite.get("type"), *(identite.get("tags") or [])} & {
            "bot", "exchange", "pool", "developer", "hacker"}:
        return None
    # Réussite ramenée vers 50 % quand il y a peu de tokens clos.
    reussite = ((tokens.get("profitable") or 0) + 10) / (clos + 20)
    if reussite < 0.45:
        return None
    return reussite * min(gain / investi, 2) * math.log10(1 + gain)


def trouver_traders(ecartes=()):
    r = solana_tracker("/v2/pnl/leaderboard/top", days=30, sort="realized", direction="desc",
                       limit=100, excludeArbitrage="true", minTrades=40, minDays=7,
                       minClosedTokens=20, maxSingleTokenPct=40)
    notes = []
    for t in r.get("traders") or []:
        note = noter_trader(t, time.time())
        if note is not None and t["wallet"] not in ecartes:
            notes.append((note, t))
    notes.sort(key=lambda x: -x[0])
    return [t for _, t in notes[:NB_TRADERS]]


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
    ecarts = {m: e for m, e in ecarts.items() if e}
    if len(ecarts) != 1:
        return None
    mint, ecart = next(iter(ecarts.items()))
    paye, recu = sol < -0.01 or usd < -1, sol > 0.001 or usd > 0.1
    montant = f"{abs(usd):.0f} $" if abs(usd) > 0.1 else f"{abs(sol):.2f} SOL"
    if ecart > 0 and paye:
        return {"sens": "achat", "mint": mint, "montant": montant}
    if ecart < 0 and recu:
        return {"sens": "vente", "mint": mint, "montant": montant,
                "part": min(1.0, -ecart / avant[mint])}
    return None


# ---------------------------------------------------------------- filtre des tokens

def refus_token(d):
    """Raison de ne pas acheter ce token, ou "" s'il passe. Donnée absente = refus."""
    pools, risque = d.get("pools") or [], d.get("risk") or {}
    if not pools:
        return "aucun pool connu"
    pool = max(pools, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    liquidite = (pool.get("liquidity") or {}).get("usd") or 0
    secu = pool.get("security")
    if liquidite < LIQUIDITE_MIN:
        return f"liquidité trop faible ({liquidite:,.0f} $)".replace(",", " ")
    if not isinstance(secu, dict) or "mintAuthority" not in secu or "freezeAuthority" not in secu:
        return "sécurité inconnue"
    if secu["mintAuthority"]:
        return "le créateur peut encore créer des tokens"
    if secu["freezeAuthority"]:
        return "le créateur peut geler la revente"
    if risque.get("rugged") is not False:
        return "signalé comme rug"
    if risque.get("top10") is None or risque["top10"] > TOP10_MAX:
        return "trop concentré dans les 10 premiers wallets"
    return ""


# ---------------------------------------------------------------- portefeuille fictif

class Portefeuille:
    def __init__(self, fichier=ETAT):
        self.fichier = fichier
        try:
            self.e = json.loads(fichier.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.e = {"capital": CAPITAL, "solde": CAPITAL, "positions": {}, "traders": {},
                      "jour": "", "gain_jour": 0.0}

    def sauver(self):
        self.fichier.parent.mkdir(exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.e, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.fichier)

    @property
    def positions(self):
        return self.e["positions"]

    def _jour(self):
        jour = time.strftime("%Y-%m-%d", time.gmtime())
        if self.e["jour"] != jour:
            self.e["jour"], self.e["gain_jour"] = jour, 0.0

    def refus_achat(self, mint):
        self._jour()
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
        self.positions[mint] = {"symbole": symbole, "trader": trader, "quantite": int(quantite),
                                "cout": cout, "ouvert": time.time(), "objectif": False,
                                "echecs": 0, "gain": 0.0}
        self.sauver()

    def vendre(self, mint, quantite, recu):
        """Vend `quantite` tokens contre `recu` SOL net. Renvoie le gain de cette vente."""
        self._jour()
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
        for w, s in sorted(self.e["traders"].items(), key=lambda x: -x[1]["gain"]):
            lignes.append(f"• {court(w)} : {s['gain']:+.3f} SOL, "
                          f"{s['gagnantes']}/{s['copies']} copies gagnantes")
        return "\n".join(lignes)


def court(wallet):
    return f"{wallet[:4]}…{wallet[-4:]}"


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
        self.taches = set()

    def verrou(self, mint):
        # Un seul ordre à la fois par token : une vente attend la fin de l'achat en cours.
        return self.verrous.setdefault(mint, asyncio.Lock())

    def lancer(self, coro):
        t = asyncio.create_task(coro)
        self.taches.add(t)
        t.add_done_callback(self._finie)

    def _finie(self, t):
        self.taches.discard(t)
        if not t.cancelled() and t.exception():
            print(f"Erreur : {t.exception()!r}", flush=True)

    async def dire(self, texte):
        print(texte, flush=True)
        if all(radar.secrets_telegram()):
            try:
                await asyncio.to_thread(radar.envoyer, texte)
            except radar.ErreurTelegram as e:
                print(f"Telegram : {e}", flush=True)

    def wallets(self):
        """Les meilleurs traders, plus ceux dont on tient encore une position."""
        return self.traders | {p["trader"] for p in self.p.positions.values()}

    async def sur_signature(self, wallet, signature):
        if (wallet, signature) in self.vues:
            return
        self.vues[(wallet, signature)] = True
        if len(self.vues) > 5000:
            self.vues.popitem(last=False)
        tx = await asyncio.to_thread(lire_transaction, signature)
        ordre = analyser_tx(tx, wallet) if tx else None
        if not ordre:
            return
        if ordre["sens"] == "achat":
            retard = time.time() - (tx.get("blockTime") or 0)
            await self.copier_achat(wallet, ordre, retard)
        else:
            p = self.p.positions.get(ordre["mint"])
            if (p and p["trader"] == wallet) or self.verrou(ordre["mint"]).locked():
                await self.vendre(ordre["mint"], ordre["part"], "le trader vend", wallet)

    async def copier_achat(self, wallet, ordre, retard):
        mint = ordre["mint"]
        if wallet not in self.traders:
            return
        async with self.verrou(mint):
            if retard > RETARD_MAX:
                raison = f"trop tard ({retard:.0f} s)"
            else:
                raison = self.p.refus_achat(mint)
            if not raison:
                try:
                    infos, recu = await asyncio.gather(
                        asyncio.to_thread(solana_tracker, f"/tokens/{mint}"),
                        asyncio.to_thread(coter, SOL, mint, MISE * LAMPORTS))
                    raison = refus_token(infos)
                    quantite = int(recu * (1 - GLISSEMENT))
                    if not raison:
                        retour = net(await asyncio.to_thread(coter, mint, SOL, quantite))
                        if retour < MISE * (1 - ALLER_RETOUR_MAX):
                            raison = "revente trop chère"
                except ErreurApi as e:
                    raison = str(e)
            # D'autres achats ont pu passer pendant les appels réseau.
            raison = raison or self.p.refus_achat(mint)
            if raison:
                print(f"Achat ignoré {mint} ({court(wallet)}) : {raison}", flush=True)
                return
            symbole = (infos.get("token") or {}).get("symbol") or court(mint)
            self.p.acheter(mint, symbole, wallet, quantite)
        await self.dire(f"🟢 <b>Achat fictif de {radar.esc(symbole)}</b> : {MISE} SOL\n"
                        f"Copie de {court(wallet)}, qui a mis {ordre['montant']} "
                        f"(environ {max(retard, 0):.0f} s avant)\n<code>{mint}</code>")

    async def vendre(self, mint, part, raison, trader=None):
        async with self.verrou(mint):
            p = self.p.positions.get(mint)
            if not p or (trader and p["trader"] != trader):
                return
            quantite = p["quantite"] if part > 0.95 else int(p["quantite"] * part)
            if quantite <= 0:
                return
            try:
                recu = net(await asyncio.to_thread(coter, mint, SOL, quantite))
            except ErreurApi as e:
                # Vente du trader non passée : la surveillance réessaiera.
                p["a_vendre"] = max(part, p.get("a_vendre", 0))
                print(f"Vente de {mint} à refaire : {e}", flush=True)
                return
            await self._solder(mint, quantite, recu, raison)

    async def _solder(self, mint, quantite, recu, raison):
        p = self.p.positions[mint]
        p.pop("a_vendre", None)
        symbole, tout = p["symbole"], quantite == p["quantite"]
        gain = self.p.vendre(mint, quantite, recu)
        self.lancer(self.dire(
            f"{'✅' if gain > 0 else '🔴'} <b>Vente fictive de {radar.esc(symbole)}</b>"
            f"{'' if tout else ' (en partie)'} : {gain:+.4f} SOL\n"
            f"Raison : {raison}. Disponible : {self.p.e['solde']:.3f} SOL"))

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
                    await self._solder(mint, p["quantite"], 0.0, "revente impossible, perte totale")
                return
            except ErreurApi:
                return  # panne du service : on ne conclut rien
            p["echecs"] = 0
            evolution = valeur / p["cout"] - 1
            part, raison = 0, ""
            if evolution <= -STOP:
                part, raison = 1, f"stop à {evolution:+.0%}"
            elif time.time() - p["ouvert"] > DUREE_MAX_H * 3600:
                part, raison = 1, f"position ouverte depuis plus de {DUREE_MAX_H:g} h"
            elif p.get("a_vendre"):
                part, raison = p["a_vendre"], "le trader a vendu"
            elif evolution >= OBJECTIF and not p["objectif"]:
                part, raison = 0.5, f"objectif atteint ({evolution:+.0%})"
                p["objectif"] = True
        if part:
            await self.vendre(mint, part, raison)

    async def boucle_positions(self):
        while True:
            for mint in list(self.p.positions):
                await self.surveiller_position(mint)
                await asyncio.sleep(1)  # limite de débit de Jupiter
            await asyncio.sleep(10)

    async def boucle_traders(self):
        while True:
            try:
                liste = await asyncio.to_thread(trouver_traders, self.p.ecartes())
                nouveaux = {t["wallet"] for t in liste}
                if nouveaux != self.traders:
                    self.traders = nouveaux
                    await self.dire("🔎 <b>Traders suivis</b>\n" + (
                        "\n".join(ligne_trader(t) for t in liste) or "Aucun ne passe les filtres."))
            except ErreurApi as e:
                print(f"Classement indisponible : {e}", flush=True)
                await asyncio.sleep(60)
                continue
            await asyncio.sleep(6 * 3600)

    async def boucle_ecoute(self):
        import websockets
        attente = 1
        while True:
            voulus = self.wallets()
            if not voulus:
                await asyncio.sleep(2)
                continue
            try:
                async with websockets.connect(WS_URL, ping_interval=20, max_size=2**23) as ws:
                    await self.ecouter(ws, voulus)
                attente = 1
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
                print(f"Connexion Solana perdue ({type(e).__name__}), reprise dans {attente} s",
                      flush=True)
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
                else:
                    print(f"Abonnement refusé pour {court(ids[m['id']])} : {m.get('error')}",
                          flush=True)
            elif m.get("method") == "logsNotification":
                v = m["params"]["result"]["value"]
                wallet = abonnements.get(m["params"]["subscription"])
                if wallet and not v.get("err"):
                    self.lancer(self.sur_signature(wallet, v["signature"]))

    async def marche(self):
        await self.dire(f"🤖 Copieur en marche, argent <b>fictif</b> : "
                        f"{self.p.e['solde']:.2f} SOL disponibles, {MISE} SOL par achat.")
        await asyncio.gather(self.boucle_traders(), self.boucle_ecoute(), self.boucle_positions())


def ligne_trader(t):
    clos = t["tokens"]["closed"]
    return (f"• <code>{t['wallet']}</code>\n   {t['period']['realized']:+,.0f} $ en 30 jours, "
            f"{t['tokens']['profitable'] / clos:.0%} de réussite sur {clos} tokens").replace(",", " ")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "marche"
    try:
        if mode == "traders":
            for t in trouver_traders():
                print(ligne_trader(t))
        elif mode == "bilan":
            print(Portefeuille().bilan())
        elif mode == "test":
            radar.envoyer("✅ Le copieur peut vous écrire. Argent fictif seulement.")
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
