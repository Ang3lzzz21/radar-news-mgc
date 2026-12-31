"""Le vrai argent, contre une fausse blockchain et un faux Jupiter qui tiennent leurs propres comptes."""
import asyncio
import base64
import json
import os
import struct
import subprocess
import time
import urllib.parse

import pytest

import argent as a
import copieur as c
from test_copieur import BON, M, USDC, W, WSOL, tx

SOL = 10**9
FRAIS = 5000
CAUTION = 750_000
AUTRE = "6TLGYDawCa6sHQ5aVXETsm8vr5wgMeHSYjczGPnjt7MQ"
dormir = asyncio.sleep


class Arret(BaseException):
    """Le serveur s'arrête en plein milieu."""


class Banque:
    """1 SOL = 100 $, et l'unité du coin M vaut 1000 lamports au départ."""
    def __init__(self, monkeypatch, dossier):
        self.sol, self.tokens, self.txs, self.dossier = {}, {}, {}, dossier
        self.trader = {}                                # {signature: transaction du trader qu'on copie}
        self.bloques = set()                            # tokens dont on ne peut pas fermer le compte
        self.archives = set()                           # transactions que Solana ne retrouve qu'en fouillant
        self.numeros = {}                               # {ordre de Jupiter: son numéro de demande}
        self.prix = {M: 1000.0, USDC: 10.0}
        self.demandes, self.incidents, self.commandes, self.retard = {}, [], [], 0
        self.slot, self.hauteur, self.payeur, self.priorite = 100, 1000, None, 0
        monkeypatch.setattr(c, "http_json", self.http)
        monkeypatch.setattr(c.time, "sleep", lambda s: None)
        monkeypatch.setattr(c.asyncio, "sleep", lambda s: dormir(0))

    def http(self, url, entetes=None, corps=None, delai=10, patience=()):
        if url == c.RPC_URL:
            r = getattr(self, corps["method"])(*corps["params"])
            return {"result": r}
        chemin, _, question = url.partition("?")
        if chemin.endswith("/execute"):
            return self.executer(corps["signedTransaction"], corps["requestId"])
        q = dict(urllib.parse.parse_qsl(question))
        if chemin.endswith("/search"):
            return [BON]
        if chemin.endswith("/quote"):
            return {"outAmount": str(self.recu(q["inputMint"], q["outputMint"], int(q["amount"])))}
        assert chemin.endswith("/swap/v2/order")
        return self.commander(q)

    def recu(self, entree, sortie, quantite):
        if None in (self.prix.get(entree, 1), self.prix.get(sortie, 1)):
            raise c.SansRoute("aucune route")
        return int(quantite * self.prix.get(entree, 1) / self.prix.get(sortie, 1))

    def commander(self, q):
        self.commandes.append(q)
        w, entree, sortie, quantite = q["taker"], q["inputMint"], q["outputMint"], int(q["amount"])
        possede = self.sol.get(w, 0) if entree == WSOL else self.tokens.get((w, entree), 0)
        if possede < quantite:
            return {"transaction": "", "requestId": "x", "errorCode": 1, "errorMessage": "Insufficient funds"}
        sorti, n = self.recu(entree, sortie, quantite), len(self.demandes) + 1
        payeur = self.payeur if self.payeur and "excludeRouters" not in q else w
        self.slot += 1
        corps = b"\x80" + a.message(payeur, [(a.SYSTEME, [(w, True, True)], b"")], a.b58(bytes([n]) * 32)) + b"\0"
        nombre = 1 if payeur == w else 2
        self.demandes[f"r{n}"] = (w, entree, sortie, quantite, sorti)
        self.numeros[corps] = f"r{n}"
        return {"transaction": base64.b64encode(bytes([nombre]) + bytes(64 * nombre) + corps).decode(),
                "requestId": f"r{n}", "outAmount": str(sorti), "otherAmountThreshold": str(int(sorti * .98)),
                "signatureFeePayer": payeur, "lastValidBlockHeight": str(self.hauteur + 150),
                "signatureFeeLamports": FRAIS,
                "prioritizationFeeLamports": min(self.priorite, int(q.get("priorityFeeLamports", self.priorite)))}

    def verifier(self, wallet, corps, signature):
        for nom, contenu in (("cle", bytes.fromhex("302a300506032b6570032100") + a.de_b58(wallet)),
                             ("corps", corps), ("signature", signature)):
            (self.dossier / nom).write_bytes(contenu)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", "cle", "-keyform", "DER", "-rawin",
                        "-in", "corps", "-sigfile", "signature"], cwd=self.dossier, check=True, capture_output=True)

    def lire(self, signee):
        brut = base64.b64decode(signee)
        n = brut[0]
        corps = brut[1 + 64 * n:]
        version = corps[0] >> 7
        cles = [a.b58(corps[4 + version + 32 * k:36 + version + 32 * k]) for k in range(corps[3 + version])]
        return [brut[1 + 64 * k:65 + 64 * k] for k in range(n)], corps, cles

    def executer(self, signee, demande):
        incident = self.incidents.pop(0) if self.incidents else ""
        if incident == "refus":
            return {"status": "Failed", "code": -1000, "error": "pas passé"}
        if incident == "coupure avant":
            raise c.ErreurApi("api.jup.ag : TimeoutError")
        w, entree, sortie, quantite, sorti = self.demandes[demande]
        signatures, corps, cles = self.lire(signee)
        rang = cles.index(w)
        self.verifier(w, corps, signatures[rang])
        signature = a.b58(signatures[0]) if rang == 0 else "signature du payeur"
        self.passer(signature, w, entree, sortie, quantite, sorti, 0 if rang else FRAIS)
        if incident == "coupure après":
            raise c.ErreurApi("api.jup.ag : TimeoutError")
        if incident == "arrêt":
            raise Arret
        return {"status": "Success", "signature": signature, "code": 0}

    def passer(self, signature, w, entree, sortie, quantite, sorti, frais):
        avant, jetons = self.sol.get(w, 0), dict(self.tokens)
        self.sol[w] = avant - frais - (CAUTION if sortie != WSOL and (w, sortie) not in self.tokens else 0)
        for mint, n in ((entree, -quantite), (sortie, sorti)):
            if mint == WSOL:
                self.sol[w] += n
            else:
                self.tokens[w, mint] = self.tokens.get((w, mint), 0) + n
                assert self.tokens[w, mint] >= 0
        assert self.sol[w] >= 0
        self.noter(signature, w, avant, jetons)

    def noter(self, signature, w, avant, jetons=None):
        def soldes(t):
            return [{"mint": m, "owner": x, "uiTokenAmount": {"amount": str(n)}} for (x, m), n in (t or {}).items()]
        assert signature not in self.txs                # un ordre ne passe jamais deux fois
        self.slot += 1
        self.txs[signature] = {
            "slot": self.slot, "transaction": {"message": {"accountKeys": [{"pubkey": w, "signer": True}]}},
            "meta": {"err": None, "preBalances": [avant], "postBalances": [self.sol.get(w, 0)],
                     "preTokenBalances": soldes(jetons), "postTokenBalances": soldes(self.tokens)}}

    # ---- questions posées à Solana

    def getBalance(self, w, options):
        if options.get("minContextSlot", 0) > self.slot - self.retard:
            raise c.ErreurApi("Solana getBalance : minimum context slot has not been reached")
        return {"value": self.sol.get(w, 0)}

    def getTokenAccountsByOwner(self, w, filtre, options):
        def programme(mint):
            return a.TOKENS[1] if mint == M else a.TOKENS[0]
        return {"value": [{"pubkey": a.b58(m[:32].encode()), "account": {"data": {"parsed": {"info": {
            "mint": m, "tokenAmount": {"amount": str(n)}}}}}} for (x, m), n in self.tokens.items() if x == w
            and (m == filtre["mint"] if "mint" in filtre else programme(m) == filtre["programId"])]}

    def getSignatureStatuses(self, signatures, options):
        connues = {*self.txs} - (set() if options["searchTransactionHistory"] else self.archives)
        return {"value": [{"confirmationStatus": "confirmed", "err": None} if s in connues else None
                          for s in signatures]}

    def getBlockHeight(self, options):
        self.hauteur += 60
        return self.hauteur

    def getLatestBlockhash(self, options):
        self.slot += 1
        return {"value": {"blockhash": a.b58(struct.pack(">I", self.slot) * 8), "lastValidBlockHeight": self.hauteur + 150}}

    def getFeeForMessage(self, corps, options):
        return {"value": FRAIS + 50}

    def getTransaction(self, signature, options):
        return self.txs.get(signature) or self.trader.get(signature)

    def getAccountInfo(self, adresse, options):
        return {"value": {"owner": a.TOKENS[0]} if adresse == USDC else {"owner": a.SYSTEME} if adresse == AUTRE else None}

    def sendTransaction(self, signee, options):
        signatures, corps, cles = self.lire(signee)
        if a.b58(signatures[0]) in self.txs:            # déjà passée : Solana n'en fait rien
            return
        if corps[0] >> 7:                               # un ordre de Jupiter qu'on renvoie nous-mêmes
            if self.incidents and self.incidents[0] == "perdu":
                self.incidents.pop(0)
                return
            return self.executer(signee, self.numeros[corps])
        w, avant, jetons = cles[0], self.sol.get(cles[0], 0), dict(self.tokens)
        self.verifier(w, corps, signatures[0])
        self.sol[w] = avant - FRAIS - 50
        i = 4 + 32 * len(cles) + 32
        for _ in range(corps[i]):                       # chaque instruction : programme, comptes, données
            programme, n = cles[corps[i + 1]], corps[i + 2]
            comptes = [cles[k] for k in corps[i + 3:i + 3 + n]]
            taille = corps[i + 3 + n]
            donnees = corps[i + 4 + n:i + 4 + n + taille]
            i += 3 + n + taille
            if programme == a.SYSTEME:
                assert comptes[0] == w
                montant = struct.unpack("<IQ", donnees)[1]
                self.sol[w] -= montant
                self.sol[comptes[1]] = self.sol.get(comptes[1], 0) + montant
            elif programme in a.TOKENS:
                mint = next(m for x, m in jetons if x == w and a.b58(m[:32].encode()) == comptes[0])
                if mint in self.bloques:
                    self.sol[w], self.tokens = avant, jetons
                    raise c.ErreurApi("Solana sendTransaction : custom program error: 0x23")
                assert donnees == b"\x09" and comptes[1:] == [w, w] and self.tokens.pop((w, mint)) == 0
                self.sol[w] += CAUTION
        assert self.sol[w] == 0 or self.sol[w] > 890_880   # Solana refuse de laisser des poussières
        self.noter(a.b58(signatures[0]), w, avant, jetons)


@pytest.fixture
def banque(tmp_path, monkeypatch):
    return Banque(monkeypatch, tmp_path)


def demarrer(banque, monkeypatch):
    """Un bot neuf, qui relit l'état laissé par le précédent."""
    liste = banque.dossier / "traders.json"
    liste.write_text(json.dumps({"date": 0, "marche": [{"wallet": W, "nom": "Toto", "resultat": "+9%", "verifie": True}]}))
    monkeypatch.setattr(c, "TRADERS", liste)
    monkeypatch.setattr(c, "SUR_SERVEUR", True)
    monkeypatch.setattr(c, "CLE", banque.dossier / "etat" / "wallet.pem")
    b = c.Copieur(c.Portefeuille(banque.dossier / "etat" / "copieur.json"))
    b.messages, b.traders, b.t, b.sonneries = [], {W}, b.telecommande, 0
    if c.CLE.exists():
        b.wallet = a.Wallet(c.CLE)

    async def dire(texte, silence=False):
        b.messages.append(texte)
        b.sonneries += not silence
        return True
    b.dire = dire
    return b


def ecrire(b, *textes):
    """L'utilisateur écrit au bot. Renvoie les réponses."""
    b.messages.clear()
    for texte in textes:
        asyncio.run(b.t.repondre(texte))
    return b.messages


def jouer(b, banque, *txs, wallet=W):
    """Le trader suivi fait ces transactions, ou les mêmes avec un autre de ses wallets."""
    async def f():
        for t in txs:
            signature = f"trader {len(banque.trader)}"
            banque.trader[signature] = json.loads(json.dumps(t).replace(W, wallet))
            await b.sur_signature(wallet, signature)
        await dormir(0)
    asyncio.run(f())


def surveiller(b):
    b.messages.clear()

    async def tour():
        await b.reprendre()
        for mint in list(b.p.positions):
            await b.surveiller_position(mint)
        await b.synchroniser()
        await b.limiter_pertes()
        await dormir(0)
    asyncio.run(tour())
    return b.messages


def juste(b, banque):
    """Nos comptes sont-ils exactement ceux de la blockchain ?"""
    reel, w = b.p.e["reel"], b.wallet.adresse
    coins = {m: p["quantite"] for m, p in b.p.positions.items() if p.get("reel")}
    return (reel["lamports"] == banque.sol.get(w, 0) and not reel["ordres"] and not b.ordres
            and coins == {m: n for (x, m), n in banque.tokens.items() if x == w and n and m != USDC})


@pytest.fixture
def b(banque, monkeypatch):
    """Un bot déjà allumé, avec 1 SOL en vrai."""
    b = demarrer(banque, monkeypatch)
    ecrire(b, "/argent")
    banque.sol[b.wallet.adresse] = SOL
    surveiller(b)
    ecrire(b, "OUI")
    assert b.p.e["reel"]["etat"] == "actif" and juste(b, banque)
    banque.commandes.clear()
    return b


ACHAT = dict(sol=-1, avant=0, apres=10**6)


def test_formats():
    for octets in (bytes(32), b"\0\0" + bytes(range(30)), os.urandom(32), b"\xff" * 32):
        assert a.de_b58(a.b58(octets)) == octets
    assert len(a.de_b58(AUTRE)) == 32 and a.b58(a.de_b58(WSOL)) == WSOL
    for faux in ("", "abc", AUTRE + "x", AUTRE.replace("6", "0"), AUTRE + " ", "l" + AUTRE[1:], "1" + AUTRE):
        with pytest.raises(ValueError):
            a.de_b58(faux)
    for n, octets in ((0, b"\0"), (127, b"\x7f"), (128, b"\x80\x01"), (300, b"\xac\x02")):
        assert a.en_compact(n) == octets and a.compact(b"?" + octets, 1) == (n, 1 + len(octets))


def test_cle(banque):
    """La clé est créée une fois, lisible par le bot seul, et ne sort que pour l'écran du serveur."""
    fichier = banque.dossier / "neuf" / "wallet.pem"
    w = a.Wallet(fichier)
    assert fichier.stat().st_mode & 0o777 == 0o600 and [f.name for f in fichier.parent.iterdir()] == ["wallet.pem"]
    pem = fichier.read_bytes()
    assert a.Wallet(fichier).adresse == w.adresse and fichier.read_bytes() == pem
    with pytest.raises(FileExistsError):
        w._creer()
    assert fichier.read_bytes() == pem
    banque.verifier(w.adresse, b"bonjour", w.signer(b"bonjour"))
    n = 0
    for lettre in w.cle_secrete():                      # format de Phantom : 64 octets, clé puis adresse
        n = n * 58 + a.ALPHABET.index(lettre)
    graine = n.to_bytes(64, "big")
    assert graine[32:] == w.cle and graine[:32] in base64.b64decode(b"".join(pem.splitlines()[1:-1]))
    fichier.write_text("abîmé")
    with pytest.raises(c.ErreurApi) as e:
        a.Wallet(fichier)
    assert str(fichier) not in str(e.value)


def test_signer_refuse(banque):
    """On ne signe qu'une transaction qui nous attend, et dont on connaîtra le numéro."""
    w = a.Wallet(banque.dossier / "wallet.pem")

    def ordre(payeur, signataire, version=b"\x80"):
        corps = a.message(payeur, [(a.SYSTEME, [(signataire, True, True)], b"")], WSOL)
        return {"transaction": base64.b64encode(bytes([corps[0]]) + bytes(64 * corps[0]) + version + corps).decode()}
    signee, signature, bloc = a.signer_ordre(w, ordre(w.adresse, w.adresse))
    assert len(signature) > 80 and bloc > 150
    for faux in (ordre(AUTRE, AUTRE), ordre(AUTRE, w.adresse), ordre(w.adresse, w.adresse, b"\x81")):
        with pytest.raises(a.ErreurOrdre):
            a.signer_ordre(w, faux)


def test_du_depot_au_retrait(banque, monkeypatch):
    """Tout le parcours. Rien n'est acheté en vrai avant le OUI, et tout peut être repris."""
    b = demarrer(banque, monkeypatch)
    assert "/argent" in ecrire(b, "oui")[0] and not c.CLE.exists() and not b.wallet
    texte, = ecrire(b, "/argent")
    w, reel = b.wallet.adresse, b.p.e["reel"]
    assert w in texte and "0.1 SOL (environ 10 $)" in texte and reel["etat"] == "attente"
    assert w in ecrire(b, "Argent")[0] and w in ecrire(b, "OUI")[0]
    assert "pas d'argent" in ecrire(b, "/retirer")[0]
    assert not surveiller(b)

    banque.sol[w] = SOL // 20
    assert "0.05 SOL reçus" in surveiller(b)[0] and "au moins 0.1" in b.messages[0]
    banque.sol[w] += SOL
    messages = surveiller(b)
    assert "1.05 SOL (environ 105 $)" in messages[0] and "L'essai a marché" in messages[1]
    assert "de 0.0525 SOL (environ 5 $) à 0.21 SOL (environ 21 $) par coin" in messages[1] and len(messages) == 2
    assert reel["etat"] == "pret" and juste(b, banque) and reel["depose"] == pytest.approx(1.05)
    assert 0 < reel["essai"] < 0.001
    assert "Aucun coin" not in b.messages and "OUI" in ecrire(b, "/argent")[0]

    b.messages.clear()
    jouer(b, banque, tx(**ACHAT))                  # pas encore de OUI : achat fictif
    assert "Achat fictif" in b.messages[0] and juste(b, banque) and len(banque.commandes) == 2
    jouer(b, banque, tx(1, 10**6, 0))
    assert not b.p.positions and b.p.e["traders"][W]["copies"] == 1

    assert "C'est parti" in ecrire(b, "oui !")[0] and "Toto" in b.messages[0] and reel["etat"] == "actif"
    b.messages.clear()
    b.sonneries = 0
    jouer(b, banque, tx(**ACHAT))
    p = b.p.positions[M]
    assert "Achat en vrai de XYZ" in b.messages[0] and p["reel"] and juste(b, banque)
    assert p["quantite"] == pytest.approx(0.105e6, rel=.01) and p["cout"] == pytest.approx(0.1058, abs=2e-4)
    banque.prix[M] = 2000.0
    jouer(b, banque, tx(1, 10**6, 5 * 10**5))
    assert "Vente en vrai" in b.messages[1] and "(en partie)" in b.messages[1] and juste(b, banque)
    assert b.sonneries == 2                             # le vrai argent, lui, fait sonner le téléphone
    jouer(b, banque, tx(1, 5 * 10**5, 0))
    assert not b.p.positions and juste(b, banque) and reel["traders"][W]["gagnantes"] == 1
    assert reel["traders"][W]["parts"] == pytest.approx(1.0, abs=.02) and b.p.e["traders"][W]["copies"] == 1
    assert "Vrai argent" in ecrire(b, "/bilan")[0] and "Maintenant : 1.15 SOL (115 $), soit +9.8%" in b.messages[0]
    assert "• 24 heures : +0.10" in b.messages[0].split("argent fictif")[0] and sum(v[2] for v in b.p.e["ventes"]) == 2

    banque.prix[M] = 1000.0
    jouer(b, banque, tx(**ACHAT))
    assert "Je n'achète plus" in ecrire(b, "/stop")[0] and "en cours : 1" in b.messages[0]
    assert "Où veux-tu" in ecrire(b, "/retirer")[0]
    for faux in (AUTRE[:-3], "Mon wallet", USDC, w):
        assert not ecrire(b, faux)[0].startswith("✅") and AUTRE not in banque.sol
    assert "J'attends l'adresse" in ecrire(b, "OUI")[0] and reel["etat"] == "pause"
    assert ecrire(b, AUTRE)[0].startswith("✅ J'ai envoyé 0.02 SOL") and banque.sol[AUTRE] == SOL // 50
    assert juste(b, banque) and b.p.positions
    total = banque.sol[w]
    messages = ecrire(b, "OUI")
    assert "Vente en vrai" in messages[1] and "SOL envoyés" in messages[2] and "Il ne reste rien" in messages[2]
    assert not b.p.positions and banque.sol[w] == 0 and juste(b, banque) and not banque.tokens
    assert banque.sol[AUTRE] > SOL // 50 + total and (reel["etat"], reel["depose"], reel["base"]) == ("attente", 0, 0)
    assert not surveiller(b) and "Envoie des SOL" in ecrire(b, "OUI")[0]


def test_ordre_incertain(b, banque, monkeypatch):
    """Une panne pendant l'envoi ne fait ni acheter deux fois, ni oublier un achat."""
    for incidents, passe in ((["coupure après"], True), (["coupure avant"], True),
                             (["coupure avant", "perdu"], False), (["refus"], False)):
        banque.incidents = incidents
        jouer(b, banque, tx(**ACHAT))
        assert (M in b.p.positions) is passe and juste(b, banque)
        jouer(b, banque, tx(1, 10**6, 0))
        assert not b.p.positions and juste(b, banque)
    b.rates.clear()
    b.messages.clear()
    for essai in range(3):
        banque.incidents = ["refus"]
        jouer(b, banque, tx(**ACHAT))
        assert not b.p.positions and juste(b, banque) and len(b.messages) == (essai == 2)
    assert "abandonné" in b.messages[0]


@pytest.mark.parametrize("incident", ["arrêt", "coupure après"])
def test_arret_en_plein_ordre(b, banque, monkeypatch, incident):
    """Le serveur s'arrête juste après l'envoi : au redémarrage, l'achat puis la vente sont retrouvés."""
    if incident == "coupure après":                     # arrêt un peu plus tard, pendant qu'on attend le verdict
        monkeypatch.setattr(a, "issue", lambda *x: (_ for _ in ()).throw(Arret()))
    for ordre, reste in ((ACHAT, 1), (dict(sol=1, avant=10**6, apres=0), 0)):
        banque.incidents = [incident]
        with pytest.raises(Arret):
            jouer(b, banque, tx(**ordre))
        banque.archives = {*banque.txs}                 # le serveur est resté éteint plus d'une minute
        b = demarrer(banque, monkeypatch)
        assert list(b.p.e["reel"]["ordres"]) == [M] and not juste(b, banque)
        with monkeypatch.context() as m:                # pas encore tranché : surtout pas un deuxième ordre
            m.setattr(b, "reprendre", lambda: dormir(0))
            n = len(banque.commandes)
            jouer(b, banque, tx(**ordre))
            assert list(b.p.e["reel"]["ordres"]) == [M] and len(banque.demandes) == len(set(banque.demandes))
            assert len(banque.txs) == len(set(banque.txs)) and len(banque.commandes) > n
        if incident == "coupure après":
            monkeypatch.setattr(a, "issue", lambda s, bloc, ancien: ancien and s in banque.txs)
        surveiller(b)
        assert len(b.p.positions) == reste and juste(b, banque)
        if incident == "coupure après" and reste:
            monkeypatch.setattr(a, "issue", lambda *x: (_ for _ in ()).throw(Arret()))
    assert b.p.e["reel"]["traders"][W]["copies"] == 1


def test_verdict_apres_une_panne(banque, monkeypatch):
    """Solana n'a sous la main que la dernière minute : après une longue panne, on lui demande de fouiller."""
    heure, demandes = [0.0], []

    def statuts(signatures, options):
        demandes.append(options["searchTransactionHistory"])
        heure[0] += 10
        if len(demandes) < 6:
            raise c.ErreurApi("api.mainnet-beta.solana.com : TimeoutError")
        return {"value": [{"confirmationStatus": "finalized", "err": None} if demandes[-1] else None]}
    monkeypatch.setattr(a.time, "time", lambda: heure[0])
    monkeypatch.setattr(banque, "getSignatureStatuses", statuts)
    assert a.issue("achat passé pendant la panne", 0) and demandes == [False] * 4 + [True] * 2


def test_vente_difficile(b, banque, monkeypatch):
    """Si la vente échoue, on insiste tout de suite et on accepte un prix de moins en moins bon."""
    jouer(b, banque, tx(**ACHAT))
    banque.commandes.clear()
    b.messages.clear()
    banque.incidents = ["refus"] * 7
    jouer(b, banque, tx(1, 10**6, 0))
    assert [q.get("slippageBps") for q in banque.commandes] == [None] * 3 and not b.messages
    surveiller(b)
    assert [q.get("slippageBps") for q in banque.commandes[3:]] == ["2500"] * 3
    assert "Je n'arrive pas à revendre" in b.messages[0]
    surveiller(b)
    assert [q.get("slippageBps") for q in banque.commandes[6:]] == ["5000"] * 2 and juste(b, banque)
    assert not b.p.positions and not b.rates and "Vente en vrai" in b.messages[0]

    jouer(b, banque, tx(**ACHAT))
    banque.tokens[b.wallet.adresse, M] = 0              # vendu à la main, avec la clé du wallet
    jouer(b, banque, tx(1, 10**6, 0))
    assert M in b.p.positions
    assert "plus dans le wallet" in surveiller(b)[0] and juste(b, banque)


def test_achat_refuse(b, banque, monkeypatch, capsys):
    def refuse(raison):
        jouer(b, banque, tx(**ACHAT))
        assert not b.p.positions and raison in capsys.readouterr().out, raison
        assert juste(b, banque) and len(banque.txs) == 2  # seulement l'essai
    banque.prix[M] = 1300.0
    refuse("prix déjà +31%")
    banque.prix[M] = 1000.0
    commander = a.commander
    monkeypatch.setattr(a, "commander", lambda *x, **k: {**commander(*x, **k), "prioritizationFeeLamports": SOL // 100})
    refuse("frais de réseau trop élevés")
    monkeypatch.setattr(a, "commander", lambda *x, **k: {**commander(*x, **k), "otherAmountThreshold": "70000"})
    refuse("prix trop instable (jusqu'à +43%)")
    monkeypatch.setattr(a, "commander", commander)
    b.p.e["reel"]["gain_jour"] = -.21
    refuse("perte maximale du jour")
    b.p.e["reel"]["gain_jour"], b.p.e["reel"]["lamports"] = 0, 0.11 * SOL
    monkeypatch.setattr(b.p, "mise_reelle", lambda part: 0.1)
    jouer(b, banque, tx(**ACHAT))
    assert "solde insuffisant" in capsys.readouterr().out and not b.p.positions


def test_vrai_achat_malgre_les_essais(b, banque, capsys):
    """L'essai d'un autre trader sur le même coin n'empêche pas un vrai achat, et le reste suit son cours."""
    autre, un_autre = "A" * 44, "B" * 44
    for w in (autre, un_autre):
        b.p.acheter(M, "XYZ", w, 10**5)
    jouer(b, banque, tx(**ACHAT))
    assert sorted(b.p.positions) == [M, f"{M}:{autre}", f"{M}:{un_autre}"] and b.p.positions[M]["reel"] and juste(b, banque)
    assert b.p.refus_achat(M, "C" * 44, reel=True) == "déjà en portefeuille"     # une seule vraie position par coin
    assert not b.p.refus_achat(M, "C" * 44)                                      # mais son essai, lui, continue
    assert ecrire(b, "/vendre") and sorted(b.p.positions) == [f"{M}:{autre}", f"{M}:{un_autre}"] and juste(b, banque)
    assert "Copies en cours : 0" in b.bilan_reel() and "Copies en cours : 2" in b.bilan()


def test_une_personne_deux_wallets_en_vrai(b, banque, monkeypatch, capsys):
    """Un seul vrai achat pour ses deux wallets, gardé tant que l'un des deux garde, même après un redémarrage."""
    autre = "A" * 44

    def deux_wallets(b):
        b.p.e["selection"]["traders"][0]["aussi"] = [autre]
        return b

    deux_wallets(b).messages.clear()
    jouer(b, banque, tx(**ACHAT), wallet=autre)                      # le second achète le premier
    jouer(b, banque, tx(**ACHAT))
    assert b.p.positions[M]["gardes"] == {autre: 1, W: 1} and juste(b, banque) and len(b.messages) == 1
    assert b.p.positions[M]["reel"] and "Achat en vrai" in b.messages[0] and "Comme Toto" in b.messages[0]
    b = deux_wallets(demarrer(banque, monkeypatch))
    depart = b.p.positions[M]["quantite"]
    jouer(b, banque, tx(1, 10**6, 0), wallet=autre)                  # il vend tout, mais pas avec l'autre wallet
    assert b.p.positions[M]["quantite"] == depart and not b.messages and juste(b, banque)
    jouer(b, banque, tx(1, 10**6, 5 * 10**5))
    assert b.p.positions[M]["quantite"] == pytest.approx(depart / 2, abs=1) and juste(b, banque)
    jouer(b, banque, tx(1, 5 * 10**5, 0))
    assert not b.p.positions and juste(b, banque) and b.p.e["reel"]["traders"][W]["copies"] == 1
    jouer(b, banque, tx(**ACHAT))                                    # il en rachète avec le premier : déjà copié
    assert not b.p.positions and juste(b, banque) and "déjà copié, avec un autre de ses wallets" in capsys.readouterr().out
    jouer(b, banque, tx(**ACHAT), tx(1, 10**6, 0), tx(**ACHAT), wallet=autre)
    jouer(b, banque, tx(**ACHAT))
    assert b.p.positions[M]["gardes"] == {autre: 1, W: 1} and juste(b, banque)
    assert "Vente en vrai" in ecrire(b, "/vendre")[0] and not b.p.positions and juste(b, banque)


def test_vendu_avant_sa_chute(b, banque, monkeypatch):
    """Un vrai coin de trader « souple » est vendu à 280 SOL de valeur, même si le bot a redémarré depuis l'achat."""
    b.p.e["selection"]["traders"][0]["souple"] = True
    monkeypatch.setattr(c, "infos_token", lambda m: {**BON, "circSupply": 125, "decimals": 6})  # 125 SOL à l'achat
    jouer(b, banque, tx(**ACHAT))
    b = demarrer(banque, monkeypatch)
    banque.prix[M] = 2200.0
    surveiller(b)
    assert b.p.positions[M]["offre"] == 125 * 10**6 and juste(b, banque)
    banque.prix[M] = 2220.0                                  # 1,25 % de moins que le vrai prix : 281 SOL
    assert "le coin vaut 280 SOL" in surveiller(b)[0] and not b.p.positions and juste(b, banque)


def test_frais_plafonnes(b, banque):
    """Même pour une petite mise et quand Jupiter en demande beaucoup, les frais restent sous 5 %."""
    banque.priorite = SOL // 100
    for mise, frais in ((.02, 990_000), (.03, 1_490_000), (.5, 2_000_000)):
        ordre = b.devis_achat(M, mise, True)[1]
        assert ordre["prioritizationFeeLamports"] == frais and frais + FRAIS <= c.FRAIS_MAX * mise * SOL
    jouer(b, banque, tx(**ACHAT))
    assert b.p.positions[M]["reel"] and banque.commandes[-1]["broadcastFeeType"] == "maxCap"
    jouer(b, banque, tx(1, 10**6, 0))
    assert banque.commandes[-1]["priorityFeeLamports"] == "2000000" and not b.p.positions


def test_deux_mises(b, banque, monkeypatch):
    """Sur les coins des « souples », le premier vrai achat est deux fois plus petit que les autres."""
    for souple, mise in (True, .05), (False, .1):
        b.p.e["selection"]["traders"][0]["souple"] = souple
        jouer(b, banque, tx(**ACHAT))
        assert b.p.positions[M]["cout"] == pytest.approx(mise, rel=.03) and "Achat en vrai" in b.messages[-1]
        assert "Vente en vrai" in ecrire(b, "/vendre")[0] and juste(b, banque)
    for total, normale, premiere, deuxieme in (.1, .02, .02, .02), (.3, .03, .02, .045), (4, .4, .2, .6), (50, 1, .5, 1.5):
        b.p.e["reel"]["lamports"] = total * SOL
        assert (b.p.mise_reelle(), b.p.mise_reelle(c.PREMIER), b.p.deuxieme_mise(True)) == pytest.approx(
            (normale, premiere, deuxieme))
    for total, deuxieme in (.05, .03), (.039, 0):           # presque tout est déjà placé : ce qui reste, ou rien
        b.p.acheter("m", "M", W, 1, cout=10)
        b.p.e["reel"]["lamports"] = total * SOL
        assert b.p.deuxieme_mise(True) == pytest.approx(deuxieme)
        del b.p.positions["m"]
    b.p.e["reel"].update(lamports=4 * SOL, gain_jour=-.8)
    assert b.p.deuxieme_mise(True) == 0                     # déjà un cinquième de perdu aujourd'hui
    b.p.e["reel"]["gain_jour"] = -.79
    assert b.p.deuxieme_mise(True) == pytest.approx(.6)


@pytest.fixture
def lance(b, banque, monkeypatch):
    """Un coin de 125 SOL acheté en vrai il y a deux minutes, comme un trader « souple ». L'équipe n'en a presque plus."""
    monkeypatch.setattr(c, "infos_token", lambda m: {**BON, "circSupply": 125, "decimals": 6})
    monkeypatch.setattr(c, "equipe", lambda mint, offre: (70, ["gros"]))
    monkeypatch.setattr(c, "part_gardee", lambda bloc, comptes, offre: .05)
    b.p.e["selection"]["traders"][0]["souple"] = True
    jouer(b, banque, tx(**ACHAT))
    b.p.positions[M]["ouvert"] -= 120
    surveiller(b)
    surveiller(b)
    p = b.p.positions[M]
    assert p["equipe"] == [70, ["gros"]] and p["partie"] and p["cout"] == pytest.approx(.05, rel=.03) and juste(b, banque)
    return b


def test_vrai_deuxieme_achat(lance, banque):
    b, avant = lance, len(banque.txs)
    premier = b.p.positions[M]["cout"]
    messages = surveiller(b)
    p = b.p.positions[M]
    deuxieme = p["cout"] - premier                          # ce qu'il a vraiment coûté
    assert f"Deuxième achat en vrai de XYZ</b> : {deuxieme:.4g} SOL" in messages[0] and "Prix : -1%" in messages[0]
    assert deuxieme == pytest.approx(.15, rel=.02) and p["mise"] == p["cout"] and p["equipe"] is False and b.sonneries
    assert juste(b, banque) and len(banque.txs) == avant + 1
    for _ in range(3):
        surveiller(b)
    assert len(banque.txs) == avant + 1
    banque.prix[M] = 1500.0
    jouer(b, banque, tx(1, 10**6, 0))                       # le trader revend : tout part, les deux achats ensemble
    assert "Vente en vrai" in b.messages[-1] and not b.p.positions and juste(b, banque) and not banque.tokens.get(
        (b.wallet.adresse, M))


def test_deuxieme_achat_coupe(lance, banque, monkeypatch):
    """Le serveur s'arrête juste après avoir envoyé le deuxième ordre : au redémarrage, il est retrouvé, pas renvoyé."""
    b, avant = lance, len(banque.txs)
    banque.incidents = ["arrêt"]
    with pytest.raises(Arret):
        surveiller(b)
    b = demarrer(banque, monkeypatch)
    assert b.p.positions[M]["cout"] == pytest.approx(.05, rel=.03) and b.p.e["reel"]["ordres"]
    surveiller(b)
    p = b.p.positions[M]
    assert p["cout"] == pytest.approx(.2, rel=.03) and p["equipe"] is False and juste(b, banque)
    surveiller(b)
    assert len(banque.txs) == avant + 1


def test_deuxieme_achat_rate(lance, banque):
    """L'ordre ne passe pas : trois essais, puis on garde le premier achat et on le dit."""
    b, avant = lance, len(banque.txs)
    for n in range(3):
        banque.incidents = ["refus"]
        messages = surveiller(b)
        assert bool(messages) is (n == 2) and M not in b.rates                  # une vente n'est pas concernée
    assert "❌ Deuxième achat de XYZ abandonné" in messages[0] and len(messages) == 1
    surveiller(b)
    p = b.p.positions[M]
    assert p["equipe"] is False and p["cout"] == pytest.approx(.05, rel=.03) and len(banque.txs) == avant and juste(b, banque)
    assert c.Portefeuille(b.p.fichier).positions[M]["equipe"] is False                              # même s'il redémarre


def test_deuxieme_achat_interdit(lance, banque, monkeypatch):
    """Rien si l'utilisateur a tout arrêté, si la journée est trop mauvaise, ou si l'ordre pourrait coûter trop cher."""
    b, avant, reel = lance, len(banque.txs), lance.p.e["reel"]

    def rien():
        surveiller(b)
        return len(banque.txs) == avant and b.p.positions[M]["equipe"] == [70, ["gros"]]
    ecrire(b, "/stop")
    assert not b.en_reel(W) and rien()
    ecrire(b, "/argent", "OUI")
    assert b.en_reel(W)
    reel["gain_jour"] = -.21
    assert rien()
    reel["gain_jour"] = 0
    commander = a.commander
    monkeypatch.setattr(a, "commander", lambda *x, **k: {**commander(*x, **k), "otherAmountThreshold": "110000"})
    assert rien()
    monkeypatch.setattr(a, "commander", lambda *x, **k: {**commander(*x, **k), "prioritizationFeeLamports": SOL // 100})
    assert rien()
    monkeypatch.setattr(a, "commander", commander)
    surveiller(b)
    assert len(banque.txs) == avant + 1 and juste(b, banque)


def test_arret_pendant_un_devis(b, banque, monkeypatch, capsys):
    """/stop pendant qu'un achat se prépare : rien n'est acheté, même en fictif."""
    commander = a.commander_suivi

    def lent(*x, **k):
        b.p.e["reel"]["etat"] = "pause"
        return commander(*x, **k)
    monkeypatch.setattr(a, "commander_suivi", lent)
    jouer(b, banque, tx(**ACHAT))
    assert not b.p.positions and "achats arrêtés" in capsys.readouterr().out


def test_un_tiers_perdu(b, banque, monkeypatch):
    """Il s'arrête quand l'argent perd un tiers depuis son plus haut : les gains encaissés sont protégés aussi."""
    reel, w = b.p.e["reel"], b.wallet.adresse
    assert b.p.mise_reelle() == pytest.approx(0.1, abs=.001) and reel["base"] == pytest.approx(1, abs=.001)
    banque.sol[w] += SOL
    assert "1 SOL de plus" in surveiller(b)[0] and reel["base"] == pytest.approx(2, abs=.001)
    banque.sol[w] -= SOL                                # repris avec la clé : ce n'est pas une perte
    assert not surveiller(b) and [reel["base"], reel["depose"]] == pytest.approx([1, 1], abs=.001)
    banque.sol[w] += 1000                               # poussières
    assert not surveiller(b) and juste(b, banque) and reel["depose"] == pytest.approx(1, abs=.001)

    b.p.acheter(M, "XYZ", W, 9 * 10**5, cout=.9)
    banque.tokens[w, M] = 9 * 10**5
    banque.sol[w] -= int(.9 * SOL)
    reel["lamports"] = banque.sol[w]
    banque.prix[M] = 650.0
    assert not surveiller(b) and reel["etat"] == "actif"
    banque.prix[M] = 620.0
    assert "un tiers est perdu" in surveiller(b)[0] and reel["etat"] == "pause"
    assert not surveiller(b) and M in b.p.positions
    assert "Écris <b>OUI</b> pour reprendre" in ecrire(b, "/argent")[0]
    assert "C'est parti" in ecrire(b, "OUI")[0] and reel["base"] < .7 and not surveiller(b)
    banque.prix[M] = 2000.0
    assert "Vente en vrai" in ecrire(b, "/vendre")[0] and not b.p.positions and reel["etat"] == "actif"
    assert not surveiller(b) and reel["base"] == pytest.approx(1.9, abs=.03) and reel["depose"] == pytest.approx(1, abs=.001)

    b.p.acheter(M, "XYZ", W, 9 * 10**5, cout=1.8)       # presque tout, au double du prix : 1,9 SOL au plus haut
    banque.tokens[w, M] = 9 * 10**5
    banque.sol[w] -= int(1.8 * SOL)
    reel["lamports"] = banque.sol[w]
    banque.prix[M] = 2900.0                             # un gain pas encore encaissé ne compte pas
    assert not surveiller(b) and reel["base"] == pytest.approx(1.9, abs=.03)
    banque.prix[M] = 1400.0
    assert not surveiller(b) and reel["etat"] == "actif"
    banque.prix[M] = 1200.0                             # il reste plus que le dépôt, mais un tiers des gains est parti
    message = surveiller(b)[0]
    assert "un tiers est perdu" in message and "contre 1.9 au plus haut" in message and b.total_reel() > 1.1
    assert "Vente en vrai" in ecrire(b, "/vendre")[0] and juste(b, banque)
    assert "aucun coin" in ecrire(b, "/vendre")[0]


def test_serveur_en_retard(b, banque):
    """Un serveur qui ne connaît pas encore notre dernière transaction ne fait pas croire à un dépôt."""
    avant = dict(b.p.e["reel"])
    banque.retard, banque.sol[b.wallet.adresse] = 5, 2 * SOL
    assert not surveiller(b) and b.p.e["reel"] == avant
    banque.retard, b.ordres = 0, 1                      # un ordre est en cours : on ne conclut rien
    assert not surveiller(b) and b.p.e["reel"] == avant
    b.ordres = 0
    assert "1 SOL de plus" in surveiller(b)[0]


def test_depot_en_dollars(banque, monkeypatch):
    """Des dollars au lieu de SOL, sans rien pour payer les frais : Jupiter les avance."""
    b = demarrer(banque, monkeypatch)
    ecrire(b, "/argent")
    w = b.wallet.adresse
    banque.tokens[w, USDC], banque.payeur = 50 * 10**6, AUTRE
    surveiller(b)
    if not b.messages:                                  # vu au tour suivant
        surveiller(b)
    assert "0.5 SOL (environ 50 $)" in b.messages[0] and "L'essai a marché" in b.messages[1] and juste(b, banque)
    # pour nos propres ordres, on redemande un ordre dont on paie les frais
    assert [q.get("excludeRouters") for q in banque.commandes] == [None, None, "jupiterz", None, "jupiterz"]


def test_essai_rate(banque, monkeypatch):
    b = demarrer(banque, monkeypatch)
    ecrire(b, "/argent")
    banque.sol[b.wallet.adresse] = SOL
    banque.incidents = ["", "refus"]
    assert "n'est pas passé" in surveiller(b)[1] and b.p.e["reel"]["etat"] == "attente"
    assert "OUI" not in b.messages[1]
    messages = ecrire(b, "/argent")
    assert "L'essai a marché" in messages[1] and b.p.e["reel"]["etat"] == "pret"


def test_retrait_incomplet(b, banque, monkeypatch):
    """Un coin invendable ne bloque pas le reste ; un retrait abandonné ne se déclenche plus."""
    jouer(b, banque, tx(**ACHAT))
    ecrire(b, "/retirer", "solana:" + AUTRE, "/argent")
    assert ecrire(b, "OUI")[0].startswith("💰") and banque.sol[AUTRE] == SOL // 50   # /argent a annulé le retrait
    ecrire(b, "/retirer", AUTRE)
    banque.prix[M] = None
    messages = ecrire(b, "OUI")
    assert "revendre 1 coin(s)" in messages[-1] and banque.sol[b.wallet.adresse] == c.RESERVE * SOL
    assert juste(b, banque) and b.p.e["reel"]["etat"] == "pause"
    banque.prix[M] = 1000.0
    assert "Vente en vrai" in surveiller(b)[0] and juste(b, banque)
    ecrire(b, "/retirer", AUTRE)
    b.t.retrait["heure"] -= 25 * 3600                   # un vieux « OUI » ne vide pas le wallet
    ecrire(b, "OUI")
    assert banque.sol[b.wallet.adresse] > 0


def test_cautions(b, banque):
    """Un compte impossible à fermer ne bloque pas les autres."""
    w = b.wallet.adresse
    for i in range(13):
        banque.tokens[w, f"T{i:02}" + "y" * 41] = 5 if i == 4 else 0
    banque.bloques = {"T03" + "y" * 41}
    avant = banque.sol[w]
    asyncio.run(b.recuperer_cautions())
    assert sorted(m[:3] for x, m in banque.tokens) == ["T03", "T04"]
    assert b.p.e["reel"]["lamports"] == banque.sol[w]
    assert banque.sol[w] > avant + 12 * CAUTION - 6 * 6000
    b.wallet = None
    asyncio.run(b.recuperer_cautions())


def test_ecouter(b, monkeypatch, capsys):
    """Seul le propriétaire, dans sa conversation privée, et jamais deux fois le même message."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    recus, appels = [], []

    def message(n, texte, chat=5550001, de=5550001, age=0):
        return {"update_id": n, "message": {"text": texte, "date": time.time() - age, "chat": {"id": chat}, "from": {"id": de}}}
    paquets = [[message(1, "/traders", de=42), message(2, "/traders", chat=-42), message(3, "/traders", age=700)],
               c.ErreurApi("code 502"), c.ErreurApi("code 502"),
               [message(4, "/traders@monbot"), {"update_id": 5}, message(6, "/bilan"), message(7, "coucou")]]

    def telegram(methode, delai=20, **corps):
        appels.append((methode, corps.get("offset")))
        if methode == "setMyCommands":
            return True
        if not paquets:
            raise Arret
        r = paquets.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def repondre(texte):
        recus.append((texte, json.loads(b.p.fichier.read_text())["lu"]))
        if texte == "/bilan":
            raise KeyError("oups")
    monkeypatch.setattr(b.t, "telegram", telegram)
    monkeypatch.setattr(b.t, "repondre", repondre)
    b.messages.clear()
    with pytest.raises(Arret):
        asyncio.run(b.t.ecouter())
    assert recus == [("/traders@monbot", 5), ("/bilan", 7), ("coucou", 8)]  # noté avant d'obéir
    assert [x for x in appels if x[0] == "getUpdates"] == [("getUpdates", n) for n in (0, 4, 4, 4, 8)]
    assert "Je n'ai pas pu le faire" in b.messages[0] and len(b.messages) == 1
    sortie = capsys.readouterr().out
    assert sortie.count("illisibles") == 1 and "AAAA" not in sortie


def test_personne_de_prouve(banque, monkeypatch):
    """Tant qu'aucun trader n'a réussi son essai, il ne demande pas d'argent. S'il en reçoit, il attend."""
    b = demarrer(banque, monkeypatch)
    fiche, reel = b.p.e["selection"]["traders"][0], b.p.e["reel"]
    del fiche["verifie"]
    texte, = ecrire(b, "/argent")
    assert "garde ton argent" in texte and "au moins 10 copies, et 67% de chances d'être vraiment bon" in texte
    assert not c.CLE.exists() and not b.wallet and reel["etat"] == "eteint"
    fiche["verifie"] = True
    assert "Envoie des SOL" in ecrire(b, "/argent")[0] and reel["etat"] == "attente"
    del fiche["verifie"]
    assert "garde ton argent" in ecrire(b, "/argent")[0] and "garde ton argent" in ecrire(b, "oui")[0]
    banque.sol[b.wallet.adresse] = SOL                  # envoyé quand même
    assert "L'essai a marché" in surveiller(b)[1] and "OUI" in ecrire(b, "/argent")[0]
    assert "j'attends le premier" in ecrire(b, "OUI")[0] and reel["etat"] == "actif"
    b.messages.clear()
    jouer(b, banque, tx(**ACHAT))
    assert "Achat fictif" in b.messages[0] and juste(b, banque) and len(banque.commandes) == 2
    b.p.e["traders"][W] = {"copies": 20, "gagnantes": 12, "gain": 1.0, "parts": 14.0, "carres": 15.0}
    b.messages.clear()
    asyncio.run(b.choisir_traders())
    assert "Toto a réussi son essai" in b.messages[1] and "maintenant avec ton argent" in b.messages[1]


def test_commandes(b, monkeypatch):
    assert "/retirer" in ecrire(b, "coucou")[0] and "/argent" in ecrire(b, "/start")[0]
    assert "Toto" in ecrire(b, "/traders@monbot")[0] and "Je copie avec ton argent" in ecrire(b, "/argent")[0]
    monkeypatch.setattr(c, "SUR_SERVEUR", False)
    assert "que sur le petit serveur" in ecrire(b, "/argent")[0]
