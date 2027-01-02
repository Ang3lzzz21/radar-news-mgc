import json
import lzma
import sqlite3
import time
import zlib

import pytest

import carnet as k

M, N = "14sfpsb3iQ825vq6tKG1M8XrW1d3KePLBHQD53Rvpump", "DyRGSMb5YFS7" + "2" * 32  # deux coins
A, B, C, D, E = (lettre * 44 for lettre in "ABCDE")  # des traders
UNITE = 10 ** 6


def test_adresses():
    assert k.adresse(k.octets(M)) == M and k.adresse(bytes(32)) == "1" * 32
    # Relevé sur Solana : le vrai compte de ce coin sur le grand marché.
    assert k.bassin(M) == "3UmHxoFZaJAp5QPFfDcSAsThbbDkNoAZS42KwCpDonw9"
    assert -(1 << 63) <= k.cle(M) < 1 << 63 and k.cle(M) == int.from_bytes(k.octets(M)[:8], "little", signed=True)


class Marche:
    """Un coin sur la courbe, puis sur le grand marché. `echange` donne ce que le service enverrait."""

    def __init__(self, mint=M, tokens=793_100_000):
        self.mint, self.courbe, self.bassin = mint, k.courbe(mint), k.bassin(mint)
        self.tokens, self.sol, self.soldes, self.grand = (tokens + 206_900_000) * UNITE, 0.0, {}, False

    @property
    def prix(self):
        if self.grand:
            return (self.sol + self.invisible) / self.tokens
        return k.CONSTANTE / (self.tokens + k.VIRTUELS) ** 2

    def passer(self, sol, invisible):
        """Sur le grand marché, au même prix."""
        prix = self.prix
        self.grand, self.sol, self.invisible = True, sol, invisible
        self.tokens = round((sol + invisible) / prix)

    def echange(self, qui, sol=0.0, part=0.0):
        """Il achète pour tant de SOL, ou vend cette part de ce qu'il a."""
        avant, tokens, reel = self.soldes.get(qui, 0), self.tokens, self.sol
        if self.grand:
            produit, y = self.tokens * (self.sol + self.invisible), self.sol + self.invisible
        else:
            produit, y = k.CONSTANTE, k.CONSTANTE / (self.tokens + k.VIRTUELS)
        decalage = 0 if self.grand else k.VIRTUELS
        if sol:
            self.tokens = round(produit / (y + sol) - decalage)
        else:
            self.tokens += round(avant * part)
        self.sol += produit / (self.tokens + decalage) - y
        self.soldes[qui] = avant + tokens - self.tokens
        lui = self.bassin if self.grand else self.courbe
        tx = {self.mint: {lui: [tokens, self.tokens], qui: [avant, self.soldes[qui]]}}
        if self.grand:
            tx[k.SOL] = {lui: [round(reel * 1e9), round(self.sol * 1e9)]}
        return tx


def test_lire_marche():
    m = Marche()
    tx = m.echange(A, sol=2)
    quel, prix, liquidite, sol, ecart, lui, _ = k.lire_marche(tx, M, m.courbe, None)
    assert (quel, lui) == (k.COURBE, m.courbe) and ecart == -m.soldes[A]
    assert prix == pytest.approx(m.prix) and sol == pytest.approx(2) and liquidite == pytest.approx(32)
    assert k.lire_marche({**tx, "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": {m.courbe: [0, 5]}}, M, m.courbe, None) is None
    assert k.lire_marche({M: {A: [5, 0], B: [0, 5]}}, M, m.courbe, lambda: m.bassin) is None  # un cadeau
    for invisible in 0, k.INVISIBLE:
        m.passer(67.4, invisible)
        for ordre in {"sol": 1}, {"part": 0.5}:
            quel, prix, liquidite, sol, ecart, lui, vue = k.lire_marche(m.echange(A, **ordre), M, m.courbe, lambda: m.bassin)
            assert (quel, lui) == (k.BASSIN, m.bassin) and vue == pytest.approx(invisible, abs=0.01)
            assert liquidite == pytest.approx(m.sol) and prix == pytest.approx(m.sol / m.tokens)


@pytest.fixture
def jeu(tmp_path):
    return Jeu(k.Carnet(tmp_path / "carnet.db"))


class Jeu:
    def __init__(self, carnet):
        self.c, self.bloc = carnet, 1_000_000

    def attendre(self, blocs):
        self.bloc += blocs
        self.c.avancer(self.bloc)

    def trade(self, marche, qui, attendre=100, **ordre):
        self.c.avancer(self.bloc)
        self.c.transaction(self.bloc, marche.echange(qui, **ordre))
        self.attendre(attendre)

    def copies(self):
        self.c.ecrire()
        noms = dict(self.c.b.execute("SELECT cle, adresse FROM adresses"))
        return {noms[w]: round(gain, 3) for w, gain in self.c.b.execute("SELECT wallet, gain FROM copies")}


def test_copie(jeu):
    """Acheté quatre secondes après lui, revendu quatre secondes après sa vente, frais compris."""
    m = Marche()
    jeu.trade(m, A, sol=2)
    achat = m.prix
    jeu.trade(m, B, sol=10)
    vente = m.prix
    jeu.trade(m, A, part=1, attendre=10)  # il fait baisser le prix, et nous vendons après lui
    assert jeu.copies() == {}
    jeu.attendre(10)
    copies = jeu.copies()
    assert copies == {A: round(m.prix / achat * k.COUT - 1 + k.RABAIS, 3)} and m.prix < vente
    jeu.trade(m, A, sol=2)                # déjà copié sur ce coin : seul le premier achat compte
    jeu.trade(m, B, sol=30)
    jeu.trade(m, A, part=1)
    assert jeu.copies() == copies


def test_pas_de_copie(jeu):
    m = Marche()
    jeu.c.naissance(jeu.bloc, M, {C}, False)
    jeu.trade(m, C, sol=2)                 # celui qui l'a créé
    jeu.trade(m, A, sol=0.07)              # presque rien
    jeu.trade(m, A, sol=0.1)               # il en a déjà : ce n'est plus son premier achat
    jeu.trade(m, B, sol=1, attendre=5)
    jeu.trade(m, "D" * 44, sol=9)          # et le prix bondit avant que nous arrivions
    for qui in A, B, C:
        jeu.trade(m, qui, part=1)
    assert jeu.copies() == {}
    m = Marche(N)                          # un robot de la plateforme y fausse les prix
    jeu.c.naissance(jeu.bloc, N, {C}, True)
    jeu.trade(m, A, sol=2)
    jeu.trade(m, A, part=1)
    assert jeu.copies() == {} and k.Carnet(jeu.c.b.execute("PRAGMA database_list").fetchone()[2]).mayhem == {N}


def test_ventes(jeu):
    """La même part que lui, et tout dès que la copie vaut trois fois sa mise."""
    m = Marche()
    jeu.trade(m, A, sol=2)
    jeu.trade(m, B, sol=1)
    achat = m.prix
    jeu.trade(m, A, part=0.2)              # moins d'un quart : on ne bouge pas
    jeu.trade(m, A, part=0.5)              # avec la première, 60 %
    moitie = m.prix
    jeu.trade(m, "D" * 44, sol=40)         # × 5
    copies = jeu.copies()
    assert set(copies) == {A, B}           # vendues au regard suivant
    trois = m.prix / achat * k.COUT
    assert copies[A] > 0.5 and copies[B] == round(min(2, trois - 1) + k.RABAIS, 3) and moitie < m.prix


def test_envoi_et_rachat(jeu):
    """S'il envoie ses coins à un autre wallet, sa copie est finie, et c'est elle qui compte, même s'il en rachète. Mais un
    plus gros rachat, sans rien avoir vendu ni envoyé, n'y change rien."""
    m, gain = Marche(), lambda achat: round(m.prix / achat * k.COUT - 1 + k.RABAIS, 3)
    jeu.trade(m, A, sol=2)
    achat_a = m.prix
    jeu.trade(m, B, sol=1)
    achat_b = m.prix
    jeu.trade(m, C, sol=10)
    m.soldes[A] = 0
    jeu.trade(m, A, sol=3)
    gain_a = gain(achat_a)
    assert jeu.copies() == {A: gain_a} and gain_a > 0.4
    jeu.trade(m, B, sol=5)
    jeu.trade(m, C, part=1)
    jeu.trade(m, A, part=1)
    assert B not in jeu.copies()
    jeu.trade(m, B, part=1)
    copies = jeu.copies()
    assert (copies[A], copies[B]) == (gain_a, gain(achat_b))


def test_grand_marche(jeu):
    """La réserve invisible compte dans le prix. Pas de copie sur un coin arrivé là en moins d'un quart d'heure."""
    m = Marche()
    jeu.c.naissance(jeu.bloc, M, (), False)
    jeu.trade(m, C, sol=60)
    m.passer(67.4, k.INVISIBLE)
    jeu.trade(m, C, sol=5)
    jeu.trade(m, A, sol=2)
    jeu.attendre(k.JEUNE)
    jeu.trade(m, B, sol=2)
    achat = m.prix
    jeu.trade(m, C, part=0.4)
    jeu.trade(m, B, part=1)
    jeu.trade(m, A, part=1)
    assert jeu.copies() == {B: round(m.prix / achat * k.COUT - 1 + k.RABAIS, 3)} or jeu.copies().keys() == {B}
    assert jeu.c.coins[M].prix == pytest.approx(m.prix)


def test_oublier(jeu):
    m = Marche()
    jeu.trade(m, A, sol=2)
    achat = m.prix
    jeu.trade(m, B, sol=5)
    jeu.attendre(k.TROIS_H - 1000)
    jeu.trade(m, C, sol=.01, attendre=1000)
    jeu.c.oublier()
    copies = jeu.copies()
    assert copies[A] == round(m.prix / achat * k.COUT - 1 + k.RABAIS, 3) and not jeu.c.coins[M].tenus
    jeu.trade(m, A, part=1)
    assert jeu.copies() == copies
    jeu.attendre(k.OUBLI + 1)
    jeu.c.oublier()
    assert not jeu.c.coins


def noter(carnet, wallet, gains, debut=5_000_000, coins="coin"):
    carnet.b.execute("INSERT OR IGNORE INTO adresses VALUES (?,?)", (k.cle(wallet), wallet))
    carnet.b.executemany("INSERT INTO copies VALUES (?,?,?,?,?)", [
        (k.cle(wallet), hash((coins, i)), debut + i, debut + i + 10, gain) for i, gain in enumerate(gains)])


def test_bons(tmp_path):
    c = k.Carnet(tmp_path / "carnet.db")
    c.bloc = 5_000_100
    assert c.bons() == ([], [])
    noter(c, A, [.3] * 10)
    noter(c, B, [.3] * 9)                                 # pas encore assez de coins
    noter(c, C, [.9, -.8] * 10, coins="autres")           # le hasard suffit à l'expliquer
    noter(c, D, [2.0] * (k.LIER_MIN - 1))
    t = round(.3 * 10 ** .5 / .05 ** .5, 2)
    assert c.bons() == ([(t, 10, .3, [A])], [C, A, B])    # et qui a payé ces trois-là ? les plus actifs d'abord
    c.apprendre([(A, E, 5), (C, "", 0)])
    assert c.bons() == ([(t, 10, .3, [A])], [B])
    c.bloc += k.SEMAINE + 3                               # les plus vieux sont oubliés
    def combien(table):
        return c.b.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    assert c.bons() == ([], []) and (combien("copies"), combien("liens"), combien("adresses")) == (0, 2, 3)
    c.bloc += k.SEMAINE
    assert c.bons() == ([], []) and (combien("liens"), combien("adresses")) == (0, 0)


def test_personnes(tmp_path, monkeypatch):
    """Deux wallets payés par le même compte : une seule personne."""
    c = k.Carnet(tmp_path / "carnet.db")
    c.bloc = 5_000_100
    noter(c, A, [.23] * 9)
    noter(c, B, [.23] * 9)                                # les mêmes coins ne comptent qu'une fois
    noter(c, B, [.23], debut=5_000_050, coins="encore")

    def bons(*debuts):
        c.b.executescript("DELETE FROM liens; DELETE FROM plateformes;")
        c.apprendre(debuts)
        return c.bons()
    (bon,), a_chercher = bons((A, D, 5), (B, D, 5))
    assert bon[1:] == (10, .23, [B, A]) and k.NOTE_MIN < bon[0] < k.NOTE_SEUL and not a_chercher
    assert bons((A, D, 5), (B, "", 0)) == ([], [])        # à lui seul, il lui faut une meilleure note
    assert bons((A, D, 5)) == ([], [B])
    assert bons((A, D, 5), (B, E, 5), (E, D, 0))[0] == [(*bon[:3], [B, A, E])]  # E n'a encore rien acheté : on le surveille
    assert bons((A, B, 5), (B, "", 0))[0] == [bon] == bons((B, A, 5))[0]  # l'un a payé l'autre
    assert bons((A, D, 5), (B, D, 5), (D, "", -1)) == ([], [])  # un guichet
    noter(c, C, [-.5] * 9, debut=5_000_020)               # un troisième wallet, qui perd
    assert bons((A, D, 5), (B, D, 5), (C, D, 5))[0][0][:3] == bon[:3]  # sur un même coin, seul le premier achat compte
    noter(c, C, [-.5] * 9, coins="d'autres")
    assert bons((A, D, 5), (B, D, 5), (C, D, 5)) == ([], []) and bons((A, D, 5), (B, D, 5)) == ([bon], [C])
    monkeypatch.setattr(k, "PAYES_MAX", 1)
    assert bons((A, D, 5), (B, D, 5))[0] == []
    monkeypatch.setattr(k, "PAYES_MAX", 2)
    monkeypatch.setattr(k, "WALLETS_MAX", 1)
    assert bons((A, D, 5), (B, D, 5))[0] == []


def test_prets(tmp_path, monkeypatch):
    """Les wallets qu'une bonne personne n'a pas encore utilisés : les derniers payés d'abord, et pas ceux qui paient."""
    c = k.Carnet(tmp_path / "carnet.db")
    c.bloc = 5_000_100
    noter(c, A, [.3] * 10)
    noter(c, B, [-.3] * 3)                                # à quelqu'un d'autre
    c.apprendre([(A, D, 1), (C, D, 1), (B, "", 1)])
    c.bloc += 5
    c.apprendre([(E, A, 1), (A, D, 1)])
    ((*_, siens),), _ = c.bons()
    assert siens == [A, E, C]
    monkeypatch.setattr(k, "PRETS", 1)
    ((*_, siens),), _ = c.bons()
    assert siens == [A, E]
    c.b.execute("DELETE FROM adresses WHERE adresse = ?", (E,))
    ((*_, siens),), _ = c.bons()
    assert siens == [A, C]                                # une adresse qu'on ne connaît pas ne sert à rien


def test_depart(tmp_path):
    """La semaine lue d'avance, une seule fois par fichier."""
    f = tmp_path / "carnet.xz"
    c = k.Carnet(tmp_path / "carnet.db")
    c.commencer(f)
    assert c.bloc == 0
    c.b.execute("INSERT INTO liens VALUES (1, 2, 3)")     # d'un fichier plus ancien
    f.write_bytes(lzma.compress(json.dumps({
        "bloc": 2000, "wallets": [A, B, M], "personnes": [[0, 1, k.cle(E)], [k.cle(C)]], "plateformes": [k.cle(D)],
        "coins": list(range(12)),
        "copies": [[0, i, 1000 + i, 5, 250] for i in range(6)] + [[1, i, 1100 + i, 5, 350] for i in range(6, 12)]
        + [[2, i, 1050, 5, -300] for i in range(k.LIER_MIN)]}).encode()))
    c.commencer(f)
    ((_, *bon),), a_chercher = c.bons()
    assert (c.bloc, bon, a_chercher) == (2000, [12, .3, [B, A]], [M])
    assert c.b.execute("SELECT COUNT(*) FROM liens").fetchone() == (4,)
    for _ in range(2):                                    # payé par un compte de cette personne ; D est une plateforme
        c.apprendre([(M, E, 5), (C, D, 5), (E, "", 0)])
        assert c.b.execute("SELECT COUNT(*) FROM liens").fetchone() == (7,)
    ((_, *bon),), a_chercher = c.bons()
    assert bon == [12, .3, [B, M, A, E]] and not a_chercher and c.personnes().chef(k.cle(C)) is None
    c.apprendre([(B, "u" * 43, 5), (C, "u" * 43, 5)])     # et un autre compte la paie maintenant
    assert len({c.personnes().chef(k.cle(x)) for x in (A, B, C, E, M)}) == 1
    c.b.execute("DELETE FROM copies")
    c.commencer(f)
    assert c.bons() == ([], [])


# Deux vraies naissances relevées sur Solana.
NAISSANCES = json.loads((k.DOSSIER / "test_naissances.json").read_text())


@pytest.mark.parametrize("cas", NAISSANCES)
def test_lire_naissance(cas):
    coin, createurs, mayhem = k.lire_naissance(cas["instruction"])
    assert (coin, sorted(createurs), mayhem) == (cas["coin"], cas["createurs"], cas["mayhem"])


def test_lire_vieille_naissance():
    """L'autre façon de créer un coin, plus rare."""
    donnees = bytes.fromhex(k.NAISSANCE[0][2:]) + b"".join(len(x).to_bytes(4, "little") + x for x in (b"Nom", b"N", b"")) + k.octets(A)
    comptes = [M, *"1234567"[:6], B, C]
    assert k.lire_naissance({"data": "0x" + donnees.hex(), "accounts": comptes}) == (M, {A, B}, False)


class Reponse:
    def __init__(self, texte, plie=True):
        plieur = zlib.compressobj(wbits=31)
        self.texte = plieur.compress(texte) + plieur.flush() if plie else texte
        self.headers = {"Content-Encoding": "gzip"} if plie else {}

    def __enter__(self):
        return self

    def __exit__(self, *x):
        pass

    def read(self, n=None):
        n = n and 7  # de tout petits morceaux
        lu, self.texte = self.texte[:n], self.texte[n:] if n else b""
        return lu


def test_service(monkeypatch):
    s, demandes, attentes = k.Service(), [], []
    monkeypatch.setattr(time, "sleep", attentes.append)

    def lignes(*blocs):
        return b"\n".join(json.dumps({"header": {"number": b}, "é": "é"}).encode() for b in blocs)
    reponses = [Reponse(lignes(10, 12) + b"\n"), Reponse(lignes(15), plie=False), Reponse(b"")]

    def ouvrir(demande, timeout):
        demandes.append(json.loads(demande.data)["fromBlock"] if demande.data else demande.full_url)
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(k.urllib.request, "urlopen", ouvrir)
    assert [b["header"]["number"] for b in s.blocs(10, 20, {}, {})] == [10, 12, 15]
    assert demandes == [10, 13, 16]                       # il reprend là où le service s'est arrêté
    reponses[:] = [Reponse(b'{"number": 77}')]
    assert s.tete() == 77
    reponses[:] = [k.urllib.error.HTTPError("", 529, "", {"retry-after": "40"}, None)]
    with pytest.raises(k.Panne):
        s.tete()
    assert 35 < s.libre - time.time() <= 40               # il attend aussi longtemps qu'on le lui demande
    reponses[:] = [Reponse(lignes(20)[:-3])]
    with pytest.raises(k.Panne):
        list(s.blocs(20, 21, {}, {}))


def b58(brut):
    n, texte = int.from_bytes(brut, "big"), ""
    while n:
        n, reste = divmod(n, 58)
        texte = k.ALPHABET[reste] + texte
    return "1" * (len(brut) - len(brut.lstrip(b"\0"))) + texte


def test_payeurs(monkeypatch):
    """Le premier virement que chacun a reçu. Pas un trop petit, ni un échange de tokens, ni un wallet qui se paie lui-même."""
    def bloc(numero, *virements, tokens=()):
        return {"header": {"number": numero}, "tokenBalances": [*tokens], "instructions": [
            {"transactionIndex": i, "accounts": [de, vers], "data": b58(b"\2\0\0\0" + round(sol * 1e9).to_bytes(8, "little"))}
            for i, (de, vers, sol) in enumerate(virements)]}
    demandes = []

    def blocs(*x):
        demandes.append(x)
        return iter([
            bloc(1, (D, A, .049), (A, A, 1), (E, B, .05), tokens=[
                {"transactionIndex": 2, "preAmount": "7", "postAmount": "7"}]),
            bloc(2, (D, A, 3), tokens=[{"transactionIndex": 0, "preAmount": None, "postAmount": "7"}]),
            bloc(3, (C, A, .5), (D, B, 9)), {"header": {"number": 4}}])
    s = k.Service()
    monkeypatch.setattr(s, "blocs", blocs)
    assert s.payeurs(1, 9, [A, B]) == {A: C, B: E}
    (debut, fin, quoi, _), = demandes
    assert (debut, fin, quoi["a1"]) == (1, 9, [A, B])


class Faux:
    """Le service, avec un échange par bloc."""
    def __init__(self, tete):
        self.t, self.demandes, self.nes, self.marche, self.panne = tete, [], [], Marche(), None
        self.liens, self.paie = [], {}

    def tete(self):
        return self.t

    def payeurs(self, debut, fin, comptes):
        self.liens.append((debut, fin, comptes))
        if self.panne == "liens":
            raise k.Panne("x")
        return {x: self.paie[x] for x in comptes if x in self.paie}

    def naissances(self, debut, fin):
        self.demandes.append((debut, fin))
        return [n for n in self.nes if debut <= n[0] <= fin]

    def echanges(self, debut, fin):
        for bloc in range(debut, fin + 1, 100):
            if bloc == self.panne:
                raise k.Panne("x")
            tx = self.marche.echange(A, sol=.1)
            yield {"header": {"number": bloc}, "tokenBalances": [
                {"transactionIndex": 1, "preMint": mint, "postMint": mint, "preOwner": qui, "postOwner": qui,
                 "preAmount": str(avant), "postAmount": str(apres)}
                for mint, soldes in tx.items() for qui, (avant, apres) in soldes.items()]}


def test_programme(tmp_path, monkeypatch):
    monkeypatch.setattr(k, "DEPART", tmp_path / "rien")
    p = k.Programme(tmp_path)
    p.service = f = Faux(9_000_000)
    f.nes = [(f.t - k.PERDU // 2 - 10, N, (), True), (f.t - k.PERDU // 2 + 1, M, {C}, False)]
    assert p.tour()                                       # premier démarrage : pas de passé
    debut = f.t - k.PERDU // 2
    assert p.carnet.bloc == debut + k.LECTURE and f.demandes == [(debut - k.PERDU // 3, debut + k.LECTURE)]
    assert p.carnet.mayhem == {N} and p.carnet.coins[M].createurs == {C} and p.carnet.coins[M].tenus.keys() == {A}
    while p.tour():
        pass
    assert p.carnet.bloc == f.t and f.demandes[1][0] == debut + k.LECTURE + 1
    f.t += 1000
    f.panne = p.carnet.bloc + 1 + 300
    with pytest.raises(k.Panne):
        p.tour()
    assert p.carnet.bloc == f.panne - 100                 # il reprendra juste après
    p.donner()
    assert json.loads((tmp_path / "bons.json").read_text())["personnes"] == []
    recus = []
    monkeypatch.setattr(p.carnet, "apprendre", recus.append)
    monkeypatch.setattr(p.carnet, "bons", lambda: ([], [A]))
    (tmp_path / "debuts.txt").write_text(f"{A} {B} 5\n{B}  0\n{D}  -1\ntronq")
    p.donner()                                            # trop tôt
    assert not recus
    p.liste = 0
    p.donner()
    assert recus == [[(A, B, 5), (B, "", 0), (D, "", -1)]]
    assert json.loads((tmp_path / "bons.json").read_text())["a_chercher"] == [A]
    assert k.Carnet(tmp_path / "carnet.db").bloc == p.carnet.bloc


def test_relier(tmp_path, monkeypatch):
    """Tous les dix minutes, qui a payé les wallets qu'on ne connaît pas encore, puis qui avait payé ceux-là."""
    monkeypatch.setattr(k, "DEPART", tmp_path / "rien")
    p = k.Programme(tmp_path)
    p.service, c, fin = Faux(0), p.carnet, 5_000_100
    p.service.paie, p.service.panne, c.bloc = {A: D, C: D, D: E, E: B}, "liens", fin
    noter(c, A, [.3] * 10)
    noter(c, C, [.3] * 10, debut=fin - 5)
    c.apprendre([(M, "", 5), (N, "", -1)])                # ceux-là, on sait déjà
    noter(c, "o" * 43, [.1], debut=fin - k.AVANT - 1)     # et celui-là, on l'a déjà cherché
    noter(c, B, [.1], debut=fin - k.AVANT)
    c.nouveaux = dict.fromkeys([A, M, "o" * 43, C, N, B])
    with pytest.raises(k.Panne):
        p.relier()
    p.relier()                                            # trop tôt
    assert p.service.liens == [(fin - k.AVANT, fin, [A, C, B])] and c.nouveaux
    p.liens, p.service.panne, p.liste = 0, None, time.time()
    p.relier()
    assert p.liste == 0                                   # on refait la liste aussitôt
    assert p.service.liens[1:] == [(fin - k.AVANT, fin, [A, C, B]), (fin - k.AVANT, fin, [D])] and not c.nouveaux
    assert k.Carnet(tmp_path / "carnet.db").bons()[0] == [(*c.bons()[0][0][:3], [C, A, D])]
    c.nouveaux = dict.fromkeys([A, M, C, N])
    p.liens = 0
    p.relier()                                            # plus rien à demander
    assert len(p.service.liens) == 3


def test_main(tmp_path, monkeypatch):
    """Un seul à la fois. Et s'il trouve son fichier abîmé, il repart de zéro."""
    monkeypatch.setattr(k.sys, "argv", ["carnet.py", str(tmp_path)])
    monkeypatch.setattr(k.os, "nice", lambda n: None)
    monkeypatch.setattr(k.Path, "write_text", lambda *x: None)
    tournees = []
    monkeypatch.setattr(k.Programme, "tourner", lambda p: tournees.append(p) or k.main())  # le second s'arrête
    k.main()
    assert len(tournees) == 1 and (tmp_path / "carnet.db").exists()

    def abime(p):
        raise sqlite3.DatabaseError("abîmé")
    monkeypatch.setattr(k.Programme, "tourner", abime)
    k.main()
    assert not (tmp_path / "carnet.db").exists()
