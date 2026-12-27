"""Tests de la ligne ouverte avec Solana, contre un faux serveur sur cet ordinateur : python3 -m pytest test_avis.py"""
import asyncio
import base64
import hashlib
import json
import struct

import pytest

import avis

A, B = "A" * 44, "B" * 44
TOKENS = "Program TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA invoke [2]"  # dans le journal de chaque trade


def trame(contenu, code=1, dernier=True):
    """Un message du serveur, qui ne se brouille pas."""
    n = len(contenu)
    taille = (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536
              else b"\x7f" + struct.pack(">Q", n))
    return bytes([dernier << 7 | code]) + taille + contenu


def annonce(numero, signature, erreur=None, journal=TOKENS):
    return json.dumps({"jsonrpc": "2.0", "method": "logsNotification", "params": {"subscription": numero, "result": {
        "context": {"slot": 5}, "value": {"signature": signature, "err": erreur, "logs": ["Program log: oui", journal]}
    }}}).encode()


class Solana:
    """Accepte les abonnements (numéros 100, 101…), puis envoie les octets que `suite` lui donne."""
    def __init__(self, suite=(), accueil="101 Switching Protocols", reponse=None):
        self.suite, self.accueil, self.reponse = suite, accueil, reponse
        self.appels, self.recus = [], []

    async def __aenter__(self):
        self.serveur = await asyncio.start_server(self.repondre, "127.0.0.1", 0)
        self.url = "http://127.0.0.1:%d/v2?api-key=SECRET" % self.serveur.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *rien):
        self.serveur.close()

    async def lire(self, lecture):
        code, n = await lecture.readexactly(2)
        assert n & 128                                  # celui qui appelle doit brouiller ses messages
        n &= 127
        if n > 125:
            n = int.from_bytes(await lecture.readexactly(2 if n == 126 else 8), "big")
        cle, contenu = await lecture.readexactly(4), await lecture.readexactly(n)
        return code & 15, bytes(o ^ cle[i % 4] for i, o in enumerate(contenu))

    async def repondre(self, lecture, ecriture):
        try:
            demande = (await lecture.readuntil(b"\r\n\r\n")).decode()
            self.appels.append(demande)
            cle = next(x for x in demande.split("\r\n") if "Sec-WebSocket-Key" in x).split(": ")[1]
            accord = base64.b64encode(hashlib.sha1((cle + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            ecriture.write(f"HTTP/1.1 {self.accueil}\r\nSec-WebSocket-Accept: {accord.decode()}\r\n\r\n".encode())
            while True:
                code, contenu = await self.lire(lecture)
                self.recus.append((code, contenu))
                if code != 1:
                    continue
                m = json.loads(contenu)
                assert m["method"] == "logsSubscribe" and m["params"][1] == {"commitment": "confirmed"}
                ecriture.write(trame(json.dumps(
                    self.reponse or {"jsonrpc": "2.0", "id": m["id"], "result": 100 + m["id"]}).encode()))
                if m["id"] == 1:
                    for morceau in self.suite:
                        ecriture.write(morceau)
        except (EOFError, ConnectionError):
            pass
        finally:
            ecriture.close()


def ecouter(solana, secondes=1.0, wallets=(A, B)):
    """Ce qui a été annoncé, puis la raison de la coupure (None si c'est nous qui avons arrêté)."""
    trades = []

    async def f():
        async with solana:
            fin = asyncio.get_running_loop().time() + secondes
            try:
                await avis.ecouter(solana.url, wallets,
                                   lambda w, s, bloc, inutile: trades.append((w, s, "inutile" if inutile else bloc)),
                                   lambda: asyncio.get_running_loop().time() < fin)
            except avis.Coupee as e:
                return str(e)
            finally:
                await asyncio.sleep(0.02)
    return trades, asyncio.run(f())


@pytest.fixture(autouse=True)
def vite(monkeypatch):
    monkeypatch.setattr(avis, "PAUSE", 0.02)


def test_trades_annonces():
    """Chaque transaction réussie, au nom du bon wallet, même longue, en morceaux, ou coupée par un « coucou »."""
    long = annonce(101, "S3", journal=TOKENS + "x" * 70_000)
    s = Solana([trame(annonce(100, "S1")), trame(annonce(101, "S2", {"InstructionError": [0, "Custom"]})),
                trame(annonce(999, "INCONNU")), trame(long[:100], 1, False), trame(b"ici ?", 9),
                trame(long[100:40_000], 0, False), trame(b"", 10), trame(long[40_000:], 0),
                trame(annonce(100, "S4", journal="Program FxrCvG7e invoke [1]")),  # un robot qui cite ce wallet
                trame(annonce(100, "S5", journal="Log truncated" + "y" * 300))])
    assert ecouter(s, .3) == ([(A, "S1", 5), (B, "S3", 5), (A, "S4", "inutile"), (A, "S5", 5)], None)
    assert not avis.sans_token([]) and not avis.sans_token(None)  # dans le doute, on lit la transaction
    assert [json.loads(m)["params"][0] for code, m in s.recus if code == 1] == [{"mentions": [A]}, {"mentions": [B]}]
    assert (10, b"ici ?") in s.recus
    assert s.appels[0].startswith("GET /v2?api-key=SECRET HTTP/1.1\r\nHost: 127.0.0.1:")


def test_ligne_coupee(monkeypatch):
    """Dès que la ligne ne sert plus, on le sait, et la raison ne cite jamais l'adresse, qui peut contenir une clé."""
    un = trame(annonce(100, "S1"))
    assert ecouter(Solana([un, trame(struct.pack(">H", 1001) + b"bye", 8)])) == ([(A, "S1", 5)], "Solana a raccroché bye")
    assert ecouter(Solana([un, trame(b"{pas du json")])) == ([(A, "S1", 5)], "JSONDecodeError")
    assert ecouter(Solana(accueil="429 Too Many Requests")) == ([], "réponse « HTTP/1.1 429 Too Many Requests »")
    trades, raison = ecouter(Solana(reponse={"id": 0, "error": {"code": -32600, "message": "trop d'abonnements"}}))
    assert not trades and raison.startswith("refus : ") and "trop d'abonnements" in raison
    with monkeypatch.context() as m:
        m.setattr(avis, "TAILLE_MAX", 1000)
        assert ecouter(Solana([trame(b"x" * 1001)])) == ([], "message trop long")

    async def personne():
        with pytest.raises(avis.Coupee) as e:
            await avis.ecouter("https://127.0.0.1:1/?api-key=SECRET", [A], None)
        assert str(e.value) == "ConnectionRefusedError"
    asyncio.run(personne())


def test_ligne_muette(monkeypatch):
    """Une ligne morte sans le dire : Solana ne répond même plus aux « coucou », ou n'a jamais accepté un wallet."""
    monkeypatch.setattr(avis, "PING", 0.05)
    monkeypatch.setattr(avis, "SILENCE", 0.2)
    s = Solana()
    assert ecouter(s) == ([], "Solana ne répond plus") and (9, b"") in s.recus
    monkeypatch.setattr(avis, "SILENCE", 50)
    monkeypatch.setattr(avis, "OUVERTURE", 0.2)
    assert ecouter(Solana(reponse={"id": 0, "result": 100})) == ([], "Solana ne répond plus")
    assert ecouter(Solana(), .5) == ([], None)          # tout va bien : c'est nous qui arrêtons


def test_reponse_aux_coucous(monkeypatch):
    """Rien à annoncer, mais Solana répond aux « coucou » : la ligne reste ouverte."""
    monkeypatch.setattr(avis, "PING", 0.05)
    monkeypatch.setattr(avis, "SILENCE", 0.2)

    class Poli(Solana):
        async def lire(self, lecture):
            code, contenu = await super().lire(lecture)
            if code == 9:
                self.ecriture.write(trame(contenu, 10))
            return code, contenu

        async def repondre(self, lecture, ecriture):
            self.ecriture = ecriture
            await super().repondre(lecture, ecriture)
    s = Poli()
    assert ecouter(s, .8) == ([], None) and len([1 for code, _ in s.recus if code == 9]) > 5
