"""Copie en direct, avec de l'argent fictif à part, les personnes que le carnet du marché vient de trouver.

`carnet.py` note en continu tous les wallets de pump.fun, et refait sans cesse la liste de ceux dont la dernière semaine
est très difficile à expliquer par la chance. Leurs bons jours durent peu : une liste vieille d'un jour ou deux rapporte
déjà deux fois moins. On copie donc leur premier achat de chaque coin en quelques secondes, et on revend comme eux.

Seuls les wallets tout neufs sont copiés. Sur trente jours relus dans les archives, ils ont rapporté 12 % par copie, et les
anciens presque rien : ceux qui gagnent vraiment changent souvent de wallet, alors qu'un vieux wallet qui vient de passer
une bonne semaine a surtout eu de la chance. Pour les reconnaître d'un wallet à l'autre, on cherche qui les a payés.

Ces essais ont leur propre argent et leurs propres chiffres. Quand ils ont assez gagné, et si l'utilisateur a mis du vrai
argent, chaque copie fictive devient aussi un vrai achat, et c'est elle qui dit quand revendre."""
import asyncio
import base64
import collections
import itertools
import json
import sqlite3
import sys
import time

import carnet
import chercheur
import copieur as c

DEPART = 10.0            # SOL fictifs
MISE = 0.1               # SOL par copie
PERTE = 4                # mises : quelqu'un qui nous en a fait perdre autant n'est plus copié. C'est qu'il a changé, ou
#                          qu'il sait qu'on le copie, et qu'il nous vend ses coins
PAUSE = 0.8              # secondes entre deux regards : Solana accepte quarante de ces questions en dix secondes, et le bot
#                          en pose déjà vingt
COMPTES = 100            # comptes par question
COPIES = 20              # dont ceux de tant de copies, au plus : trois chacune
AUTRES = 20              # et de tant de wallets qui ne peuvent rien acheter pour l'instant, au moins
VIDES = 10               # dont tant de poches vides
POCHES = {carnet.SOL: 1, carnet.DOLLAR: 20}  # un trader sur six environ paie avec des SOL « emballés » ou des dollars, gardés
#                          dans un compte à part : son wallet n'en montre rien. Voici ce que vaut leur plus petite unité, en
#                          lamports (pour 50 $ par SOL : il s'agit seulement de voir qu'il a payé)
ASSOCIES = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"  # le programme de Solana qui range les tokens de chacun…
TOKENS = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"     # … et celui de ces tokens
ORDRE = 1.5              # secondes : le temps qu'un vrai ordre passe
ESSAI, JOURS_ESSAI, GAIN_ESSAI = 30, 3, 0.05  # copies fictives finies, jours différents, et gain moyen d'une copie : il faut
#                          les trois pour les copier aussi avec du vrai argent
LISTES = 4               # listes de transactions demandées en dix secondes, au plus : les autres sont pour les traders du bot
ESSAIS = 0, 0.6, 1.2, 2.5  # secondes avant chaque recherche de la transaction d'un wallet qui vient de payer
PATIENCE, SUIVANT = 12, 0.5  # secondes : quand trop de wallets achètent à la fois, chacun attend son tour, et pas plus
RECHERCHES = 3           # à la fois pour un même wallet, au plus : celui qui paie sans arrêt ne prend pas la place des autres
RETARD_MAX = 25          # secondes après l'achat du trader : c'est trop tard
MORT = 0.05              # une copie qui ne vaut plus que cette part de sa mise est perdue
DUREE_MAX = 3 * 86400    # secondes : au-delà, on revend même s'il garde
LISTE_MAX = 3 * 86400    # secondes : une liste plus vieille ne vaut plus grand-chose
DEBUT, FIN = 8, 253      # la partie des comptes de Solana qui nous sert
GARDEES = 30 * 86400     # secondes pendant lesquelles on garde les résultats
NEUF = 8 * 86400         # secondes : au-delà, un wallet n'est plus neuf…
VIEILLES = 50            # … s'il avait déjà fait tant de transactions
PAGE, PAGES = 1000, 12   # transactions par liste, et listes lues pour connaître le début d'un wallet
REPERE = 6 * 3600        # secondes pendant lesquelles on garde le même repère d'il y a huit jours
GUICHET = 86400          # secondes : un compte qui remplit une liste en si peu de temps est à une plateforme, ou à un robot
ROBOT = GUICHET / 2      # et un wallet qui achète : là aussi, on ne le suivra pas
RECENT = 15 * 86400      # secondes : un virement plus ancien ne dit plus à qui est un wallet
PREMIERES = 4            # transactions où l'on cherche le premier virement, au plus
ENVOI = 0.05             # SOL : un plus petit virement non plus
NIVEAUX = 3              # on cherche qui a payé un wallet, puis qui a payé ce compte-là, et ainsi de suite
DEBUTS = 10_000          # wallets dont on retient le début, au moins
DERNIERES = 40           # transactions d'un wallet suivi où l'on cherche à qui il a passé son argent, au plus
ECHANGES = 3, 20         # et parmi elles, échanges : trois d'abord, pour retrouver vite le wallet du moment, puis vingt, car
#                          certains paient leur prochain wallet bien avant d'avoir tout revendu
CHAINE = 2 * 86400       # secondes : inutile de remonter plus loin
MANQUES = ("transaction introuvable", "transaction illisible", "trop d'achats en même temps", "trop tard",
           "prix introuvable")


def payeur(tx, compte):
    """Qui envoie des SOL à ce compte dans cette transaction ? Personne si des tokens bougent aussi, ou si plusieurs paient."""
    meta = (tx or {}).get("meta")
    if not meta or meta["err"] or any(
            avant != apres for comptes in soldes(tx).values() for avant, apres in comptes.values()):
        return ""
    bouge = {k["pubkey"]: (apres - avant) / c.LAMPORTS for k, avant, apres in zip(
        tx["transaction"]["message"]["accountKeys"], meta["preBalances"], meta["postBalances"])}
    bouge[next(iter(bouge))] += meta["fee"] / c.LAMPORTS  # le premier compte a aussi payé les frais
    donneurs = [k for k, x in bouge.items() if x <= -ENVOI]
    return donneurs[0] if len(donneurs) == 1 and bouge.get(compte, 0) >= ENVOI else ""


def signe(tx, wallet):
    """Est-ce lui qui a fait cette transaction ?"""
    return any(k["pubkey"] == wallet and k["signer"] for k in tx["transaction"]["message"]["accountKeys"])


def soldes(tx):
    """Une transaction de Solana, rangée comme celles du carnet : {token : {propriétaire : [avant, après]}}."""
    ranges = {}
    for i, moment in enumerate(("preTokenBalances", "postTokenBalances")):
        for b in tx["meta"].get(moment) or []:
            x = ranges.setdefault(b["mint"], {}).setdefault(b.get("owner"), [0, 0])
            x[i] += int(b["uiTokenAmount"]["amount"])
    return ranges


def ses_comptes(tx, mint, qui):
    """Les comptes où cette personne garde ce token."""
    cles = tx["transaction"]["message"]["accountKeys"]
    return [cles[b["accountIndex"]]["pubkey"] for b in tx["meta"].get("postTokenBalances") or []
            if b["mint"] == mint and b.get("owner") == qui]


def lire_achat(tx, wallet):
    """Ce que ce wallet vient d'acheter sur pump.fun, si c'est son premier achat de ce coin et que le bot peut le copier."""
    if (tx.get("meta") or {}).get("err"):
        return None
    ranges = soldes(tx)
    for mint, comptes in ranges.items():
        avant, apres = comptes.get(wallet, (0, 0))
        if mint in carnet.MONNAIES or apres <= avant or avant > (apres - avant) / 2:
            continue
        marche = carnet.lire_marche(ranges, mint, carnet.courbe(mint), lambda: carnet.bassin(mint))
        if not marche:
            continue
        quel, prix, liquidite, sol, ecart, lui, invisible = marche
        if quel == carnet.BASSIN and invisible > carnet.INVISIBLE / 2:
            prix *= 1 + carnet.INVISIBLE / liquidite
        if ecart >= 0 or sol * min(1, (apres - avant) / -ecart) < carnet.ENTREE:
            continue
        if not carnet.LIQUIDITE[0] <= liquidite <= carnet.LIQUIDITE[1] or prix * carnet.OFFRE > carnet.CAP:
            continue
        return {"mint": mint, "prix": prix, "marche": quel, "garde": apres, "compte": ses_comptes(tx, mint, wallet)[0],
                # La courbe garde les deux côtés du marché. Le grand marché a un compte pour chacun.
                "coffres": [lui] if quel == carnet.COURBE else [ses_comptes(tx, m, lui)[0] for m in (mint, carnet.SOL)]}
    return None


def octets(etat, debut, fin):
    """Ces octets d'un compte, que l'on a lu à partir du huitième."""
    return base64.b64decode(etat["data"][0])[debut - DEBUT:fin - DEBUT] if etat else b""


def nombre(etat, place, signe=False):
    return int.from_bytes(octets(etat, place, place + 8), "little", signed=signe)


def reserves(p, etats):
    """(unités du coin, SOL) dans le marché de cette copie. Le grand marché y ajoute une réserve invisible."""
    if p["marche"] == carnet.COURBE:
        return nombre(etats[0], 8), nombre(etats[0], 16) / c.LAMPORTS
    return nombre(etats[0], 64), (nombre(etats[1], 64) + p["invisible"]) / c.LAMPORTS


def tokens_recus(mise, unites, sol):
    net = mise * (1 - c.FRAIS_POOL)
    return unites * net / (sol + net)


def sol_recus(quantite, unites, sol):
    return max(0.0, sol * quantite / (unites + quantite) * (1 - c.FRAIS_POOL) - c.FRAIS_ORDRE) if unites else 0.0


class Preuves:
    def __init__(self, bot):
        self.bot, self.dossier = bot, c.ETAT.parent
        self.fichier, self.liste, self.lue = self.dossier / "preuves.json", self.dossier / "bons.json", 0
        try:
            self.e = json.loads(self.fichier.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.e = {"depuis": time.time(), "solde": DEPART, "positions": {}, "copies": [], "deja": {}, "refus": {}}
        self.registre = self.dossier / "debuts.txt"  # une ligne par compte : le premier qui l'a payé, et depuis quand il sert
        self.debuts = {}
        self.lire_registre()
        self.bons = {}     # {wallet suivi : (t, un wallet de cette personne)}
        self.suivis = []   # ceux que le carnet nous a donnés, la meilleure personne d'abord
        self.a_chercher = []  # wallets actifs dont on ne sait pas encore qui les a payés
        self.remontes = {}  # {wallet suivi dont on a lu les derniers virements : sa dernière transaction à ce moment-là}
        self.bouges = set()  # ceux qui ont dépensé quelque chose depuis, et qu'il faut relire
        self.profonds = set()  # ceux dont on a lu bien plus que les derniers
        self.heure = 0     # de la liste
        self.lamports = {}  # {wallet ou poche : (bloc, ce qu'il avait)}
        self.poches, self.maitres = {}, {}  # {wallet : ses poches}, et {poche : (wallet, ce que vaut une unité)}
        self.tour = 0      # par quel wallet commence la prochaine question
        self.bloc = 0, 0   # (heure, bloc) de la dernière réponse prise en compte
        self.listes = []   # heures des dernières listes demandées
        self.cherches = collections.Counter()  # {wallet : combien de recherches en cours}
        self.lues = {}     # {transaction déjà lue : son heure}
        self.en_cours = set()  # copies qu'on est en train d'acheter ou de vendre
        self.rates = 0     # débuts que Solana n'a pas voulu donner
        self.huit_jours = 0, ""  # (heure où on l'a cherchée, une transaction quelconque d'il y a huit jours)

    def sauver(self):
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.e, indent=1), encoding="utf-8")
        tmp.replace(self.fichier)

    def refuser(self, raison):
        self.e["refus"][raison] = self.e["refus"].get(raison, 0) + 1

    # ------------------------------------------------ qui suivre

    async def boucle_carnet(self):
        """Garde le carnet en marche, sur le serveur seulement. S'il y en a déjà un, lancé avant une mise à jour du bot, le
        nouveau s'arrête tout de suite."""
        while True:
            if c.SUR_SERVEUR and carnet.DEPART.exists():
                p = await asyncio.create_subprocess_exec(
                    sys.executable, "-u", str(c.DOSSIER / "carnet.py"), str(self.dossier))
                await p.wait()
            await asyncio.sleep(600)

    def relire(self):
        """La dernière liste du carnet, avec les wallets que ces personnes ont ouverts depuis."""
        try:
            date = self.liste.stat().st_mtime
            if date != self.lue:
                liste = json.loads(self.liste.read_text(encoding="utf-8"))
                self.lue, self.heure = date, liste["heure"]
                # Le dernier wallet de chacun d'abord, puis l'avant-dernier : le prochain a sans doute été payé par eux.
                self.bons = {x[3][i]: (x[0], x[3][0]) for i in range(max(len(x[3]) for x in liste["personnes"] or [[0] * 4]))
                             for x in liste["personnes"] if i < len(x[3])}
                self.suivis, self.a_chercher = [*self.bons], liste["a_chercher"]
                payes = collections.Counter(qui for qui, _ in self.debuts.values())
                for compte, (qui, depuis) in self.debuts.items():
                    if qui in self.bons and depuis >= 0 and payes[qui] <= carnet.PAYES_MAX:
                        self.bons.setdefault(compte, self.bons[qui])
                self.remontes = {w: x for w, x in self.remontes.items() if w in self.bons}
                self.profonds &= self.bons.keys()
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if time.time() - self.heure > LISTE_MAX:
            self.bons = {}

    # ------------------------------------------------ depuis quand leurs wallets servent, et qui les a payés

    def lire_registre(self):
        try:
            lignes = [ligne.split(" ") for ligne in self.registre.read_text(encoding="utf-8").splitlines()]
        except OSError:
            return
        self.debuts = {x[0]: (x[1], int(x[2])) for x in lignes if len(x) == 3 and x[2].lstrip("-").isdigit()}
        if len(lignes) > DEBUTS:
            self.raccourcir()

    def noter(self, compte, qui, depuis):
        self.debuts[compte] = qui, round(depuis)
        with open(self.registre, "a", encoding="utf-8") as f:
            print(compte, qui, round(depuis), file=f)
        if len(self.debuts) > 2 * DEBUTS:
            self.raccourcir()

    def raccourcir(self):
        self.debuts = dict([*self.debuts.items()][-DEBUTS:])
        tmp = self.registre.with_suffix(".tmp")
        tmp.write_text("".join(f"{x} {qui} {depuis}\n" for x, (qui, depuis) in self.debuts.items()), encoding="utf-8")
        tmp.replace(self.registre)

    def depuis(self, compte):
        """Depuis quand il sert vraiment. Zéro : on ne sait pas, ou il y a trop longtemps. Négatif : c'est un guichet."""
        return self.debuts.get(compte, ("", 0))[1]

    def neuf(self, wallet):
        return time.time() - self.depuis(wallet) < NEUF

    def a_lire(self):
        """Les comptes dont on veut connaître le début, et leur niveau : les wallets qu'on suit, puis ceux qui les ont payés,
        et ainsi de suite, puis pareil pour tous les wallets actifs, qu'ils gagnent ou non. Niveau négatif : un wallet suivi,
        dont on veut savoir à qui il a passé son argent, et combien d'échanges relire pour ça."""
        yield from ((w, 0) for w in self.suivis if w not in self.debuts)
        yield from ((w, -ECHANGES[0]) for w in self.bons if w not in self.remontes or w in self.bouges)
        yield from self.payeurs(self.suivis)
        yield from ((w, -ECHANGES[1]) for w in self.bons if w not in self.profonds)
        yield from self.payeurs(self.a_chercher)

    def payeurs(self, wallets):
        for compte in wallets:
            for niveau in range(NIVEAUX):
                if compte and compte not in self.debuts:
                    yield compte, niveau
                compte = self.debuts.get(compte, ("", 0))[0]

    async def boucle_debuts(self):
        while True:
            await asyncio.sleep(PAUSE)
            if suivants := [*itertools.islice(self.a_lire(), 10)]:
                compte, niveau = suivants[self.rates % len(suivants)]
                try:
                    if niveau < 0:
                        await self.remonter(compte, -niveau)
                    else:
                        self.noter(compte, *await self.debut(compte, niveau))
                except Exception as e:
                    self.rates += 1  # on passe au suivant, et on y reviendra
                    if not isinstance(e, c.ErreurApi):
                        raise

    async def debut(self, compte, niveau=0):
        """Le premier qui l'a payé ces derniers jours, et l'heure de sa cinquantième transaction : c'est là qu'il a vraiment
        commencé à servir. Certains préparent leurs wallets un mois à l'avance, avec quelques transactions. Niveau zéro :
        c'est un wallet qui achète, il a le droit d'être plus actif."""
        liste, avant = [], ""
        for _ in range(PAGES):
            page = await self.signatures(compte, PAGE, avant)
            liste += [(s["blockTime"] or time.time(), s["signature"], s["err"]) for s in page]
            if len(page) < PAGE:
                depuis = liste[-VIEILLES][0] if len(liste) >= VIEILLES else time.time()
                if time.time() - depuis >= NEUF:
                    depuis = 0
                qui, recentes = "", [s for heure, s, erreur in reversed(liste) if not erreur and time.time() - heure < RECENT]
                for signature in recentes[:PREMIERES] if niveau or depuis else ():
                    qui = qui or payeur(await self.transaction(signature), compte)
                return qui, depuis
            duree = liste[0][0] - liste[-1][0]
            if niveau and duree < GUICHET:
                return "", -1
            if liste[-VIEILLES][0] < time.time() - NEUF or duree < ROBOT:
                break
            repere = "" if avant else await self.repere()
            if repere and len(await self.signatures(compte, VIEILLES, repere)) == VIEILLES:
                break  # il est vieux : inutile de lire ses milliers de transactions
            avant = page[-1]["signature"]
        return "", 0

    async def remonter(self, wallet, echanges):
        """À qui a-t-il passé son argent ? Certaines équipes vident chaque wallet dans le suivant, parfois plusieurs fois par
        heure : quand le carnet les reconnaît, elles sont déjà plus loin. Ce suivant est alors suivi et lu à son tour, et
        ainsi de suite jusqu'au wallet du moment."""
        self.bouges.discard(wallet)
        liste, profond = await self.signatures(wallet, DERNIERES, ""), echanges == ECHANGES[1]
        for s in liste:
            if time.time() - (s["blockTime"] or 0) > CHAINE or not profond and s["signature"] == self.remontes.get(wallet):
                break
            tx = None if s["err"] else await self.transaction(s["signature"])
            if not tx or not signe(tx, wallet):
                continue  # beaucoup de publicités lui envoient des tokens, ou presque rien
            if soldes(tx):
                echanges -= 1
                if not echanges:
                    break
            elif (vers := c.destinataire(tx, wallet)) and vers not in self.debuts:
                self.noter(vers, *await self.debut(vers))
                self.adopter(vers)
        self.remontes[wallet] = liste[0]["signature"] if liste else ""
        if profond:
            self.profonds.add(wallet)

    def adopter(self, compte):
        """Si le premier à l'avoir payé est une personne qu'on suit, c'est sans doute son prochain wallet."""
        qui, depuis = self.debuts[compte]
        if qui in self.bons and depuis >= 0 and [x for x, _ in self.debuts.values()].count(qui) <= carnet.PAYES_MAX:
            self.bons.setdefault(compte, self.bons[qui])

    async def signatures(self, compte, nombre, avant):
        """Ses dernières transactions avant celle-là. Tout le reste du bot passe d'abord."""
        while time.time() < self.bot.priorite or not self.une_liste(LISTES // 2):
            await asyncio.sleep(1)
        return await asyncio.to_thread(c.rpc, "getSignaturesForAddress", compte, {
            "commitment": "confirmed", "limit": nombre, **({"before": avant} if avant else {})})

    async def transaction(self, signature):
        """Solana n'en montre qu'une par seconde, et le bot passe d'abord : la recherche de traders et nous nous partageons le
        reste."""
        heures = self.bot.chercheur.lectures
        while (pause := max(self.bot.priorite, heures.get("getTransaction", 0) + chercheur.PAUSE) - time.time()) > 0:
            await asyncio.sleep(pause)
        heures["getTransaction"] = time.time()
        return await asyncio.to_thread(c.rpc, "getTransaction", signature, {
            "encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 1})

    async def repere(self):
        """Une transaction quelconque d'il y a huit jours, ou rien. Solana veut bien partir d'elle pour lire l'histoire de
        n'importe quel compte : une seule question dit alors s'il servait déjà."""
        if time.time() - self.huit_jours[0] > REPERE:
            self.huit_jours = time.time() - REPERE + 600, ""  # si Solana ne veut pas, on réessaiera dans dix minutes
            try:
                bloc = await asyncio.to_thread(c.rpc, "getSlot") - round(NEUF / 86400 * carnet.JOUR)
                for bloc in range(bloc, bloc + 5):  # certains blocs n'existent pas
                    r = await asyncio.to_thread(c.solana, "getBlock", bloc, {
                        "transactionDetails": "signatures", "rewards": False, "maxSupportedTransactionVersion": 1})
                    if signatures := (r.get("result") or {}).get("signatures"):
                        self.huit_jours = time.time(), signatures[0]
                        break
            except c.ErreurApi:
                pass
        return self.huit_jours[1]

    # ------------------------------------------------ regarder leurs comptes

    async def boucle_veille(self):
        while True:
            self.relire()
            try:
                await self.regarder()
            except c.ErreurApi:
                pass  # la veille du bot prévient déjà quand Solana ne répond plus
            await asyncio.sleep(PAUSE)

    async def regarder(self):
        """Une seule question : les comptes de nos copies, puis les wallets qui peuvent acheter, puis les autres, chacun son
        tour. Un wallet trop vieux pour être copié, ou vide, paie souvent le suivant."""
        self.tour += 1
        positions = {mint: [p["compte"], *p["coffres"]] for mint, p in self.tranche(self.e["positions"].items(), COPIES)}
        comptes = [x for liste in positions.values() for x in liste]
        prets, autres, vides = [], [], []
        for w in self.bons:
            neuf = self.neuf(w)
            (prets if neuf and self.argent(w) >= carnet.ENTREE else autres).append(w)
            for x in self.ses_poches(w) if neuf else ():
                (prets if self.argent(x) >= carnet.ENTREE else vides).append(x)
        wallets = self.tranche(prets, COMPTES - len(comptes) - AUTRES) + self.tranche(vides, VIDES)
        wallets += self.tranche(autres, COMPTES - len(comptes) - len(wallets))
        if not comptes and not wallets:
            return
        r = await asyncio.to_thread(c.rpc, "getMultipleAccounts", comptes + wallets, {
            "encoding": "base64", "commitment": "confirmed", "dataSlice": {"offset": DEBUT, "length": 64}}, delai=4)
        bloc = r["context"]["slot"]
        if bloc < self.bloc[1] and time.time() - self.bloc[0] < 60:
            return  # serveur en retard sur un autre
        self.bloc = time.time(), bloc
        etats, payeurs = dict(zip(comptes + wallets, r["value"])), {}
        for x in wallets:
            (w, unite), vu, avant = self.maitres.get(x, (x, 0)), self.lamports.get(x, (0, 0))[0], self.argent(x)
            self.lamports[x] = bloc, nombre(etats[x], 64) * unite if unite else etats[x]["lamports"] if etats[x] else 0
            apres = self.argent(x)
            if not vu:
                continue
            if not self.neuf(w):
                if avant - apres >= chercheur.ENVOI_MIN[0]:
                    self.bouges.add(w)
            elif avant - apres >= carnet.ENTREE or avant < carnet.ENTREE <= apres:  # il achète, ou vient d'être rempli
                payeurs[w] = min(vu, payeurs.get(w, vu))
        for w, vu in payeurs.items():
            self.bot.lancer(self.chercher(w, vu))
        for mint, liste in positions.items():
            p = self.e["positions"].get(mint)
            if p and mint not in self.en_cours and liste == [p["compte"], *p["coffres"]] and bloc >= p["bloc"]:
                self.suivre(mint, p, [etats[x] for x in liste])

    def argent(self, compte):
        """Ce qu'il avait la dernière fois, en SOL. Jamais vu : on fait comme s'il en avait beaucoup, pour le regarder vite."""
        return self.lamports[compte][1] / c.LAMPORTS if compte in self.lamports else 1e9

    def ses_poches(self, wallet):
        """Les comptes où ce wallet garderait des SOL « emballés » et des dollars."""
        if wallet not in self.poches:
            self.poches[wallet] = [carnet.compte(ASSOCIES, *map(carnet.octets, (wallet, TOKENS, m))) for m in POCHES]
            self.maitres.update((x, (wallet, unite)) for x, unite in zip(self.poches[wallet], POCHES.values()))
        return self.poches[wallet]

    def tranche(self, tous, place):
        """Tous s'il y a la place, sinon chacun son tour."""
        parts = max(1, -(-len(tous) // place))
        return [x for i, x in enumerate(sorted(tous)) if i % parts == self.tour % parts]

    async def chercher(self, wallet, avant):
        """Ce wallet vient de payer quelque chose après ce bloc : trouve quoi."""
        if self.cherches[wallet] >= RECHERCHES:
            return  # une recherche qui attend encore son tour verra aussi ce paiement
        self.cherches[wallet] += 1
        try:
            nouvelles = await self.nouvelles(wallet, avant)
        finally:
            self.cherches[wallet] -= 1
        for s in reversed(nouvelles):
            self.lues[s["signature"]] = time.time()
            try:
                tx = await asyncio.to_thread(c.lire_transaction, s["signature"])
            except c.ErreurApi:
                self.refuser("transaction illisible")
                continue
            if achat := lire_achat(tx, wallet):
                await self.acheter(wallet, achat, tx["slot"], tx.get("blockTime") or time.time())
            elif vers := c.destinataire(tx, wallet):
                await self.relier(wallet, vers)
        self.lues = {x: heure for x, heure in self.lues.items() if time.time() - heure < 600}

    async def nouvelles(self, wallet, avant):
        """Ses transactions après ce bloc. Solana met parfois quelques secondes à les montrer."""
        fin = time.time() + PATIENCE
        for pause in ESSAIS:
            await asyncio.sleep(pause)
            while not self.une_liste():
                if time.time() > fin:
                    self.refuser("trop d'achats en même temps")
                    return []
                await asyncio.sleep(SUIVANT)
            self.bot.priorite = max(self.bot.priorite, time.time() + 5)  # la recherche de traders laisse la place
            try:
                liste = await asyncio.to_thread(
                    c.rpc, "getSignaturesForAddress", wallet, {"commitment": "confirmed", "limit": 5}, patience=())
            except c.ErreurApi:
                continue
            if nouvelles := [s for s in liste
                             if s["slot"] > avant and not s.get("err") and s["signature"] not in self.lues]:
                return nouvelles
        self.refuser("transaction introuvable")
        return []

    def une_liste(self, reserve=0):
        """Peut-on encore demander une liste de transactions, en en laissant autant pour plus urgent ?"""
        self.listes = [h for h in self.listes if time.time() - h < 10]
        if len(self.listes) >= LISTES - reserve:
            return False
        self.listes.append(time.time())
        return True

    async def relier(self, wallet, vers):
        """Il envoie de l'argent à un compte. S'il est tout neuf, c'est sans doute son prochain wallet. Sinon, ou si Solana ne
        répond pas, on regardera dans un moment qui l'a payé en premier."""
        if vers in self.debuts:
            return
        try:
            liste = self.une_liste(1) and await asyncio.to_thread(
                c.rpc, "getSignaturesForAddress", vers, {"commitment": "confirmed", "limit": 3}, patience=())
        except c.ErreurApi:
            liste = False
        if liste is False or len(liste) > 2:
            self.bouges.add(wallet)
        else:
            self.noter(vers, wallet, time.time())
            self.adopter(vers)

    # ------------------------------------------------ acheter

    async def lire(self, comptes, bloc):
        """Ces comptes maintenant, vus par un serveur de Solana qui connaît déjà ce bloc."""
        for essai in range(3):
            try:
                r = await asyncio.to_thread(c.rpc, "getMultipleAccounts", comptes, {
                    "encoding": "base64", "commitment": "confirmed", "minContextSlot": bloc,
                    "dataSlice": {"offset": DEBUT, "length": FIN - DEBUT}}, delai=4)
                return r["value"]
            except c.ErreurApi:
                if essai == 2:
                    raise
                await asyncio.sleep(0.4)

    async def acheter(self, wallet, achat, bloc, heure):
        mint = achat["mint"]
        if mint in self.e["deja"] or mint in self.en_cours or not self.neuf(wallet):
            return
        if time.time() - heure > RETARD_MAX:
            return self.refuser("trop tard")
        if self.e["solde"] < MISE + c.FRAIS_ORDRE:
            return self.refuser("plus d'argent")
        siens = [w for w, (_, qui) in self.bons.items() if qui == self.bons.get(wallet, (0, 0))[1]]
        if self.connait(siens, mint):
            return self.refuser("déjà acheté avant")
        if sum(x[1] for x in self.e["copies"] if x[5] in siens) <= -PERTE * MISE:
            return self.refuser("il nous a trop fait perdre")
        self.en_cours.add(mint)
        try:
            vrai = self.en_vrai()
            raison, unites, sol = await self.examiner(wallet, achat, bloc, heure, 0 if vrai else ORDRE)
            if raison:
                return self.refuser(raison)
            if vrai:
                self.bot.lancer(self.acheter_en_vrai(wallet, achat))
                unites, sol = await self.un_peu_apres(achat, bloc) or (unites, sol)
            self.e["solde"] -= MISE + c.FRAIS_ORDRE
            self.e["deja"] = {m: h for m, h in self.e["deja"].items() if time.time() - h < GARDEES} | {mint: time.time()}
            quantite = tokens_recus(MISE, unites, sol)
            self.e["positions"][mint] = {
                "wallet": wallet, "t": self.bons.get(wallet, (0,))[0], "ouvert": time.time(), "attente": time.time() - heure,
                "compte": achat["compte"], "marche": achat["marche"], "coffres": achat["coffres"],
                "invisible": achat["invisible"], "bloc": bloc, "quantite": quantite, "entiere": quantite, "recu": 0.0,
                "garde": achat["garde"],  # ce que le trader avait la dernière fois qu'on a regardé
                "groupe": 1.0,            # part qu'il en garde depuis notre dernière vente
                "vrai": float(vrai)}      # part à garder de ce qu'on a acheté avec du vrai argent, ou zéro
            self.sauver()
            print(f"Preuves : {c.court(wallet)} achète {mint}, copié {time.time() - heure:.1f} s après", flush=True)
        except c.ErreurApi:
            self.refuser("prix introuvable")
        finally:
            self.en_cours.discard(mint)

    async def examiner(self, wallet, achat, bloc, heure, pause):
        """(raison de ne pas copier cet achat, unités du coin et SOL dans son marché), après cette pause."""
        mint, grand = achat["mint"], achat["marche"] == carnet.BASSIN
        jeune, _ = await asyncio.gather(self.trop_jeune(mint, heure) if grand else asyncio.sleep(0), asyncio.sleep(pause))
        if jeune:
            return "monté trop vite", 0, 0
        comptes = [*achat["coffres"], achat["compte"], carnet.courbe(mint), *([carnet.bassin(mint)] if grand else [])]
        etats = dict(zip(comptes, await self.lire(comptes, bloc)))
        courbe = etats[carnet.courbe(mint)]
        achat["invisible"] = nombre(etats[comptes[-1]], 245, signe=True) if grand else 0
        unites, sol = reserves(achat, [etats[x] for x in achat["coffres"]])
        raison = ""
        if not unites:
            raison = "vient de changer de marché"
        elif octets(courbe, 81, 82) != b"\0":
            raison = "un robot y fausse les prix"
        elif carnet.adresse(octets(courbe, 49, 81)) == wallet:
            raison = "il l'a créé"
        elif sol / unites / achat["prix"] > carnet.HAUSSE:
            raison = "déjà trop monté"
        elif nombre(etats[achat["compte"]], 64) <= achat["garde"] * (1 - carnet.VENTE_MIN):
            raison = "il a déjà revendu"
        return raison, unites, sol

    async def un_peu_apres(self, achat, bloc):
        """Le marché de ce coin quand l'ordre arrive : c'est ce prix-là que paie la copie fictive."""
        await asyncio.sleep(ORDRE)
        try:
            unites, sol = reserves(achat, await self.lire(achat["coffres"], bloc))
        except c.ErreurApi:
            return None
        return (unites, sol) if unites else None

    def connait(self, siens, mint):
        """Un de ces wallets a-t-il déjà acheté ce coin ? Le carnet s'en souvient."""
        try:
            b = sqlite3.connect(f"file:{self.dossier / 'carnet.db'}?mode=ro", uri=True, timeout=0.2)
            try:
                return bool(b.execute(f"SELECT 1 FROM copies WHERE coin = ? AND wallet IN ({','.join('?' * len(siens))})",
                                      (carnet.cle(mint), *map(carnet.cle, siens))).fetchone())
            finally:
                b.close()
        except sqlite3.Error:
            return False

    async def trop_jeune(self, mint, heure):
        """Déjà sur le grand marché moins d'un quart d'heure après sa naissance ? Ceux-là retombent presque toujours."""
        for _ in range(2):
            try:
                return c.trop_vite(await asyncio.to_thread(c.infos_token, mint), heure)
            except c.ErreurApi:
                await asyncio.sleep(0.5)
        return True  # dans le doute, non

    # ------------------------------------------------ avec du vrai argent

    def reussi(self):
        """Ces copies gagnent-elles assez pour y mettre du vrai argent ? Une fois que c'est oui, ça le reste tant qu'elles
        gagnent encore : sinon, le bot changerait sans cesse d'avis. Mais si les vraies perdent, c'est non."""
        copies, vraies = self.e["copies"], self.bot.p.e["reel"]["traders"].get(c.CARNET, {"copies": 0})
        return (len(copies) >= ESSAI and len({x[0] // 86400 for x in copies}) >= JOURS_ESSAI
                and sum(x[1] for x in copies) > (0 if self.e.get("reussi") else GAIN_ESSAI * MISE * len(copies))
                and not (vraies["copies"] >= ESSAI and vraies["parts"] <= 0))

    def juger(self):
        """Prévient quand l'essai vient de réussir, ou quand ces copies ne gagnent plus."""
        reussi = self.reussi()
        if reussi == self.e.get("reussi", False):
            return
        self.e["reussi"] = reussi
        gains, actif = [x[1] / MISE for x in self.e["copies"]], self.bot.p.e["reel"]["etat"] == "actif"
        self.bot.lancer(self.bot.dire(
            f"✅ <b>Les 🧪 traders trouvés sur tout le marché ont réussi leur essai</b> : "
            f"{sum(gains) / len(gains):+.0%} par copie en moyenne, sur {len(gains)} copies fictives.\n" + (
                "Je les copie maintenant aussi avec ton argent, avec de petites mises. /stop pour arrêter." if actif else
                "C'est bon signe, pas une garantie : la suite est souvent moins bonne que l'essai.\n"
                "Pour mettre de l'argent, si tu le veux, commence petit : /argent") if reussi else
            "⚠️ <b>Les 🧪 traders trouvés sur tout le marché</b> ne gagnent plus assez : je ne les copie plus qu'avec de "
            "l'argent fictif."))

    def en_vrai(self):
        return bool(self.bot.wallet) and self.bot.p.e["reel"]["etat"] == "actif" and self.reussi()

    async def acheter_en_vrai(self, wallet, achat):
        """Le même achat, avec l'argent de l'utilisateur. Si le trader revend avant que l'ordre passe, le verrou du coin fait
        attendre notre vente : elle a lieu juste après."""
        bot, mint = self.bot, achat["mint"]
        async with bot.verrou(mint):
            mise, ordre = bot.p.mise_carnet(), None
            raison = bot.p.refus_achat(mint, wallet, True, mise) if mise else "pas assez d'argent, ou trop de copies en cours"
            if not raison:
                try:
                    recu, ordre = await asyncio.to_thread(bot.devis_achat, mint, mise, True)
                    # Avant les frais de la plateforme, comme le prix du trader.
                    trop = mise * (1 - c.FRAIS_POOL) / max(recu, 1) / achat["prix"] > carnet.HAUSSE
                    raison = "déjà trop monté" if trop else c.trop_cher(ordre, mise, achat["prix"])
                except c.ErreurApi as e:
                    raison = str(e)
            if not raison and not self.en_vrai():  # l'utilisateur vient de tout arrêter
                raison = "achats arrêtés"
            # La copie fictive est notée juste après le départ de cet ordre. Si elle se revend déjà, il est trop tard.
            if not raison and mint in self.e["deja"] and self.e["positions"].get(mint, {"vrai": 0})["vrai"] < 1:
                raison = "il a déjà revendu"
            if not raison and not await bot.ordre_reel(
                    mint, ordre, sens="achat", symbole=c.court(mint), trader=wallet, carnet=True):
                raison = "l'ordre n'est pas passé"
        print(f"Vrai achat de {mint} : {raison or 'fait'}", flush=True)

    # ------------------------------------------------ revendre

    def suivre(self, mint, p, etats):
        """Le trader a-t-il vendu ? Notre copie vaut-elle trois fois sa mise ?"""
        solde = nombre(etats[0], 64)
        if solde < p["garde"]:
            p["groupe"] *= solde / p["garde"]
        p["garde"] = solde
        unites, sol = reserves(p, etats[1:])
        if not unites:  # il vient de passer sur le grand marché
            self.en_cours.add(mint)
            self.bot.lancer(self.changer(mint, p))
            return
        reste = sol_recus(p["quantite"], unites, sol)
        p["valeur"] = p["recu"] + reste
        vaut = reste / MISE * p["entiere"] / p["quantite"]  # par rapport à ce que ce reste a coûté
        if 1 - p["groupe"] >= carnet.VENTE_MIN:
            self.vendre(mint, p, 1 - p["groupe"])
        elif vaut >= carnet.GAIN_MAX or vaut < MORT or time.time() - p["ouvert"] > DUREE_MAX:
            self.vendre(mint, p, 1)

    def vendre(self, mint, p, part):
        reste = p["quantite"] * (1 - part)
        if reste < carnet.RESTE_MIN * p["entiere"]:
            reste = 0
        self.en_cours.add(mint)
        self.bot.lancer(self._vendre(mint, p, reste))
        garde, avant = reste / p["entiere"], p.get("vrai", 0)
        if garde < avant:  # si la vente fictive est à refaire, la vraie ne part pas deux fois
            p["vrai"] = garde
            self.bot.lancer(self.bot.copier_vente(p["wallet"], {"mint": mint, "part": 1 - garde / avant}, carnet=True))

    async def _vendre(self, mint, p, reste):
        try:
            await asyncio.sleep(ORDRE)
            unites, sol = reserves(p, await self.lire(p["coffres"], p["bloc"]))
            if not unites:
                return  # le prochain regard verra qu'il a changé de marché
            p["recu"] += sol_recus(p["quantite"] - reste, unites, sol)
            p["quantite"], p["groupe"] = reste, 1.0
            if not reste:
                self.solder(mint, p)
            self.sauver()
        except c.ErreurApi:
            pass  # on réessaie au prochain regard
        finally:
            self.en_cours.discard(mint)

    def solder(self, mint, p):
        gain = p["recu"] - MISE - c.FRAIS_ORDRE
        self.e["solde"] += p["recu"]
        self.e["copies"] = [x for x in self.e["copies"] if time.time() - x[0] < GARDEES] + [
            [time.time(), round(gain, 5), p["t"], round(p["attente"], 1), round(time.time() - p["ouvert"]), p["wallet"], mint]]
        del self.e["positions"][mint]
        self.bot.p.e["mouvement"] = True  # il y aura un bilan ce soir
        self.juger()
        print(f"Preuves : {mint} revendu, {gain / MISE:+.0%}", flush=True)

    async def changer(self, mint, p):
        """Trouve ses comptes sur le grand marché."""
        try:
            etat, = await self.lire([carnet.bassin(mint)], p["bloc"])
            if etat:
                p.update(marche=carnet.BASSIN, invisible=nombre(etat, 245, signe=True),
                         coffres=[carnet.adresse(octets(etat, i, i + 32)) for i in (139, 171)])
                self.sauver()
            else:
                await asyncio.sleep(5)  # pas encore ouvert
        except c.ErreurApi:
            pass
        finally:
            self.en_cours.discard(mint)

    # ------------------------------------------------ raconter

    def bilan(self, sol=0):
        """Quelques lignes pour Telegram, ou rien tant qu'il n'y a rien à dire."""
        copies, ouvertes = self.e["copies"], self.e["positions"]
        if not copies and not ouvertes and not self.bons:
            return ""
        personnes = len({qui for wallet, (_, qui) in self.bons.items() if self.neuf(wallet)})
        total = self.e["solde"] + sum(p.get("valeur", MISE) for p in ouvertes.values())
        lignes = ["🧪 <b>Traders trouvés sur tout le marché</b> (argent fictif, à part)",
                  f"Départ : {DEPART:.2f} SOL. Maintenant : {total:.2f} SOL{c.dollars(total, sol)}",
                  f"Suivis en ce moment : {personnes}. Copies en cours : {len(ouvertes)}"]
        if copies:
            gain = sum(x[1] for x in copies)
            lignes.append(f"Copies finies : {len(copies)}, dont {sum(x[1] > 0 for x in copies)} gagnantes. En moyenne "
                          f"{gain / len(copies) / MISE:+.1%} par copie, soit {gain:+.3f} SOL{c.dollars(gain, sol, '+')}")
            if not self.reussi():
                lignes.append(f"Pour le vrai argent, il en faut {ESSAI}, sur {JOURS_ESSAI} jours, "
                              f"à {GAIN_ESSAI:+.0%} en moyenne")
        if manques := sum(self.e["refus"].get(raison, 0) for raison in MANQUES):
            lignes.append(f"Achats vus trop tard ou illisibles : {manques}")
        return "\n".join(lignes)
