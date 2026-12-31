"""Achète les coins d'une équipe qui en lance un presque chaque lundi et chaque jeudi, toujours de la même façon.

Elle les crée avec un outil public, en laissant toujours le même gros pourboire pour passer devant tout le monde. Certains
jours, elle fait un ou plusieurs essais avant le bon, et les abandonne vite : le prix monte, puis tombe à zéro d'un seul coup.
Mais un coin encore debout au bout de douze minutes est le bon. Il monte presque toujours jusqu'au grand marché, en une
demi-heure ou en une nuit. On le revend juste avant : une fois là-bas, il s'effondre souvent."""
import asyncio
import base64
import time

import copieur as c

OUTIL = "uxtoRPdPjRekYmxs1uUqVRZWh38iqonc9KgPuZXPeSY"  # reçoit les frais de l'outil, à chaque coin créé
RELAIS = "moon"          # début des adresses qui reçoivent les pourboires
POURBOIRE = 0.045        # SOL : l'équipe en laisse 0,05, et presque tous les autres 0,003

OFFRE = 10 ** 15         # unités d'un coin de cette plateforme : un milliard, à six décimales
NEUF = 28                # SOL : ce que vaut un coin entier à sa naissance

ATTENTE = 12 * 60        # secondes après la naissance : tous les essais abandonnés étaient tombés avant dix minutes
FIN = 90 * 60            # secondes après la naissance : on n'achète plus
DEBOUT = 4 * NEUF        # valeur d'un coin que l'équipe a vraiment lancé
PLAFOND = 9 * NEUF       # au-delà, il ne reste plus assez à gagner
CIBLE = 364              # SOL : à cette valeur, on revend. Il passe sur le grand marché à 411
PLANCHER = 3 * NEUF      # s'il retombe là, l'équipe l'a laissé tomber
DUREE = 18 * 3600        # secondes après l'achat : il ne montera sans doute plus

PAUSE_OUTIL = 60         # secondes entre deux regards sur l'outil
PAR_TOUR = 10            # et ce qu'on lit à chaque fois, au plus : il crée trois coins par minute, parfois dix
PAUSE_LECTURE = 3        # l'essentiel de ce que Solana nous accorde reste là pour voir les trades
PAUSE_COINS = 5          # secondes entre deux regards sur les coins de l'équipe
PAUSE_ACHAT = 60         # et entre deux essais d'achat, si le premier n'a pas été possible


def naissance(tx):
    """(coin, réserve de la plateforme), si cette transaction de l'outil est la naissance d'un coin de l'équipe."""
    comptes, meta = tx["transaction"]["message"]["accountKeys"], tx["meta"]
    pourboire = sum(apres - avant for compte, avant, apres in zip(comptes, meta["preBalances"], meta["postBalances"])
                    if compte["pubkey"].startswith(RELAIS))
    if pourboire < POURBOIRE * c.LAMPORTS or meta.get("preTokenBalances"):
        return None
    signent = {compte["pubkey"] for compte in comptes if compte["signer"]}  # la réserve, elle, ne signe pas
    return next(((b["mint"], b["owner"]) for b in meta.get("postTokenBalances") or [] if b["owner"] not in signent), None)


def sortir(valeur, age=0):
    """Raison de revendre un de ces coins, ou "" s'il faut encore attendre."""
    if valeur >= CIBLE:
        return f"le coin vaut {CIBLE} SOL, juste avant le grand marché, où ils s'effondrent souvent"
    if valeur < PLANCHER:
        return "l'équipe a laissé tomber ce coin"
    return f"toujours pas arrivé au grand marché après {DUREE // 3600} heures" if age > DUREE else ""


class Guetteur:
    def __init__(self, bot):
        self.bot = bot
        self.lues = {}    # {transaction de l'outil déjà lue : son heure}
        self.essais = {}  # {coin : heure du dernier essai d'achat}

    @property
    def coins(self):
        """{coin de l'équipe : [réserve, heure de naissance]}, gardés avec les comptes du bot en cas de redémarrage."""
        return self.bot.p.e.setdefault("lancements", {})

    async def boucle_naissances(self):
        while True:
            try:
                if OUTIL in self.bot.traders:
                    await self.chercher()
            except c.ErreurApi as e:
                print(f"Lancements pas encore lus : {e}", flush=True)
            await asyncio.sleep(PAUSE_OUTIL)

    async def chercher(self):
        """Lit ce que l'outil vient de faire, en commençant par la fin, et note les coins de l'équipe."""
        liste = await asyncio.to_thread(
            c.rpc, "getSignaturesForAddress", OUTIL, {"limit": 100, "commitment": "confirmed"}, patience=())
        nouvelles = [s for s in liste if not s.get("err") and s["signature"] not in self.lues
                     and time.time() - (s.get("blockTime") or time.time()) < FIN]
        for s in nouvelles[:PAR_TOUR]:
            try:
                tx = await asyncio.to_thread(c.lire_transaction, s["signature"], s["slot"])
            except c.ErreurApi:
                continue  # on la relira au prochain tour
            self.lues[s["signature"]] = time.time()
            if trouve := naissance(tx):
                mint, reserve = trouve
                print(f"Coin de l'équipe : {mint}", flush=True)
                self.coins[mint] = [reserve, tx.get("blockTime") or time.time()]
                self.bot.p.sauver()
            await asyncio.sleep(PAUSE_LECTURE)
        self.lues = {x: heure for x, heure in self.lues.items() if time.time() - heure < 2 * FIN}

    async def boucle_coins(self):
        while True:
            try:
                await self.regarder()
            except c.ErreurApi as e:
                print(f"Coins de l'équipe pas lus : {e}", flush=True)
            await asyncio.sleep(PAUSE_COINS)

    async def regarder(self):
        """Achète les coins encore debout, et revend ceux qu'on a. Une seule question pour tous."""
        for mint, (_, ne) in list(self.coins.items()):
            if self.fini(mint, ne):
                del self.coins[mint]
        coins = [(mint, reserve, ne) for mint, (reserve, ne) in self.coins.items() if time.time() - ne > ATTENTE]
        if not coins:
            return
        r = await asyncio.to_thread(c.rpc, "getMultipleAccounts", [reserve for _, reserve, _ in coins], {
            "encoding": "base64", "commitment": "confirmed", "dataSlice": {"offset": 8, "length": 16}}, delai=4)
        for (mint, _, ne), etat in zip(coins, r["value"]):
            if not etat:
                continue  # ce serveur ne connaît pas encore ce coin
            donnees = base64.b64decode(etat["data"][0])
            tokens, sol = (int.from_bytes(donnees[i:i + 8], "little") for i in (0, 8))
            if tokens:
                valeur = sol / tokens * OFFRE / c.LAMPORTS
                raison = sortir(valeur)
            else:  # sa réserve vient d'être vidée
                valeur, raison = 0, "il vient de passer sur le grand marché, où ces coins s'effondrent souvent"
            tenues = self.bot.p.tenues(mint, OUTIL)
            for cle in tenues if raison else ():
                await self.bot.revendre(cle, raison)
            if not tenues and DEBOUT <= valeur <= PLAFOND and time.time() - self.essais.get(mint, 0) > PAUSE_ACHAT:
                self.essais[mint] = time.time()
                await self.bot.copier_achat(OUTIL, {
                    "mint": mint, "prix": valeur / OFFRE, "en_usd": False, "valeur": valeur, "montant": f"{valeur:.0f} SOL",
                    "quantite": 1, "garde": 1}, ne)

    def fini(self, mint, ne):
        """Faut-il cesser de suivre ce coin ? On ne l'achète jamais deux fois."""
        return not self.bot.p.tenues(mint, OUTIL) and (
            f"{mint}:{OUTIL}" in self.bot.p.e["deja"] or time.time() - ne > FIN)
