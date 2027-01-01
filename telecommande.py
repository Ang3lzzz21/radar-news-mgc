"""Commandes envoyées au bot sur Telegram : bilan, traders suivis, et tout ce qui touche au vrai argent.

Le bot n'obéit qu'à la conversation privée de son propriétaire, et jamais à un vieux message.
"""
import asyncio
import re
import time
import traceback

import argent
import copieur as c
import preuves
import radar

COMMANDES = {
    "bilan": "gains et pertes",
    "traders": "qui je copie",
    "argent": "mettre du vrai argent, ou voir où il en est",
    "stop": "ne plus acheter avec le vrai argent",
    "vendre": "revendre tout de suite les coins achetés en vrai",
    "retirer": "récupérer tout l'argent",
    "aide": "la liste des commandes",
}
TROP_VIEUX = 600          # secondes : un « OUI » oublié ne doit rien déclencher plus tard
ESSAI_RETRAIT = 0.02      # SOL envoyés d'abord, pour vérifier l'adresse
DELAI_RETRAIT = 24 * 3600  # temps laissé pour confirmer


class Telecommande:
    def __init__(self, bot):
        self.bot, self.p, self.reel = bot, bot.p, bot.p.e["reel"]
        self.retrait = {}  # {"heure", "adresse" une fois donnée, "essaye" une fois l'essai envoyé}
        self.panne = self.occupee = False

    # ------------------------------------------------------------ réception

    def telegram(self, methode, delai=20, **corps):
        token, _ = radar.secrets_telegram()
        return c.http_json(f"https://api.telegram.org/bot{token}/{methode}", corps=corps, delai=delai)["result"]

    async def ecouter(self):
        """Attend les messages. Telegram garde la question ouverte : la réponse arrive tout de suite."""
        _, proprietaire = radar.secrets_telegram()
        if radar.probleme_secrets() or proprietaire.startswith("-"):  # pas réglé, ou un groupe
            await asyncio.Event().wait()
        try:
            await asyncio.to_thread(self.telegram, "setMyCommands", commands=[
                {"command": nom, "description": texte} for nom, texte in COMMANDES.items()])
        except c.ErreurApi as e:
            print(f"Menu Telegram : {e}", flush=True)
        while True:
            try:
                recus = await asyncio.to_thread(self.telegram, "getUpdates", 70, timeout=50,
                                                offset=self.p.e.get("lu", 0), allowed_updates=["message"])
                self.panne = False
            except c.ErreurApi as e:
                if not self.panne:  # une seule ligne par panne
                    print(f"Messages Telegram illisibles : {e}", flush=True)
                self.panne = True
                await asyncio.sleep(10)
                continue
            for recu in recus:
                # Noté avant d'obéir : après un redémarrage, un ordre n'est jamais exécuté deux fois.
                self.p.e["lu"] = recu["update_id"] + 1
                self.p.sauver()
                m = recu.get("message") or {}
                ids = {str((m.get(k) or {}).get("id")) for k in ("chat", "from")}
                if ids == {proprietaire} and time.time() - m.get("date", 0) < TROP_VIEUX:
                    self.occupee = True
                    try:
                        await self.repondre(m.get("text") or "")
                    except Exception as e:  # une commande qui échoue ne doit pas rendre le bot sourd
                        traceback.print_exc()
                        await self.bot.dire("❌ Je n'ai pas pu le faire. Réessaie dans un instant.\n"
                                            f"Raison : {radar.esc(str(e) or type(e).__name__)}")
                    finally:
                        self.occupee = False

    async def repondre(self, texte):
        texte = texte.strip()
        mot, _, suite = texte.partition(" ")
        mot = mot.lower().lstrip("/").partition("@")[0]
        if time.time() - self.retrait.get("heure", 0) > DELAI_RETRAIT:
            self.retrait = {}
        if re.fullmatch(r"oui[\s!.]*", texte.lower()):
            await self.oui()
        elif mot in COMMANDES and (texte.startswith("/") or not suite):  # « Vendre quand ? » n'est pas un ordre
            self.retrait = {}  # un « OUI » ne doit plus confirmer un retrait abandonné
            await getattr(self, mot)(suite.strip())
        elif self.retrait and not texte.startswith("/"):  # il vient d'envoyer /retirer : c'est l'adresse
            await self.retirer(texte)
        else:
            await self.aide()

    # ------------------------------------------------------------ informations

    async def aide(self, _=""):
        await self.bot.dire("🤖 <b>Tu peux m'écrire :</b>\n" + "\n".join(
            f"/{nom} : {texte}" for nom, texte in COMMANDES.items()))

    async def bilan(self, _):
        await self.bot.dire(self.bot.bilan())

    async def traders(self, _):
        await self.bot.dire(self.bot.annonce_traders())

    async def en_dollars(self, sol):
        try:
            return f"{sol:.3g} SOL (environ {sol * await self.bot.prix_sol():.0f} $)"
        except c.ErreurApi:
            return f"{sol:.3g} SOL"

    # ------------------------------------------------------------ mettre de l'argent

    def prouves(self):
        """Ceux qu'il copierait avec du vrai argent."""
        return [w for w in sorted(self.bot.traders) if self.p.approuve(w)] + (
            [c.CARNET] if self.bot.preuves and self.bot.preuves.reussi() else [])

    def minimum(self):
        return c.DEPOT_CARNET if self.prouves() == [c.CARNET] else c.DEPOT_MIN

    def assez(self):
        return self.p.argent_reel()[0] >= 0.9 * self.minimum()  # son application a pu garder des frais au passage

    async def argent(self, _=""):
        if not c.SUR_SERVEUR:
            await self.bot.dire("Le vrai argent ne marche que sur le petit serveur.")
            return
        if self.reel["etat"] in ("eteint", "attente") and not self.reel["lamports"] and not self.prouves():
            await self.bot.dire(
                "⏳ <b>Pas encore : garde ton argent.</b>\n"
                "Aucun trader n'a prouvé qu'on gagne en le copiant. Je les essaie avec de l'argent fictif : il leur faut "
                f"au moins {c.COPIES_REEL} copies, et {c.CHANCE_REEL:.0%} de chances d'être vraiment bon.\n"
                f"Les 🧪, trouvés sur tout le marché, sont jugés ensemble : {preuves.ESSAI} copies au moins, sur "
                f"{preuves.JOURS_ESSAI} jours, et {preuves.GAIN_ESSAI:+.0%} par copie en moyenne.\n"
                "Je t'écris dès que c'est bon.")
            return
        if not self.bot.wallet:
            self.bot.wallet = await asyncio.to_thread(argent.Wallet, c.CLE)
        if self.reel["etat"] == "eteint":
            self.reel["etat"] = "attente"
            self.p.sauver()
        if self.reel["etat"] == "attente" and self.assez():
            await self.essayer()
        elif self.reel["etat"] == "attente":
            await self.bot.dire(
                "💰 <b>Mettre du vrai argent</b>\n"
                "Envoie des SOL à cette adresse, sur le réseau Solana. Appuie dessus pour la copier :\n"
                f"<code>{self.bot.wallet.adresse}</code>\n\n"
                f"Il en faut au moins {await self.en_dollars(self.minimum())}. N'envoie que ce que tu acceptes de "
                "perdre en entier : sur fomo, neuf wallets sur dix perdent de l'argent.\n"
                "Je t'écris dès que je les reçois, et je n'achète rien sans ton OUI.")
        elif self.reel["etat"] == "pret":
            await self.demander()
        else:
            await self.bot.dire(
                self.bot.bilan_reel() + "\n\n"
                + ("Je copie avec ton argent. /stop pour arrêter d'acheter."
                   if self.reel["etat"] == "actif" else "Je n'achète plus. Écris <b>OUI</b> pour reprendre.")
                + f"\nPour en ajouter, envoie des SOL ici :\n<code>{self.bot.wallet.adresse}</code>")

    async def recu(self, sol):
        """Appelée quand de l'argent vient d'arriver sur le wallet."""
        if self.reel["etat"] != "attente":
            await self.bot.dire(f"💰 <b>{sol:.3g} SOL de plus reçus.</b> " + (
                "Écris <b>OUI</b> pour que je m'en serve." if self.reel["etat"] == "pause"
                else "Je m'en servirai pour les prochains achats."))
        elif not self.assez():
            await self.bot.dire(f"💰 {sol:.3g} SOL reçus, mais il en faut au moins {self.minimum():g} en tout pour commencer. "
                                "Envoie le reste à la même adresse.")
        else:
            await self.essayer()

    async def essayer(self):
        """Un petit aller-retour en vrai, pour vérifier toute la chaîne avant le premier achat."""
        if self.bot.ordres:  # déjà en cours
            return
        self.bot.ordres += 1  # pendant l'essai, un écart de solde n'est pas un dépôt
        try:
            avant, quantite, passe = self.reel["lamports"], c.ESSAI_REEL * c.LAMPORTS, None
            await self.bot.dire(f"💰 <b>J'ai bien {await self.en_dollars(avant / c.LAMPORTS)}.</b> "
                                "Je fais un petit échange d'essai…")
            for entree, sortie in ((c.SOL, c.USDC), (c.USDC, c.SOL)):
                ordre = await asyncio.to_thread(argent.commander_suivi, self.bot.wallet, entree, sortie, quantite,
                                                **argent.plafond(c.ESSAI_REEL))
                passe = await self.bot.ordre_reel(c.USDC, ordre, sens="essai")
                if not passe:
                    break
                quantite = abs(passe[1])
        except c.ErreurApi as e:
            print(f"Essai : {e}", flush=True)
            passe = None
        finally:
            self.bot.ordres -= 1
        if not passe:
            await self.bot.dire("❌ L'échange d'essai n'est pas passé, donc je n'achète rien. Ton argent est toujours là. "
                                "Écris /argent pour réessayer.")
            return
        self.reel["etat"], self.reel["essai"] = "pret", (avant - self.reel["lamports"]) / c.LAMPORTS
        self.p.sauver()
        await self.demander()

    async def demander(self):
        libre, _ = self.p.argent_reel()
        carnet = "" if c.CARNET not in self.prouves() else (
            f"Pour les 🧪, ce sera {await self.en_dollars(mise)}. " if (mise := self.p.mise_carnet()) else
            f"C'est trop peu pour copier les 🧪 : il leur faut {c.DEPOT_CARNET:g} SOL en tout. ")
        await self.bot.dire(
            f"✅ <b>L'essai a marché</b> (il a coûté {self.reel.get('essai', 0):.4f} SOL).\n"
            f"Tu as {await self.en_dollars(libre)}. Je mettrai de {await self.en_dollars(self.p.mise_reelle(c.PREMIER))} à "
            f"{await self.en_dollars(self.p.mise_reelle(c.PREMIER + c.DEUXIEME))} par coin, selon le risque. {carnet}"
            "J'arrête d'acheter si ton argent perd un tiers depuis son plus haut.\n\n"
            "Pour que je commence, écris <b>OUI</b>.\n\n"
            "/stop arrête les achats, /retirer te rend ton argent.\n"
            "⚠️ Avant de supprimer le serveur, fais /retirer : sinon cet argent est perdu.")

    async def oui(self):
        if self.retrait.get("essaye"):
            await self.tout_rendre()
        elif self.retrait:
            await self.bot.dire("J'attends l'adresse de ton wallet Solana. Utilise le bouton Copier, puis colle-la ici.")
        elif self.reel["etat"] in ("pret", "pause"):
            self.reel["etat"], self.reel["base"] = "actif", self.bot.total_reel()
            self.p.sauver()
            noms = ", ".join(radar.esc(self.p.nom(w)) for w in self.prouves())
            await self.bot.dire("🚀 <b>C'est parti, avec ton argent.</b>\n" + (
                f"Je copie en vrai : {noms}." if noms else
                "Aucun trader n'a encore réussi son essai : j'attends le premier avant d'acheter en vrai.")
                + "\nTu reçois un message à chaque achat et à chaque vente. /stop pour arrêter.")
        elif self.reel["etat"] == "eteint":
            await self.aide()
        else:
            await self.argent()

    # ------------------------------------------------------------ arrêter et récupérer

    def coins_reels(self):
        return [m for m, p in self.p.positions.items() if p["reel"]]

    async def stop(self, _=""):
        if self.reel["etat"] != "actif":
            await self.bot.dire("Je n'achète rien avec du vrai argent en ce moment.")
            return
        self.reel["etat"] = "pause"
        self.p.sauver()
        n = len(self.coins_reels())
        await self.bot.dire("⏸ <b>Je n'achète plus avec ton argent.</b>\n" + (
            f"Coins encore en cours : {n}. Je les revends quand leur trader vend, ou tout de suite avec /vendre.\n"
            if n else "") + "Écris <b>OUI</b> pour reprendre, ou /retirer pour récupérer ton argent.")

    async def vendre(self, _=""):
        coins = self.coins_reels()
        if not coins:
            await self.bot.dire("Je n'ai aucun coin acheté en vrai.")
        elif not await self.tout_vendre(coins):
            await self.bot.dire("⚠️ Tout n'est pas encore vendu. Je continue d'essayer.")

    async def tout_vendre(self, coins):
        """Vrai si tout est vendu. Sinon, la surveillance réessaie toute seule."""
        for mint in coins:
            async with self.bot.verrou(mint):
                if mint in self.p.positions:
                    self.p.positions[mint]["gardes"] = {self.p.positions[mint]["trader"]: 0.0}  # comme s'il avait tout vendu
                    self.p.sauver()
                    await self.bot.suivre_vente(mint, "tu me l'as demandé")
        return not self.coins_reels()

    async def retirer(self, adresse=""):
        adresse = adresse.removeprefix("solana:")
        if not self.bot.wallet or not (self.reel["lamports"] or self.coins_reels()):
            await self.bot.dire("Il n'y a pas d'argent à récupérer.")
            return
        if not adresse:
            self.retrait = {"heure": time.time()}
            await self.bot.dire("💸 <b>Où veux-tu recevoir ton argent ?</b>\n"
                                "Envoie-moi l'adresse de ton wallet Solana. Dans ton application, elle est derrière le bouton "
                                "Recevoir (ou Déposer), puis SOL, réseau Solana. Utilise le bouton Copier.")
            return
        try:
            argent.de_b58(adresse)
        except ValueError:
            await self.bot.dire("Ce n'est pas une adresse Solana complète. Utilise le bouton Copier, puis colle-la ici.")
            return
        compte = (await asyncio.to_thread(c.rpc, "getAccountInfo", adresse, {"encoding": "base64"}))["value"]
        if adresse == self.bot.wallet.adresse or (compte and compte["owner"] != argent.SYSTEME):
            await self.bot.dire("Ce n'est pas l'adresse de ton wallet : l'argent y serait bloqué. Vérifie-la.")
            return
        self.retrait = {"heure": time.time(), "adresse": adresse}
        if self.reel["lamports"] > 3 * ESSAI_RETRAIT * c.LAMPORTS:
            await self.virer(argent.virer, adresse, int(ESSAI_RETRAIT * c.LAMPORTS))
            essai = (f"✅ J'ai envoyé {ESSAI_RETRAIT:g} SOL à <code>{adresse}</code>, pour vérifier.\n"
                     "Regarde dans ton application si tu les as bien reçus. ")
        else:
            essai = f"Je vais tout envoyer à <code>{adresse}</code>. Vérifie bien cette adresse. "
        self.retrait["essaye"] = True
        await self.bot.dire(essai + "Si c'est bon, écris <b>OUI</b> : je revends mes coins et je t'envoie tout.\n"
                                    "Sinon, n'écris pas OUI et recommence avec /retirer.")

    async def virer(self, action, *arguments):
        """Un envoi hors échange : le solde change, mais ce n'est ni un gain ni une perte."""
        self.bot.ordres += 1
        try:
            signature = await asyncio.to_thread(action, self.bot.wallet, *arguments)
            sol, _ = await self.bot.constater(signature)
        finally:
            self.bot.ordres -= 1
        for cle in ("depose", "base"):
            self.reel[cle] = max(0.0, self.reel[cle] + sol)
        self.p.sauver()
        return -sol

    async def tout_rendre(self):
        adresse, self.retrait = self.retrait["adresse"], {}
        self.reel["etat"] = "pause"
        self.p.sauver()
        await self.bot.dire("💸 Je revends mes coins, puis je t'envoie tout…")
        while self.bot.ordres:  # un dernier achat est peut-être en route
            await asyncio.sleep(1)
        for _ in range(4):
            if await self.tout_vendre(self.coins_reels()):
                break
            await asyncio.sleep(5)
        await self.bot.recuperer_cautions()
        restent = len(self.coins_reels())
        # S'il reste un coin à revendre, on garde de quoi payer les frais de sa vente.
        envoye = await self.virer(argent.tout_envoyer, adresse, c.RESERVE if restent else 0)
        if not restent:
            self.reel.update(etat="attente", depose=0.0, base=0.0)
        self.p.sauver()
        await self.bot.dire(f"✅ <b>{envoye:.4g} SOL envoyés</b> à <code>{adresse}</code>." + (
            f"\n⚠️ Je n'arrive pas à revendre {restent} coin(s). Je continue d'essayer : refais /retirer plus tard."
            if restent else " Il ne reste rien ici. /argent pour recommencer un jour."))
