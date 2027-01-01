"""Cherche de nouveaux traders, jour et nuit et sans rien payer, dans les trades de l'application fomo :
ils sont tous publics, inscrits sur la blockchain Solana.

1. Prend un trader. Une fois sur deux, s'il y en a, un wallet qui achète souvent les mêmes coins que les
   traders suivis, au même moment. Sinon, d'abord ceux de listes/candidats.txt, puis des wallets tirés au
   hasard parmi ceux qui viennent de faire un trade assez gros dans fomo, avec une certaine somme sur leur
   compte. Ceux de listes/deja_lus.txt ont déjà été étudiés ailleurs, sans succès : inutile d'y revenir
   trop tôt.
2. Relit ses trades, du plus récent au plus ancien : aurait-on gagné à le copier ? La plupart sont
   écartés après quelques coins, dès que leurs chances de réussir deviennent trop faibles.
3. Pour les meilleurs, relève le vrai prix des coins au moment où notre copie serait arrivée, puis relit
   leur passé plus ancien : leurs bons résultats récents ne sont parfois que de la chance.

Chaque jour, il cherche aussi si un trader suivi se sert d'un nouveau wallet, et plus souvent s'il se tait.

Il va lentement exprès : le serveur public de Solana est partagé avec le bot, qui passe avant.
"""
import json
import math
import random
import statistics
import time
from pathlib import Path

import copieur as c

PAYEUR = "AgmLJBMDCqWynYnQiPCuj9ewsNNsBJXyzoUhD9LJzN51"  # paie les frais de réseau des trades faits dans fomo
CANDIDATS = Path(__file__).resolve().parent / "listes" / "candidats.txt"
SOUPLE = "souple"        # mot ajouté, dans cette liste, à ceux qui jouent des coins détenus par quelques wallets
GAGNANT = "gagnant:"     # et à ceux qu'on a remarqués parce qu'ils avaient acheté tôt un coin qui a beaucoup monté, avec
                         # les 8 premiers caractères de ce coin
DEJA_LUS = CANDIDATS.with_name("deja_lus.txt")  # la date des études, puis les 8 premiers caractères de chaque wallet
PAUSE = 1.5              # secondes entre deux lectures de transactions
PAUSE_RARES = 3          # et entre deux listes, ou deux blocs : un tiers ou la moitié de ce que Solana accepte, car le bot
                         # en a besoin pour trouver un achat tout de suite
DEBORDE = 10, 20, 40     # secondes d'attente quand Solana en demande : insister gênerait la copie, qui se sert aussi de lui
PATIENCE = 3600          # secondes : les archives de Solana tombent parfois en panne, et reviennent
ESSAIS_LECTURE = 4       # avant d'admettre qu'une transaction est introuvable
TIRAGE = 25              # trades lus à chaque tirage
FORTUNE_MIN = 1000       # dollars sur son compte : les bons traders trouvés à la main en ont davantage
MISE_MIN = 100           # dollars dans ce trade : sur 91 traders relus, les 11 bons misaient tous plus de 87 $ en moyenne
SIGNATURES_MIN = 40
PAGE = 1000              # transactions données par Solana d'un seul coup
PAGES_AVANT = 2          # pages plus anciennes relues avant de retenir un trader
ANCIENS = 300            # et s'il a toujours l'air bon, tant de ses derniers coins sont revus au vrai prix
JOURS_MIN = 10           # durée couverte par ses 1 000 dernières transactions : en dessous, c'est un robot
PAR_JOUR = 20, 10, 10    # au-delà de 20 transactions par jour, on en lit 10 : s'il fait vraiment plus de 10 trades par jour,
#                          on l'écarte. Sur 7 900 traders lus, les bons en font presque tous moins de 6
INACTIF_J = 10           # jours sans trader : les plus lents achètent un ou deux coins par semaine
RECENT_J = 2             # un coin acheté depuis moins longtemps ne dit encore rien, vendu ou non
SONDAGE = 20, 10, 2      # transactions sans dollars essayées, 10 s'il n'y a aucun trade : à 2, il ne paie pas qu'en dollars
AILLEURS_MAX = 20        # trades relus, au plus, pour savoir ce qu'est devenu un coin qu'il a l'air de garder
RECENTES_MAX = 30        # au-delà, les transactions trop récentes pour compter sont lues en dernier
# Dès deux coins, on ne continue que s'il garde assez de chances par rapport à un inconnu : un vingtième après deux
# coins, un quart après dix, la moitié à partir de vingt. Rejoué sur 6 500 traders déjà lus : 38 % de lectures en moins
# qu'en jugeant à 10, 20 et 40 coins, et 23 des 24 meilleurs gardés.
JUGER, DOUTE = 2, 0.5
JUGER_SUITE = 10, 0.1    # celui qui continue un bon trader mérite plus de patience
COINS_MIN = 15
ESSAIS_PRIX = 12         # coins dont on relève le vrai prix
FAVEUR_MAX = 0.25        # plus favorable encore, l'écart de prix ne compte pas : trop beau pour être sûr
SUIVI = 20, 5, 4         # après 20 coins, on relève 5 vrais prix : si 4 se sont envolés, d'autres bots le copient déjà
BLOC = 0.216             # durée d'un bloc, en secondes
# pump.fun fait ses prix comme si son coffre contenait 73 millions de tokens de plus. Quand il n'en reste que 206,9, le
# coin part sur le grand marché.
FICTIFS, DEPART = 73 * 10**12, 206_900_000 * 10**6
REVOIR_J = 45            # jours avant de réexaminer un trader
# Sur dix traders retenus, trois ont été trouvés ainsi : ils achetaient les mêmes coins qu'un autre, au même moment.
VOISINS = 30             # trades relus juste avant, puis juste après, l'achat d'un trader suivi
RECUL = 400              # secondes après cet achat : le temps que les autres aient acheté
COMPAGNON = 3            # coins en commun à partir desquels un wallet mérite d'être étudié
DOUBLE = 10              # secondes : deux wallets qui achètent les mêmes coins à si peu d'écart n'en font qu'un
COINS_VUS = 200          # derniers coins dont on retient les acheteurs
ESPOIR_J, ESPOIR = 10, 0.002  # ou moins, si ses chances d'être bon dépassent déjà nettement celles d'un inconnu
SILENCE_J = 2            # jours sans trade : ce trader a peut-être changé de wallet
SUITE_H = 6, 24          # heures entre deux recherches de ses nouveaux wallets : quand il se tait, et le reste du temps
SUITE_COINS, SUITE_J = 2, 10  # coins qu'un nouveau wallet doit avoir achetés, depuis tant de jours au plus
ENVOIS_LUS = 300         # transactions relues sur chacun de ses comptes d'échange : environ un mois
ENVOI_MIN = 0.2, 12      # SOL, dollars
MACHINE = 3600           # secondes : un wallet qui fait cent transactions en si peu de temps n'est à personne, c'est le
                         # guichet d'une plateforme d'échange, par exemple


def solde(tx, wallet, mint, cle):
    return sum(int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get(cle) or []
               if b.get("owner") == wallet and b["mint"] == mint)


def coffre(tx, mint, wallet):
    """Le compte où le marché garde ce token : celui qui a le plus bougé, en dehors du trader."""
    avant = {b["accountIndex"]: int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("preTokenBalances") or []}
    mouvements = [(abs(int(b["uiTokenAmount"]["amount"]) - avant.get(b["accountIndex"], 0)), b["accountIndex"])
                  for b in tx["meta"].get("postTokenBalances") or [] if b["mint"] == mint and b.get("owner") != wallet]
    ecart, i = max(mouvements, default=(0, 0))
    return tx["transaction"]["message"]["accountKeys"][i]["pubkey"] if ecart else ""


def tirelire(tx, mint, wallet):
    """Le compte où le trader garde ce token."""
    i = next((b["accountIndex"] for cle in ("postTokenBalances", "preTokenBalances") for b in tx["meta"].get(cle) or []
              if b["mint"] == mint and b.get("owner") == wallet), None)
    return "" if i is None else tx["transaction"]["message"]["accountKeys"][i]["pubkey"]


def contenu(tx, compte):
    """Ce qu'il reste dans le coffre du marché. Une transaction le dit même si elle a raté ou n'a rien échangé."""
    cles = [k["pubkey"] for k in tx["transaction"]["message"]["accountKeys"]]
    return next((int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("postTokenBalances") or []
                 if cles[b["accountIndex"]] == compte), None)


def prix_marche(tx, mint, compte):
    """(monnaie, prix payé par unité du token dans ce marché, prix juste après cette transaction, tokens fictifs)."""
    meta, cles = tx["meta"], [k["pubkey"] for k in tx["transaction"]["message"]["accountKeys"]]
    if meta.get("err") or compte not in cles:
        return None
    avant = {b["accountIndex"]: b for b in meta.get("preTokenBalances") or []}
    apres = {b["accountIndex"]: b for b in meta.get("postTokenBalances") or []}

    def reste(liste, i):
        return int(liste[i]["uiTokenAmount"]["amount"]) if i in liste else 0

    ici = cles.index(compte)
    marche = (apres.get(ici) or avant.get(ici) or {}).get("owner")
    tokens = reste(apres, ici) - reste(avant, ici)
    if not marche or not tokens:
        return None

    def prix(monnaie, echange, fictifs=0):
        # Moins il reste de tokens au marché, plus il est cher : c'est vrai aussi pour pump.fun. Vérifié sur 109 gros
        # trades suivis d'un autre : ce prix annonce le suivant à 4 % près, contre 18 % pour le prix payé.
        paye = abs(echange / tokens)
        plein = reste(avant, ici) and reste(apres, ici)
        return (monnaie, paye, paye * (reste(avant, ici) + fictifs) / (reste(apres, ici) + fictifs) if plein else paye,
                fictifs)

    # La monnaie donnée en face, dans un autre compte du même marché : des SOL, des dollars, parfois une action…
    echanges = {}
    for i in {*avant, *apres}:
        b = apres.get(i) or avant[i]
        echange = reste(apres, i) - reste(avant, i)
        if b.get("owner") == marche and b["mint"] != mint and echange * tokens < 0:
            echanges[b["mint"]] = echange
    for monnaie in (c.SOL, *c.STABLES, *sorted(echanges)):
        if monnaie in echanges:
            return prix(monnaie, echanges[monnaie])
    if marche in cles:  # … ou directement en SOL (pump.fun)
        i = cles.index(marche)
        echange = meta["postBalances"][i] - meta["preBalances"][i]
        if echange * tokens < 0:
            return prix(c.SOL, echange, FICTIFS)
    return None


def trop_petit(repere):
    """Le coin venait-il de naître sur pump.fun quand le trader l'a acheté ? Le bot refuse ceux qui ont si peu de liquidité.
    Sur 6 500 traders relus, 84 semblaient mériter un essai : huit ne le devaient qu'à ces achats."""
    if not repere["prix"] or not repere["reste"]:
        return False
    _, _, prix, fictifs = repere["prix"]
    return bool(fictifs) and prix * (repere["reste"] + fictifs) < c.LIQUIDITE_MIN * c.LAMPORTS


class Chercheur:
    def __init__(self, fichier, attente=5, occupe=lambda: False, suivis=lambda: (), personnes=lambda: ()):
        self.fichier, self.attente, self.occupe, self.suivis = fichier, attente, occupe, suivis
        self.personnes = personnes
        self.lectures = {}  # {méthode: heure de la dernière lecture}
        self.echecs = {}    # {wallet: études interrompues par une panne}
        self.sol = (0, 0)   # (heure, dollars pour un SOL)
        self.fiches = {}    # {mint: (nombre d'unités qui existent, dates du coin)}
        self.releves = {}   # {signature: de combien le prix a bougé après ce trade}
        self.verifies = set()  # coins qu'il a l'air de garder, et dont on a cherché la vente ailleurs
        self.gagnants = set()  # le coin qui l'a fait remarquer
        self.souple = False    # joue-t-il des coins tout neufs ? Le bot ne les copie alors que tant qu'ils sont petits
        try:
            self.e = json.loads(fichier.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.e = {"vus": {}, "file": [], "etudies": 0}
        self.e.setdefault("espoirs", {})  # {wallet: [jour où le revoir, pseudo]}
        self.e.setdefault("achats", [])   # [heure, trader, coin, signature, souple] : achats à regarder de plus près
        self.e.setdefault("autour", {})   # {coin: [souple, {wallet qui l'a acheté avec un trader suivi : heure}]}
        self.e.setdefault("echanges", {})  # {compte d'échange : {"vu": heure, "lus": {compte: signature}, "envois": {wallet: heure}}}
        date, *lus = (DEJA_LUS.read_text(encoding="utf-8") if DEJA_LUS.exists() else "").split() or [""]
        self.lus = set(lus) if date > c.jour(-REVOIR_J) else set()

    def sauver(self):
        limite = time.time() / 86400 - REVOIR_J
        self.e["vus"] = {w: jour for w, jour in self.e["vus"].items() if jour > limite}
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.e), encoding="utf-8")
        tmp.replace(self.fichier)

    def deja_vu(self, wallet):
        return wallet[:12] in self.e["vus"] or wallet[:8] in self.lus

    def lire(self, methode, *parametres):
        """Une lecture de la blockchain, à son tour, quand le bot n'en a pas besoin. En cas de panne, on patiente :
        abandonner ferait perdre toute l'étude en cours."""
        debut, pause = time.time(), 5
        while True:
            pause_methode = PAUSE_RARES if methode in c.RARES else PAUSE
            while (attente := self.lectures.get(methode, 0) + pause_methode - time.time()) > 0:
                time.sleep(attente)  # `preuves.py` lit aussi des transactions
            while self.occupe():
                time.sleep(1)
            self.lectures[methode] = time.time()
            try:
                return c.rpc(methode, *parametres, delai=c.ARCHIVES, patience=DEBORDE)
            except c.ErreurApi as e:
                # Quand Solana répond clairement non, insister n'y change rien.
                non = str(e).startswith("Solana ") and "try again" not in str(e)
                if "skipped" in str(e) or time.time() - debut > (60 if non else PATIENCE):
                    raise
            time.sleep(pause)
            pause = min(60, pause + 5)

    def transaction(self, signature):
        """Une transaction que Solana a lui-même listée. Certains de ses serveurs ne la trouvent pas : on redemande."""
        for _ in range(ESSAIS_LECTURE):
            if tx := self.lire("getTransaction", signature, {
                    "encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 1}):
                return tx
        return None

    # ------------------------------------------------------------ qui étudier ?

    def candidats(self):
        """[(wallet, pseudo)] de la liste de départ. Une date en plus : il est inutile de l'étudier avant."""
        return [(wallet, mots[0] if mots else wallet) for wallet, *mots in self.liste()
                if [m for m in mots[1:] if m != SOUPLE and not m.startswith(GAGNANT)] <= [c.jour()]]

    def liste(self):
        lignes = CANDIDATS.read_text(encoding="utf-8").splitlines() if CANDIDATS.exists() else []
        return [l.split() for l in lignes if l.strip() and not l.startswith("#")]

    def remarque(self, wallet):
        """Le coin gagnant grâce auquel on a remarqué ce wallet, s'il y en a un."""
        return {m[len(GAGNANT):] for l in self.liste() if l[0] == wallet for m in l if m.startswith(GAGNANT)}

    def suivant(self):
        """(wallet, nom) du prochain trader à étudier. None si le tirage n'a rien donné."""
        for wallet, (jour, nom) in self.e["espoirs"].items():
            if jour <= time.time() / 86400:
                return wallet, nom
        # Une étude sur deux seulement : ils sont nombreux, et jouent tous les mêmes coins.
        if self.e["etudies"] % 2 == 0 and (compagnons := self.compagnons()):
            return compagnons[0], c.court(compagnons[0])
        for wallet, nom in self.candidats():
            if not self.deja_vu(wallet):
                return wallet, nom
        if not self.e["file"]:
            self.tirer()
        while self.e["file"]:
            wallet = self.e["file"].pop(0)
            if not self.deja_vu(wallet):
                return wallet, c.court(wallet)
        return None

    def compagnons(self):
        """Ceux qui achètent souvent les mêmes coins que nos traders, le plus assidu d'abord. Sans les doubles : mêmes
        coins, aux mêmes secondes qu'un trader suivi ou déjà étudié. C'est la même personne, ou un bot qui la copie."""
        achats, suivis = {}, self.suivis()
        for mint, (_, heures) in self.e["autour"].items():
            for wallet, heure in heures.items():
                achats.setdefault(wallet, {})[mint] = heure
        connus = [a for w, a in achats.items() if w in suivis or self.deja_vu(w)]

        def double(a):
            return any(sum(abs(a[m] - b[m]) <= DOUBLE for m in a if m in b) >= max(COMPAGNON, 0.8 * len(a)) for b in connus)
        return [w for w, a in sorted(achats.items(), key=lambda x: -len(x[1]))
                if len(a) >= COMPAGNON and w not in suivis and not self.deja_vu(w) and not double(a)]

    def tirer(self):
        """Lit quelques trades fomo tout récents, et met de côté les wallets qui ont de l'argent."""
        recents = [s for s in self.lire("getSignaturesForAddress", PAYEUR, {"limit": 1000}) if not s["err"]]
        if not recents:
            raise c.ErreurApi("aucun trade fomo récent")
        for s in random.sample(recents, min(TIRAGE, len(recents))):
            tx = self.transaction(s["signature"])
            wallet = next((k["pubkey"] for k in tx["transaction"]["message"]["accountKeys"]
                           if k["signer"] and k["pubkey"] != PAYEUR), None) if tx else None
            if not wallet or self.deja_vu(wallet) or wallet in self.e["file"]:
                continue
            t = self.trade(tx, wallet)
            # Ses dollars avant l'achat, ou après la vente.
            fortune = max(solde(tx, wallet, c.USDC, cle) for cle in ("preTokenBalances", "postTokenBalances")) / 1e6
            if t and fortune >= FORTUNE_MIN and t["dollars"] >= MISE_MIN:
                self.e["file"].append(wallet)
        self.sauver()

    def noter_achat(self, wallet, mint, signature, souple):
        """Un trader suivi vient d'acheter ce coin : on regardera bientôt qui d'autre l'achète."""
        if mint not in self.e["autour"] and all(a[2] != mint for a in self.e["achats"]):
            self.e["achats"].append([time.time(), wallet, mint, signature, souple])

    def regarder_autour(self, wallet, mint, signature, souple):
        """Retient qui a acheté ce coin juste avant et juste après lui. Ceux qui reviennent d'un coin à l'autre ont
        bien plus de chances d'être bons qu'un inconnu : souvent, ils ont les mêmes informations."""
        tx = self.transaction(signature)
        marche = coffre(tx, mint, wallet)
        avant = self.lire("getSignaturesForAddress", marche, {"before": signature, "limit": 2 * VOISINS})
        for secondes in 0.8 * RECUL, 60, 15:  # plus près de lui si le coin s'échange à toute allure
            borne = self.borne(tx["slot"] + round(secondes / BLOC))
            apres = self.lire("getSignaturesForAddress", marche, {"before": borne, "until": signature, "limit": 1000})
            if len(apres) < 1000:
                break
        heures = {wallet: tx["blockTime"]}
        for liste in avant, apres[::-1]:
            for s in [s for s in liste if not s["err"]][:VOISINS]:
                tx = self.transaction(s["signature"])
                for k in tx["transaction"]["message"]["accountKeys"] if tx else ():
                    qui = k["pubkey"]
                    if k["signer"] and solde(tx, qui, mint, "postTokenBalances") > solde(tx, qui, mint, "preTokenBalances"):
                        heures[qui] = min(tx["blockTime"], heures.get(qui, tx["blockTime"]))
        self.e["autour"][mint] = [souple, heures]
        self.e["autour"] = dict(list(self.e["autour"].items())[-COINS_VUS:])

    # ------------------------------------------------------------ un trader suivi a-t-il un nouveau wallet ?

    def suite(self):
        """La fiche d'un nouveau wallet d'un trader suivi, sinon None. Les meilleurs en changent souvent pour ne pas être
        copiés, et s'en servent quelques jours avant de laisser les anciens. Mais tous envoient leur argent aux mêmes
        comptes d'échange (`echange`, le principal, et `depots`, les autres)."""
        for fiche, dernier, connus in self.personnes():
            echange = self.e["echanges"].setdefault(fiche["echange"], {"vu": 0, "envois": {}})
            actif = time.time() - dernier < SILENCE_J * 86400
            if time.time() - echange["vu"] < SUITE_H[actif] * 3600:
                continue
            echange["vu"] = time.time()
            for compte in fiche["echange"], *fiche.get("depots", ()):
                self.lire_envois(compte, echange)
            # Un wallet qui s'arrête après son envoi ne servira plus : seuls comptent ses achats d'après.
            depuis = time.time() - SUITE_J * 86400 if actif else dernier
            coins = {w: self.coins_achetes(w, max(depuis, heure)) for w, heure in echange["envois"].items()
                     if w not in connus}
            if actif:  # s'il n'achetait pas les mêmes coins que les traders suivis, ce wallet lui servirait à autre chose
                notres = {*self.e["autour"], *(mint for _, _, mint, *_ in self.e["achats"])}
                coins = {w: achetes & notres for w, achetes in coins.items()}
            for wallet in sorted((w for w in coins if len(coins[w]) >= SUITE_COINS), reverse=True,
                                 key=lambda w: (len(coins[w]), echange["envois"][w])):
                # Il hérite de la confiance gagnée par les autres, sauf si ses propres copies disent le contraire.
                _, resultat, _ = self.etudier(wallet, *JUGER_SUITE)
                sien = c.lire_resultat(resultat)
                print(f"{c.court(wallet)}, autre wallet de {fiche['nom']} : {resultat}", flush=True)
                if resultat.startswith("trop peu") or sien[0] and c.chances(*sien) >= JUGER_SUITE[1] * c.BONS:
                    return {**{cle: fiche[cle] for cle in ("resultat", "souple", "echange", "depots") if cle in fiche},
                            "wallet": wallet, "depuis": time.time(),
                            "nom": f"{c.court(wallet)}, suite de {fiche['nom'].split(', suite de ')[-1]}"}
        return None

    def lire_envois(self, adresse, echange):
        """Note les wallets qui ont envoyé de l'argent à cette adresse depuis la dernière fois, et l'heure de leur premier
        envoi. Les dollars, monnaie de fomo, arrivent sur un autre compte."""
        lus = echange.setdefault("lus", {})
        for compte in [adresse, *self.comptes_dollars(adresse)]:
            depuis = {"until": lus[compte]} if compte in lus else {}
            liste = self.lire("getSignaturesForAddress", compte, {"limit": ENVOIS_LUS, **depuis})
            for s in reversed([s for s in liste if not s["err"]]):
                tx = self.transaction(s["signature"])
                if not tx:
                    continue
                cles, meta = tx["transaction"]["message"]["accountKeys"], tx["meta"]
                if compte == adresse:
                    soldes = {k["pubkey"]: (apres - avant) / c.LAMPORTS
                              for k, avant, apres in zip(cles, meta["preBalances"], meta["postBalances"])}
                else:
                    soldes = {w: (solde(tx, w, c.USDC, "postTokenBalances") - solde(tx, w, c.USDC, "preTokenBalances")) / 10**6
                              for w in (adresse, *(k["pubkey"] for k in cles))}
                qui = min(soldes, key=soldes.get)
                # Il a signé son envoi. Un marché où cette personne vend un coin la paie aussi, mais ne signe rien.
                if soldes.get(adresse, 0) >= ENVOI_MIN[compte != adresse] and any(
                        k["signer"] for k in cles if k["pubkey"] == qui):
                    echange["envois"].setdefault(qui, tx["blockTime"])
            if liste:
                lus[compte] = liste[0]["signature"]

    def coins_achetes(self, wallet, heure):
        """Les coins que ce wallet a achetés depuis cette heure, d'après ses trente dernières transactions."""
        liste = self.lire("getSignaturesForAddress", wallet, {"limit": 100})
        if len(liste) == 100 and liste[0]["blockTime"] - liste[-1]["blockTime"] < MACHINE:
            return set()
        liste = [s for s in liste if not s["err"] and s["blockTime"] > heure]
        ordres = [c.analyser_tx(tx, wallet) for s in liste[:30] if (tx := self.transaction(s["signature"]))]
        return {ordre["mint"] for ordre in ordres if ordre and ordre["sens"] == "achat"}

    # ------------------------------------------------------------ aurait-on gagné à le copier ?

    def trade(self, tx, wallet):
        """Son achat ou sa vente, avec de quoi retrouver ensuite le prix du coin sur ce marché."""
        ordre = c.analyser_tx(tx, wallet)
        if not ordre or not ordre["valeur"]:
            return None
        compte = coffre(tx, ordre["mint"], wallet)
        return {"heure": tx["blockTime"], "sens": ordre["sens"], "mint": ordre["mint"], "quantite": ordre["quantite"],
                "dollars": ordre["valeur"] * (1 if ordre["en_usd"] else self.prix_sol()),
                "repere": {"marche": compte, "prix": prix_marche(tx, ordre["mint"], compte), "bloc": tx["slot"],
                           "reste": contenu(tx, compte),
                           "signature": tx["transaction"]["signatures"][0],
                           "tirelire": tirelire(tx, ordre["mint"], wallet)}}

    def prix_sol(self):
        """Dollars pour un SOL, demandés une fois par jour."""
        if time.time() - self.sol[0] > 86400:
            self.sol = time.time(), c.coter(c.SOL, c.USDC, c.LAMPORTS) / 1e6
        return self.sol[1]

    def gains(self, positions, **ecarts):
        """Gain de chaque copie. Ce qu'il n'a pas vendu compte au prix du jour, ou pour rien si c'est invendable.
        Le bot, lui, revend tout au bout de 30 jours : ce que le trader gagne après ne compte pas."""
        ouverts = [p["mint"] for p in positions if p["fin"] is None]
        actuels = {t["id"]: (t.get("usdPrice") or 0) / 10 ** t["decimals"]
                   for fiches in c.par_paquets("/tokens/v2/search", "query", ouverts, 100) for t in fiches
                   if (t.get("liquidity") or 0) >= c.LIQUIDITE_MIN * self.prix_sol()}
        gains = []
        for p in positions:
            actuel, fin = actuels.get(p["mint"], 0), p["debut"] + c.DUREE_MAX_J * 86400
            apres = [prix for heure, _, prix in p["ventes"] if heure > fin]
            if apres or (p["fin"] is None and time.time() > fin):  # au mieux, on aurait revendu au prix d'achat
                actuel = min(p["prix"], apres[0] if apres else actuel)
                p = {**p, "ventes": [v for v in p["ventes"] if v[0] <= fin], "fin": None}
            gains.append(c.gain_copie(p, actuel, **ecarts))
        return gains

    def copiables(self, trades):
        """Ses coins, du plus ancien au plus récent, sans ceux que le bot n'aurait pas copiés : déjà trop gros à son
        achat, encore trop petits, montés trop vite, ou revendus avant que notre copie n'arrive. Et sans le coin gagnant
        qui l'a fait remarquer : parmi des milliers d'acheteurs, il ne prouve rien, et gonflerait ses chances."""
        limite = time.time() - RECENT_J * 86400
        positions = sorted((p for p in c.lire_positions(trades) if p["mise"] >= c.ACHAT_MIN and p["debut"] < limite
                            and (not p["ventes"] or p["ventes"][0][0] - p["debut"] > self.attente)),
                           key=lambda p: p["debut"])
        inconnus = [p["mint"] for p in positions if p["mint"] not in self.fiches]
        self.fiches.update(dict.fromkeys(inconnus, (0, {})))
        for fiches in c.par_paquets("/tokens/v2/search", "query", inconnus, 100):
            self.fiches.update((t["id"], ((t.get("circSupply") or 0) * 10 ** t["decimals"],
                                          {k: t.get(k) for k in ("createdAt", "firstPool", "graduatedAt")}))
                               for t in fiches)
        return [p for p in positions for offre, dates in [self.fiches[p["mint"]]]
                if p["mint"][:8] not in self.gagnants and p["prix"] * offre <= c.CAP_MAX
                and not (self.souple and self.valeur(p, offre) > c.CAP_SOUPLE)
                and not c.trop_vite(dates, p["debut"]) and not trop_petit(p["achat"])]

    def valeur(self, p, offre):
        """Ce que valait le coin à son achat, en SOL."""
        prix = p["achat"]["prix"]
        return prix[1] * offre / c.LAMPORTS if prix and prix[0] == c.SOL else p["prix"] * offre / self.prix_sol()

    def est_souple(self, wallet):
        """Joue-t-il des coins tout neufs, encore chez quelques wallets ? C'est écrit dans la liste, ou on l'a vu
        acheter surtout avec des traders qui en jouent."""
        communs = [souple for souple, wallets in self.e["autour"].values() if wallet in wallets]
        return sum(communs) > len(communs) / 2 or any(l[0] == wallet and SOUPLE in l for l in self.liste())

    def ventes_ailleurs(self, wallet, trades, liste):
        """Certains achètent dans fomo, puis revendent dans une autre application, en SOL : leur compte en dollars n'en
        montre rien, et on croit qu'ils gardent le coin. Le compte où ils le rangeaient, lui, montre tout."""
        for p in self.copiables(trades):
            if p["fin"] is None and p["achat"]["tirelire"] and p["mint"] not in self.verifies:
                self.verifies.add(p["mint"])
                tout = self.lire("getSignaturesForAddress", p["achat"]["tirelire"], {"limit": 1000})
                for s in [s for s in tout if not s["err"] and s["signature"] not in liste][:AILLEURS_MAX]:
                    tx = self.transaction(s["signature"])
                    if tx and (t := self.trade(tx, wallet)):
                        trades.append(t)

    def comptes_dollars(self, wallet):
        return [a["pubkey"] for a in self.lire("getTokenAccountsByOwner", wallet, {"mint": c.USDC},
                                               {"encoding": "jsonParsed", "commitment": "confirmed"})["value"]]

    def mouvements(self, wallet):
        """Ses 1 000 dernières transactions, de la plus récente à la plus ancienne. Dans fomo on paie en dollars : le
        compte en dollars d'un trader ne montre que ses trades, alors que son wallet est plein de publicités et de
        cadeaux. Un trader lent, qu'on ne reconnaît que sur des mois, passait ainsi inaperçu. D'autres paient en SOL."""
        self.compte = wallet
        toutes = self.lire("getSignaturesForAddress", wallet, {"limit": PAGE})
        reussies = [s for s in toutes if not s["err"]]
        if len(reussies) < SIGNATURES_MIN or time.time() - reussies[0]["blockTime"] > INACTIF_J * 86400:
            return toutes  # trop peu de trades, ou il a arrêté : le reste ne changerait rien
        compte, dollars = max(((a, self.lire("getSignaturesForAddress", a, {"limit": PAGE}))
                               for a in self.comptes_dollars(wallet)), key=lambda cl: len(cl[1]), default=("", []))
        if len(dollars) < SIGNATURES_MIN:
            return toutes
        vues = {s["signature"] for s in dollars}
        autres = [s for s in toutes if s["signature"] not in vues and not s["err"]]
        if len(autres) > 0.1 * len(toutes):  # paie-t-il aussi en SOL ?
            trades = 0
            for n, s in enumerate(autres[::len(autres) // SONDAGE[0] + 1], 1):
                tx = self.transaction(s["signature"])
                trades += bool(tx and self.trade(tx, wallet))
                if trades == SONDAGE[2]:
                    return toutes
                if n >= SONDAGE[1] and not trades:
                    break
        self.compte = compte
        return dollars

    def trop_rapide(self, wallet, signatures, jours):
        """Fait-il trop de trades par jour ? Un tiers de ceux qu'on croit rapides sont des traders calmes, noyés sous les
        publicités : on relit quelques-unes de leurs transactions, d'un bout à l'autre de la liste."""
        limite, essais, trades = PAR_JOUR
        par_jour = len(signatures) / max(JOURS_MIN, jours)
        if par_jour <= limite:
            return False
        lues = [self.transaction(s["signature"]) for s in signatures[::len(signatures) // essais + 1]]
        return par_jour * sum(bool(tx and self.trade(tx, wallet)) for tx in lues) / len(lues) > trades

    def etudier(self, wallet, juger=JUGER, doute=DOUTE):
        """Aurait-on gagné à le copier ? Renvoie (vrai ou faux, explication, chances qu'il soit vraiment bon : zéro
        s'il n'y a pas de quoi le revoir). On peut l'écarter à partir de `juger` coins, si ses chances passent sous
        la part `doute` de celles d'un inconnu."""
        for memoire in self.fiches, self.releves, self.verifies:
            memoire.clear()  # sinon la mémoire du petit serveur se remplirait, mois après mois
        self.gagnants, self.souple = self.remarque(wallet), self.est_souple(wallet)
        toutes = self.mouvements(wallet)
        signatures = [s for s in toutes if not s["err"]]
        if len(signatures) < SIGNATURES_MIN:
            return False, f"trop peu de trades ({len(signatures)})", 0
        if time.time() - signatures[0]["blockTime"] > INACTIF_J * 86400:
            return False, "il ne trade plus", 0
        jours = (signatures[0]["blockTime"] - signatures[-1]["blockTime"]) / 86400
        if len(toutes) == PAGE and jours < JOURS_MIN or self.trop_rapide(wallet, signatures, jours):
            return False, "trop rapide pour être copié", 0

        limite = time.time() - RECENT_J * 86400
        recentes = [s for s in signatures if s["blockTime"] > limite]
        anciennes, avant = max(1, len(signatures) - len(recentes)), len(recentes)  # `avant` : lues avant les autres
        if avant > RECENTES_MAX:
            signatures, avant = signatures[avant:] + recentes, 0

        trades, suivi, liste = [], False, {s["signature"] for s in toutes}
        for n, s in enumerate(signatures, 1):
            tx = self.transaction(s["signature"])
            if tx and (t := self.trade(tx, wallet)):
                trades.append(t)
            if n == 60 and len(trades) < 8:
                return False, "la plupart de ses transactions ne sont pas des trades de coins", 0
            if n % 10:
                continue
            positions = self.copiables(trades)
            # S'il devait avoir assez de coins, il en aurait déjà montré plus : sauf une fois sur vingt.
            attendus = COINS_MIN * min(max(0, n - avant), anciennes) / anciennes
            if len(positions) < COINS_MIN and au_plus(len(positions), attendus) < 0.05:
                return False, ("il trade toujours les mêmes coins, ou les revend trop vite" if len(signatures) >= 150
                               else f"trop peu de coins gardés assez longtemps ({len(positions)})"), 0
            if len(positions) >= juger:
                self.ventes_ailleurs(wallet, trades, liste)
                positions = self.copiables(trades)
            if len(positions) >= juger:
                juger = len(positions) + max(1, len(positions) // 10)
                gains = self.gains(positions)
                # Les vrais bons achètent rarement plus d'un coin par jour : au-delà, ses chances comptent moins.
                jours = max(1, (positions[-1]["debut"] - positions[0]["debut"]) / 86400)
                par_jour = max(1, (len(positions) - 1) / jours)
                if chances(gains) / par_jour ** 1.5 < min(doute, len(gains) / 40) * c.BONS:
                    return False, texte(gains), 0
            if not suivi and len(positions) >= SUIVI[0]:
                suivi = True
                if self.trop_suivi(positions):
                    return False, "le prix monte trop vite après lui", 0
        self.ventes_ailleurs(wallet, trades, liste)
        positions = self.copiables(trades)
        gains = self.gains(positions)
        if len(positions) < COINS_MIN:
            return False, f"trop peu de coins gardés assez longtemps ({len(positions)})", chances(gains)
        if chances(gains) < c.CHANCE_ESSAI:
            return False, texte(gains), chances(gains)
        crees = sum(t.get("dev") == wallet for fiches in c.par_paquets(
            "/tokens/v2/search", "query", [p["mint"] for p in positions], 100) for t in fiches)
        if crees > 0.1 * len(positions):
            return False, "il crée lui-même une partie de ses coins", 0

        # Dernier contrôle : que vaut le coin quand notre copie arrive vraiment ?
        ecarts = self.ecarts_reels(positions)
        if len(ecarts) < ESSAIS_PRIX / 2:
            return False, "vrais prix introuvables pour ses coins", 0
        hausses = [h for h, _ in ecarts if h <= c.HAUSSE_MAX]  # au-delà, le bot n'achète pas
        if len(hausses) < len(ecarts) / 2:
            return False, "le prix monte trop vite après lui", 0
        moyens = {"hausse": max(0.0, statistics.mean(hausses)), "baisse": max(0.0, statistics.mean(b for _, b in ecarts))}
        gains = self.gains(positions, **moyens)
        if chances(gains) >= c.CHANCE_ESSAI:  # il a l'air bon : cette fois, coin par coin
            gains = self.gains_reels(positions, **moyens)
        if chances(gains) >= c.CHANCE_ESSAI and len(toutes) == PAGE:
            gains = self.remonter(wallet, trades, liste, toutes[-1], moyens)
        return chances(gains) >= c.CHANCE_ESSAI, texte(gains), chances(gains)

    def remonter(self, wallet, trades, liste, derniere, moyens):
        """Était-il déjà bon avant ses 1 000 dernières transactions ? On l'a remarqué pour ses résultats récents, qui
        doivent souvent beaucoup à la chance : l'un d'eux, à +34 % par copie sur 21 coins, n'était qu'à +3 % sur 190."""
        debut = derniere["blockTime"]  # avant, l'écart moyen suffit pour l'instant
        for _ in range(PAGES_AVANT):
            page = self.lire("getSignaturesForAddress", self.compte, {"limit": PAGE, "before": derniere["signature"]})
            for s in page:
                tx = self.transaction(s["signature"]) if not s["err"] and s["signature"] not in liste else None
                if tx and (t := self.trade(tx, wallet)):
                    trades.append(t)
            liste.update(s["signature"] for s in page)
            self.ventes_ailleurs(wallet, trades, liste)
            liste.update(t["repere"]["signature"] for t in trades)
            gains = self.gains_reels(self.copiables(trades), **moyens, depuis=debut)
            if len(page) < PAGE or chances(gains) < c.CHANCE_ESSAI:
                break
            derniere = page[-1]
        if chances(gains) >= c.CHANCE_ESSAI:  # ses anciens coins s'envolaient-ils aussi ? L'un passait de +12 % à +8 %
            gains = self.gains_reels(self.copiables(trades)[-ANCIENS:], **moyens)
        return gains

    # ------------------------------------------------------------ à quel prix serait-on arrivé ?

    def trop_suivi(self, positions):
        """D'autres bots le copient-ils déjà ? Vu sur ses derniers coins, avant de lire tous les autres."""
        hausses = []
        for p in positions[:-2 * SUIVI[1] - 1:-1]:
            if len(hausses) < SUIVI[1] and p["achat"]["prix"]:
                hausses.append(self.ecart(p["mint"], p["achat"]))
        return sum(h is not None and h > c.HAUSSE_MAX for h in hausses) >= SUIVI[2]

    def ecarts_reels(self, positions):
        """[(hausse avant notre achat, baisse avant notre vente)], aux vrais prix de la blockchain. Sur ses
        derniers coins : un bon trader finit par être copié par d'autres bots, et le prix s'envole alors."""
        vendus = [p for p in positions if p["ventes"] and p["achat"]["prix"] and p["vente"]["prix"]]
        ecarts = []
        for p in vendus[:-2 * ESSAIS_PRIX - 1:-1]:
            if len(ecarts) == ESSAIS_PRIX:
                break
            achat = self.ecart(p["mint"], p["achat"])
            vente = self.ecart(p["mint"], p["vente"]) if achat is not None else None
            if vente is not None:
                ecarts.append((achat, -vente))
        return ecarts

    def gains_reels(self, positions, hausse, baisse, depuis=0):
        """Le gain de chaque copie à son vrai prix, ou à l'écart moyen s'il est introuvable, sans les coins que le bot
        aurait refusés : ce sont souvent les meilleurs, ceux qui s'envolent. Un trader passait ainsi de +16 % à +4 %."""
        gains = []
        for p in positions:
            recent = p["debut"] >= depuis
            achat = self.ecart(p["mint"], p["achat"]) if recent and p["achat"]["prix"] else None
            if achat is not None and achat > c.HAUSSE_MAX:
                continue
            vente = self.ecart(p["mint"], p["vente"]) if recent and p["ventes"] and p["vente"]["prix"] else None
            gains += self.gains([p], hausse=hausse if achat is None else max(-FAVEUR_MAX, achat),
                                baisse=baisse if vente is None else max(-FAVEUR_MAX, -vente))
        return gains

    def ecart(self, mint, repere):
        """De combien le prix diffère du sien au moment où notre copie serait arrivée. Il le fait bouger lui-même :
        après une grosse vente dans un petit marché, il reste parfois 20 % de moins pour nous."""
        if repere["signature"] not in self.releves:
            self.releves[repere["signature"]] = self.relever(mint, repere)
        return self.releves[repere["signature"]]

    def borne(self, debut):
        """La première transaction de ce bloc, ou d'un des suivants s'il a été sauté : un point de repère dans le
        temps pour lire l'historique d'un marché."""
        for numero in range(debut, debut + 5):
            try:
                bloc = self.lire("getBlock", numero, {"transactionDetails": "signatures", "rewards": False,
                                                      "commitment": "confirmed", "maxSupportedTransactionVersion": 1})
            except c.ErreurApi as e:
                if "skipped" not in str(e):
                    raise
                continue
            if bloc and bloc.get("signatures"):
                return bloc["signatures"][0]
        return None

    def relever(self, mint, repere):
        monnaie, paye, prix, fictifs = repere["prix"]
        borne = self.borne(repere["bloc"] + round(self.attente / BLOC))
        if not borne:
            return None
        suite = self.lire("getSignaturesForAddress", repere["marche"], {
            "before": borne, "until": repere["signature"], "limit": 1000})
        for s in suite[:4]:
            tx = self.transaction(s["signature"])
            apres = tx and prix_marche(tx, mint, repere["marche"])
            if apres and apres[0] == monnaie:
                return min(9, apres[2] / paye - 1)
            # Des robots inondent les coins très suivis de transactions qui n'échangent rien. Le prix se déduit alors de
            # ce qu'il reste dans le coffre : deux fois moins de tokens, prix multiplié par quatre.
            reste = contenu(tx, repere["marche"]) if tx else None
            if reste is not None and fictifs:
                reste = max(reste, DEPART)
            if reste and repere["reste"]:
                return min(9, prix / paye * ((repere["reste"] + fictifs) / (reste + fictifs)) ** 2 - 1)
        return None if suite else prix / paye - 1  # personne n'a tradé entre-temps : c'est le prix qu'il a laissé

    # ------------------------------------------------------------ boucle

    def tour(self):
        """Étudie un trader de plus. Renvoie sa fiche s'il mérite d'être essayé, sinon None."""
        if self.e["achats"] and time.time() - self.e["achats"][0][0] > RECUL:
            _, *achat = self.e["achats"].pop(0)
            try:
                self.regarder_autour(*achat)
            except Exception as e:  # tant pis pour ce coin : il y en aura d'autres
                print(f"Acheteurs de {achat[1]} non lus : {e!r}", flush=True)
            self.sauver()
            return None
        try:
            if fiche := self.suite():
                self.sauver()
                return fiche
        except Exception as e:  # on réessaiera dans quelques heures
            print(f"Autres wallets des traders suivis non lus : {e!r}", flush=True)
        choix = self.suivant()
        if not choix:
            return None
        wallet, nom = choix
        try:
            bon, resultat, chance = self.etudier(wallet)
        except c.ErreurApi as e:  # panne : on recommencera, mais pas sans fin
            self.echecs[wallet] = self.echecs.get(wallet, 0) + 1
            if self.echecs[wallet] < 3:
                raise
            bon, resultat, chance = False, f"non vérifié ({e})", 0
        except Exception as e:  # des données inattendues sur un wallet ne bloquent pas les autres
            bon, resultat, chance = False, f"non vérifié ({e!r})", 0
        aujourdhui = int(time.time() / 86400)
        self.e["vus"][wallet[:12]] = aujourdhui
        self.e["etudies"] += 1
        self.e["espoirs"].pop(wallet, None)
        espoir = chance >= ESPOIR and not bon
        if espoir:
            self.e["espoirs"][wallet] = [aujourdhui + ESPOIR_J, nom]
        self.sauver()
        print(f"{'✅' if bon else '❌'} {nom} : {resultat}"
              + (f". Prometteur, à revoir dans {ESPOIR_J} jours" if espoir else ""), flush=True)
        if not bon:
            return None
        return {"wallet": wallet, "nom": nom, "resultat": resultat, "depuis": time.time(), "souple": self.souple}


def au_plus(nombre, attendus):
    """Probabilité de n'en voir que `nombre`, ou moins, quand on en attend `attendus` (loi de Poisson)."""
    return math.exp(-attendus) * sum(attendus ** i / math.factorial(i) for i in range(nombre + 1))


def erreur_type(gains):
    return statistics.stdev(gains) / math.sqrt(len(gains))


def chances(gains):
    return c.chances(len(gains), sum(gains), sum(g * g for g in gains))


def texte(gains):
    return f"{statistics.mean(gains):+.0%} par copie, à {1.64 * erreur_type(gains):.0%} près ({len(gains)} coins)"
