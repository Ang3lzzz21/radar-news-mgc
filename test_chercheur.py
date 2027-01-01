"""La recherche de traders, contre une fausse blockchain où l'on choisit ce que chaque trader gagne."""
import itertools
import json
import time

import pytest

import chercheur as h
import copieur as c
from test_copieur import USDC, WSOL
from test_copieur import tx as simple

JOUR = 86400
BON, NUL, ECHANGE = "B" * 44, "N" * 44, "E" * 44  # deux wallets, et un compte d'échange



class Chaine:
    """`fois` : à combien de fois le prix d'achat le trader revend chaque coin, à tour de rôle.
    `apres` (à tour de rôle aussi), `sortie` : prix par rapport au sien quand notre copie arrive."""
    def __init__(self, monkeypatch, tmp_path):
        self.lus, self.demandes, self.pannes, self.pauses = [], [], [], []
        self.fois, self.apres, self.sortie, self.coins, self.delai = [2.0], [1.0], 1.0, 40, 3600
        self.createur, self.invendus, self.actuel, self.liquidite, self.bruit, self.age = "x", 0, 9.0, 1e6, 0, 3
        self.txs, self.fomo, self.monnaie, self.pas = {}, [], USDC, 1
        self.offre, self.offres_lues, self.inconnu = [20_000], [], ""  # chaque coin s'achète 1 $ : 20 000 $ en tout
        self.virements = 0                              # mouvements de dollars qui ne sont pas des trades
        self.ailleurs = 0                               # un coin sur tant est revendu dans une autre application, en SOL
        self.vite, self.achats = 0, {}                  # un coin sur tant est monté trop vite ; heure de chaque achat
        self.petits = 0                                 # un coin sur tant est acheté à sa naissance, sur pump.fun
        self.voisins = {}                               # {coin: (trades avant l'achat d'un trader suivi, trades après)}
        self.envois, self.envois_dollars = [], []       # transactions du compte d'échange ECHANGE
        self.ailleurs_envois = {}                       # {autre compte où quelqu'un envoie de l'argent : ses transactions}
        self.perdues = []                               # celles que le prochain serveur interrogé ne trouvera pas
        monkeypatch.setattr(c, "rpc", self.rpc)
        monkeypatch.setattr(c, "jupiter", self.jupiter)
        monkeypatch.setattr(c, "coter", lambda *a: 100 * 10**6)  # 1 SOL = 100 $
        monkeypatch.setattr(h, "CANDIDATS", tmp_path / "candidats.txt")
        monkeypatch.setattr(h, "DEJA_LUS", tmp_path / "deja_lus.txt")
        self.avance, heure = 0, time.time
        monkeypatch.setattr(h.time, "sleep", self.dormir)
        monkeypatch.setattr(h.time, "time", lambda: heure() + self.avance)

    def dormir(self, secondes):
        self.pauses.append(secondes)
        self.avance += secondes

    def jupiter(self, chemin, query):
        assert chemin == "/tokens/v2/search"
        self.offres_lues.append(query.count(",") + 1)
        return [{"id": m, "dev": self.createur, "usdPrice": self.actuel, "decimals": 6, "liquidity": self.liquidite,
                 "circSupply": self.offre[int(m[1:4]) % len(self.offre)], **self.dates(m)}
                for m in query.split(",") if m != self.inconnu]

    def dates(self, mint):
        """Un coin sur `vite` : né cinq minutes avant l'achat du trader, sur le grand marché deux minutes après."""
        vite = self.vite and int(mint[1:4]) % self.vite == 0
        return {k: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.achats.get(mint, JOUR) - avant))
                for k, avant in (("createdAt", 300 if vite else 3000), ("graduatedAt", 180 if vite else 2000))}

    def tx(self, signature, wallet, mint, heure, bloc, dollars, unites, prix, monnaie=USDC, solde=0):
        """Échange dans un marché dont les réserves donnent `prix` (en dollars par unité) après coup."""
        par = 1e6 if monnaie == USDC else 1e7           # unités de monnaie par dollar
        reserve, argent = 10**12, round(10**12 * prix * par)

        def b(i, m, proprio, n):
            return {"accountIndex": i, "mint": m, "owner": proprio, "uiTokenAmount": {"amount": str(round(n))}}
        return {"slot": bloc, "blockTime": heure, "transaction": {"signatures": [signature], "message": {"accountKeys": [
            {"pubkey": k, "signer": k in (h.PAYEUR, wallet)} for k in
            (h.PAYEUR, wallet, "coffre " + mint, "caisse " + mint, f"jetons {mint} {wallet}", "marche " + mint, "argent " + wallet)]}},
            "meta": {"err": None, "fee": 5000, "preBalances": [10**9] * 7, "postBalances": [10**9] * 7,
                     "preTokenBalances": [b(2, mint, "marche " + mint, reserve + unites), b(4, mint, wallet, max(0, -unites)),
                                          b(3, monnaie, "marche " + mint, argent - dollars * par),
                                          b(6, monnaie, wallet, (solde + max(0, dollars)) * par)],
                     "postTokenBalances": [b(2, mint, "marche " + mint, reserve), b(4, mint, wallet, max(0, unites)),
                                           b(3, monnaie, "marche " + mint, argent),
                                           b(6, monnaie, wallet, (solde + max(0, -dollars)) * par)]}}

    def naissance(self, tx, dollars, unites):
        """Le même échange, dans un coin de pump.fun : 30 SOL et 1,073 milliard de tokens au départ, en partie fictifs."""
        meta, fois = tx["meta"], 1.073e15 / 30e9 * 1e9 / 10**8  # un SOL vaut 100 $
        for cle in ("preTokenBalances", "postTokenBalances"):
            meta[cle] = [b for b in meta[cle] if b["accountIndex"] != 3]  # le marché garde ses SOL à part
            for b in meta[cle]:
                n = int(b["uiTokenAmount"]["amount"])
                if b["accountIndex"] in (2, 4):
                    n = 10**15 + n * fois - 10**12 * fois if b["accountIndex"] == 2 else n * fois
                    b["uiTokenAmount"] = {"amount": str(round(n))}
        meta["postBalances"][5] += round(dollars * 1e7)

    def trader(self, wallet):
        """Ses transactions, de la plus ancienne à la plus récente."""
        debut, liste = time.time() - self.age * JOUR - self.coins * JOUR * self.pas, []
        self.txs = {k: t for k, t in self.txs.items() if not k.startswith("suite")}
        for i in range(self.coins):
            mint, heure, bloc, fois = f"T{i:03}" + "y" * 40, debut + i * JOUR * self.pas, 10**6 * (i + 1), self.fois[i % len(self.fois)]
            arrivee, self.achats[mint] = bloc + round(5 / h.BLOC), heure
            petit = self.petits and i % self.petits == 0
            for nom, t, x, dollars, unites, prix, suite in (
                    ("achat", heure, bloc, 100, 10**8, 1e-6, self.apres[i % len(self.apres)]),
                    ("vente", heure + self.delai, bloc + 5000, -100 * fois, -10**8, 1e-6 * fois,
                     self.sortie)):
                if nom == "vente" and i < self.invendus:
                    continue
                s, monnaie = f"{wallet[0]} {nom} {i}", self.monnaie
                if nom == "vente" and self.ailleurs and i % self.ailleurs == 0:
                    s, monnaie = "ailleurs " + s, WSOL
                self.txs[s] = self.tx(s, wallet, mint, t, x, dollars, unites, prix, monnaie=monnaie)
                if petit:
                    self.naissance(self.txs[s], dollars, unites)
                liste.append({"signature": s, "err": None, "blockTime": t})
                if suite != 1.0:                        # quelqu'un d'autre échange juste après lui
                    s = f"suite {mint} {x}"
                    self.txs[s] = self.tx(s, "Q" * 44, mint, t + 2, arrivee - 9, 5, 5 / prix / suite, prix * suite)
            liste += [{"signature": f"bruit {wallet[0]} {i} {k}", "err": None, "blockTime": heure} for k in range(self.bruit)]
        return liste

    def envoi(self, wallet, sol, jours, dollars=0, signe=True, vers=ECHANGE):
        """Il y a tant de jours, ce wallet a envoyé tant de SOL, ou de dollars, au compte d'échange."""
        liste, bouge = self.envois_dollars if dollars else self.envois, round(sol * 10**9)
        if vers != ECHANGE:
            liste = self.ailleurs_envois.setdefault(vers, [])
        s, heure = f"envoi {'$ ' * bool(dollars)}{vers[0] * (vers != ECHANGE)}{len(liste)}", time.time() - jours * JOUR
        liste.append({"signature": s, "err": None, "blockTime": heure})
        self.txs[s] = {"blockTime": heure, "transaction": {"message": {"accountKeys": [
            {"pubkey": k, "signer": k != vers and signe} for k in ("payeur", wallet, *[vers] * (not dollars))]}},
            "meta": {"preBalances": [10**9, 10**12, 5], "postBalances": [10**9 - 5000, 10**12 - bouge, 5 + bouge],
                     **{cle: [{"owner": w, "mint": USDC, "uiTokenAmount": {"amount": str(round(n * 10**6))}}
                              for w, n in ((wallet, 900 - part), (ECHANGE, part))]
                        for cle, part in (("preTokenBalances", 0), ("postTokenBalances", dollars))}}}

    def rpc(self, methode, sujet, options, *_, delai=10, patience=()):
        assert delai == c.ARCHIVES                      # il fouille de vieux trades : c'est parfois très long
        assert min(patience) >= 10                      # Solana demande dix secondes quand il est débordé
        self.demandes.append(methode)
        if self.pannes:
            panne = self.pannes.pop(0)
            if panne:
                raise c.ErreurApi(panne)
        if methode == "getTransaction":
            self.lus.append(sujet)
            if sujet in self.perdues:
                return self.perdues.remove(sujet)
            return simple(avant=5, apres=5) if sujet.startswith(("bruit", "virement")) else self.txs.get(sujet)
        if methode == "getBlock":
            if sujet % 2:
                raise c.ErreurApi(f"Solana getBlock : Slot {sujet} was skipped, or missing")
            return {"signatures": [f"borne {sujet}"]}
        if methode == "getTokenAccountsByOwner":
            assert options == {"mint": USDC}
            oui = self.envois_dollars if sujet == ECHANGE else self.monnaie == USDC or self.virements
            return {"value": [{"pubkey": "argent " + sujet}] if oui else []}
        assert methode == "getSignaturesForAddress"
        if sujet == h.PAYEUR:
            return self.fomo
        if sujet in (ECHANGE, "argent " + ECHANGE, *self.ailleurs_envois):
            envois = self.ailleurs_envois.get(sujet, self.envois if sujet == ECHANGE else self.envois_dollars)
            lus = [s["signature"] for s in envois].index(options["until"]) + 1 if "until" in options else 0
            return envois[lus:][::-1]
        if sujet[7:] in self.voisins:                   # le plus récent d'abord, comme Solana
            avant, apres = self.voisins[sujet[7:]]
            if "until" not in options:
                assert options == {"before": "lui " + sujet[7:], "limit": 2 * h.VOISINS}
                return avant[::-1]
            borne = int(options["before"].split()[1]) - self.txs[options["until"]]["slot"]
            assert options["until"] == "lui " + sujet[7:] and borne < h.RECUL / h.BLOC
            return [s for s in apres if s.get("bloc", 0) < borne][::-1][:options["limit"]]
        if sujet.startswith("coffre"):
            fin = options["until"]
            assert int(options["before"].split()[1]) - self.txs[fin]["slot"] in (23, 24)  # cinq secondes après lui
            s = f"suite {sujet[7:]} {self.txs[fin]['slot']}"
            return [{"signature": s, "err": None}] if s in self.txs else []
        if sujet.startswith("argent "):                 # son compte en dollars : ses trades, sans le bruit
            if self.monnaie != USDC:
                return [{"signature": f"virement {i}", "err": None, "blockTime": time.time()} for i in range(self.virements)]
            return self.page([s for s in self.trader(sujet[7:]) if not s["signature"].startswith(("bruit", "ailleurs"))],
                             options)
        if sujet.startswith("jetons "):                 # le compte où il range un coin : tous ses trades sur ce coin
            _, mint, wallet = sujet.split()
            return [{"signature": s, "err": None, "blockTime": t["blockTime"]} for s, t in list(self.txs.items())[::-1]
                    if s.split()[-1] == str(int(mint[1:4])) and s.split()[-3] == wallet[0]]
        return self.page(self.trader(sujet), options)

    @staticmethod
    def page(liste, options):
        """Les plus récentes d'abord, comme Solana. `before` : la suite, de plus en plus ancienne."""
        avant = [s["signature"] for s in liste].index(options["before"]) if "before" in options else len(liste)
        return liste[:avant][::-1][:options["limit"]]


@pytest.fixture
def chaine(monkeypatch, tmp_path):
    return Chaine(monkeypatch, tmp_path)


@pytest.fixture
def x(chaine, tmp_path):
    return h.Chercheur(tmp_path / "recherche.json")


def test_etudier(chaine, x):
    bon, texte, chance = x.etudier(BON)
    assert (bon, texte) == (True, "+88% par copie, à 0% près (40 coins)") and chance > .99
    assert len(chaine.lus) == 80 and chaine.demandes.count("getBlock") == 2 * 2 * 40  # un bloc sur deux est sauté
    chaine.apres, chaine.sortie = [1.1], .8               # vrais prix : 10 % plus cher, puis 20 % moins cher
    assert x.etudier(BON)[:2] == (True, "+37% par copie, à 0% près (40 coins)")
    chaine.sortie = .3                                  # le coin s'effondre après sa vente
    assert x.etudier(BON)[:2] == (False, "-49% par copie, à 0% près (40 coins)")
    chaine.apres, chaine.sortie = [1.0] * 28 + [1.5] * 12, 1.0  # d'autres bots le copient, depuis peu
    assert x.etudier(BON)[:2] == (False, "le prix monte trop vite après lui")
    chaine.apres = [1.5] * 28 + [1.0] * 12              # plus personne ne le copie : seuls comptent les coins d'après
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (12 coins)")
    chaine.apres, chaine.createur = [1.0], BON
    assert x.etudier(BON)[:2] == (False, "il crée lui-même une partie de ses coins")


def test_passe_plus_ancien(chaine, x, monkeypatch):
    """Bon depuis peu, il ne l'était pas avant : ses bons résultats récents étaient de la chance."""
    monkeypatch.setattr(h, "PAGE", 60)                  # trente coins par page
    chaine.coins, chaine.fois = 100, [.2] * 70 + [2.0] * 30
    bon, texte, chance = x.etudier(BON)                 # une page de plus suffit à le voir : la suivante n'est pas lue
    assert (bon, texte) == (False, "+4% par copie, à 18% près (60 coins)") and chance < c.CHANCE_ESSAI
    assert len(chaine.lus) == 120 and chaine.demandes.count("getBlock") == 2 * 2 * 30  # vrais prix : les récents seulement
    chaine.fois = [2.0]                                 # il l'a toujours été : deux pages de plus, pas davantage
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (90 coins)")
    chaine.ailleurs, chaine.actuel = 7, 0.0             # un coin sur sept, revendu dans une autre application
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (97 coins)")
    chaine.ailleurs = 0
    chaine.coins = 45                                   # tout son passé tient en une page et demie
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (45 coins)")
    chaine.coins, chaine.fois, chaine.apres = 100, [4.0] * 70 + [2.0] * 30, [1.5] * 70 + [1.0] * 30
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (30 coins)")  # les anciens, trop vite montés : refusés
    monkeypatch.setattr(h, "ANCIENS", 20)
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (20 coins)")
    chaine.coins, chaine.fois, chaine.apres = 45, [2.0], [1.0]
    monkeypatch.setattr(h, "ANCIENS", 300)
    chaine.monnaie, chaine.lus = WSOL, []               # payer en SOL : la suite est lue sur son wallet, pas ailleurs
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (45 coins)") and x.compte == BON


def test_coins_envoles(chaine, x):
    """Ses meilleurs coins s'envolent dès son achat : le bot les refuse, donc ils ne comptent pas."""
    chaine.fois, chaine.apres = [1.0, 1.0, 1.0, 4.0], [1.0, 1.0, 1.0, 1.5]
    assert x.etudier(BON)[:2] == (False, "-6% par copie, à 0% près (30 coins)")
    chaine.apres = [1.0]
    assert x.etudier(BON)[1].startswith("+46% par copie")
    chaine.fois = [2.0]
    x.ecart = lambda mint, r: None if mint < "T010" else .1 if r["prix"][1] < 1.5 else -.05
    assert x.etudier(BON)[:2] == (True, "+63% par copie, à 0% près (40 coins)")   # sans prix : comme la moyenne des autres
    x.ecart = lambda mint, r: -.1 if r["prix"][1] < 1.5 else .05
    assert x.etudier(BON)[:2] == (True, "+120% par copie, à 0% près (40 coins)")  # parfois, on achète et vend mieux que lui
    x.ecart = lambda mint, r: -.6 if r["prix"][1] < 1.5 else 0.0
    assert x.etudier(BON)[:2] == (True, "+151% par copie, à 0% près (40 coins)")  # trop beau : 25 % de mieux au plus


def test_trop_suivi(chaine, x):
    """Un bon trader que d'autres bots copient déjà : écarté sans lire tous ses trades."""
    chaine.coins, chaine.apres = 200, [1.5, 1.5, 1.5, 1.5, 1.0]
    assert x.etudier(BON)[:2] == (False, "le prix monte trop vite après lui") and len(chaine.lus) < 60
    chaine.apres = [1.5, 1.5, 1.0, 1.5, 1.0]            # trois sur cinq : rien n'est sûr, l'étude continue
    chaine.lus.clear()
    assert x.etudier(BON)[:2] == (False, "le prix monte trop vite après lui") and len(chaine.lus) > 400


def test_ecarter_vite(chaine, x):
    """La plupart des traders sont écartés après quelques coins, avec très peu de vrais prix relevés."""
    def etudier(**changements):
        depart = {k: getattr(chaine, k) for k in changements}
        vars(chaine).update(changements)
        chaine.lus.clear()
        chaine.demandes.clear()
        bon, texte, _ = x.etudier(BON)
        vars(chaine).update(depart)
        assert not bon and chaine.demandes.count("getBlock") <= 2 * h.SUIVI[1]
        return texte, len(chaine.lus)
    assert etudier(fois=[.5]) == ("-55% par copie, à 0% près (5 coins)", 10)
    assert etudier(fois=[.9]) == ("-19% par copie, à 0% près (10 coins)", 20)
    assert etudier(fois=[1.5] * 28 + [.9] * 12) == ("-19% par copie, à 0% près (10 coins)", 20)  # il ne gagne plus
    assert etudier(fois=[.8] * 39 + [90.0]) == ("-13% par copie, à 25% près (15 coins)", 30)     # un coup de chance
    assert etudier(fois=[.6, 1.6])[0].startswith("-1% par copie")                                # trop peu
    assert etudier(fois=[1.1])[0].startswith("-1%")                                              # mangé par les frais
    assert etudier(coins=15) == ("trop peu de trades (30)", 0)
    assert etudier(age=11) == ("il ne trade plus", 0) and chaine.demandes == ["getSignaturesForAddress"]
    assert etudier(delai=4)[0] == "trop peu de coins gardés assez longtemps (0)"                 # revendu avant nous
    assert etudier(coins=600, pas=.01) == ("trop rapide pour être copié", 0)
    assert etudier(coins=400, pas=.09) == ("trop rapide pour être copié", 10)                    # 22 trades par jour
    assert etudier(fois=[.5], coins=360, pas=.11)[1] == 10                                       # 18 : on l'étudie
    assert etudier(fois=[.5], coins=90, pas=.02)[0] == "-55% par copie, à 0% près (5 coins)"     # il vient de commencer


def test_noye_sous_la_publicite(chaine, x):
    """25 transactions par jour, mais 2 trades seulement : le reste est de la publicité. On l'étudie quand même."""
    chaine.monnaie, chaine.bruit, chaine.coins, chaine.fois = WSOL, 23, 41, [.5]
    assert x.etudier(BON)[1] == "la plupart de ses transactions ne sont pas des trades de coins"
    chaine.bruit, chaine.pas = 7, 1 / 3                 # 27 par jour, dont 6 trades
    assert x.etudier(BON)[1] == "-55% par copie, à 0% près (3 coins)"
    chaine.coins, chaine.pas = 100, 1 / 8               # 72 par jour, dont 16 trades
    chaine.lus.clear()
    assert x.etudier(BON)[1] == "trop rapide pour être copié" and len(chaine.lus) <= 10


def test_abandon(chaine, x):
    """Plus il a lu de coins, plus il est exigeant : un trader moyen ne lui coûte pas une étude complète."""
    def coins_lus(*fois):
        chaine.fois = list(fois)
        return int(x.etudier(BON)[1].split("(")[1].split()[0])
    chaine.coins = 170
    assert coins_lus(2.0) == 170 and coins_lus(.5) == 5 and coins_lus(.9) == 10 and coins_lus(1.05) == 20
    assert coins_lus(.3, 2.2, .5, 1.4, .2) == 15        # des hauts et des bas : il faut un peu plus de coins
    assert coins_lus(*[.8] * 160, *[1.5] * 10) == 30    # ses dix derniers coins étaient bons, pas les autres
    assert coins_lus(*[.8] * 150, *[1.5] * 20) == 55
    assert coins_lus(.6, 1.6) == 170 and not x.etudier(BON)[0]  # il ne gagne rien, mais il fallait le vérifier
    assert coins_lus(.6, 1.8) == 170 and x.etudier(BON)[0]
    assert coins_lus(*[2.0] * 166, *[.5] * 4) == 170 and x.etudier(BON)[0]  # quatre pertes de suite arrivent aux meilleurs
    chaine.pas = 1 / 6                                  # six coins par jour : c'est rarement un bon, il est écarté plus tôt
    assert coins_lus(1.05) == 5 and coins_lus(2.0) == 170 and x.etudier(BON)[0]


def test_jamais_assez(chaine, x):
    """Il s'arrête dès qu'il est presque sûr que ce trader n'aura jamais assez de coins copiables."""
    assert .049 < h.au_plus(0, 3) < .051 and h.au_plus(5, 0) == 1 and .46 < h.au_plus(14, 15) < .47
    chaine.offre = [200_000] * 9 + [20_000]             # neuf coins sur dix étaient déjà trop gros
    assert x.etudier(BON)[1] == "trop peu de coins gardés assez longtemps (2)" and len(chaine.lus) == 40
    chaine.coins = 200
    chaine.lus.clear()
    assert x.etudier(BON)[0] and len(chaine.lus) == 400  # vingt coins sur deux cents : assez pour le juger
    chaine.offre = [200_000] * 49 + [20_000]
    chaine.lus.clear()
    assert x.etudier(BON)[1].startswith("il trade toujours les mêmes coins") and len(chaine.lus) == 170


def test_coin_gagnant(chaine, x):
    """On l'a remarqué grâce à un coin qui a beaucoup monté : ce coin-là ne compte pas, les suivants si."""
    chaine.fois = [.9] * 10 + [90.0] + [.9] * 29
    assert x.etudier(BON)[1] == "-19% par copie, à 0% près (10 coins)"  # ses dix derniers coins suffisent
    chaine.coins, chaine.fois = 24, [.9, .9, 90.0] * 8
    avec = x.etudier(BON)
    h.CANDIDATS.write_text(f"{NUL} titi gagnant:T005yyyy\n{BON} toto\n")
    assert x.etudier(BON) == avec and avec[1].endswith("(24 coins)") and not x.gagnants
    h.CANDIDATS.write_text(f"{BON} toto gagnant:T005yyyy\n")
    sans = x.etudier(BON)
    assert sans[1].endswith("(23 coins)") and x.gagnants == {"T005yyyy"} and x.candidats() == [(BON, "toto")]
    ecart = [int(texte.split("%")[0]) for _, texte, _ in (avec, sans)]
    assert ecart == [56, 50]                            # un seul coin gagnant en moins : (24 x 56 - 200) / 23


def test_trader_lent(chaine, x):
    """Un coin tous les trois jours, et un wallet plein de publicités : il remonte assez loin quand même, sans les lire."""
    attendu = x.etudier(BON)
    assert attendu[0]
    chaine.pas, chaine.bruit = 3, 60                    # les 1 000 dernières transactions ne couvrent que 16 coins
    chaine.lus.clear()
    assert x.etudier(BON) == attendu and len(chaine.lus) == 80 + h.SONDAGE[1]


def test_payer_en_sol(chaine, x):
    chaine.monnaie, chaine.bruit = WSOL, 2
    for chaine.virements in 0, 100:                     # il a parfois des dollars, sans s'en servir pour trader
        chaine.lus.clear()
        assert x.etudier(BON)[1] == "+88% par copie, à 0% près (40 coins)"
        assert len(chaine.lus) <= 40 * 4 + (h.SONDAGE[0] if chaine.virements else 0)
    chaine.bruit, chaine.virements = 8, 100             # un trade sur cinq : le deuxième se fait parfois attendre
    assert x.etudier(BON)[0]
    chaine.virements = 30                               # trop peu de dollars pour y trouver des trades : inutile d'essayer
    chaine.lus.clear()
    assert x.etudier(BON)[0] and len(chaine.lus) == 40 * 10
    chaine.bruit, chaine.virements = 20, 100            # presque que des publicités : on n'y voit rien
    assert not x.etudier(BON)[0]
    chaine.virements = 0
    assert x.etudier(NUL)[0] is False


def test_ventes_ailleurs(chaine, x):
    """Il achète dans fomo et revend parfois dans une autre application : sans la voir, on croirait qu'il garde le coin."""
    chaine.ailleurs, chaine.actuel = 4, .1              # un coin sur quatre, qui ne vaut plus rien aujourd'hui
    chaine.bruit = 24                                   # ces ventes sont perdues au milieu des publicités
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (40 coins)")
    assert len(chaine.lus) == 80 + h.SONDAGE[1]
    assert chaine.demandes.count("getSignaturesForAddress") == 2 + 10 + 2 * 40
    chaine.fois, chaine.actuel = [.5], 9.0              # il revend à perte des coins qui ont remonté sans lui
    assert x.etudier(BON)[:2] == (False, "-55% par copie, à 0% près (5 coins)")
    chaine.ailleurs, chaine.delai = 1, 2                # il revend tout ailleurs, avant que notre copie n'arrive
    assert x.etudier(BON)[1] == "trop peu de coins gardés assez longtemps (0)"


def test_trades_recents(chaine, x):
    """Beaucoup de trades ces deux derniers jours : ils ne comptent pas encore, il les lit en dernier."""
    chaine.age, chaine.pas = 0, 1 / 9                   # neuf coins par jour, jusqu'à maintenant
    chaine.coins, chaine.fois, chaine.actuel = 9 * 38, [.9], .9
    chaine.lus.clear()
    assert x.etudier(BON)[1] == "-19% par copie, à 0% près (5 coins)" and len(chaine.lus) < 20
    chaine.fois, chaine.delai = [2.0], 2                # il revend presque tout avant que notre copie n'arrive
    chaine.lus.clear()
    assert x.etudier(BON)[1] == "il trade toujours les mêmes coins, ou les revend trop vite" and len(chaine.lus) == 210


def test_gros_coins(chaine, x):
    """Le bot n'achète pas les coins déjà gros : l'étude ne compte pas ceux que le trader a achetés à ce moment-là."""
    chaine.fois, chaine.offre = [2.0, .5], [50_000, 200_000]                                     # il perd sur les gros
    chaine.coins = 28
    assert x.etudier(BON)[:2] == (False, "trop peu de coins gardés assez longtemps (14)")
    chaine.coins = 80
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (40 coins)")
    chaine.inconnu = "T041" + "y" * 40                  # sans information, on le garde
    assert h.Chercheur(x.fichier).etudier(BON)[1].endswith("(41 coins)")
    assert max(chaine.offres_lues) <= 100

    # Ceux qui jouent des coins tout neufs : jusqu'à 200 SOL seulement, donc ici 20 000 $, qu'ils paient en dollars ou en SOL.
    chaine.offre, chaine.inconnu = [19_000, 21_000], ""
    for monnaie in USDC, WSOL:
        chaine.monnaie = monnaie
        h.CANDIDATS.write_text(f"{BON} toto souple\n")
        assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (40 coins)")
        h.CANDIDATS.write_text(f"{BON} toto\n")
        assert x.etudier(BON)[1].endswith("(80 coins)")


def test_coins_montes_trop_vite(chaine, x):
    """Le bot les refuse : l'étude ne les compte pas non plus."""
    chaine.fois, chaine.vite = [.5, 2.0], 2                                                        # il perd sur ceux-là
    chaine.coins = 28
    assert x.etudier(BON)[:2] == (False, "trop peu de coins gardés assez longtemps (14)")
    chaine.coins = 80
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (40 coins)")


def test_coins_trop_petits(chaine, x):
    """Le bot refuse aussi ceux qui viennent de naître : l'étude ne les compte pas."""
    chaine.fois, chaine.petits = [90.0, 1.0], 2                                                    # il ne gagne que là
    assert x.etudier(BON)[:2] == (False, "-10% par copie, à 0% près (13 coins)")
    chaine.fois = [.5, 2.0]
    chaine.coins = 80
    assert x.etudier(BON)[:2] == (True, "+88% par copie, à 0% près (40 coins)")

    def petit(fois, fictifs=h.FICTIFS):                 # le prix de départ, multiplié par tant
        return h.trop_petit({"prix": (WSOL, 0, fois * 30e9 / 1.073e15, fictifs), "reste": 1.073e15 / fois**.5 - h.FICTIFS})
    assert petit(1) and petit(1.7) and not petit(1.9) and not petit(10)                            # 30, 39, 41 et 95 SOL
    assert not petit(1, fictifs=0)                      # ailleurs, ce calcul ne vaut rien : on garde le coin
    assert not h.trop_petit({"prix": None, "reste": 1}) and not h.trop_petit({"prix": (WSOL, 0, 1, 1), "reste": None})


def test_coins_non_vendus(chaine, x):
    """Au prix du jour s'ils sont vendables, pour rien sinon ; trop récents, ils ne comptent pas."""
    chaine.invendus, chaine.actuel, chaine.pas = 20, 3.0, .6  # 3 $ = trois fois le prix d'achat
    assert x.etudier(BON)[:2] == (True, "+135% par copie, à 12% près (40 coins)")
    chaine.liquidite = 100
    assert x.etudier(BON)[1] == "-10% par copie, à 24% près (40 coins)"
    chaine.liquidite, chaine.invendus, chaine.age, chaine.pas = 1e6, 0, -10, 1
    assert x.etudier(BON)[1].endswith("(29 coins)")


def test_coins_gardes_longtemps(chaine, x):
    """Le bot revend tout au bout de 30 jours : ce que le trader gagne après ne compte pas, ce qu'il perd si."""
    def gain(jours, *ventes, actuel=3.0):               # ventes : (jours après l'achat, part vendue, fois le prix d'achat)
        chaine.actuel, debut = actuel, time.time() - jours * JOUR
        ventes = [(debut + j * JOUR, part, 1e-6 * fois) for j, part, fois in ventes]
        return round(x.gains([{"mint": "T001" + "y" * 40, "debut": debut, "prix": 1e-6, "ventes": ventes,
                               "fin": ventes[-1][0] if ventes and ventes[-1][1] == 1 else None}])[0], 2)
    assert gain(60, (29, 1, 3.0)) == gain(20) == 1.7
    assert gain(60, (31, 1, 3.0)) == gain(60) == gain(20, actuel=1.0) == -.1
    assert gain(60, (29, 1, 5.0)) == gain(20, actuel=5.0) == 2                 # vendu dès que la copie vaut trois fois sa mise
    assert gain(60, (31, 1, .5)) == gain(60, actuel=.5) == gain(20, actuel=.5)
    assert gain(60, (10, .5, 3.0), (31, 1, 5.0)) == gain(60, (10, .5, 3.0)) == gain(20, actuel=2.0)


def test_prix_marche(chaine):
    achat = chaine.tx("s", BON, "M", 0, 1, 100, 10**8, 1e-6)
    assert h.coffre(achat, "M", BON) == "coffre M"
    assert h.prix_marche(achat, "M", "coffre M") == (USDC, *[pytest.approx(1.0, abs=.001)] * 2, 0)  # µ$ par unité
    assert h.prix_marche(achat, "M", "ailleurs") is None
    cher = chaine.tx("s", BON, "M", 0, 1, 500, 10**8, 1e-6)                           # son rapport de réserves ne dit rien
    assert h.prix_marche(cher, "M", "coffre M") == (USDC, *[pytest.approx(5.0, abs=.001)] * 2, 0)
    sol = chaine.tx("s", BON, "M", 0, 1, -100, -10**8, 1e-6, monnaie=WSOL)
    assert h.prix_marche(sol, "M", "coffre M") == (WSOL, *[pytest.approx(10.0, abs=.002)] * 2, 0)
    action = chaine.tx("s", BON, "M", 0, 1, 100, 10**8, 1e-6, monnaie="action")       # certains coins s'échangent ainsi
    assert h.prix_marche(action, "M", "coffre M")[0] == "action"
    for cle in ("preTokenBalances", "postTokenBalances"):                             # pump.fun garde ses SOL à part
        sol["meta"][cle] = [b for b in sol["meta"][cle] if b["mint"] != WSOL]
    sol["meta"]["postBalances"][5] -= 10**9
    assert h.prix_marche(sol, "M", "coffre M") == (WSOL, *[pytest.approx(10.0, abs=.002)] * 2, h.FICTIFS)
    sol["meta"]["err"] = "x"
    assert h.prix_marche(sol, "M", "coffre M") is None


def test_petit_marche(chaine, x):
    """Il fait bouger le prix lui-même : notre copie part de ce qu'il a laissé, pas de ce qu'il a payé."""
    def echange(signature, dollars, *reserves):         # dollars et unités du marché, avant et après
        tx = chaine.txs[signature] = chaine.tx(signature, BON, "M", time.time(), 1000, dollars, 1, 1e-6)
        for cle, compte, n in zip(("preTokenBalances", "postTokenBalances") * 2, (3, 3, 2, 2), reserves):
            next(b for b in tx["meta"][cle] if b["accountIndex"] == compte)["uiTokenAmount"]["amount"] = str(round(n))
        unites = reserves[2] - reserves[3]
        for cle, n in (("preTokenBalances", max(0, -unites)), ("postTokenBalances", max(0, unites))):
            next(b for b in tx["meta"][cle] if b["accountIndex"] == 4)["uiTokenAmount"]["amount"] = str(round(n))
        return x.trade(tx, BON)["repere"]
    achat = echange("a", 100, 1000e6, 1100e6, 1.1e9, 1e9)
    assert achat["prix"] == (USDC, pytest.approx(1.0), pytest.approx(1.1), 0) and achat["reste"] == 1e9
    assert x.ecart("M", achat) == pytest.approx(.1)     # personne d'autre n'a tradé : 10 % plus cher que lui
    vente = echange("v", -200, 1000e6, 800e6, 1e9, 1.25e9)
    assert x.ecart("M", vente) == pytest.approx(-.2)
    virtuel = echange("w", 100, 10_000e6, 10_100e6, 2.1e9, 2e9)  # pump.fun compte aussi des dollars qui n'existent pas
    assert virtuel["prix"][1:3] == (pytest.approx(1.0), pytest.approx(1.05))
    vide = echange("z", 100, 10_000e6, 10_100e6, .1e9, 0)        # il a tout pris : on n'en sait pas plus
    assert vide["prix"][1:3] == (pytest.approx(1.0), pytest.approx(1.0))
    chaine.txs["suite M 1000"] = chaine.tx("suite M 1000", "Q" * 44, "M", time.time(), 1014, 5, 5 / 1.3e-6, 1.3e-6)
    x.releves.clear()
    assert x.ecart("M", achat) == pytest.approx(.3, abs=.001)  # quelqu'un est passé avant nous : +30 % par rapport à lui

    def robot(reste, erreur=None):                      # sa transaction n'échange rien : elle montre seulement le coffre
        chaine.txs["suite M 1000"]["meta"].update(err=erreur, preTokenBalances=(b := [
            {"accountIndex": 2, "mint": "M", "owner": "marche M", "uiTokenAmount": {"amount": str(round(reste))}}]),
            postTokenBalances=b)
        x.releves.clear()
    robot(1e9)
    assert x.ecart("M", achat) == pytest.approx(.1)     # le coffre n'a pas bougé : c'est encore le prix qu'il a laissé
    robot(.5e9, "raté")
    assert x.ecart("M", achat) == pytest.approx(3.4)    # deux fois moins de tokens : quatre fois plus cher
    pump = {**achat, "prix": (USDC, 1.0, 1.1, h.FICTIFS), "reste": 2 * h.DEPART}
    robot(h.DEPART)
    parti = x.ecart("M", pump)
    assert parti == pytest.approx(1.1 * ((2 * 206.9 + 73) / (206.9 + 73)) ** 2 - 1)
    robot(0)                                            # le coin est parti sur le grand marché : au moins ce prix-là
    assert x.ecart("M", pump) == parti


def test_qui_etudier(chaine, x, monkeypatch, capsys):
    """La liste de départ, puis des traders tirés au hasard qui ont de l'argent. Jamais deux fois le même."""
    h.CANDIDATS.write_text(f"# liste\n\n{BON} toto\n{NUL}\n")
    assert x.suivant() == (BON, "toto")
    fiche = x.tour()
    assert (fiche["wallet"], fiche["nom"]) == (BON, "toto") and "+88%" in fiche["resultat"]
    assert c.lire_resultat(fiche["resultat"])[:2] == pytest.approx((40, 40 * .88)) and c.chances(
        *c.lire_resultat(h.texte([.5, -.4, .8, -.1] * 10))) == pytest.approx(c.chances(40, 8, 10.6), abs=.05)
    chaine.fois = [.9]
    assert x.suivant() == (NUL, NUL) and x.tour() is None
    assert "✅ toto" in (journal := capsys.readouterr().out) and "❌ NNNN" in journal

    chaine.fomo = [{"signature": f"f{i}", "err": None} for i in range(5)] + [{"signature": "raté", "err": {}}]
    for i, (w, solde, dollars) in enumerate((("P", 100, 150), ("R", 950, 120), (BON[0], 5000, 500), ("V", 0, -1200),
                                             ("S", 5000, 50))):
        chaine.txs[f"f{i}"] = chaine.tx(f"f{i}", w * 44, "M" * 44, time.time(), 1, dollars, 10**6 * dollars, 1e-6, solde=solde)
    x = h.Chercheur(x.fichier)                          # après un redémarrage, il reprend où il en était
    assert x.e["etudies"] == 2 and x.suivant()[0][0] in "RV" and len(x.e["file"]) == 1
    assert x.suivant()[0][0] in "RV" and x.e["file"] == []
    x.e["vus"].update({w * 12: time.time() / JOUR for w in "PRVS"})
    assert x.suivant() is None and x.tour() is None
    x.e["vus"][BON[:12]] -= h.REVOIR_J + 1
    x.sauver()
    assert h.Chercheur(x.fichier).suivant() == (BON, "toto")  # réexaminé après un mois et demi
    chaine.fomo = []
    x.e["vus"][BON[:12]] = 0
    with pytest.raises(c.ErreurApi):
        x.suivant()


def test_deja_lus(chaine, x):
    """Inutile de relire trop tôt les wallets étudiés ailleurs, sauf ceux que la liste de départ demande pour plus tard."""
    for i, w in enumerate("PRV"):
        chaine.txs[f"f{i}"] = chaine.tx(f"f{i}", w * 44, "M" * 44, time.time(), 1, 500, 5 * 10**8, 1e-6, solde=5000)
    chaine.fomo = [{"signature": f"f{i}", "err": None} for i in range(3)]
    h.CANDIDATS.write_text(f"{BON} toto {c.jour(1)}\n{NUL} titi {c.jour()}\n")
    h.DEJA_LUS.write_text(f"{c.jour(-3)}\n{'P' * 8} {'R' * 8}\n")
    x = h.Chercheur(x.fichier)
    assert x.candidats() == [(NUL, "titi")] and x.suivant() == (NUL, "titi")
    x.e["vus"][NUL[:12]] = time.time() / JOUR
    assert x.suivant()[0] == "V" * 44 and x.e["file"] == []
    h.CANDIDATS.write_text(f"{BON} toto {c.jour()}\n")  # le jour venu
    assert x.suivant() == (BON, "toto")
    h.CANDIDATS.write_text(f"{BON} toto {c.jour(1)} souple\n")
    assert x.candidats() == []
    h.CANDIDATS.write_text(f"{BON} toto souple\n")      # le bot devra accepter ses coins, détenus par quelques wallets
    chaine.offre = [10_000]                             # et encore tout petits
    assert x.candidats() == [(BON, "toto")] and x.tour()["souple"] is True
    for texte in "", f"{c.jour(-h.REVOIR_J)}\n{'P' * 8}\n":  # fichier vide, ou études trop anciennes
        h.DEJA_LUS.write_text(texte)
        assert h.Chercheur(x.fichier).lus == set()


def test_compagnons(chaine, x, capsys):
    """Une étude sur deux va à ceux qui achètent souvent les mêmes coins que nos traders, au même moment."""
    lui, vendeur, robot, loin = "L" * 44, "V" * 44, "R" * 44, "O" * 44
    x.suivis, chaine.offre = lambda: {lui}, [10_000]
    h.CANDIDATS.write_text(f"{NUL} titi\n")

    def trade(mint, wallet, k, dollars=50, err=None):
        """Trente secondes entre deux numéros."""
        s = f"{wallet[0]}{k} {mint}"
        chaine.txs[s] = chaine.tx(s, wallet, mint, 1000 + 30 * k, 1000 + k, dollars, 5 * 10**7 * (1 if dollars > 0 else -1), 1e-6)
        return {"signature": s, "err": err}

    def coin(n, souple=True):
        """Un trader suivi achète ce coin : BON l'achète aussi, un robot de même, un autre bien trop tôt."""
        mint = f"C{n:03}" + "y" * 40
        chaine.txs["lui " + mint] = chaine.tx("lui " + mint, lui, mint, 1000, 1000, 100, 10**8, 1e-6)
        chaine.voisins[mint] = (
            [trade(mint, loin, -90)] + [trade(mint, vendeur, -k, -50) for k in range(h.VOISINS, 1, -1)]
            + [trade(mint, robot, -1), trade(mint, "E" * 44, 0, err="raté")],
            [trade(mint, lui, 1), trade(mint, BON, 2), trade(mint, BON, 3), {"signature": "introuvable", "err": None}])
        x.noter_achat(lui, mint, "lui " + mint, souple)
        return mint

    chaine.fois, premier = [.9], coin(1)
    x.noter_achat(lui, premier, "autre achat", True)    # une seule fois par coin
    assert x.tour() is None and list(x.e["vus"]) == [NUL[:12]] and len(x.e["achats"]) == 1  # pas tout de suite
    chaine.avance += h.RECUL
    assert x.tour() is None and x.e["achats"] == [] and x.e["autour"] == {premier: [True, {lui: 1000, robot: 970, BON: 1060}]}
    x.noter_achat(lui, premier, "lui " + premier, True)
    assert x.e["achats"] == [] and len(x.e["vus"]) == 1

    chaine.txs.pop("lui " + coin(2))                    # illisible : tant pis pour ce coin
    coin(3, souple=False)
    chaine.avance += h.RECUL + 1
    assert x.tour() is None and "non lus" in capsys.readouterr().out and x.tour() is None and x.e["achats"] == []
    chaine.fomo = [{"signature": "f", "err": None}]
    assert len(x.e["autour"]) == 2 and x.suivant() is None  # deux coins en commun ne suffisent pas
    coin(4)
    chaine.avance += h.RECUL + 1
    assert x.tour() is None and x.e["etudies"] == 1 and x.suivant() is None  # une étude sur deux : pas cette fois
    x.e["etudies"] = 2
    assert x.suivant()[0] in (BON, robot)
    x.sauver()
    x = h.Chercheur(x.fichier, suivis=lambda: {lui, robot})  # après un redémarrage ; celui-ci est maintenant suivi
    assert len(x.e["autour"]) == 3 and x.suivant() == (BON, c.court(BON))
    chaine.fois = [2.0]
    assert (fiche := x.tour())["wallet"] == BON and fiche["souple"]  # deux coins sur trois avec un trader « souple »
    x.e["vus"].clear()
    assert x.suivant() == (NUL, "titi") and x.tour()["souple"] is False and x.suivant()[0] == BON

    x.e["autour"] = {str(i): [True, {}] for i in range(h.COINS_VUS)}
    fou = coin(5)                                       # la foule arrive une minute après : on s'arrête avant elle
    chaine.voisins[fou][1].extend({"signature": f"foule {k}", "err": None, "bloc": 300} for k in range(1200))
    chaine.avance += h.RECUL + 1
    x.tour()
    assert len(x.e["autour"]) == h.COINS_VUS and "0" not in x.e["autour"] and BON in x.e["autour"][fou][1]


def test_doubles(x):
    """Mêmes coins aux mêmes secondes qu'un trader suivi ou déjà étudié : un autre wallet de la même personne."""
    lui, jumeau, autre = "L" * 44, "J" * 44, "A" * 44

    def autour(**ecarts):
        """Leur retard sur lui, coin par coin (None : il ne l'a pas acheté)."""
        x.e["autour"] = {f"C{i}": [True, {lui: 1000, **{w * 44: 1000 + s[i] for w, s in ecarts.items() if s[i] is not None}}]
                         for i in range(5)}
        return "".join(w[0] for w in x.compagnons())
    x.suivis = lambda: ()
    assert autour(J=[1, 2, 0, -3, 2], A=[60, 40, 90, 70, 80]) == "LJA"  # personne n'est encore connu
    x.suivis = lambda: {lui}
    assert autour(J=[1, 2, 0, -3, 2], A=[60, 40, 90, 70, 80]) == "A"
    assert autour(J=[1, 2, 0, -3, 500], A=[60, 40, 90, 70, 80]) == "A"  # quatre fois sur cinq suffisent
    assert autour(J=[1, 2, 0, 50, 500], A=[60, 40, 90, None, None]) == "JA"
    assert autour(J=[1, 2, 0, None, None], A=[1, 2, None, None, None]) == ""
    assert autour(J=[60, 40, 90, 70, 80], A=[61, 40, 95, 70, 79]) == "JA"
    x.e["vus"][autre[:12]] = time.time() / JOUR         # A est étudié : son jumeau n'apporterait rien de plus
    assert autour(J=[60, 40, 90, 70, 80], A=[61, 40, 95, 70, 79]) == "" and jumeau not in x.e["vus"]


def test_transaction_perdue(chaine, x):
    """Un serveur de Solana ne trouve pas une transaction qu'un autre vient de lister : on redemande."""
    chaine.perdues = ["B achat 3", "B vente 5", "B vente 5"]
    assert x.etudier(BON)[1] == "+88% par copie, à 0% près (40 coins)"
    assert len(chaine.lus) == 83 and chaine.perdues == []
    chaine.perdues = ["B achat 3"] * 9                  # vraiment introuvable : tant pis pour elle
    assert x.etudier(BON)[1] == "+88% par copie, à 0% près (39 coins)" and len(chaine.perdues) == 9 - h.ESSAIS_LECTURE


def test_change_de_wallet(chaine, x, capsys):
    """Un nouveau wallet d'un trader suivi envoie son argent au même endroit que l'ancien, et achète encore."""
    lui, heure = "L" * 44, time.time() - 7 * JOUR
    fiche = {"wallet": lui, "nom": "Lui", "resultat": "+18% par copie, à 8% près (159 coins)", "souple": True, "echange": ECHANGE}
    muets = []
    x.personnes = lambda: muets
    chaine.envoi(lui, 3, 30)
    chaine.envoi(BON, 2, 20)
    chaine.envoi("P" * 44, .01, 20)                     # une publicité
    chaine.fois = [.5]
    assert x.suite() is None and chaine.demandes == []  # aucun compte d'échange connu : rien à lire
    muets.append((fiche, heure, {lui}))
    assert x.suite() is None and "autre wallet de Lui : -5" in capsys.readouterr().out  # BON achète, mais il perd
    assert list(x.e["echanges"][ECHANGE]["envois"]) == [lui, BON] and x.e["vus"] == {}
    lectures = len(chaine.demandes)
    chaine.fois = [2.0]
    assert x.suite() is None and len(chaine.demandes) == lectures  # pas deux fois en six heures
    chaine.avance += h.SUITE_H[0] * 3600
    x.sauver()
    x = h.Chercheur(x.fichier, personnes=lambda: muets)
    chaine.pannes = ["panne"] + [None] * 9999
    x.echecs, chaine.fomo = {}, [{"signature": "f", "err": None}]
    suite = {**fiche, "wallet": BON, "nom": f"{c.court(BON)}, suite de Lui"}
    trouvee = x.tour()
    assert trouvee.pop("depuis") == pytest.approx(time.time(), abs=9) and trouvee == suite
    assert "envoi 1" not in chaine.lus[-90:]            # les envois déjà lus ne sont pas relus

    def cherche(coins=40, envoi=20, connus=(), **autres):
        """La même recherche, avec d'autres données."""
        x.e["echanges"].clear()
        chaine.coins, chaine.envois = coins, []
        chaine.envoi(BON, 2, envoi)
        muets[0] = {**fiche, **autres}, heure, {lui, *connus}
        return (x.suite() or {}).get("nom")
    assert cherche(nom="Toto, suite de Lui") == f"{c.court(BON)}, suite de Lui"
    assert cherche(coins=12) == f"{c.court(BON)}, suite de Lui"   # tout neuf : ses quelques coins ne disent rien
    assert cherche(envoi=2) is None                     # plus aucun achat depuis son envoi : lui aussi a servi
    assert cherche(connus=[BON]) is None                # on le suit déjà
    muets[0] = fiche, heure, {lui}
    for dollars, signe, trouve in (100, True, True), (5, True, False), (100, False, False):  # il passe par fomo
        x.e["echanges"].clear()
        chaine.envois, chaine.envois_dollars = [], []
        chaine.envoi(BON, 0, 20, dollars, signe)        # sans sa signature, c'est un marché qui paie, pas quelqu'un
        assert bool(x.suite()) is trouve, dollars
    chaine.envois_dollars = []

    def actif(*notres, heures=h.SUITE_H[1], achats=()):
        """Lui trade encore. Les coins que les traders suivis ont achetés : de ceux que BON a achetés il y a 13, 7 et 4 jours."""
        chaine.avance += heures * 3600 + 1
        x.e["autour"], x.e["achats"] = {c_: [True, {}] for c_ in notres}, [[time.time(), lui, c_, "s", True] for c_ in achats]
        muets[0] = fiche, time.time() - (h.SILENCE_J - .1) * JOUR, {lui}
        return (x.suite() or {}).get("wallet")
    vieux, ancien, recent = (f"T{i:03}" + "y" * 40 for i in (30, 36, 39))
    chaine.envoi(BON, 2, 20)
    assert actif(ancien, recent) == BON and actif(ancien, achats=[recent]) == BON
    assert actif(ancien) is None                        # un seul coin en commun : c'est peut-être un hasard
    assert actif(vieux, recent) is None                 # l'autre date de plus de dix jours
    assert actif(ancien, recent, heures=h.SUITE_H[0]) is None  # une fois par jour suffit
    x.e["autour"], x.e["achats"] = {}, []               # il se tait : plus besoin de coins en commun, ni d'attendre un jour
    for jours, trouve in (4.5, False), (6, True):       # mais BON doit en avoir acheté deux depuis
        muets[0] = fiche, time.time() - jours * JOUR, {lui}
        chaine.avance += h.SUITE_H[0] * 3600
        assert bool(x.suite()) is trouve
    chaine.fois = [2.0] * 34 + [.5] * 6                 # une mauvaise semaine : un inconnu serait écarté, pas lui
    assert not x.etudier(BON)[0] and cherche() == f"{c.court(BON)}, suite de Lui"


def test_plusieurs_comptes_d_echange(chaine, x):
    """Un trader peut envoyer son argent à plusieurs comptes : on lit ce qui arrive sur chacun."""
    lui, autre = "L" * 44, "A" * 44
    fiche = {"wallet": lui, "nom": "Lui", "resultat": "+18% par copie, à 8% près (159 coins)", "echange": ECHANGE}
    x.personnes = lambda: [(fiche, time.time() - 7 * JOUR, {lui})]
    chaine.envoi(lui, 3, 30)
    chaine.envoi(BON, 2, 20, vers=autre)

    def cherche():
        chaine.avance += h.SUITE_H[0] * 3600 + 1
        return x.suite()
    assert cherche() is None
    fiche["depots"] = [autre]
    trouve = cherche()
    assert (trouve["wallet"], trouve["echange"], trouve["depots"]) == (BON, ECHANGE, [autre])
    lus = len(chaine.lus)
    assert cherche()["wallet"] == BON and not any(s.startswith("envoi") for s in chaine.lus[lus:])  # déjà lus


def test_guichet(chaine, x):
    """Le guichet d'une plateforme d'échange envoie aussi de l'argent à son compte : cent transactions en dix minutes."""
    chaine.coins, heure = 60, time.time() - 90 * JOUR
    assert len(x.coins_achetes(BON, heure)) == 15       # trente transactions : un achat et une vente par coin
    lire, lus = x.lire, len(chaine.lus)

    def rapide(methode, *a):
        r = lire(methode, *a)
        return r if methode == "getTransaction" else [{**s, "blockTime": time.time() - 6 * i} for i, s in enumerate(r)]
    x.lire = rapide
    assert x.coins_achetes(BON, heure) == set() and len(chaine.lus) == lus
    chaine.coins = 10                                   # vingt en deux minutes : un wallet tout neuf
    assert len(x.coins_achetes(BON, heure)) == 10


def test_prometteur(chaine, x, capsys):
    """Un trader refusé qui a l'air bon, mais avec trop peu de coins, est revu dix jours plus tard."""
    h.CANDIDATS.write_text(f"{BON} toto\n{NUL}")
    x.fichier.write_text('{"vus": {}, "file": [], "etudies": 0}')  # écrit par une version plus ancienne
    x = h.Chercheur(x.fichier)
    chaine.pas, chaine.offre, chaine.coins, chaine.fois = 1, [20_000, 200_000], 28, [2.0, 9.0, 1.2, 9.0]
    assert x.etudier(BON)[1] == "trop peu de coins gardés assez longtemps (14)"
    assert x.tour() is None and "❌ toto : trop peu de coins gardés assez longtemps (14). Prometteur" in capsys.readouterr().out
    chaine.fois = [1.5, 9.0, .5, 9.0]                   # celui-ci perd un peu : aucun espoir
    assert x.suivant() == (NUL, NUL) and x.tour() is None and list(x.e["espoirs"]) == [BON]
    assert "Prometteur" not in capsys.readouterr().out

    chaine.fomo = [{"signature": "f", "err": None}]
    chaine.txs["f"] = chaine.tx("f", BON, "M" * 44, time.time(), 1, 500, 5 * 10**8, 1e-6, solde=5000)
    assert x.suivant() is None                          # déjà vu : le hasard ne le ramène pas avant l'heure
    x.e["espoirs"][BON][0] -= h.ESPOIR_J
    x.sauver()
    x = h.Chercheur(x.fichier)
    assert x.suivant() == (BON, "toto")
    chaine.coins, chaine.fois = 32, [2.0, 9.0, 1.2, 9.0]
    assert x.tour()["nom"] == "toto" and x.e["espoirs"] == {}
    x.e["espoirs"][BON] = [0, "toto"]                   # revu, et décevant cette fois
    chaine.fois = [.9]
    assert x.tour() is None and x.e["espoirs"] == {}


def test_pannes(chaine, x, capsys):
    """Une panne courte ne perd rien ; un wallet impossible à lire ne bloque pas les autres."""
    h.CANDIDATS.write_text(BON)
    chaine.pannes = [None, None, "code 429", "code 429", "TimeoutError"]
    assert x.tour() and chaine.pauses.count(5) == 1 and chaine.pauses.count(10) == 1 and chaine.pauses.count(15) == 1
    x.e["vus"].clear()
    chaine.pannes = [None] * 30 + ["Solana getTransaction : Failed to query long-term storage; please try again"] * 40
    assert x.tour() and not x.echecs                    # une demi-heure de panne en pleine étude
    x.e["vus"].clear()
    chaine.pannes = ["code 503"] * 999
    for _ in range(2):
        chaine.pauses.clear()
        with pytest.raises(c.ErreurApi):
            x.tour()
        assert not x.deja_vu(BON) and h.PATIENCE < sum(chaine.pauses) < h.PATIENCE + 120
    assert x.tour() is None and x.deja_vu(BON) and "non vérifié" in capsys.readouterr().out
    chaine.pannes = ["Solana getTransaction : Transaction version (9) is not supported"] * 99
    chaine.pauses.clear()
    with pytest.raises(c.ErreurApi):
        x.lire("getTransaction", "s", {})
    assert 60 < sum(chaine.pauses) < 120
    x.e["vus"].clear()
    chaine.pannes, chaine.trader = [], lambda w: [{"bizarre": 1, "err": None}] * 50
    assert x.tour() is None and x.deja_vu(BON) and "KeyError" in capsys.readouterr().out
    x.fichier.write_text("{")
    assert h.Chercheur(x.fichier).e["etudies"] == 0


def test_laisser_la_place(chaine, tmp_path):
    """Il attend tant que le bot a besoin de Solana, et ne dépasse jamais son débit."""
    reponses = itertools.chain([True, True, True], itertools.repeat(False))
    x = h.Chercheur(tmp_path / "r.json", occupe=lambda: next(reponses))
    x.lire("getTransaction", "s", {})
    assert chaine.pauses.count(1) == 3
    chaine.pauses.clear()
    x.lire("getTransaction", "s", {})
    assert chaine.pauses == [pytest.approx(h.PAUSE, abs=.2)]
    chaine.pauses.clear()
    for _ in range(2):                                  # le bot a besoin des listes pour voir un achat tout de suite
        x.lire("getSignaturesForAddress", BON, {"limit": 1})
    assert chaine.pauses == [pytest.approx(h.PAUSE_RARES, abs=.2)] and h.PAUSE_RARES > h.PAUSE
    assert json.loads(json.dumps(x.e)) == x.e
