import asyncio
import base64
import collections
import json
import time

import pytest

import carnet as k
import chercheur as h
import copieur as c
import preuves as p
from test_carnet import A, B, C, D, M, Marche

COMPTE = "T" * 43  # le compte où un trader garde son coin
COFFRES = "V" * 43, "W" * 43
VIEUX = {"id": M, "createdAt": "2026-12-01T00:00:00Z", "graduatedAt": "2026-12-01T03:00:00Z"}


class Solana:
    """Le marché d'un coin, et les questions auxquelles Solana répond."""

    def __init__(self, monkeypatch):
        self.marche, self.bloc, self.txs, self.listes = Marche(), 1000, {}, {}
        self.lamports, self.poches = {A: 10 ** 10, B: 10 ** 10}, {}
        self.mayhem, self.createur, self.questions, self.panne, self.jupiter = 0, C, [], (), VIEUX
        self.apres = lambda: None  # ce qui se passe juste avant que l'ordre du bot arrive
        monkeypatch.setattr(c, "rpc", self.rpc)
        monkeypatch.setattr(c, "solana", self.lire_bloc)
        monkeypatch.setattr(c, "lire_transaction", lambda s: self.txs[s])
        monkeypatch.setattr(c, "infos_token", self.infos)
        monkeypatch.setattr(p, "ORDRE", 0)
        monkeypatch.setattr(p, "ESSAIS", (0, 0))
        monkeypatch.setattr(p, "LISTES", 99)

    def infos(self, mint):
        if isinstance(self.jupiter, Exception):
            raise self.jupiter
        return self.jupiter

    def trade(self, qui, age=1.0, **ordre):
        """Un échange, comme `getTransaction` le raconte."""
        self.bloc += 10
        tx, avant, apres, comptes = self.marche.echange(qui, **ordre), [], [], [qui]
        for mint, soldes in tx.items():
            for proprietaire, montants in soldes.items():
                for liste, montant in zip((avant, apres), montants):
                    liste.append({"accountIndex": len(comptes), "mint": mint, "owner": proprietaire,
                                  "uiTokenAmount": {"amount": str(montant)}})
                comptes.append(COMPTE if proprietaire == qui else COFFRES[mint == k.SOL])
        signature = f"s{self.bloc}"
        self.txs[signature] = {
            "slot": self.bloc, "blockTime": time.time() - age,
            "transaction": {"message": {"accountKeys": [{"pubkey": x, "signer": x == qui} for x in comptes]}},
            "meta": {"err": None, "preTokenBalances": avant, "postTokenBalances": apres, "preBalances": [0] * len(comptes),
                     "postBalances": [0] * len(comptes)}}
        self.listes.setdefault(qui, []).insert(0, {"signature": signature, "slot": self.bloc, "err": None})
        self.lamports[qui] = self.lamports.get(qui, 10 ** 10) - round(ordre.get("sol", 0) * 1e9)

    def compte(self, x):
        m, brut = self.marche, bytearray(301)

        def ecrire(place, nombre):
            brut[place:place + 8] = round(nombre).to_bytes(8, "little", signed=nombre < 0)
        if x == m.courbe:
            if not m.grand:
                ecrire(8, m.tokens + k.VIRTUELS)
                ecrire(16, k.CONSTANTE / (m.tokens + k.VIRTUELS) * 1e9)
            brut[49:81], brut[81] = k.octets(self.createur), self.mayhem
        elif x == m.bassin and m.grand:
            brut[139:203] = b"".join(k.octets(v.replace("V", "2").replace("W", "3")) for v in COFFRES)
            ecrire(245, m.invisible * 1e9)
        elif x in COFFRES or x in self.coffres():
            ecrire(64, [m.tokens, m.sol * 1e9][(COFFRES if x in COFFRES else self.coffres()).index(x)])
        elif x in self.poches:
            ecrire(64, self.poches[x])
        elif x == COMPTE:
            ecrire(64, next((v for q, v in m.soldes.items() if q == self.trader), 0))
        else:
            return self.lamports.get(x) and {"lamports": self.lamports[x], "data": ["", "base64"]}
        return {"lamports": 1, "data": brut}

    trader = A

    def coffres(self):
        return [k.adresse(k.octets(v.replace("V", "2").replace("W", "3"))) for v in COFFRES]

    def lire_bloc(self, methode, bloc, options):
        self.rpc(methode, bloc)
        return {"error": "skipped"} if bloc % 2 else {"result": {"signatures": ["repère", "autre"]}}

    def rpc(self, methode, quoi=None, options=None, **_):
        self.questions.append((methode, quoi))
        if methode in self.panne:
            raise c.ErreurApi("x")
        if methode in ("getSlot", "getBlock"):
            return 10 ** 9 + 1
        if methode == "getTransaction":
            return self.txs[quoi]
        if methode == "getSignaturesForAddress":
            liste = self.listes.get(quoi, [])
            if options.get("before") == "repère":                 # une transaction de quelqu'un d'autre, il y a huit jours
                liste = [s for s in liste if s["blockTime"] < time.time() - p.NEUF]
            debut = next((i + 1 for i, s in enumerate(liste) if s["signature"] == options.get("before")), 0)
            return liste[debut:debut + options["limit"]]
        assert methode == "getMultipleAccounts" and len(quoi) <= 100
        debut, longueur = options["dataSlice"]["offset"], options["dataSlice"]["length"]
        if "minContextSlot" in options:
            self.apres()
        etats = [self.compte(x) for x in quoi]
        return {"context": {"slot": self.bloc}, "value": [e and {**e, "data": [base64.b64encode(
            bytes(e["data"][debut:debut + longueur])).decode() if e["data"][0] != "" else "", "base64"]} for e in etats]}


@pytest.fixture
def jeu(tmp_path, monkeypatch):
    return Jeu(tmp_path, monkeypatch)


class Jeu:
    def __init__(self, dossier, monkeypatch):
        monkeypatch.setattr(c, "ETAT", dossier / "copieur.json")
        self.s, self.taches, self.priorite, self.dossier = Solana(monkeypatch), [], 0, dossier
        self.p, self.chercheur, self.lectures, self.wallet = self, self, {}, None  # le bot, son portefeuille et sa recherche
        self.e, self.messages = {"reel": {"etat": "eteint", "traders": {}}}, []
        monkeypatch.setattr(h, "PAUSE", 0)
        self.suivre((3.5, [A, B]))
        self.q = p.Preuves(self)
        self.q.debuts = {A: ("", time.time()), B: ("", time.time())}

    def suivre(self, *personnes, heure=None, a_chercher=()):
        """personnes : (note, wallets)"""
        (self.dossier / "bons.json").write_text(json.dumps({
            "heure": heure or time.time(), "a_chercher": a_chercher,
            "personnes": [[t, 20, .2, wallets] for t, wallets in personnes]}))
        if hasattr(self, "q"):
            self.q.lue = 0

    def lancer(self, coro):
        self.taches.append(coro)

    async def dire(self, texte, silence=False):
        self.messages.append(texte)

    def regard(self, n=1):
        async def tout():
            for _ in range(n):
                self.q.relire()
                await self.q.regarder()
                while self.taches:
                    await self.taches.pop(0)
        asyncio.run(tout())

    def trade(self, qui, **ordre):
        """Il échange entre deux regards du bot."""
        self.s.lamports.setdefault(qui, 10 ** 10)
        self.regard()
        self.s.trade(qui, **ordre)
        self.regard()

    @property
    def refus(self):
        return self.q.e["refus"]

    @property
    def position(self):
        return self.q.e["positions"].get(M)


def test_achat_et_vente(jeu):
    jeu.trade(A, sol=2)
    prix, position = jeu.s.marche.prix, dict(jeu.position)
    assert position["wallet"] == A and position["t"] == 3.5 and position["compte"] == COMPTE
    assert position["quantite"] == pytest.approx(p.MISE * (1 - c.FRAIS_POOL) / prix, rel=0.01)
    assert jeu.q.e["solde"] == pytest.approx(p.DEPART - p.MISE - c.FRAIS_ORDRE)
    jeu.trade(B, sol=1)                                           # son autre wallet : déjà copié
    jeu.trade(A, sol=1)                                           # il en rachète : rien
    assert len(jeu.q.e["positions"]) == 1 and jeu.position["quantite"] == position["quantite"]
    jeu.s.trade(C, sol=5)
    jeu.trade(A, part=.1)
    assert jeu.position["recu"] == 0                              # moins d'un quart
    jeu.trade(A, part=.5)
    assert jeu.position["quantite"] == pytest.approx(position["quantite"] * .45) and jeu.position["recu"] > 0
    jeu.trade(A, part=.9)
    gain = jeu.q.e["copies"][0][1]
    assert not jeu.position and gain > 0 and jeu.q.e["solde"] == pytest.approx(p.DEPART + gain, abs=1e-5)
    assert json.loads((jeu.dossier / "preuves.json").read_text())["copies"] == jeu.q.e["copies"] and jeu.e["mouvement"]
    jeu.s.marche.soldes[A] = 0
    jeu.trade(A, sol=2)                                           # une seule fois par coin
    assert not jeu.position and len(jeu.q.e["copies"]) == 1 and not jeu.refus


@pytest.mark.parametrize("raison, avant", [
    ("trop tard", lambda s: None),
    ("un robot y fausse les prix", lambda s: setattr(s, "mayhem", 1)),
    ("il l'a créé", lambda s: setattr(s, "createur", A)),
    ("déjà trop monté", lambda s: setattr(s, "apres", lambda: s.marche.echange(C, sol=5))),
    ("il a déjà revendu", lambda s: setattr(s, "apres", lambda: s.marche.echange(A, part=1))),
    ("prix introuvable", lambda s: None),
    ("transaction introuvable", lambda s: setattr(s, "panne", ("getSignaturesForAddress",))),
    ("déjà acheté avant", lambda s: None),
    ("il nous a trop fait perdre", lambda s: None)])
def test_refus(jeu, monkeypatch, raison, avant):
    avant(jeu.s)
    if raison == "prix introuvable":
        lire = jeu.q.lire

        async def panne(*x):
            jeu.s.panne = "getMultipleAccounts",
            try:
                return await lire(*x)
            finally:
                jeu.s.panne = ()
        monkeypatch.setattr(jeu.q, "lire", panne)
    if raison == "déjà acheté avant":                             # avec un autre de ses wallets
        carnet = k.Carnet(jeu.dossier / "carnet.db")
        carnet.b.execute("INSERT INTO copies VALUES (?,?,1,2,.5)", (k.cle(B), k.cle(M)))
        carnet.b.commit()
    if raison == "il nous a trop fait perdre":                     # avec un autre de ses wallets aussi
        jeu.q.e["copies"] = [[1, x * p.MISE, 3, 1, 9, w, "m"] for x, w in ((-3, B), (-1, A), (5, C))]
    jeu.trade(A, sol=2, age=60 if raison == "trop tard" else 1)
    assert jeu.refus == {raison: 1} and not jeu.position and jeu.q.e["solde"] == p.DEPART


def test_assez_bon(jeu):
    jeu.q.e["copies"] = [[1, x * p.MISE, 3, 1, 9, w, "m"] for x, w in ((-4, B), (.5, A), (-9, C))]
    jeu.trade(A, sol=2)
    assert jeu.position


def test_rien_a_copier(jeu):
    jeu.trade(A, sol=.05)                                         # trop petit
    jeu.s.lamports[A] -= 10 ** 8
    jeu.s.listes[A].insert(0, {"signature": "x", "slot": jeu.s.bloc, "err": {"rate": 1}})
    jeu.regard()                                                  # une transaction ratée
    assert not jeu.position and jeu.refus == {"transaction introuvable": 1}
    jeu.s.marche.echange(C, sol=300)                              # un coin trop gros
    jeu.s.marche.soldes[A] = 0
    jeu.trade(A, sol=2)
    assert not jeu.position


def test_grand_marche(jeu):
    """La réserve invisible compte dans le prix, et le coin ne doit pas être monté là trop vite."""
    s = jeu.s
    s.marche.passer(100, k.INVISIBLE)
    s.jupiter = c.ErreurApi("x")
    jeu.trade(A, sol=2)
    assert jeu.refus == {"monté trop vite": 1} and not jeu.position
    s.jupiter, s.marche.soldes[A] = VIEUX, 0
    jeu.trade(A, sol=2)
    assert jeu.position["marche"] == k.BASSIN and jeu.position["invisible"] == pytest.approx(k.INVISIBLE * 1e9)
    assert jeu.position["quantite"] == pytest.approx(p.MISE * (1 - c.FRAIS_POOL) / s.marche.prix, rel=0.01)
    prix = s.marche.prix
    s.trade(C, sol=30)
    jeu.trade(A, part=1)
    attendu = s.marche.prix / prix * (1 - c.FRAIS_POOL) ** 2 - 1 - 2 * c.FRAIS_ORDRE / p.MISE
    assert jeu.q.e["copies"][0][1] / p.MISE == pytest.approx(attendu, abs=0.01)


def test_change_de_marche(jeu):
    """Le coin passe sur le grand marché : le bot y trouve ses nouveaux comptes, et y revend."""
    jeu.trade(A, sol=2)
    jeu.s.marche.passer(90, k.INVISIBLE)
    jeu.regard()
    assert jeu.position["marche"] == k.BASSIN and jeu.position["coffres"] == jeu.s.coffres()
    jeu.regard()
    jeu.trade(A, part=1)
    assert not jeu.position and jeu.q.e["copies"][0][1] < 0


@pytest.mark.parametrize("avant, ordre, gain", [(5, {"sol": 40}, 2), (70, {"part": 1}, -.9)])
def test_vendre_tout(jeu, avant, ordre, gain):
    """Trois fois la mise : on prend. Plus rien : on ferme."""
    jeu.s.marche.echange(C, sol=avant)
    jeu.trade(A, sol=1)
    assert jeu.position
    if gain < 0:
        jeu.s.marche.soldes[C] = jeu.s.marche.tokens * 9
    jeu.s.marche.echange(C, **ordre)
    jeu.regard()
    assert not jeu.position and (jeu.q.e["copies"][0][1] / p.MISE - gain) * (1 if gain > 0 else -1) >= -.1


def envoi(de, vers, sol=1.0, frais=5000, **plus):
    """Un virement, comme `getTransaction` le raconte."""
    return {"slot": 1001, "blockTime": time.time(), "transaction": {"message": {"accountKeys": [
        {"pubkey": x, "signer": x == de} for x in (de, vers, "1" * 32)]}}, "meta": {
        "err": None, "fee": frais, "preTokenBalances": [], "postTokenBalances": [], "preBalances": [3 * 10 ** 9, 0, 1],
        "postBalances": [3 * 10 ** 9 - round(sol * 1e9) - frais, round(sol * 1e9), 1], **plus}}


def test_nouveau_wallet(jeu, monkeypatch):
    """Il envoie son argent à un compte tout neuf : on le suit là aussi, même quand la liste est refaite. Pas s'il paie
    trop de monde : c'est une plateforme."""
    neuf = "E" * 44
    jeu.regard()
    jeu.s.txs["envoi"] = envoi(A, neuf)
    jeu.s.listes[A] = [{"signature": "envoi", "slot": 1001}]
    jeu.s.lamports[A] = 10 ** 10
    jeu.regard()
    jeu.s.lamports[A], jeu.s.bloc = 10 ** 9, 1002
    jeu.regard()
    assert jeu.q.debuts[neuf] == (A, pytest.approx(time.time(), abs=2)) and jeu.q.bons[neuf] == (3.5, A)
    assert (jeu.dossier / "debuts.txt").read_text().startswith(f"{neuf} {A} 1")
    jeu.suivre((2.6, [B, A]))
    jeu.q.relire()
    assert jeu.q.bons == {A: (2.6, B), B: (2.6, B), neuf: (2.6, B)}
    monkeypatch.setattr(k, "PAYES_MAX", 0)
    jeu.q.lue = 0
    jeu.q.relire()
    assert jeu.q.bons.keys() == {A, B}
    jeu.q.debuts.pop(neuf)
    asyncio.run(jeu.q.relier(A, neuf))
    assert jeu.q.bons.keys() == {A, B} and neuf in jeu.q.debuts


def test_chaine(jeu, monkeypatch):
    """Une équipe vide chaque wallet dans le suivant. Quand le carnet la reconnaît, elle en est déjà au quatrième."""
    monkeypatch.setattr(p, "ECHANGES", (1, 20))
    E, F, H = "E" * 44, "F" * 44, "H" * 44
    jeu.suivre((3.5, [A]))

    def envoyer(de, vers, **plus):
        s = f"{de[0]}{vers[0]}"
        jeu.s.txs[s] = envoi(de, vers)
        for x in de, vers:
            jeu.s.listes.setdefault(x, []).insert(0, {
                "signature": s, "slot": 1001, "err": None, "blockTime": time.time(), **plus})
    envoyer(A, F, blockTime=time.time() - p.CHAINE - 1)           # il y a trop longtemps
    envoyer(A, E)
    jeu.s.trade(E, sol=1)
    jeu.s.listes[E][0]["blockTime"] = time.time()
    envoyer(E, D)                                                 # E a tout revendu, puis envoie tout à D…
    envoyer(D, H)
    envoyer(D, C, err="x")                                        # … qui essaie C, puis…
    envoyer(D, B)
    jeu.q.debuts = {A: ("", time.time()), H: ("", -1)}            # … paie une plateforme, et enfin B
    jeu.s.trade(C, sol=1)                                         # une publicité : ce n'est pas lui qui l'a faite
    jeu.s.listes[D].insert(0, {**jeu.s.listes[C][0], "blockTime": time.time()})

    async def tout():
        jeu.q.relire()
        for _ in range(9):
            if suivants := [x for x in jeu.q.a_lire() if x[1] == -1]:
                await jeu.q.remonter(suivants[0][0], 1)
    asyncio.run(tout())
    assert [*jeu.q.bons] == [A, E, D, B] and {*jeu.q.bons.values()} == {(3.5, A)}
    assert jeu.q.debuts[D][0] == E and C not in jeu.q.debuts and F not in jeu.q.debuts
    vus = len(jeu.s.questions)
    jeu.suivre((3.5, [A]))                                        # une nouvelle liste : rien à relire…
    asyncio.run(tout())
    assert len(jeu.s.questions) == vus and [*jeu.q.bons] == [A, E, D, B]
    jeu.q.debuts.pop(B)
    jeu.q.bouges = {E, D}                                         # … sauf ceux qui ont payé quelque chose depuis
    jeu.s.trade(E, sol=1)
    jeu.s.listes[E][0]["blockTime"] = time.time()
    envoyer(D, F)
    asyncio.run(tout())
    assert jeu.s.questions[vus:] == [
        ("getSignaturesForAddress", E), ("getTransaction", "s1030"), ("getSignaturesForAddress", D), ("getTransaction", "DF"),
        ("getSignaturesForAddress", F), ("getTransaction", "AF"), ("getSignaturesForAddress", F), ("getTransaction", "DF")]
    assert not jeu.q.bouges and jeu.q.debuts[F][0] == A and [*jeu.q.bons] == [A, E, D, B, F]


def test_plus_loin(jeu, monkeypatch):
    """Il a payé son prochain wallet avant de revendre ses derniers coins : on lit alors plus loin, une seule fois."""
    monkeypatch.setattr(p, "ECHANGES", (1, 3))
    E, F = "E" * 44, "F" * 44
    jeu.suivre((3.5, [A]))
    jeu.s.txs.update(vieux=envoi(A, F), envoi=envoi(A, E))

    def transaction(signature):
        jeu.s.listes.setdefault(A, []).insert(0, {"signature": signature, "slot": 1, "err": None})
    transaction("vieux")
    jeu.s.trade(A, sol=1)
    transaction("envoi")
    jeu.s.trade(A, sol=1)
    jeu.s.trade(A, part=1)
    for s in jeu.s.listes[A]:
        s["blockTime"] = time.time()
    jeu.s.listes[E] = [{"signature": "envoi", "slot": 1, "err": None, "blockTime": time.time()}]
    jeu.q.relire()
    asyncio.run(jeu.q.remonter(A, 1))
    assert jeu.q.remontes[A] == "s1030" and not jeu.q.profonds and (A, -3) in jeu.q.a_lire()
    asyncio.run(jeu.q.remonter(A, 3))
    assert [*jeu.q.bons] == [A, E] and F not in jeu.q.debuts and (A, -3) not in jeu.q.a_lire() and (E, -3) in jeu.q.a_lire()


def test_partage(jeu, monkeypatch):
    """Une transaction à la fois, en tout, et le bot passe d'abord."""
    monkeypatch.setattr(h, "PAUSE", 1.5)
    attendu = []

    async def pause(s):
        attendu.append(s)
        jeu.priorite = 0
        jeu.lectures["getTransaction"] -= s
    monkeypatch.setattr(p.asyncio, "sleep", pause)
    jeu.s.txs["x"] = 5
    jeu.priorite, jeu.lectures = time.time() + 5, {"getTransaction": time.time()}
    assert asyncio.run(jeu.q.transaction("x")) == 5 and attendu == [pytest.approx(5, abs=.1)]
    assert asyncio.run(jeu.q.transaction("x")) == 5 and attendu[1:] == [pytest.approx(1.5, abs=.1)]


@pytest.mark.parametrize("cas", ["Solana occupé", "trop de questions", "déjà servi"])
def test_relier_plus_tard(jeu, monkeypatch, cas):
    """On n'a pas pu savoir tout de suite si ce compte est neuf : on y reviendra."""
    jeu.q.relire()
    jeu.s.listes[C] = [{"signature": f"x{i}", "slot": i, "err": None, "blockTime": time.time()} for i in range(3)]
    if cas == "Solana occupé":
        jeu.s.panne = "getSignaturesForAddress",
    elif cas == "trop de questions":
        monkeypatch.setattr(p, "LISTES", 1)
    asyncio.run(jeu.q.relier(A, C))
    assert jeu.q.bouges == {A} and C not in jeu.q.debuts and C not in jeu.q.bons


def test_reveil(jeu, monkeypatch):
    """Un wallet vide est regardé moins souvent. S'il vient d'être rempli, il a peut-être déjà acheté."""
    monkeypatch.setattr(p, "AUTRES", 2)
    monkeypatch.setattr(p, "VIDES", 1)
    monkeypatch.setattr(p, "COMPTES", 3)
    jeu.s.lamports[A], jeu.s.lamports[C] = 10 ** 7, 0
    jeu.suivre((3.5, [A, B, C]))
    jeu.q.debuts[C] = "", time.time()
    jeu.regard(30)
    vus = collections.Counter(x for _, quoi in jeu.s.questions[-12:] for x in quoi)
    assert vus[B] == 12 and vus[A] == vus[C] == 6 and {vus[x] for w in (A, B, C) for x in jeu.q.ses_poches(w)} == {2}
    jeu.s.trade(A, sol=2)
    jeu.s.lamports[A] = 5 * 10 ** 9
    jeu.regard(2)
    assert jeu.position["wallet"] == A


@pytest.mark.parametrize("monnaie, cent", [(0, 10 ** 8), (1, 6 * 10 ** 6)])
def test_poche(jeu, monnaie, cent):
    """Certains paient avec des SOL « emballés » ou des dollars, gardés dans un compte à part : leur wallet n'en montre rien."""
    poche = jeu.q.ses_poches(A)[monnaie]
    jeu.s.poches[poche] = 50 * cent
    jeu.regard(2)
    jeu.s.trade(A, sol=2)
    jeu.s.lamports[A], jeu.s.poches[poche] = 10 ** 10, 30 * cent
    jeu.regard()
    assert jeu.position["wallet"] == A
    jeu.s.lamports[A] -= 10 ** 9                                  # les deux baissent : une seule recherche
    jeu.s.poches[poche] -= 10 * cent
    jeu.regard()
    assert [m for m, _ in jeu.s.questions].count("getSignaturesForAddress") == 1 + len(p.ESSAIS)


def test_vieux_wallet(jeu):
    """Un vieux wallet n'est ni copié ni surveillé, un wallet dont on ne sait rien non plus."""
    for depuis in time.time() - p.NEUF - 1, 0, None:
        jeu.q.debuts = {A: ("", depuis)} if depuis is not None else {}
        jeu.trade(A, sol=2)
        jeu.s.marche.soldes[A] = 0
        assert not jeu.position and not jeu.refus and {m for m, _ in jeu.s.questions} == {"getMultipleAccounts"}
        assert jeu.q.bouges == {A}                                # mais s'il a payé quelqu'un, on veut le savoir
    assert "Suivis en ce moment : 0." in jeu.q.bilan()


@pytest.mark.parametrize("tx, attendu", [
    (envoi(A, C), A), (envoi(B, C, sol=.05), B), (envoi(A, C, sol=.049), ""), (envoi(A, B), ""), (None, ""),
    (envoi(A, C, err="x"), ""), (envoi(A, C, frais=10 ** 8, postBalances=[29 * 10 ** 8, 10 ** 8, 1]), ""),
    (envoi(A, C, preBalances=[3 * 10 ** 9, 0, 10 ** 9], postBalances=[2 * 10 ** 9, 15 * 10 ** 8, 5 * 10 ** 8]), ""),
    (envoi(A, C, postTokenBalances=[{"mint": M, "owner": C, "uiTokenAmount": {"amount": "5"}}]), "")])
def test_payeur(tx, attendu):
    """Un virement tout simple, d'une seule personne. Les frais ne comptent pas."""
    assert p.payeur(tx, C) == attendu


@pytest.mark.parametrize("jours, neuf, questions", [
    ([], True, 1), ([1] * 80, True, 1), ([1] * 60 + [9] * 40, True, 3), ([1] * 60 + [9] * 50, False, 2),
    ([0] * 60 + [1] * 200 + [30] * 900, False, 2), ([i / 150 for i in range(900)], False, 5),
    ([i / 99 for i in range(100)], True, 3), ([9] * 900, False, 1), ([1] * 900, False, 1)])
def test_age(jeu, monkeypatch, jours, neuf, questions):
    """Neuf : il n'avait presque rien fait il y a huit jours. On ne lit que ce qu'il faut pour le savoir, et rien d'un robot."""
    monkeypatch.setattr(p, "PAGE", 100)
    monkeypatch.setattr(p, "PAGES", 4)
    monkeypatch.setattr(jeu.q, "une_liste", lambda reserve: True)
    jeu.s.listes[C] = [{"signature": str(i), "blockTime": time.time() - j * 86400, "err": "x"} for i, j in enumerate(jours)]
    jeu.q.noter(C, *asyncio.run(jeu.q.debut(C)))
    assert jeu.q.neuf(C) == neuf and [m for m, _ in jeu.s.questions].count("getSignaturesForAddress") == questions


def test_repere(jeu, monkeypatch):
    """La même transaction sert pour tous les wallets pendant six heures. Sans elle, on lit tout."""
    blocs = [("getSlot", None), *(("getBlock", 10 ** 9 + 1 - 8 * k.JOUR + i) for i in range(2))]
    jeu.s.panne = "getSlot",
    assert asyncio.run(jeu.q.repere()) == asyncio.run(jeu.q.repere()) == "" and jeu.s.questions == blocs[:1]
    monkeypatch.setattr(p, "PAGE", 100)
    jeu.s.listes[C] = [{"signature": str(i), "blockTime": time.time() - i * 3600, "err": "x"} for i in range(900)]
    assert asyncio.run(jeu.q.debut(C)) == ("", 0) and jeu.s.questions[1:] == [("getSignaturesForAddress", C)] * 3
    jeu.s.panne, jeu.s.questions[:] = (), []
    jeu.q.huit_jours = time.time() - p.REPERE - 1, ""
    assert asyncio.run(jeu.q.repere()) == asyncio.run(jeu.q.repere()) == "repère" and jeu.s.questions == blocs


def test_premier_payeur(jeu, monkeypatch):
    """Le premier virement des quinze derniers jours, parmi les premières transactions."""
    monkeypatch.setattr(jeu.q, "une_liste", lambda reserve: True)
    jeu.s.txs = {"poussière": envoi(B, C, sol=.001), "un": envoi(A, C), "deux": envoi(B, C)}
    jeu.s.listes[C] = [{"signature": s, "blockTime": time.time() - j * 86400, "err": e} for s, j, e in (
        ("deux", 1, None), ("un", 2, None), ("ratée", 3, "x"), ("poussière", 3, None))]
    assert asyncio.run(jeu.q.debut(C))[0] == A
    assert [x for x in jeu.s.questions if x[0] == "getTransaction"] == [("getTransaction", "poussière"), ("getTransaction", "un")]
    vieille = {"signature": "deux", "blockTime": time.time() - 40 * 86400, "err": None}
    jeu.s.listes[C] += [vieille] * p.PREMIERES                    # un wallet préparé un mois à l'avance
    assert asyncio.run(jeu.q.debut(C)) == (A, pytest.approx(time.time(), abs=2))
    monkeypatch.setattr(p, "PREMIERES", 1)
    assert asyncio.run(jeu.q.debut(C))[0] == ""
    jeu.s.listes[C] = [vieille] * p.VIEILLES
    assert asyncio.run(jeu.q.debut(C)) == ("", 0)
    jeu.s.questions.clear()
    jeu.s.listes[C].insert(0, {"signature": "un", "blockTime": time.time(), "err": None})
    assert asyncio.run(jeu.q.debut(C)) == ("", 0) and len(jeu.s.questions) == 1  # un vieux wallet ne nous apprend rien
    assert asyncio.run(jeu.q.debut(C, 1)) == (A, 0)               # mais un vieux compte qui paie, si


def test_guichet(jeu, monkeypatch):
    """Une plateforme a paye ce wallet : elle a trop d'activité pour qu'on la suive."""
    monkeypatch.setattr(p, "PAGE", 100)
    monkeypatch.setattr(jeu.q, "une_liste", lambda reserve: True)
    jeu.s.listes[C] = [{"signature": str(i), "blockTime": time.time() - 600 * i, "err": None} for i in range(100)]
    jeu.s.txs["99"] = envoi(A, C)
    assert asyncio.run(jeu.q.debut(C, 1)) == ("", -1) and asyncio.run(jeu.q.debut(C, 0))[0] == A
    jeu.q.noter(C, "", -1)
    jeu.q.noter(D, A, 0)
    jeu.suivre((3, [A]))
    jeu.q.relire()
    assert jeu.q.bons.keys() == {A, D} and not jeu.q.neuf(C)


def test_registre(jeu, monkeypatch):
    """Il survit à un redémarrage, même coupé en pleine écriture, et ne grossit pas sans fin."""
    monkeypatch.setattr(p, "DEBUTS", 3)
    registre, jeu.q.debuts = jeu.dossier / "debuts.txt", {}
    for i in range(7):
        jeu.q.noter(f"w{i}", "", i)
    assert len(registre.read_text().splitlines()) == 3 and jeu.q.debuts == {"w4": ("", 4), "w5": ("", 5), "w6": ("", 6)}
    jeu.q.noter("w5", A, -1)
    with open(registre, "a") as f:
        f.write("w7 ")
    assert p.Preuves(jeu).debuts == {"w4": ("", 4), "w5": (A, -1), "w6": ("", 6)}
    assert len(registre.read_text().splitlines()) == 3


def test_a_lire(jeu):
    """Les bonnes personnes d'abord, puis les wallets actifs, et de proche en proche ceux qui les ont payés."""
    jeu.suivre((4, [B, M]), (3, [A]), a_chercher=[C, D])
    jeu.q.debuts = {}
    jeu.q.relire()
    assert [*jeu.q.a_lire()] == [(x, 0) for x in (B, A, M)] + [(x, -3) for x in (B, A, M)] + [
        (x, 0) for x in (B, A, M)] + [(x, -20) for x in (B, A, M)] + [(x, 0) for x in (C, D)]
    jeu.q.remontes, jeu.q.profonds = {A: "a", B: "b", M: "m"}, {A, B, M}
    jeu.q.bouges = {M, C}                                         # celui-ci a payé quelqu'un depuis, C n'est plus suivi
    assert [*jeu.q.a_lire()][3:5] == [(M, -3), (B, 0)]
    jeu.q.bouges.clear()
    jeu.q.debuts = {A: ("", 0), B: ("", 0), M: ("", 0), C: ("x", 0), D: ("", 0)}
    assert [*jeu.q.a_lire()] == [("x", 1)]
    jeu.q.debuts["x"] = "y", 0
    assert [*jeu.q.a_lire()] == [("y", 2)]
    jeu.q.debuts["y"] = "z", 0                                    # mais on ne remonte pas sans fin
    assert not [*jeu.q.a_lire()]


def test_boucle_debuts(jeu, monkeypatch):
    """Quand Solana refuse, on passe au suivant, et on y revient."""
    demandes, reponses = [], {A: 5, B: c.ErreurApi("x"), C: 7}

    async def debut(wallet, niveau):
        demandes.append(wallet)
        if isinstance(reponses[wallet], Exception):
            erreur, reponses[wallet] = reponses[wallet], 6
            raise erreur
        return "", reponses[wallet]

    async def pause(s, vraie=asyncio.sleep):
        if len(demandes) == 4:
            raise asyncio.CancelledError
        await vraie(0)
    monkeypatch.setattr(p.asyncio, "sleep", pause)
    monkeypatch.setattr(jeu.q, "debut", debut)
    jeu.suivre((4, [B]), (3, [A]), (2.6, [C]))
    jeu.q.relire()
    jeu.q.debuts = {}
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(jeu.q.boucle_debuts())
    assert demandes == [B, A, C, B] and jeu.q.debuts == {A: ("", 5), C: ("", 7), B: ("", 6)}
    jeu.q.debuts, jeu.q.rates, reponses[B] = {}, 0, KeyError("surprise")
    demandes.clear()
    with pytest.raises(KeyError):                                 # le bot relance la boucle : elle passe au suivant
        asyncio.run(jeu.q.boucle_debuts())
    assert jeu.q.rates == 1 and not jeu.q.debuts


def test_laisse_la_place(jeu, monkeypatch):
    """Les achats passent avant : on n'étudie le début d'un wallet que si l'on a demandé peu de listes depuis dix secondes."""
    monkeypatch.setattr(p, "LISTES", 2)
    attendu = []

    async def pause(s):
        attendu.append(s)
        jeu.q.listes.clear()
        jeu.priorite = 0
    monkeypatch.setattr(p.asyncio, "sleep", pause)
    assert jeu.q.une_liste()
    asyncio.run(jeu.q.debut(C))
    assert attendu == [1] and jeu.q.une_liste() and not jeu.q.une_liste()
    jeu.priorite = time.time() + 5
    asyncio.run(jeu.q.debut(C))
    assert attendu == [1, 1]


def test_liste(jeu):
    jeu.q.relire()
    assert jeu.q.bons == {A: (3.5, A), B: (3.5, A)}
    jeu.suivre((3.5, [A]), heure=time.time() - p.LISTE_MAX - 1)   # le carnet s'est arrêté depuis longtemps
    jeu.q.relire()
    assert jeu.q.bons == {}
    jeu.regard()
    assert not jeu.s.questions
    (jeu.dossier / "bons.json").write_text("{")
    jeu.q.relire()


def test_beaucoup_de_wallets(jeu):
    """Cent comptes par question, chacun son tour."""
    wallets = [k.adresse(bytes([1, i] * 16)) for i in range(130)]
    jeu.suivre(*((3, [w]) for w in wallets))
    jeu.q.debuts = {w: ("", time.time()) for w in wallets}
    jeu.regard(5)
    poches = {x for w in wallets for x in jeu.q.ses_poches(w)}
    assert {x for _, quoi in jeu.s.questions for x in quoi} == {*wallets} | poches and len(jeu.s.questions) == 5


def test_peu_de_listes(jeu, monkeypatch):
    """Les listes de Solana sont rares : le bot en a besoin pour ses propres traders. Quand trop de wallets achètent à la
    fois, chacun attend donc son tour, mais pas trop longtemps."""
    monkeypatch.setattr(p, "LISTES", 1)
    monkeypatch.setattr(p, "SUIVANT", 0)
    monkeypatch.setattr(p, "PATIENCE", 0.05)
    jeu.trade(A, sol=2)
    jeu.trade(B, sol=1)
    assert [m for m, _ in jeu.s.questions].count("getSignaturesForAddress") == 1 and jeu.position
    assert jeu.refus == {"trop d'achats en même temps": 1} and jeu.priorite > time.time()
    assert "ou illisibles : 1" in jeu.q.bilan()
    places = [False, False, True]
    monkeypatch.setattr(p, "PATIENCE", 12)
    monkeypatch.setattr(jeu.q, "une_liste", lambda: places.pop(0))
    jeu.q.e.update(positions={}, deja={})
    jeu.s.marche.soldes[A] = 0
    jeu.trade(A, sol=2)
    assert jeu.position and not places


def test_wallet_qui_paie_sans_arret(jeu):
    """Il ne prend pas la place des autres : quelques recherches à la fois, puis les suivantes attendent."""
    async def tout(n):
        await asyncio.gather(*(jeu.q.chercher(A, 0) for _ in range(n)))
    asyncio.run(tout(5))
    assert jeu.refus == {"transaction introuvable": p.RECHERCHES}
    jeu.s.trade(A, sol=2)
    asyncio.run(tout(5))
    assert jeu.position and not jeu.q.cherches[A]


def test_serveur_en_retard(jeu):
    jeu.trade(A, sol=2)
    jeu.s.trade(A, part=1)
    jeu.s.bloc = 5                                                # il n'a pas encore vu la vente, ni même l'achat
    jeu.regard()
    assert jeu.position


def test_bilan(jeu):
    assert "Suivis en ce moment" not in p.Preuves(jeu).bilan()
    jeu.q.relire()
    assert "Suivis en ce moment : 1. Copies en cours : 0" in jeu.q.bilan() and "finies" not in jeu.q.bilan()
    jeu.q.e["positions"] = {M: {"valeur": .04}}
    assert "Départ : 10.00 SOL. Maintenant : 10.04 SOL\n" in jeu.q.bilan()
    jeu.q.e["copies"] = [[time.time(), .05, 3.2, 3, 60, A, M], [time.time(), -.03, 2.6, 3, 60, B, M]]
    jeu.q.e["refus"] = {"trop tard": 2, "déjà trop monté": 5}
    texte = jeu.q.bilan(100)
    assert "Copies finies : 2, dont 1 gagnantes. En moyenne +10.0% par copie, soit +0.020 SOL (+2.00 $)" in texte
    assert "illisibles : 2" in texte and "il en faut 30, sur 3 jours, à +5% en moyenne" in texte
    jeu.q.e["copies"] = [[86400 * (i % 3), .01, 3.2, 3, 60, A, M] for i in range(30)]
    assert "il en faut" not in jeu.q.bilan(100)


def test_boucles(jeu, monkeypatch):
    lances, pauses = [], []

    class Fini(Exception):
        pass

    async def programme(*x):
        lances.append(x)
        return type("P", (), {"wait": lambda s: asyncio.sleep(0)})()

    async def pause(s, vraie=asyncio.sleep):
        pauses.append(s)
        if len(pauses) > 3:
            raise Fini
        await vraie(0)
    monkeypatch.setattr(p.asyncio, "create_subprocess_exec", programme)
    monkeypatch.setattr(p.asyncio, "sleep", pause)
    monkeypatch.setattr(k, "DEPART", jeu.dossier / "carnet.xz")
    for serveur, depart in (False, True), (True, False), (True, True):
        assert not lances
        pauses.clear()
        monkeypatch.setattr(c, "SUR_SERVEUR", serveur)
        k.DEPART.touch() if depart else k.DEPART.unlink()
        with pytest.raises(Fini):
            asyncio.run(jeu.q.boucle_carnet())
    assert lances[0][2:] == (str(c.DOSSIER / "carnet.py"), str(jeu.dossier)) and 600 in pauses
    pauses.clear()
    jeu.s.panne = "getMultipleAccounts",                          # Solana ne répond pas : on continue
    with pytest.raises(Fini):
        asyncio.run(jeu.q.boucle_veille())
    assert pauses == [p.PAUSE] * 4


def test_avec_du_vrai_argent(jeu, monkeypatch):
    """Le vrai ordre part sans attendre, et la copie fictive paie le prix d'un peu plus tard. Ensuite, elle dit quand revendre."""
    vrais, prix = [], []

    async def noter(*x, **plus):
        vrais.append((x[-1], plus))
        prix.append(jeu.s.marche.prix)
    monkeypatch.setattr(jeu.q, "reussi", lambda: True)
    monkeypatch.setattr(jeu.q, "acheter_en_vrai", noter)
    jeu.copier_vente, jeu.wallet = noter, "w"
    jeu.trade(A, sol=2)
    assert jeu.position["vrai"] == 0 and not vrais                # pas allumé
    jeu.q.e.update(positions={}, deja={})
    jeu.e["reel"]["etat"], fois = "actif", []

    def apres():
        fois.append(1)
        if len(fois) == 2:
            jeu.s.marche.echange(C, sol=5)
    jeu.s.apres = apres
    jeu.s.marche.soldes[A] = 0
    jeu.trade(A, sol=2)
    assert vrais[0][0]["mint"] == M and jeu.position["vrai"] == 1 and len(fois) == 2
    assert jeu.position["quantite"] == pytest.approx(p.MISE * (1 - c.FRAIS_POOL) / jeu.s.marche.prix, rel=.01) and (
        jeu.s.marche.prix > 1.1 * vrais[0][0]["prix"])
    jeu.trade(A, part=.5)
    assert vrais[1] == ({"mint": M, "part": pytest.approx(.5)}, {"carnet": True}) and jeu.position["vrai"] == pytest.approx(.5)
    jeu.trade(A, part=1)
    assert vrais[2] == ({"mint": M, "part": 1}, {"carnet": True}) and not jeu.position and len(vrais) == 3
    jeu.q.e.update(deja={})
    jeu.s.marche.soldes[A], jeu.s.apres = 0, lambda: setattr(jeu.s, "panne", ("getMultipleAccounts",)) if len(
        vrais) == 4 else None                                     # Solana tombe en panne juste après notre vrai ordre
    jeu.trade(A, sol=2)
    assert len(vrais) == 4 and jeu.position["vrai"] == 1          # la copie fictive existe quand même : elle dira quand revendre
