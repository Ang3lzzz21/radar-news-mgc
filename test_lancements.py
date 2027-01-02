import asyncio
import base64
import struct
import time
import types

import pytest

import copieur as c
import lancements as l

M, R = "M" * 44, "R" * 44  # le coin, et la réserve de la plateforme
P, S = "P" * 44, "S" * 44  # celui qui crée le coin, et quelqu'un d'autre


def tx(avant=(), apres=(), pourboire=0.0, comptes=(P, S, "moon" + "1" * 40)):
    """Une transaction de l'outil. `avant` et `apres` : [(propriétaire, part du coin)]. Le pourboire va au dernier compte."""
    def soldes(liste):
        return [{"accountIndex": i, "mint": M, "owner": qui, "uiTokenAmount": {"amount": str(round(part * l.OFFRE))}}
                for i, (qui, part) in enumerate(liste, 1)]
    return {"slot": 1000, "blockTime": time.time(),
            "transaction": {"message": {"accountKeys": [{"pubkey": x, "signer": x == P} for x in comptes]}},
            "meta": {"preBalances": [10 ** 9, 0, 5], "postBalances": [0, 0, 5 + round(pourboire * c.LAMPORTS)],
                     "preTokenBalances": soldes(avant), "postTokenBalances": soldes(apres)}}


NE = [(P, 0.15), (R, 0.85)]
NAISSANCE = tx(apres=NE, pourboire=0.05)


def test_naissance():
    assert l.naissance(NAISSANCE) == (M, R)
    assert l.naissance(tx(apres=[(P, 0.6), (R, 0.4)], pourboire=0.05)) == (M, R)  # il en prend plus que la moitié
    assert l.naissance(tx(apres=NE, pourboire=0.003)) is None                     # quelqu'un d'autre
    assert l.naissance(tx(avant=NE, apres=NE, pourboire=0.05)) is None            # un simple trade
    assert l.naissance(tx(pourboire=0.05)) is None                                # aucun coin
    assert l.naissance(tx(apres=NE, pourboire=0.05, comptes=(P, S, "1" * 44))) is None  # ce n'est pas un pourboire


def test_sortir():
    assert "juste avant le grand marché" in l.sortir(l.CIBLE) and "laissé tomber" in l.sortir(l.PLANCHER - 1)
    assert l.sortir(l.CIBLE - 1, l.DUREE) == l.sortir(l.PLANCHER) == "" != l.sortir(l.CIBLE - 1, l.DUREE + 1)


class Monde:
    """Solana et le bot, réduits à ce dont le guetteur se sert."""
    def __init__(self, monkeypatch):
        self.outil, self.txs, self.valeur = [], {}, 38  # `valeur` : du coin entier, en SOL. Zéro sur le grand marché
        self.questions, self.achats, self.ventes = [], [], []
        self.traders, self.p, self.e, self.positions, self.accepte = {l.OUTIL}, self, {"deja": {}}, [], True
        monkeypatch.setattr(c, "rpc", self.rpc)
        monkeypatch.setattr(c, "lire_transaction", self.lire)
        monkeypatch.setattr(l, "PAUSE_LECTURE", 0)
        self.g = l.Guetteur(self)

    def lire(self, signature, bloc):
        self.questions.append(signature)
        if isinstance(self.txs[signature], Exception):
            raise self.txs[signature]
        return self.txs[signature]

    def operation(self, signature, tx, age=5, err=None):
        self.txs[signature] = tx
        self.outil.insert(0, {"signature": signature, "slot": 1000, "err": err, "blockTime": time.time() - age})

    def rpc(self, methode, quoi, options, **_):
        if methode == "getSignaturesForAddress":
            assert quoi == l.OUTIL
            return self.outil[:options["limit"]]
        assert methode == "getMultipleAccounts" and options["dataSlice"] == {"offset": 8, "length": 16} and set(quoi) == {R}
        self.questions.append("prix")
        tokens = 10 ** 15 if self.valeur else 0
        compte = {"data": [base64.b64encode(struct.pack("<2Q", tokens, round((self.valeur or 0) * c.LAMPORTS))).decode(), "base64"]}
        return {"value": [None if self.valeur is None else compte for _ in quoi]}

    def tenues(self, mint, wallet):
        assert wallet == l.OUTIL
        return [cle for cle in self.positions if cle.startswith(mint)]

    def sauver(self):
        self.sauve = dict(self.e["lancements"])

    async def copier_achat(self, wallet, ordre, heure):
        assert wallet == l.OUTIL and ordre["garde"] == ordre["quantite"] and not ordre["en_usd"]
        assert ordre["prix"] * l.OFFRE == pytest.approx(self.valeur)
        self.achats.append((ordre["mint"], round(self.valeur), round((time.time() - heure) / 60)))
        if self.accepte:
            self.positions.append(f"{ordre['mint']}:{wallet}")
            self.e["deja"][f"{ordre['mint']}:{wallet}"] = wallet
        return True

    async def revendre(self, cle, raison):
        self.ventes.append(raison)
        if self.accepte:
            self.positions.remove(cle)

    def tour(self, valeur, minutes=0, longtemps=False):
        """Un regard, tant de minutes plus tard. `longtemps` : assez pour réessayer un achat."""
        self.valeur = valeur
        if longtemps:
            self.g.essais.clear()
        for coin in self.g.coins.values():
            coin[1] -= minutes * 60
        asyncio.run(self.g.regarder())
        return len(self.achats)


@pytest.fixture
def monde(monkeypatch):
    m = Monde(monkeypatch)
    m.operation("NAISSANCE", {**NAISSANCE, "blockTime": time.time()})  # né à l'instant, même si d'autres tests sont passés avant
    asyncio.run(m.g.chercher())
    assert m.g.coins == m.sauve == {M: [R, pytest.approx(time.time(), abs=60)]}
    m.questions.clear()
    return m


def test_lancement(monde):
    """Acheté douze minutes après sa naissance, s'il est encore debout. Revendu juste avant le grand marché, une fois."""
    assert monde.tour(200, 11.9) == 0 and not monde.questions                     # trop tôt : rien à demander
    assert monde.tour(200, 0.2) == 1 and monde.achats == [(M, 200, 12)]
    assert monde.tour(200, 1000, longtemps=True) == 1 and monde.g.coins and not monde.ventes  # il monte toujours
    assert monde.tour(l.CIBLE - 1) == 1 and not monde.ventes
    assert monde.tour(l.CIBLE) == 1 and len(monde.ventes) == 1 and "juste avant" in monde.ventes[0]
    monde.questions.clear()
    assert monde.tour(200) == 1 and not monde.g.coins and not monde.questions     # jamais deux fois le même


@pytest.mark.parametrize("valeur, raison", [(0, "vient de passer sur le grand marché"), (l.PLANCHER - 1, "laissé tomber")])
def test_sorties(monde, valeur, raison):
    """Il arrive sur le grand marché trop vite pour le vendre avant, ou il s'effondre. Et on insiste s'il le faut."""
    monde.tour(200, 13)
    monde.accepte = False
    monde.tour(valeur)
    monde.tour(None)                                                              # un serveur en retard
    assert len(monde.ventes) == 1 and raison in monde.ventes[0]
    monde.accepte = True
    monde.tour(valeur)
    assert len(monde.ventes) == 2 and not monde.positions
    assert monde.tour(200, longtemps=True) == 1 and not monde.g.coins             # même s'il est encore tout neuf


def test_essai_abandonne(monde):
    """Il est retombé avant douze minutes, ou il n'a jamais été lancé : on l'oublie au bout d'un moment."""
    assert monde.tour(l.DEBOUT - 1, 13) == monde.tour(29) == monde.tour(None) == monde.tour(0) == 0
    assert monde.tour(29, 76) == 0 and monde.g.coins
    assert monde.tour(200, 2) == 0 and not monde.g.coins


def test_trop_cher(monde):
    """On attend que le prix redescende. Et on n'insiste pas si le bot refuse l'achat."""
    monde.accepte = False
    assert monde.tour(l.PLAFOND + 1, 13) == 0
    assert monde.tour(l.PLAFOND - 1) == monde.tour(l.PLAFOND - 1) == 1
    assert monde.tour(l.DEBOUT + 1, longtemps=True) == 2


def test_redemarrage(monde):
    """Le coin est gardé avec les comptes du bot."""
    monde.tour(200, 13)
    monde.g = l.Guetteur(monde)
    assert monde.tour(l.CIBLE) == 1 and monde.ventes


def test_operations_de_l_outil(monde, monkeypatch):
    """Les plus récentes d'abord, quelques-unes à la fois, et chacune une seule fois. Ni les vieilles, ni les ratées."""
    monkeypatch.setattr(l, "PAR_TOUR", 2)

    def lues():
        monde.questions.clear()
        asyncio.run(monde.g.chercher())
        return monde.questions
    autre = tx(apres=NE, pourboire=0.003)
    monde.operation("VIEILLE", autre, age=l.FIN + 5)
    monde.operation("RATEE", autre, err={"x": 1})
    monde.operation("UN", autre)
    monde.operation("DEUX", autre)
    monde.operation("PANNE", c.ErreurApi("illisible"))
    monde.operation("QUATRE", autre)
    assert lues() == ["QUATRE", "PANNE"]
    monde.operation("CINQ", autre)
    toutes = list(monde.outil)
    assert lues() == ["CINQ", "PANNE"] and lues() == ["PANNE", "DEUX"]
    monde.outil[:] = monde.outil[3:]                                              # un serveur en retard
    assert lues() == ["UN"]
    monde.outil[:], monde.txs["PANNE"] = toutes, NAISSANCE
    monde.g.coins.clear()
    assert lues() == ["PANNE"] and lues() == [] and M in monde.g.coins
    monkeypatch.setattr(l, "FIN", 0)
    assert lues() == [] and not monde.g.lues                                      # il oublie les plus anciennes


def test_boucles(monkeypatch):
    """Une panne ne les arrête pas. Si l'équipe n'est plus dans la liste, on surveille encore les coins déjà achetés."""
    g, vus = l.Guetteur(types.SimpleNamespace(traders=set())), []

    async def chercher():
        vus.append("outil")
        raise c.ErreurApi("panne")

    async def regarder():
        vus.append("coins")
        raise c.ErreurApi("panne")
    monkeypatch.setattr(l, "PAUSE_OUTIL", 0.01)
    monkeypatch.setattr(l, "PAUSE_COINS", 0.01)
    monkeypatch.setattr(g, "chercher", chercher)
    monkeypatch.setattr(g, "regarder", regarder)

    async def essai():
        for boucle in g.boucle_naissances(), g.boucle_coins():
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(boucle, 0.05)
    asyncio.run(essai())
    assert vus.count("coins") > 1 and "outil" not in vus
    g.bot.traders = {l.OUTIL}
    asyncio.run(essai())
    assert vus.count("outil") > 1
