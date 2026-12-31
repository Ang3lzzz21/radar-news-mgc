"""Vrai argent : le wallet du bot, ses ordres et ses virements.

La clé est créée sur le serveur et n'en sort pas : aucun message ne la contient, et personne ne la
demande. Les signatures sont faites par openssl, présent sur tous les serveurs Ubuntu.
"""
import base64
import os
import struct
import subprocess
import tempfile
import time

import copieur as c

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SYSTEME = "11111111111111111111111111111111"
CALCUL = "ComputeBudget111111111111111111111111111111"
TOKENS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
MARGE_BLOCS = 40  # blocs (environ 15 s) attendus en plus avant de déclarer une transaction perdue


class ErreurOrdre(Exception):
    """L'ordre n'est pas passé, et ne passera plus : aucun argent n'a bougé, à part les frais."""


# ---------------------------------------------------------------- formats de Solana

def b58(octets):
    n, texte = int.from_bytes(octets, "big"), ""
    while n:
        n, r = divmod(n, 58)
        texte = ALPHABET[r] + texte
    return "1" * (len(octets) - len(octets.lstrip(b"\0"))) + texte


def de_b58(texte):
    """Les 32 octets d'une adresse. ValueError si elle est mal recopiée."""
    n = 0
    for lettre in texte:
        n = n * 58 + ALPHABET.index(lettre)
    if n >> 256 or b58(n.to_bytes(32, "big")) != texte:
        raise ValueError("adresse invalide")
    return n.to_bytes(32, "big")


def en_compact(n):
    """Longueur d'une liste, sept bits par octet."""
    sortie = bytearray()
    while n > 127:
        sortie.append(n & 127 | 128)
        n >>= 7
    return bytes(sortie + bytes([n]))


def compact(octets, i):
    """(longueur, position de la suite)"""
    n = decalage = 0
    while True:
        n |= (octets[i] & 127) << decalage
        i, decalage = i + 1, decalage + 7
        if octets[i - 1] < 128:
            return n, i


def message(payeur, instructions, bloc):
    """Message à signer. `instructions` : [(programme, [(compte, il signe, il change)], données)]"""
    droits = {payeur: (True, True)}
    for programme, comptes, _ in instructions:
        for compte, signe, change in comptes:
            s, e = droits.get(compte, (False, False))
            droits[compte] = (s or signe, e or change)
        droits.setdefault(programme, (False, False))
    # Ordre imposé : ceux qui signent d'abord, et parmi eux ceux qui changent d'abord.
    cles = sorted(droits, key=lambda k: (k != payeur, not droits[k][0], not droits[k][1]))
    signent = [k for k in cles if droits[k][0]]
    corps = bytes([len(signent), sum(not droits[k][1] for k in signent),
                   sum(droits[k] == (False, False) for k in cles)])
    corps += en_compact(len(cles)) + b"".join(map(de_b58, cles)) + de_b58(bloc)
    corps += en_compact(len(instructions))
    for programme, comptes, donnees in instructions:
        corps += (bytes([cles.index(programme)]) + en_compact(len(comptes))
                  + bytes(cles.index(compte) for compte, _, _ in comptes)
                  + en_compact(len(donnees)) + donnees)
    return corps


# ---------------------------------------------------------------- la clé

def openssl(*arguments):
    try:
        r = subprocess.run(["openssl", *arguments], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise c.ErreurApi(f"openssl : {type(e).__name__}") from None
    if r.returncode:
        raise c.ErreurApi("openssl refuse cette opération")  # sans détail : il citerait le fichier de la clé
    return r.stdout


class Wallet:
    """Un wallet qui n'appartient qu'au bot. Sa clé est dans un fichier que lui seul peut lire."""

    def __init__(self, fichier):
        self.fichier = fichier
        if not fichier.exists():
            self._creer()
        self.cle = openssl("pkey", "-in", str(fichier), "-pubout", "-outform", "DER")[-32:]
        self.adresse = b58(self.cle)

    def _creer(self):
        pem = openssl("genpkey", "-algorithm", "ed25519")
        self.fichier.parent.mkdir(exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with open(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(pem)
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, self.fichier)  # échoue s'il existe déjà : une clé n'est jamais remplacée
        tmp.unlink()

    def signer(self, octets):
        with tempfile.NamedTemporaryFile() as f:
            f.write(octets)
            f.flush()
            signature = openssl("pkeyutl", "-sign", "-inkey", str(self.fichier), "-rawin", "-in", f.name)
        if len(signature) != 64:
            raise c.ErreurApi("signature inattendue")
        return signature

    def cle_secrete(self):
        """La clé au format de Phantom. À n'afficher que sur l'écran du serveur."""
        return b58(openssl("pkey", "-in", str(self.fichier), "-outform", "DER")[-32:] + self.cle)


def signer_transaction(wallet, transaction):
    """Ajoute notre signature à la transaction préparée par Jupiter.
    Renvoie (transaction signée, son identifiant ou "" si un autre doit encore signer avant nous)."""
    brut = bytearray(base64.b64decode(transaction))
    nombre, debut = compact(brut, 0)
    corps = bytes(brut[debut + 64 * nombre:])
    version = corps[0] & 128
    if version and corps[0] != 128:
        raise ErreurOrdre("format de transaction inconnu")
    entete = 1 if version else 0
    _, cles = compact(corps, entete + 3)
    signataires = [corps[cles + 32 * k:cles + 32 * k + 32] for k in range(corps[entete])]
    if len(signataires) != nombre or wallet.cle not in signataires:
        raise ErreurOrdre("cette transaction n'est pas pour nous")
    rang = signataires.index(wallet.cle)
    brut[debut + 64 * rang:debut + 64 * rang + 64] = wallet.signer(corps)
    premiere = bytes(brut[debut:debut + 64])
    return base64.b64encode(brut).decode(), b58(premiere) if any(premiere) else ""


# ---------------------------------------------------------------- envoi et résultat

def issue(signature, dernier_bloc, ancien=False):
    """Attend le verdict de Solana : vrai si la transaction est passée, faux si elle ne passera plus.
    Insiste tant que Solana ne répond pas : deviner ferait acheter ou vendre deux fois.
    `ancien` : l'ordre date d'avant un arrêt du bot."""
    absences, reponse = 0, time.time()
    while True:
        try:
            # Solana a les résultats de la dernière minute sous la main. Pour les autres, il fouille ses archives.
            ancien = ancien or time.time() - reponse > 30
            statut = c.rpc("getSignatureStatuses", [signature], {"searchTransactionHistory": ancien},
                           delai=c.ARCHIVES if ancien else 10)["value"][0]
            if statut and statut.get("confirmationStatus") in ("confirmed", "finalized"):
                return not statut["err"]
            if not statut and c.rpc("getBlockHeight", {"commitment": "confirmed"}) > dernier_bloc + MARGE_BLOCS:
                absences += 1  # trois fois : un serveur en retard peut ne pas la connaître
                if absences >= 3:
                    return False
            if not ancien:
                reponse = time.time()
        except c.ErreurApi as e:
            print(f"Résultat de l'ordre {signature[:8]}… : {e}", flush=True)
            time.sleep(5)
        time.sleep(1.5)


def lire_passee(signature):
    """La transaction passée, lue sur la blockchain : elle seule dit ce qu'on a vraiment reçu."""
    while True:
        try:
            return c.lire_transaction(signature)
        except c.ErreurApi as e:
            print(e, flush=True)
            time.sleep(5)


def ecart(tx, adresse, mint=None):
    """Ce que cette transaction a changé pour nous : (lamports, unités du token)."""
    comptes, meta = tx["transaction"]["message"]["accountKeys"], tx["meta"]
    i = next((k for k, x in enumerate(comptes) if x["pubkey"] == adresse), None)
    lamports = meta["postBalances"][i] - meta["preBalances"][i] if i is not None else 0

    def solde(cle):
        return sum(int(b["uiTokenAmount"]["amount"]) for b in meta.get(cle) or []
                   if b.get("owner") == adresse and b["mint"] == mint)

    return lamports, solde("postTokenBalances") - solde("preTokenBalances")


def commander(wallet, entree, sortie, quantite, **options):
    """Demande à Jupiter un ordre prêt à signer. Rien n'est encore échangé."""
    ordre = c.jupiter("/swap/v2/order", inputMint=entree, outputMint=sortie, amount=int(quantite),
                      taker=wallet.adresse, **options)
    if not ordre.get("transaction") or not ordre.get("requestId"):
        raise c.ErreurApi(f"Jupiter : {ordre.get('errorMessage') or 'ordre vide'}")
    return ordre


def plafond(mise):
    """Option d'un ordre : des frais de réseau petits par rapport à la mise (en SOL), et jamais plus de
    0,002 SOL. Sans elle, Jupiter prend parfois 0,002 SOL même pour un tout petit ordre."""
    return {"priorityFeeLamports": int(min(2_000_000, c.FRAIS_MAX * mise * c.LAMPORTS - 10_000)),
            "broadcastFeeType": "maxCap"}


def commander_suivi(wallet, entree, sortie, quantite, **options):
    """Un ordre dont nous payons les frais : sa signature est connue d'avance, donc on peut toujours
    vérifier ce qu'il est devenu, même après une panne."""
    ordre = commander(wallet, entree, sortie, quantite, **options)
    if ordre.get("signatureFeePayer") not in (None, wallet.adresse):
        ordre = commander(wallet, entree, sortie, quantite, excludeRouters="jupiterz", **options)
    return ordre


def signer_ordre(wallet, ordre):
    """(transaction signée, signature, dernier bloc où elle peut encore passer). Rien n'est envoyé."""
    signee, signature = signer_transaction(wallet, ordre["transaction"])
    if not signature:
        raise ErreurOrdre("un autre wallet doit payer les frais de cet ordre")
    bloc = int(ordre.get("lastValidBlockHeight") or 0)
    return signee, signature, bloc or c.rpc("getBlockHeight", {"commitment": "confirmed"}) + 150


def passer_ordre(signee, demande, signature, bloc):
    """Envoie un ordre signé et attend son résultat. Vrai s'il est passé, faux s'il ne passera plus."""
    try:
        r = c.http_json("https://api.jup.ag/swap/v2/execute", delai=60,
                        corps={"signedTransaction": signee, "requestId": demande})
        if r.get("status") == "Success" and r.get("signature") == signature:
            return True
        print(f"Ordre refusé par Jupiter : {r.get('code')} {str(r.get('error'))[:120]}", flush=True)
    except c.ErreurApi as e:
        # Une panne ici ne dit rien de l'ordre : il est peut-être passé quand même.
        print(f"Envoi de l'ordre : {e}", flush=True)
        renvoyer(signee)
    return issue(signature, bloc)


def convertir_dollars(wallet):
    """Change en SOL les dollars (USDC) envoyés par l'utilisateur. Jupiter avance les frais si le wallet
    n'a pas encore de SOL. Rien à noter dans les comptes : les SOL arrivent comme un dépôt."""
    dollars = c.solde_token(wallet.adresse, c.USDC)
    if dollars < 300_000:  # moins de 0,30 $
        return
    try:
        ordre = commander(wallet, c.USDC, c.SOL, dollars)
        signee, _ = signer_transaction(wallet, ordre["transaction"])
        r = c.http_json("https://api.jup.ag/swap/v2/execute", delai=60,
                        corps={"signedTransaction": signee, "requestId": ordre["requestId"]})
        print(f"Dollars changés en SOL : {r.get('status')} {str(r.get('error') or '')[:100]}", flush=True)
    except (c.ErreurApi, ErreurOrdre) as e:
        print(f"Dollars non changés : {e}", flush=True)


def renvoyer(signee):
    """Envoie nous-mêmes une transaction signée. Sans danger si elle est déjà passée : elle est unique."""
    try:
        c.rpc("sendTransaction", signee, {"encoding": "base64", "skipPreflight": True, "maxRetries": 3})
    except c.ErreurApi as e:
        print(f"Renvoi : {e}", flush=True)


def envoyer(wallet, instructions):
    """Fait passer une transaction à nous (virement, fermeture de comptes). Renvoie sa signature."""
    recent = c.rpc("getLatestBlockhash", {"commitment": "confirmed"})["value"]
    corps = message(wallet.adresse, instructions, recent["blockhash"])
    signature = wallet.signer(corps)
    signee = base64.b64encode(b"\x01" + signature + corps).decode()
    try:
        c.rpc("sendTransaction", signee, {"encoding": "base64", "preflightCommitment": "confirmed", "maxRetries": 5})
    except c.ErreurApi as e:
        if "sendTransaction" in str(e):  # Solana l'a refusée avant de l'envoyer
            raise ErreurOrdre(str(e)) from None
        print(f"Envoi du virement : {e}", flush=True)  # panne : il est peut-être parti quand même
    if not issue(b58(signature), recent["lastValidBlockHeight"]):
        raise ErreurOrdre("Solana n'a pas pris le virement")
    return b58(signature)


def priorite(unites):
    """Un petit supplément (moins d'un millième de centime) pour passer même quand Solana est chargé."""
    return [(CALCUL, [], b"\x02" + struct.pack("<I", unites)), (CALCUL, [], b"\x03" + struct.pack("<Q", 50_000))]


def virement(wallet, destination, lamports):
    return [*priorite(1000), (SYSTEME, [(wallet.adresse, True, True), (destination, False, True)],
                              struct.pack("<IQ", 2, lamports))]


def virer(wallet, destination, lamports):
    return envoyer(wallet, virement(wallet, destination, lamports))


def tout_envoyer(wallet, destination, garder=0):
    """Vide le wallet vers `destination`, sauf `garder` SOL. Renvoie la signature."""
    solde = c.rpc("getBalance", wallet.adresse, {"commitment": "confirmed"})["value"]
    recent = c.rpc("getLatestBlockhash", {"commitment": "confirmed"})["value"]["blockhash"]
    # Solana refuse de laisser quelques poussières sur un compte : il faut connaître les frais au lamport près.
    corps = message(wallet.adresse, virement(wallet, destination, 1), recent)
    frais = c.rpc("getFeeForMessage", base64.b64encode(corps).decode(), {"commitment": "confirmed"})["value"]
    if not frais:
        raise c.ErreurApi("Solana ne donne pas le prix du virement")
    montant = solde - frais - int(garder * c.LAMPORTS)
    if montant <= 0:
        raise ErreurOrdre("il n'y a rien à envoyer")
    return virer(wallet, destination, montant)


def comptes_tokens(adresse):
    """[(compte, programme, token, quantité)] de tous les tokens de ce wallet."""
    liste = []
    for programme in TOKENS:
        for x in c.rpc("getTokenAccountsByOwner", adresse, {"programId": programme},
                       {"encoding": "jsonParsed", "commitment": "confirmed"})["value"]:
            i = x["account"]["data"]["parsed"]["info"]
            liste.append((x["pubkey"], programme, i["mint"], int(i["tokenAmount"]["amount"])))
    return liste


def fermer_vides(wallet):
    """Récupère la petite caution (environ 0,0008 SOL) bloquée dans chaque compte de token vide.
    Renvoie les signatures."""
    vides = [(compte, programme) for compte, programme, _, n in comptes_tokens(wallet.adresse) if not n]
    return [s for i in range(0, len(vides), 10) for s in fermer(wallet, vides[i:i + 10])]


def fermer(wallet, comptes):
    try:
        return [envoyer(wallet, priorite(12_000 * len(comptes)) + [
            (programme, [(compte, False, True), (wallet.adresse, False, True), (wallet.adresse, True, False)], b"\x09")
            for compte, programme in comptes])]
    except ErreurOrdre:
        # Un seul compte impossible à fermer bloque tout le lot : on le cherche, et on laisse celui-là.
        milieu = len(comptes) // 2
        return fermer(wallet, comptes[:milieu]) + fermer(wallet, comptes[milieu:]) if milieu else []
