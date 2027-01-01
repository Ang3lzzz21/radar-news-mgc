"""Carnet du marché : ce que le bot aurait gagné à copier chaque achat de chaque wallet, sur tout pump.fun.

C'est un programme à part, qui laisse toujours la place au bot. Un service gratuit lui envoie les échanges de tous les
coins, avec quelques minutes de retard. Chaque achat est « copié » quatre secondes plus tard, au prix du moment, puis
revendu avec les règles du bot. Plusieurs fois par heure, il en tire la liste des personnes dont les sept derniers jours
sont presque impossibles à expliquer par la chance, et `preuves.py` les copie en direct, avec de l'argent fictif.

Ces personnes changent souvent de wallet. Pour les reconnaître, on cherche qui a payé chacun : le même service le dit, si
c'était dans l'heure qui précède, et `preuves.py` le demande à Solana pour les autres wallets actifs."""
import bisect
import fcntl
import hashlib
import heapq
import json
import lzma
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import zlib
from array import array
from pathlib import Path

DOSSIER = Path(__file__).parent
DEPART = DOSSIER / "listes" / "carnet.xz"  # la dernière semaine, lue d'avance dans les archives de Solana

SOL = "So11111111111111111111111111111111111111112"
DOLLAR = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
MONNAIES = {SOL, DOLLAR, "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
            "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB"}
LANCEMENT = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"  # pump.fun, où les coins naissent
GRAND = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"      # PumpSwap, le grand marché où ils passent à 411 SOL
COURBE, BASSIN = 1, 2    # le marché d'un coin

SERVICE = "https://portal.sqd.dev/datasets/solana-mainnet"
ECHANGE = "0xe445a52e51cb9a1d"  # ce que ces deux programmes ajoutent à chaque échange
NAISSANCE = "0x181ec828051c0777", "0xd6904cec5f8b31b4"  # les deux façons de créer un coin
SYSTEME, VIREMENT = "1" * 32, "0x02000000"  # le programme qui envoie des SOL d'un compte à un autre
DEBIT = 100_000          # octets par seconde, au plus : ce que ce service accorde
PAUSE = 60               # secondes entre deux lectures, quand on est à jour
LECTURE = 1500           # blocs lus à la fois, au plus

# Durées en blocs : il y en a 4,6 par seconde.
JOUR = 399_076
TROIS_H = 49_885
RETARD = 18              # entre l'achat du trader et le nôtre (quatre secondes)
REGARD = 70              # le bot regarde ses positions toutes les quinze secondes
JEUNE = 4157             # pas de copie sur le grand marché avant un quart d'heure
SEMAINE = 7 * JOUR
OUBLI = TROIS_H // 3     # un coin sans copie en cours, ni échange depuis une heure, est oublié
AVANT = 12_500           # on cherche qui a payé un nouveau wallet dans les trois derniers quarts d'heure
PERDU = 10_000           # trop de retard sur le marché (36 minutes) : le service ne donne vite que la dernière heure

OFFRE = 10 ** 15         # unités d'un coin : un milliard, à six décimales
VIRTUELS = 73 * 10 ** 12  # unités que la courbe compte en plus de celles qu'elle a
CONSTANTE = 30 * 1073 * 10 ** 12  # SOL fois unités : le produit des deux côtés de la courbe ne change jamais
INVISIBLE = 17.584       # SOL que le grand marché compte en plus des siens, pour les coins récents : le prix en dépend

ENTREE = 0.08            # SOL : un achat plus petit n'est pas copié
HAUSSE = 1.15            # prix déjà trop haut quand on arrive : pas de copie
LIQUIDITE = 25, 1500     # SOL dans le marché du coin
CAP = 1650               # SOL : valeur du coin entier (100 000 dollars)
COUT = 0.97 / 1.03       # ce qui reste après un achat et une vente…
RABAIS = 0.03            # … moins trois points : c'est ce que les vrais ordres ont montré
VENTE_MIN, RESTE_MIN, GAIN_MAX = 0.25, 0.20, 3  # les règles du bot (copieur.py)

NOTE_MIN, COPIES_MIN = 2.5, 10  # pour être une bonne personne : t de Student prudent, et coins copiés en sept jours
NOTE_SEUL = 3            # et si on ne lui connaît qu'un wallet : la chance y est plus fréquente que chez une équipe
COPIES_MAX = 700         # au-delà, c'est un robot
WALLETS_MAX = 200        # et là, une plateforme : une équipe qui vide chaque wallet dans le suivant en a parfois cent par semaine
PAYES_MAX = 25           # là aussi : elle paie ses clients
LISTE = 1200             # secondes entre deux listes, au plus
LIER = 600               # secondes entre deux recherches de ceux qui viennent de payer les nouveaux wallets…
COMPTES, NIVEAUX = 2000, 2  # … pour tant de wallets par question, au plus ; puis on cherche qui a payé ces payeurs
ENVOI = 0.05             # SOL : un plus petit virement ne dit pas à qui est un wallet
LIER_MIN = 5             # copies en sept jours à partir desquelles le bot cherche lui-même qui a payé ce wallet
A_CHERCHER = 2000        # wallets que le bot cherche à relier, au plus : les plus actifs d'abord
PRETS = 20               # wallets qu'une bonne personne n'a pas encore utilisés, au plus : on les surveille aussi


# ---------------------------------------------------------------- adresses

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
RANG = {lettre: i for i, lettre in enumerate(ALPHABET)}
P = 2 ** 255 - 19
D = -121665 * pow(121666, P - 2, P) % P


def octets(adresse):
    n = 0
    for lettre in adresse:
        n = n * 58 + RANG[lettre]
    return n.to_bytes(32, "big")


def adresse(brut):
    n, texte = int.from_bytes(brut, "big"), ""
    while n:
        n, r = divmod(n, 58)
        texte = ALPHABET[r] + texte
    return "1" * (len(brut) - len(brut.lstrip(b"\0"))) + texte


def cle(texte):
    """Huit octets suffisent pour reconnaître une adresse. SQLite ne veut que des entiers signés."""
    return int.from_bytes(octets(texte)[:8], "little", signed=True)


def sur_courbe(brut):
    """Un compte dont personne n'a la clé n'est pas un point de cette courbe."""
    y = int.from_bytes(brut, "little") & ((1 << 255) - 1)
    if y >= P:
        return False
    x2 = (y * y - 1) * (D * y * y + 1) % P  # c'est une fraction : la multiplication dit aussi si c'est un carré
    return x2 == 0 or pow(x2, (P - 1) // 2, P) == 1


def compte(programme, *graines):
    """L'adresse du compte que ce programme a créé avec ces graines."""
    for bosse in range(255, -1, -1):
        brut = hashlib.sha256(b"".join(graines) + bytes([bosse]) + octets(programme) + b"ProgramDerivedAddress").digest()
        if not sur_courbe(brut):
            return adresse(brut)


def courbe(mint):
    return compte(LANCEMENT, b"bonding-curve", octets(mint))


def bassin(mint):
    qui = octets(compte(LANCEMENT, b"pool-authority", octets(mint)))
    return compte(GRAND, b"pool", b"\0\0", qui, octets(mint), octets(SOL))


# ---------------------------------------------------------------- échanges

def par_transaction(lignes):
    """Les soldes de tokens d'un bloc, rangés : une liste de {token : {propriétaire : [avant, après]}}."""
    rangees = {}
    for s in lignes:
        qui, token = s["postOwner"] or s["preOwner"], s["postMint"] or s["preMint"]
        x = rangees.setdefault(s["transactionIndex"], {}).setdefault(token, {}).setdefault(qui, [0, 0])
        x[0] += int(s["preAmount"] or 0)
        x[1] += int(s["postAmount"] or 0)
    return [rangees[i] for i in sorted(rangees)]


def lire_marche(tx, mint, sa_courbe, son_bassin):
    """(marché, prix, SOL dans le marché, SOL échangés, unités entrées dans le marché, son compte, réserve invisible) après
    cette transaction, ou None si ce n'est pas un échange. `son_bassin` est une fonction : on ne cherche cette adresse que
    s'il la faut."""
    soldes = tx[mint]
    if x := soldes.get(sa_courbe):
        if any(sa_courbe in tx.get(monnaie, ()) for monnaie in MONNAIES):
            return None  # un coin qu'on paie en dollars : son prix ne se calcule pas pareil
        avant, apres = (x[0] or OFFRE) + VIRTUELS, x[1] + VIRTUELS
        liquidite = CONSTANTE / apres
        return COURBE, liquidite / apres, liquidite, abs(liquidite - CONSTANTE / avant), apres - avant, sa_courbe, None
    son_bassin = son_bassin()
    x, y = soldes.get(son_bassin), tx.get(SOL, {}).get(son_bassin)
    if not x or not y or not x[1] or not y[1] or (x[1] - x[0]) * (y[1] - y[0]) >= 0:
        return None
    # Là aussi, le produit des deux côtés ne change presque pas. Donc l'échange lui-même montre la réserve invisible.
    invisible = (y[1] * x[1] - y[0] * x[0]) / (x[0] - x[1]) / 1e9
    return BASSIN, y[1] / 1e9 / x[1], y[1] / 1e9, abs(y[1] - y[0]) / 1e9, x[1] - x[0], son_bassin, invisible


class Coin:
    __slots__ = "courbe", "bassin", "ne", "createurs", "prix", "vu", "tenus", "seuil", "avis"

    def __init__(self, mint, bloc):
        self.courbe, self.bassin, self.ne, self.createurs = courbe(mint), None, 0, ()
        self.prix, self.vu, self.tenus, self.seuil = 0.0, bloc, {}, float("inf")
        self.avis = 0  # positif : les derniers échanges montrent une réserve invisible


class Copie:
    __slots__ = "mint", "debut", "prix", "achat", "part", "groupe", "reste", "recu", "fini", "regard", "solde"

    def __init__(self, mint, debut, prix):
        self.mint, self.debut, self.prix = mint, debut, prix
        self.achat = self.recu = 0.0
        self.part = self.groupe = self.reste = 1.0  # ce que le trader garde, dont depuis notre dernière vente, et nous
        self.fini, self.regard, self.solde = False, 0, 0  # le solde du trader après son dernier échange


class Carnet:
    """Les copies en cours sont en mémoire. Dès que leur résultat est connu, elles vont dans un fichier."""

    def __init__(self, fichier=":memory:"):
        self.b = sqlite3.connect(fichier)
        self.b.executescript(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-8000;"
            "CREATE TABLE IF NOT EXISTS copies (wallet INT, coin INT, debut INT, fin INT, gain REAL,"
            " PRIMARY KEY (wallet, coin)) WITHOUT ROWID;"
            "CREATE TABLE IF NOT EXISTS adresses (cle INTEGER PRIMARY KEY, adresse TEXT);"
            # Les comptes dont on sait qui les a payés, ou dont on sait que ça ne nous apprendra rien : payeur zéro.
            "CREATE TABLE IF NOT EXISTS liens (cle INT, payeur INT, quand INT, PRIMARY KEY (cle, payeur)) WITHOUT ROWID;"
            "CREATE TABLE IF NOT EXISTS plateformes (cle INTEGER PRIMARY KEY);"
            "CREATE TABLE IF NOT EXISTS notes (nom TEXT PRIMARY KEY, valeur);"
            # Les coins où un robot de la plateforme fausse les prix, et leur naissance. On ne les note pas.
            "CREATE TABLE IF NOT EXISTS mayhem (coin TEXT PRIMARY KEY, ne INT);")
        self.coins, self.file, self.n, self.lignes = {}, [], 0, []
        self.nouveaux = {}  # wallets qui viennent d'acheter, et dont on n'a pas encore cherché qui les a payés
        self.mayhem = {mint for mint, in self.b.execute("SELECT coin FROM mayhem")}
        self.bloc = self.lire("bloc", 0)

    def lire(self, nom, defaut=None):
        r = self.b.execute("SELECT valeur FROM notes WHERE nom=?", (nom,)).fetchone()
        return r[0] if r else defaut

    def noter(self, nom, valeur):
        self.b.execute("INSERT OR REPLACE INTO notes VALUES (?,?)", (nom, valeur))

    # ------------------------------------------------ le marché avance

    def plus_tard(self, bloc, quoi, *x):
        self.n += 1
        heapq.heappush(self.file, (bloc, self.n, quoi, x))

    def avancer(self, bloc):
        """Tout ce qui devait se passer avant ce bloc."""
        while self.file and self.file[0][0] < bloc:
            quand, _, quoi, x = heapq.heappop(self.file)
            quoi(quand, *x)
        self.bloc = bloc

    def naissance(self, bloc, mint, createurs, mayhem):
        if mayhem:
            self.mayhem.add(mint)
            self.b.execute("INSERT OR IGNORE INTO mayhem VALUES (?,?)", (mint, bloc))
            self.coins.pop(mint, None)
        else:
            c = self.coins[mint] = Coin(mint, bloc)
            c.ne, c.createurs = bloc, createurs

    def transaction(self, bloc, tx):
        for mint, soldes in tx.items():
            if mint in MONNAIES or mint in self.mayhem:
                continue
            c = self.coins.get(mint) or self.coins.setdefault(mint, Coin(mint, bloc))
            c.vu = bloc
            if not (marche := lire_marche(tx, mint, c.courbe, lambda: self.son_bassin(mint, c))):
                continue
            quel, prix, liquidite, sol, ecart, lui, invisible = marche
            if quel == BASSIN:
                c.avis = max(-5, min(5, c.avis + (1 if invisible > INVISIBLE / 2 else -1)))
                if c.avis > 0:
                    prix *= 1 + INVISIBLE / liquidite
            c.prix = prix
            if prix >= c.seuil:
                self.haut(bloc, c)
            copiable = (LIQUIDITE[0] <= liquidite <= LIQUIDITE[1] and prix * OFFRE <= CAP
                        and not (quel == BASSIN and bloc - c.ne < JEUNE))
            for qui, (avant, apres) in soldes.items():
                if qui != lui and (apres - avant) * ecart < 0:
                    self.echange(bloc, mint, c, qui, avant, apres, sol * min(1, (apres - avant) / -ecart), copiable)

    def son_bassin(self, mint, c):
        c.bassin = c.bassin or bassin(mint)
        return c.bassin

    def echange(self, bloc, mint, c, qui, avant, apres, sol, copiable):
        p = c.tenus.get(qui)
        if p and avant < 0.98 * p.solde:  # il en a envoyé à un autre wallet : pour le bot aussi, c'est une vente
            p = self.il_vend(bloc, c, qui, p, 1 - avant / p.solde)
        if apres > avant:
            # Il en avait déjà ? Ce n'est pas un premier achat : la copie en cours continue, s'il y en a une.
            if not p and avant <= (apres - avant) / 2 and sol >= ENTREE and copiable and qui not in c.createurs:
                p = c.tenus[qui] = Copie(mint, bloc, c.prix)
                self.nouveaux[qui] = True
                self.plus_tard(bloc + RETARD, self.acheter, c, qui, p)
        elif p:
            p = self.il_vend(bloc, c, qui, p, 1 - apres / avant)
        if p:
            p.solde = apres

    def il_vend(self, bloc, c, qui, p, vendu):
        """Rend la copie, s'il lui reste des coins."""
        p.part *= 1 - vendu
        self.plus_tard(bloc + RETARD, self.vendre, c, qui, p, vendu)
        if p.part >= 0.02:
            return p
        del c.tenus[qui]

    # ------------------------------------------------ ce qu'aurait fait le bot

    def acheter(self, bloc, c, qui, p):
        if c.prix / p.prix > HAUSSE:
            p.fini = True
            if c.tenus.get(qui) is p:
                del c.tenus[qui]
            return
        p.achat = c.prix
        c.seuil = min(c.seuil, GAIN_MAX * p.achat / COUT)

    def valeur(self, c, p):
        """D'une copie entière, en nombre de mises."""
        return min(GAIN_MAX, c.prix / p.achat * COUT)

    def vendre(self, bloc, c, qui, p, vendu):
        if p.fini or not p.achat:
            return
        p.groupe *= 1 - vendu
        if 1 - p.groupe < VENTE_MIN:
            return
        if p.reste * p.groupe < RESTE_MIN:
            self.finir(bloc, qui, p, p.recu + p.reste * self.valeur(c, p))
        else:
            p.recu += p.reste * (1 - p.groupe) * self.valeur(c, p)
            p.reste *= p.groupe
            p.groupe = 1.0

    def haut(self, bloc, c):
        """Une copie de ce coin vaut trois fois sa mise : le bot le verra à son prochain regard."""
        c.seuil = float("inf")
        for qui, p in c.tenus.items():
            if p.achat and not p.fini:
                seuil = GAIN_MAX * p.achat / COUT
                if c.prix >= seuil:
                    debut = p.debut + RETARD
                    quand = debut - (debut - bloc) // REGARD * REGARD
                    if quand > p.regard:
                        p.regard = quand
                        self.plus_tard(quand, self.regarder, c, qui, p)
                c.seuil = min(c.seuil, seuil)

    def regarder(self, bloc, c, qui, p):
        if not p.fini and c.prix / p.achat * COUT >= GAIN_MAX:
            self.plus_tard(bloc + RETARD // 2, self.prendre, c, qui, p)

    def prendre(self, bloc, c, qui, p):
        if not p.fini:
            self.finir(bloc, qui, p, p.recu + p.reste * c.prix / p.achat * COUT)

    def finir(self, bloc, qui, p, recu):
        p.fini = True
        self.lignes.append((qui, p.mint, p.debut, bloc, min(recu - 1, 2) + RABAIS))

    def oublier(self):
        """Pas revendu au bout de trois heures ? On compte ce que vaut le coin à ce moment-là. Attendre la suite ne trouve pas
        de meilleurs traders, et prendrait trop de mémoire."""
        for mint, c in list(self.coins.items()):
            for qui, p in list(c.tenus.items()):
                if self.bloc - p.debut > TROIS_H:
                    if not p.fini and p.achat:
                        self.finir(self.bloc, qui, p, p.recu + p.reste * self.valeur(c, p))
                    del c.tenus[qui]
            if not c.tenus and self.bloc - c.vu > OUBLI:
                del self.coins[mint]

    def ecrire(self):
        lignes = [(cle(qui), qui, cle(mint), debut, fin, gain) for qui, mint, debut, fin, gain in self.lignes]
        self.b.executemany("INSERT OR IGNORE INTO adresses VALUES (?,?)", [x[:2] for x in lignes])
        # Seul son premier achat de chaque coin compte.
        self.b.executemany("INSERT OR IGNORE INTO copies VALUES (?,?,?,?,?)", [(x[0], *x[2:]) for x in lignes])
        self.noter("bloc", self.bloc)
        self.b.commit()
        self.lignes.clear()

    # ------------------------------------------------ les bonnes personnes

    def nettoyer(self):
        """Oublie ce qui a plus d'une semaine, et les liens d'il y a plus de deux."""
        self.b.execute("DELETE FROM copies WHERE debut < ?", (self.bloc - SEMAINE,))
        self.b.execute("DELETE FROM liens WHERE quand < ?", (self.bloc - 2 * SEMAINE,))
        self.b.execute("DELETE FROM mayhem WHERE ne < ?", (self.bloc - 2 * JOUR,))
        self.mayhem = {mint for mint, in self.b.execute("SELECT coin FROM mayhem")}
        self.b.execute("DELETE FROM adresses WHERE cle NOT IN (SELECT wallet FROM copies UNION SELECT cle FROM liens"
                       " UNION SELECT payeur FROM liens)")

    def apprendre(self, debuts):
        """Des lignes (compte, le premier qui l'a payé ou rien, depuis quand il sert). Une date négative veut dire que ce
        compte est un guichet : il paie des gens qui n'ont rien à voir."""
        self.b.executemany("INSERT OR IGNORE INTO adresses VALUES (?,?)", [
            (cle(x), x) for ligne in debuts for x in ligne[:2] if x])
        self.b.executemany("INSERT OR IGNORE INTO plateformes VALUES (?)", [(cle(x),) for x, _, date in debuts if date < 0])
        self.b.executemany("INSERT OR IGNORE INTO liens VALUES (?,?,?)", [
            (cle(x), cle(qui) if qui else 0, self.bloc) for x, qui, _ in debuts])

    def inconnus(self, comptes):
        """Ceux dont on n'a pas encore cherché qui les a payés. Un wallet qui achetait déjà plus tôt a eu sa chance."""
        return [x for x in comptes if not self.b.execute(
            "SELECT 1 FROM liens WHERE cle = :x UNION ALL SELECT 1 FROM plateformes WHERE cle = :x"
            " UNION ALL SELECT 1 FROM copies WHERE wallet = :x AND debut < :avant",
            {"x": cle(x), "avant": self.bloc - AVANT}).fetchone()]

    def personnes(self):
        """À qui est chaque compte. Deux wallets payés par le même compte sont à la même personne, sauf si ce compte en paie
        beaucoup : c'est alors une plateforme."""
        self.b.executescript("CREATE TEMP TABLE IF NOT EXISTS utiles (cle INT, payeur INT); DELETE FROM utiles;")
        self.b.execute(
            "INSERT INTO utiles SELECT cle, payeur FROM liens WHERE payeur != 0 AND payeur NOT IN (SELECT cle FROM plateformes)"
            " AND payeur NOT IN (SELECT payeur FROM liens GROUP BY payeur HAVING COUNT(*) > ?)", (PAYES_MAX,))
        personnes = Personnes(x for x, in self.b.execute("SELECT cle FROM utiles UNION SELECT payeur FROM utiles ORDER BY 1"))
        for compte, payeur in self.b.execute("SELECT cle, payeur FROM utiles"):
            personnes.unir(compte, payeur)
        return personnes

    def bons(self):
        """[(t, copies, gain moyen, ses wallets)], de la meilleure preuve à la moins bonne, puis les wallets actifs dont on
        ne sait pas encore qui les a payés. Le bot les cherche tous, qu'ils gagnent ou qu'ils perdent : en ne cherchant que
        les gagnants, une ferme de mille wallets aurait l'air d'une petite équipe qui gagne toujours."""
        self.nettoyer()
        qui, bons = self.personnes(), {}
        wallets, copies = (array("i", bytes(4 * len(qui.comptes))) for _ in range(2))  # de chaque personne
        for w, n, s, q in self.b.execute("SELECT wallet, COUNT(*), SUM(gain), SUM(gain * gain) FROM copies GROUP BY wallet"):
            if (p := qui.chef(w)) is not None:
                wallets[p] += 1
                copies[p] += n
            elif COPIES_MIN <= n <= COPIES_MAX and note(n, s, q) >= NOTE_SEUL:
                bons[-1, w] = [w]
        for w, in self.b.execute("SELECT DISTINCT wallet FROM copies"):
            if (p := qui.chef(w)) is not None and copies[p] >= COPIES_MIN and wallets[p] <= WALLETS_MAX:
                bons.setdefault((p, 0), []).append(w)
        for personne, siens in [*bons.items()]:
            if bon := self.juger(siens):
                bons[personne] = bon
            else:
                del bons[personne]
        prets = {personne: [] for personne in bons}
        for i, x in enumerate(qui.comptes):  # ses autres comptes : le prochain wallet y est peut-être
            if (qui.racine(i), 0) in prets:
                prets[qui.racine(i), 0] += self.b.execute(
                    "SELECT MAX(quand), adresse FROM liens JOIN adresses USING (cle) WHERE cle = ? AND payeur != 0"
                    " AND cle NOT IN (SELECT wallet FROM copies WHERE wallet = ?) GROUP BY cle", (x, x)).fetchall()
        for personne, comptes in prets.items():
            bons[personne][3].extend(x for _, x in sorted(comptes, reverse=True)[:PRETS])
        return sorted(bons.values(), key=lambda x: -x[0]), [x for x, in self.b.execute(
            "SELECT (SELECT adresse FROM adresses WHERE cle = wallet) FROM copies WHERE wallet NOT IN (SELECT cle FROM liens)"
            " GROUP BY wallet HAVING COUNT(*) BETWEEN ? AND ? ORDER BY COUNT(*) DESC LIMIT ?",
            (LIER_MIN, COPIES_MAX, A_CHERCHER))]

    def juger(self, wallets):
        """Le résultat de cette personne, si sa preuve est assez bonne. Sur un même coin, seul son premier achat compte."""
        trous = ",".join("?" * len(wallets))
        premiers, derniers = {}, {}
        for w, coin, debut, gain in self.b.execute(
                f"SELECT wallet, coin, debut, gain FROM copies WHERE wallet IN ({trous}) ORDER BY debut", wallets):
            premiers.setdefault(coin, gain)
            derniers[w] = debut
        n, s, q = len(premiers), sum(premiers.values()), sum(g * g for g in premiers.values())
        if COPIES_MIN <= n <= COPIES_MAX and note(n, s, q) >= (NOTE_MIN if len(wallets) > 1 else NOTE_SEUL):
            noms = dict(self.b.execute(f"SELECT cle, adresse FROM adresses WHERE cle IN ({trous})", wallets))
            return round(note(n, s, q), 2), n, round(s / n, 3), [
                noms[w] for w in sorted(derniers, key=lambda w: -derniers[w])]  # le plus récent d'abord

    def commencer(self, fichier=DEPART):
        """Reprend la semaine lue d'avance dans les archives, si on ne l'a pas déjà. Les comptes dont on n'a pas les copies n'y
        ont que leur clé."""
        if not fichier.exists() or self.lire("depart") == fichier.stat().st_size:
            return
        depart = json.loads(lzma.decompress(fichier.read_bytes()))
        self.bloc = max(self.bloc, depart["bloc"])
        wallets, coins = depart["wallets"], depart["coins"]
        cles = [cle(w) for w in wallets]
        self.b.executemany("INSERT OR IGNORE INTO adresses VALUES (?,?)", zip(cles, wallets))
        self.b.executescript("DELETE FROM liens; DELETE FROM plateformes;")
        for personne in depart["personnes"]:  # le rang d'un de ces wallets, ou une clé
            comptes = [cles[x] if 0 <= x < len(cles) else x for x in personne]
            self.b.executemany("INSERT OR IGNORE INTO liens VALUES (?,?,?)", [
                (x, avant, self.bloc) for x, avant in zip(comptes, [0, *comptes])])  # une chaîne, d'un compte à l'autre
        self.b.executemany("INSERT OR IGNORE INTO plateformes VALUES (?)", [(x,) for x in depart["plateformes"]])
        self.b.executemany("INSERT OR IGNORE INTO copies VALUES (?,?,?,?,?)", [
            (cles[w], coins[m], debut, debut + duree, gain / 1000) for w, m, debut, duree, gain in depart["copies"]])
        self.noter("depart", fichier.stat().st_size)
        self.noter("bloc", self.bloc)
        self.b.commit()


class Personnes:
    """À qui est chaque compte. Il y en a des centaines de milliers : ces deux listes de nombres prennent dix fois moins de
    mémoire qu'un dictionnaire, et le serveur en a peu."""
    def __init__(self, comptes):
        self.comptes = array("q", comptes)  # du plus petit au plus grand
        self.chefs = array("i", range(len(self.comptes)))

    def place(self, compte):
        i = bisect.bisect_left(self.comptes, compte)
        return i if i < len(self.comptes) and self.comptes[i] == compte else None

    def racine(self, i):
        while self.chefs[i] != i:
            self.chefs[i] = i = self.chefs[self.chefs[i]]
        return i

    def chef(self, compte):
        """Un numéro par personne, ou rien si on ne sait pas."""
        i = self.place(compte)
        return None if i is None else self.racine(i)

    def unir(self, a, b):
        self.chefs[self.racine(self.place(a))] = self.racine(self.place(b))


def note(n, somme, carres):
    """À quel point ce résultat est difficile à expliquer par la chance : un t de Student, avec une petite réserve qui
    empêche quelques gains presque égaux d'avoir l'air d'une certitude."""
    moyenne = somme / n
    return moyenne * n ** 0.5 / (max(0, carres / n - moyenne ** 2) + 0.05) ** 0.5


def lire_debuts(dossier):
    """Le registre du bot : [(compte, le premier qui l'a payé ou rien, depuis quand il sert)]."""
    try:
        lignes = [ligne.split(" ") for ligne in (dossier / "debuts.txt").read_text(encoding="utf-8").splitlines()]
    except OSError:
        return []  # il n'a encore rien trouvé
    return [(x[0], x[1], int(x[2])) for x in lignes if len(x) == 3 and x[2].lstrip("-").isdigit()]


# ---------------------------------------------------------------- lecture du marché

class Panne(Exception):
    """Le service ne répond pas, ou demande d'attendre."""


class Service:
    """Une question à la fois, et jamais plus que le débit accordé."""

    def __init__(self):
        self.libre = 0.0  # heure à laquelle on pourra poser la question suivante

    def ouvrir(self, chemin, corps=None):
        time.sleep(max(0, self.libre - time.time()))
        self.libre = time.time() + 1
        try:
            return urllib.request.urlopen(urllib.request.Request(
                SERVICE + chemin, json.dumps(corps).encode() if corps else None,
                {"Content-Type": "application/json", "Accept-Encoding": "gzip", "User-Agent": "carnet/1.0"}), timeout=60)
        except urllib.error.HTTPError as e:
            try:
                attente = min(300, max(10, float(e.headers.get("retry-after") or 10)))
            except ValueError:
                attente = 10
            self.libre = time.time() + attente
            raise Panne(f"code {e.code}") from None
        except OSError as e:
            self.libre = time.time() + 10
            raise Panne(type(e).__name__) from None

    def tete(self):
        """Le dernier bloc que le service connaît."""
        try:
            with self.ouvrir("/finalized-head") as r:
                texte = r.read()
                return json.loads(zlib.decompress(texte, 47) if r.headers.get("Content-Encoding") == "gzip" else texte)["number"]
        except (OSError, ValueError, KeyError, TypeError, zlib.error) as e:
            raise Panne(type(e).__name__) from None

    def blocs(self, debut, fin, instructions, champs):
        """Les blocs qui contiennent ces instructions, un par un : tous ensemble, ils prendraient trop de mémoire. Le service
        s'arrête parfois avant la fin : on lui demande la suite."""
        while debut <= fin:
            recu, reste, dernier = 0, b"", debut - 1
            try:
                with self.ouvrir("/finalized-stream", {"type": "solana", "fromBlock": debut, "toBlock": fin,
                                                       "fields": {"block": {"number": True}, **champs},
                                                       "instructions": [instructions]}) as r:
                    plie = zlib.decompressobj(47) if r.headers.get("Content-Encoding") == "gzip" else None
                    while morceau := r.read(1 << 16):
                        recu += len(morceau)
                        *lignes, reste = (reste + (plie.decompress(morceau) if plie else morceau)).split(b"\n")
                        for ligne in lignes:
                            if ligne:
                                bloc = json.loads(ligne)
                                dernier = bloc["header"]["number"]
                                yield bloc
                    if reste:
                        bloc = json.loads(reste)
                        dernier = bloc["header"]["number"]
                        yield bloc
            except (OSError, ValueError, KeyError, zlib.error) as e:
                raise Panne(type(e).__name__) from None
            finally:
                self.libre = max(self.libre, time.time() + recu / DEBIT)
            if dernier < debut:
                return
            debut = dernier + 1

    def naissances(self, debut, fin):
        """[(bloc, coin, ses créateurs, mayhem)]"""
        trouvees = []
        for bloc in self.blocs(debut, fin, {"programId": [LANCEMENT], "d8": [*NAISSANCE], "isCommitted": True},
                               {"instruction": {"data": True, "accounts": True}}):
            trouvees += [(bloc["header"]["number"], *lire_naissance(i)) for i in bloc.get("instructions", ())]
        return trouvees

    def echanges(self, debut, fin):
        return self.blocs(debut, fin, {
            "programId": [LANCEMENT, GRAND], "d8": [ECHANGE], "isCommitted": True, "transactionTokenBalances": True},
            {"tokenBalance": dict.fromkeys((
                "transactionIndex", "preMint", "postMint", "preOwner", "postOwner", "preAmount", "postAmount"), True)})

    def payeurs(self, debut, fin, comptes):
        """{compte : le premier qui lui a envoyé des SOL entre ces deux blocs}. Si des tokens bougent aussi, c'est un échange,
        et pas quelqu'un qui remplit un de ses wallets."""
        trouves = {}
        for bloc in self.blocs(debut, fin, {
                "programId": [SYSTEME], "d4": [VIREMENT], "a1": comptes, "isCommitted": True, "transactionTokenBalances": True},
                {"instruction": dict.fromkeys(("transactionIndex", "accounts", "data"), True),
                 "tokenBalance": dict.fromkeys(("transactionIndex", "preAmount", "postAmount"), True)}):
            echanges = {x["transactionIndex"] for x in bloc.get("tokenBalances", ()) if x["preAmount"] != x["postAmount"]}
            for i in bloc.get("instructions", ()):
                qui, compte = i["accounts"][:2]
                if i["transactionIndex"] not in echanges and qui != compte and lire_virement(i["data"]) >= ENVOI:
                    trouves.setdefault(compte, qui)
        return trouves


def lire_virement(donnees):
    """Le nombre de SOL envoyés par cette instruction."""
    return int.from_bytes(depuis_b58(donnees)[4:12], "little") / 1e9


def lire_naissance(instruction):
    """(coin, ses créateurs, mayhem). La deuxième façon de créer un coin range ses comptes autrement, et dit s'il est
    « mayhem »."""
    donnees, comptes = depuis_b58(instruction["data"]), instruction["accounts"]
    nouvelle = donnees[:8].hex() == NAISSANCE[1][2:]
    i = 8
    for _ in range(3):  # nom, symbole, image
        i += 4 + int.from_bytes(donnees[i:i + 4], "little")
    return (comptes[0], {adresse(donnees[i:i + 32]), comptes[5 if nouvelle else 7]},
            nouvelle and donnees[i + 32:i + 33] == b"\1")


def depuis_b58(texte):
    if texte.startswith("0x"):
        return bytes.fromhex(texte[2:])
    n = 0
    for lettre in texte:
        n = n * 58 + RANG[lettre]
    return b"\0" * (len(texte) - len(texte.lstrip("1"))) + n.to_bytes((n.bit_length() + 7) // 8, "big")


# ---------------------------------------------------------------- le programme

class Programme:
    def __init__(self, dossier):
        self.dossier, self.service, self.carnet = dossier, Service(), Carnet(dossier / "carnet.db")
        self.version, self.parent = empreinte(), os.getppid()
        self.liste = self.liens = 0  # heures de la dernière liste, et de la dernière recherche des payeurs

    def tour(self):
        """Lit la suite du marché. Vrai s'il en reste à lire."""
        carnet, tete = self.carnet, self.service.tete()
        if tete - carnet.bloc > PERDU:  # premier démarrage, ou longue panne : on laisse un trou
            carnet.coins.clear()
            carnet.file.clear()
            carnet.bloc = tete - PERDU // 2
        fin = min(tete, carnet.bloc + LECTURE)
        # Au démarrage, les coins nés un peu avant aussi.
        depuis = carnet.bloc + 1 if carnet.coins else carnet.bloc - PERDU // 3
        naissances = self.service.naissances(depuis, fin)[::-1]
        try:
            for bloc in self.service.echanges(carnet.bloc + 1, fin):
                carnet.avancer(bloc["header"]["number"])
                while naissances and naissances[-1][0] <= carnet.bloc:
                    carnet.naissance(*naissances.pop())
                for tx in par_transaction(bloc.get("tokenBalances", ())):
                    carnet.transaction(carnet.bloc, tx)
            carnet.avancer(max(carnet.bloc, fin))
        finally:
            carnet.oublier()
            carnet.ecrire()
        return fin < tete

    def relier(self):
        """Qui vient de payer les wallets qu'on voit pour la première fois ? Et qui avait payé ceux-là ? On cherche pour tous,
        qu'ils gagnent ou qu'ils perdent. Beaucoup d'équipes ne se servent de chaque wallet qu'une fois ou deux, et le
        remplissent juste avant : une question toutes les dix minutes suffit pour les reconnaître."""
        if time.time() - self.liens < LIER:
            return
        self.liens = time.time()
        carnet, comptes = self.carnet, [*self.carnet.nouveaux]
        for _ in range(NIVEAUX):
            if comptes := carnet.inconnus(comptes)[-COMPTES:]:
                trouves = self.service.payeurs(carnet.bloc - AVANT, carnet.bloc, comptes)
                carnet.apprendre([(compte, qui, 1) for compte, qui in trouves.items()])
                comptes = [*{*trouves.values()}]
        carnet.nouveaux.clear()
        carnet.ecrire()
        self.liste = 0  # une bonne personne a peut-être un wallet de plus : le bot doit le savoir tout de suite

    def donner(self):
        """Écrit la liste pour le bot."""
        if time.time() - self.liste < LISTE:
            return
        self.carnet.apprendre(lire_debuts(self.dossier))
        bons, a_chercher = self.carnet.bons()
        self.carnet.ecrire()
        fichier = self.dossier / "bons.json"
        tmp = fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps({"heure": time.time(), "bloc": self.carnet.bloc, "personnes": bons,
                                   "a_chercher": a_chercher}), encoding="utf-8")
        tmp.replace(fichier)
        self.liste = time.time()
        print(f"Carnet : {len(bons)} bonnes personnes, bloc {self.carnet.bloc}, {len(self.carnet.coins)} coins suivis",
              flush=True)

    def tourner(self):
        self.carnet.commencer()
        panne = 0
        while os.getppid() == self.parent:  # sinon, le bot s'est arrêté
            if empreinte() != self.version:
                os.execv(sys.executable, [sys.executable, "-u", *sys.argv])
            suite = False
            try:
                suite, panne = self.tour(), 0
                self.relier()
            except Panne as e:
                panne += 1
                if panne in (3, 30, 300):
                    print(f"Carnet : le service ne répond pas ({e})", flush=True)
            self.donner()
            time.sleep(1 if suite else PAUSE)


def empreinte():
    return Path(__file__).stat().st_mtime_ns, DEPART.stat().st_mtime_ns if DEPART.exists() else 0


def main():
    dossier = Path(sys.argv[1])
    verrou = open(dossier / "carnet.verrou", "w")
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # il y en a déjà un
    os.nice(19)
    try:  # si la mémoire manque, c'est lui que le système doit arrêter, pas le bot
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    try:
        Programme(dossier).tourner()
    except sqlite3.DatabaseError as e:  # fichier abîmé par un arrêt brutal, ou disque plein : on repart de zéro
        print(f"Carnet : {e}, je recommence", flush=True)
        for fichier in dossier.glob("carnet.db*"):
            fichier.unlink()


if __name__ == "__main__":
    main()
