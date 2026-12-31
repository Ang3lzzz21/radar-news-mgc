"""Ligne ouverte avec Solana : il prévient tout seul, dès qu'un wallet a fait quelque chose (WebSocket).

Rien à installer : le peu qu'il faut de ce protocole tient ici."""
import asyncio
import base64
import json
import os
import struct
import time
import urllib.parse

OUVERTURE = 15          # secondes pour ouvrir la ligne, puis pour que Solana accepte de suivre tous les wallets
PAUSE = 1               # secondes entre deux contrôles de la ligne
PING = 20               # secondes entre deux « tu es toujours là ? »
SILENCE = 50            # secondes sans rien entendre, pas même « oui » : la ligne est morte
TAILLE_MAX = 2 ** 24    # octets d'un message
TEXTE, SUITE, FIN, COUCOU, REPONSE = 1, 0, 8, 9, 10


def sans_token(journal):
    """Vrai si cette transaction n'a déplacé aucun token : ce n'est pas un trade."""
    return bool(journal) and not any("Program Token" in ligne or "truncated" in ligne for ligne in journal)


class Coupee(Exception):
    """La ligne s'est coupée, ou n'a pas pu s'ouvrir."""


class Ligne:
    def __init__(self, lecture, ecriture):
        self.lecture, self.ecriture = lecture, ecriture
        self.entendu = time.monotonic()
        self.suivis = {}  # {numéro donné par Solana: wallet}

    def envoyer(self, contenu, code=TEXTE):
        """Le protocole demande à celui qui appelle de brouiller ce qu'il envoie, avec une clé tirée au hasard."""
        n, cle = len(contenu), os.urandom(4)
        taille = (bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536
                  else b"\xff" + struct.pack(">Q", n))
        self.ecriture.write(bytes([128 | code]) + taille + cle + bytes(o ^ cle[i % 4] for i, o in enumerate(contenu)))

    async def recevoir(self):
        """Le prochain message, même s'il arrive en plusieurs morceaux."""
        message = b""
        while True:
            code, n = await self.lecture.readexactly(2)
            if n > 125:
                n = int.from_bytes(await self.lecture.readexactly({126: 2, 127: 8}.get(n, 0)), "big")
            if len(message) + n > TAILLE_MAX:
                raise Coupee("message trop long")
            contenu = await self.lecture.readexactly(n)
            self.entendu = time.monotonic()
            if code & 15 == FIN:
                raise Coupee(f"Solana a raccroché {contenu[2:60].decode('utf-8', 'replace')}".strip())
            if code & 15 == COUCOU:
                self.envoyer(contenu, REPONSE)
            elif code & 15 in (TEXTE, SUITE):
                message += contenu
                if code & 128:  # dernier morceau
                    return json.loads(message)

    async def suivre(self, wallets, recu):
        for i, wallet in enumerate(wallets):
            self.envoyer(json.dumps({"jsonrpc": "2.0", "id": i, "method": "logsSubscribe", "params": [
                {"mentions": [wallet]}, {"commitment": "confirmed"}]}).encode())
        while True:
            m = await self.recevoir()
            if "error" in m:
                raise Coupee(f"refus : {str(m['error'])[:80]}")
            if "result" in m:
                self.suivis[m["result"]] = wallets[m["id"]]
            elif m.get("method") == "logsNotification":
                resultat = m["params"]["result"]
                transaction = resultat["value"]
                wallet = self.suivis.get(m["params"]["subscription"])
                if wallet and not transaction["err"]:
                    recu(wallet, transaction["signature"], resultat["context"]["slot"],
                         sans_token(transaction.get("logs")))


async def ouvrir(url):
    u = urllib.parse.urlsplit(url)
    sur = u.scheme in ("https", "wss")
    # happy_eyeballs_delay : si une des adresses de Solana ne répond pas, on essaie tout de suite la suivante.
    lecture, ecriture = await asyncio.open_connection(u.hostname, u.port or (443 if sur else 80), ssl=sur or None,
                                                      happy_eyeballs_delay=0.5)
    try:
        cle = base64.b64encode(os.urandom(16)).decode()
        ecriture.write(f"GET {u.path or '/'}{'?' * bool(u.query)}{u.query} HTTP/1.1\r\nHost: {u.netloc}\r\n"
                       "Upgrade: websocket\r\nConnection: Upgrade\r\nUser-Agent: copieur/1.0\r\n"
                       f"Sec-WebSocket-Key: {cle}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        accueil = (await lecture.readuntil(b"\r\n\r\n")).split(b"\r\n")[0].decode("latin-1")
        if accueil.split()[1:2] != ["101"]:
            raise Coupee(f"réponse « {accueil[:60]} »")
    except BaseException:
        ecriture.close()
        raise
    return Ligne(lecture, ecriture)


async def ecouter(url, wallets, recu, continuer=lambda: True):
    """Appelle recu(wallet, signature, bloc, inutile) à chaque transaction réussie qui cite un de ces wallets, tant que
    continuer() est vrai. Lève Coupee dès que la ligne ne sert plus."""
    # Les messages d'erreur ne citent jamais l'adresse : elle peut contenir une clé.
    ligne = ecoute = None
    try:
        ligne = await asyncio.wait_for(ouvrir(url), OUVERTURE)
        ecoute = asyncio.ensure_future(ligne.suivre(list(wallets), recu))
        debut = ping = time.monotonic()
        while continuer():
            await asyncio.wait({ecoute}, timeout=PAUSE)
            if ecoute.done():
                await ecoute  # lève ce qui l'a arrêtée
            maintenant = time.monotonic()
            if maintenant - ligne.entendu > SILENCE or (
                    maintenant - debut > OUVERTURE and len(ligne.suivis) < len(wallets)):
                raise Coupee("Solana ne répond plus")
            if maintenant - ping > PING:
                ping = maintenant
                ligne.envoyer(b"", COUCOU)
    except (OSError, EOFError, ValueError, LookupError, TypeError, asyncio.LimitOverrunError) as e:
        raise Coupee(type(e).__name__) from None
    finally:
        if ecoute:
            ecoute.cancel()
        if ligne:
            ligne.ecriture.close()
