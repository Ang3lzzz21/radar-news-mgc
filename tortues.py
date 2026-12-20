#!/usr/bin/env python3
"""Scanner des Tortues et du canal de régression

Surveille une liste d'actions (le S&P 500 et votre liste perso) et vous écrit sur
Telegram :
- quand une action casse son plus haut de 20 jours (système 1) ou de 55 jours
  (système 2), selon les règles des Tortues de Richard Dennis (1983) : signal
  d'achat, avec l'entrée, le stop et la sortie ;
- quand une action signalée touche sa sortie (plus bas de 10 ou 20 jours) ou
  son stop (2 N) ;
- quand une action touche la ligne −3 ou −4 de son canal de régression de 2500
  séances (le Std Dev Channel de leojez sur TradingView).

Lancé par GitHub Actions toutes les 30 minutes pendant la séance de New York.
Cours : Yahoo Finance (module yfinance).
"""

import csv
import datetime
import html
import json
import math
import os
import re
import sys
import time
import urllib.parse
from collections import Counter
from pathlib import Path

from radar import ErreurTelegram, envoyer, esc, probleme_secrets


# ======================================================================
# RÈGLES DES TORTUES
# ======================================================================

# Système 1 : cassure du plus haut de 20 jours, sortie sur le plus bas de 10 jours.
#   Une cassure est sautée si la précédente (achat ou vente) aurait été gagnante.
# Système 2 : cassure du plus haut de 55 jours, sortie sur le plus bas de 20 jours.
SYSTEMES = {
    1: {"entree": 20, "sortie": 10, "filtre": True},
    2: {"entree": 55, "sortie": 20, "filtre": False},
}
PERIODE_N = 20      # N : écart moyen d'une journée (ATR), lissé sur 20 jours
STOP_N = 2          # stop à 2 N de l'entrée
AJOUT_N = 0.5       # une unité de plus tous les ½ N, jusqu'à 4 unités
RISQUE_N = 0.01     # taille d'une unité : un mouvement de 1 N = 1 % du capital


# ======================================================================
# RÉGLAGES : variables GitHub (voir README)
# ======================================================================

def _capital(brut):
    t = re.sub(r"[\s$\u00a0\u202f]", "", brut or "")
    if re.fullmatch(r"\d+([.,]\d{1,2})?", t):
        return float(t.replace(",", "."))
    chiffres = re.sub(r"\D", "", t)
    return float(chiffres) if chiffres else 0.0


# Systèmes suivis : "1,2" (défaut), "2" (55 jours seulement) ou "1".
SYSTEMES_ACTIFS = sorted({int(c) for c in re.findall(r"[12]", os.environ.get("TORTUES_SYSTEMES") or "1,2")}) or [1, 2]
# "achat" (défaut) ; "les deux" pour recevoir aussi les ventes à découvert.
SENS_ACTIFS = (1, -1) if re.search(r"deux|tous|vente|short", os.environ.get("TORTUES_SENS") or "", re.I) else (1,)
# "sp500+perso" (défaut) ou "perso" pour ne suivre que listes/perso.txt.
UNIVERS = (os.environ.get("TORTUES_UNIVERS") or "sp500+perso").lower()
# Votre capital, pour la taille d'une unité. Facultatif.
CAPITAL = _capital(os.environ.get("CAPITAL"))


def _ecarts(brut):
    if brut is None or not brut.strip():
        return (3.0, 4.0)
    return tuple(sorted({float(x) for x in re.findall(r"\d+(?:\.\d+)?", brut)} - {0.0}))


# Canal de régression (Std Dev Channel) : longueur en séances, et lignes du bas en
# écarts-types sous la droite ("3,4" par défaut, "non" pour arrêter ces alertes).
CANAL_LONGUEUR = max(20, int(re.sub(r"\D", "", os.environ.get("CANAL_LONGUEUR") or "") or 2500))
CANAL_ECARTS = _ecarts(os.environ.get("CANAL_ECARTS"))

# Au-delà, les signaux d'un même passage sont résumés en une ligne.
SIGNAUX_DETAILLES = 25
# Séances rejouées pour les Tortues : un an après les 55 séances de mise en route.
SEANCES_TORTUES = 310

# ======================================================================

ICI = Path(__file__).resolve().parent
LISTE_SP500 = ICI / "listes" / "sp500.csv"
LISTE_PERSO = ICI / "listes" / "perso.txt"
ETAT = ICI / "etat" / "tortues.json"
SYMBOLE_RE = re.compile(r"[A-Z0-9][A-Z0-9.=-]{0,14}")


def lire_univers():
    """Symboles à analyser, avec leur nom quand on le connaît."""
    noms = {}
    if "sp500" in UNIVERS and LISTE_SP500.exists():
        with LISTE_SP500.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                noms[r["symbole"]] = r["nom"]
    if LISTE_PERSO.exists():
        for ligne in LISTE_PERSO.read_text(encoding="utf-8").splitlines():
            for s in re.split(r"[\s,;]+", ligne.split("#", 1)[0].upper()):
                if SYMBOLE_RE.fullmatch(s):
                    noms.setdefault(s, "")
    return noms


# ----------------------------------------------------------------------
# Cours
# ----------------------------------------------------------------------

def _barres(df):
    """Colonnes Open, High, Low, Close d'un tableau → liste des séances complètes."""
    barres = []
    for d, o, h, l, c in zip(df.index, df["Open"], df["High"], df["Low"], df["Close"]):
        try:
            o, h, l, c = float(o), float(h), float(l), float(c)
        except (TypeError, ValueError):
            continue
        if not (all(map(math.isfinite, (o, h, l, c))) and h >= l > 0):
            continue
        jour_ = d.strftime("%Y-%m-%d")
        if barres and barres[-1]["d"] == jour_:  # séance en cours livrée en double
            b = barres[-1]
            b.update(h=max(b["h"], h), l=min(b["l"], l), c=c)
        elif not barres or barres[-1]["d"] < jour_:
            barres.append({"d": jour_, "o": o, "h": h, "l": l, "c": c})
    return barres


def _colonnes(df, symbole):
    """Les colonnes d'un symbole dans le tableau de yfinance, quelle que soit sa forme."""
    cols = df.columns
    if getattr(cols, "nlevels", 1) == 1:
        return df
    for niveau in range(cols.nlevels):
        if symbole in cols.get_level_values(niveau):
            return df.xs(symbole, axis=1, level=niveau)
    raise KeyError(symbole)


def _telecharger(yf, lot, journal, threads=True, periode="1y"):
    for essai in range(2):
        try:
            return yf.download(lot, period=periode, interval="1d", group_by="ticker", auto_adjust=False,
                               actions=False, threads=threads, progress=False)
        except Exception as e:  # limite de débit, coupure réseau…
            journal.append(f"Yahoo ({len(lot)} symboles, essai {essai + 1}) : {type(e).__name__}: {e}"[:300])
            time.sleep(10)
    return None


def periode_yahoo(seances):
    """La plus courte période de Yahoo qui contient ce nombre de séances."""
    for periode, nb in (("2y", 490), ("5y", 1240), ("10y", 2500)):
        if seances <= nb:
            return periode
    return "max"


def charger_yahoo(symboles, journal, periode="2y"):
    """Cours de chaque symbole, par lots de 80, puis un second essai pour les manquants.

    Renvoie les SEANCES_TORTUES dernières séances de chaque symbole, et toutes ses
    clôtures pour le canal de régression.
    """
    try:
        import yfinance as yf
    except ImportError:
        journal.append("Module yfinance absent : pip install -r requirements.txt")
        return {}, {}

    donnees, clotures = {}, {}

    def lire(df, lot):
        if df is None or df.empty:
            return
        for s in lot:
            try:
                b = _barres(_colonnes(df, s))
            except Exception:
                continue
            if len(b) >= 60:
                donnees[s] = b[-SEANCES_TORTUES:]
                clotures[s] = [x["c"] for x in b]

    for debut in range(0, len(symboles), 80):
        lot = symboles[debut:debut + 80]
        lire(_telecharger(yf, lot, journal, periode=periode), lot)
        time.sleep(1)
    # Les erreurs passagères (limite de débit, cache de yfinance verrouillé) touchent
    # quelques symboles : on les redemande un par un.
    manques = [s for s in symboles if s not in donnees][:60]
    if manques:
        time.sleep(3)
        lire(_telecharger(yf, manques, journal, threads=False, periode=periode), manques)
    return donnees, clotures


# ----------------------------------------------------------------------
# Règles
# ----------------------------------------------------------------------

def calculer_n(barres):
    """N des Tortues pour chaque séance : vrai écart quotidien, lissé sur 20 jours."""
    n, somme = [None] * len(barres), 0.0
    for i, b in enumerate(barres):
        if i == 0:
            ecart = b["h"] - b["l"]
        else:
            veille = barres[i - 1]["c"]
            ecart = max(b["h"] - b["l"], abs(b["h"] - veille), abs(b["l"] - veille))
        if i < PERIODE_N:
            somme += ecart
            if i == PERIODE_N - 1:
                n[i] = somme / PERIODE_N
        else:
            n[i] = ((PERIODE_N - 1) * n[i - 1] + ecart) / PERIODE_N
    return n


def simuler(barres, n, systeme):
    """Rejoue toutes les cassures d'un système sur l'historique.

    Chaque cassure ouvre un trade fictif, jusqu'à sa sortie ou son stop. Le
    système 1 saute une cassure quand la précédente, achat ou vente, aurait été
    gagnante : c'est la règle des Tortues. Renvoie la liste des trades.
    """
    regle = SYSTEMES[systeme]
    k_in, k_out = regle["entree"], regle["sortie"]
    trades, pos, gagnant = [], None, None
    for i in range(max(k_in, PERIODE_N), len(barres)):
        b = barres[i]
        if pos:
            fenetre = barres[i - k_out:i]
            if pos["sens"] > 0:
                sortie = min(x["l"] for x in fenetre)
                niveau, raison = (pos["stop"], "stop") if pos["stop"] >= sortie else (sortie, "sortie")
                touche, prix_sortie = b["l"] <= niveau, min(b["o"], niveau)
            else:
                sortie = max(x["h"] for x in fenetre)
                niveau, raison = (pos["stop"], "stop") if pos["stop"] <= sortie else (sortie, "sortie")
                touche, prix_sortie = b["h"] >= niveau, max(b["o"], niveau)
            if touche:
                pos.update(sortie=prix_sortie, date_sortie=b["d"], raison=raison)
                gagnant = (prix_sortie - pos["entree"]) * pos["sens"] > 0
                pos = None
            continue  # pas de nouvelle entrée pendant un trade, ni le jour de la sortie
        fenetre = barres[i - k_in:i]
        haut, bas = max(x["h"] for x in fenetre), min(x["l"] for x in fenetre)
        hausse, baisse = b["h"] > haut, b["l"] < bas
        if hausse == baisse or n[i - 1] is None:  # pas de cassure, ou les deux le même jour
            continue
        sens = 1 if hausse else -1
        niveau = haut if hausse else bas
        entree = max(b["o"], niveau) if hausse else min(b["o"], niveau)
        pos = {"systeme": systeme, "sens": sens, "niveau": niveau, "entree": entree, "N": n[i - 1],
               "stop": entree - sens * STOP_N * n[i - 1], "date": b["d"],
               "pris": not (regle["filtre"] and gagnant)}
        trades.append(pos)
    return trades


def canal(cours, longueur):
    """Canal d'écart-type (Std Dev Channel de TradingView) sur les `longueur` dernières clôtures.

    Droite des moindres carrés, et écart-type des écarts entre le cours et la droite
    (divisé par longueur − 1, comme TradingView). Renvoie la valeur de la droite à la
    dernière séance, l'écart-type et la pente par séance.
    """
    y = cours[-longueur:]
    n = len(y)
    sx, sxx = n * (n - 1) / 2, (n - 1) * n * (2 * n - 1) / 6
    sy, sxy = sum(y), sum(i * v for i, v in enumerate(y))
    pente = (n * sxy - sx * sy) / (n * sxx - sx * sx)
    origine = (sy - pente * sx) / n
    ecart = math.sqrt(sum((v - origine - pente * i) ** 2 for i, v in enumerate(y)) / (n - 1))
    return origine + pente * (n - 1), ecart, pente


def niveau_sortie(barres, t):
    """Niveau de sortie qui s'applique maintenant : plus bas (ou plus haut) de 10 ou 20 jours."""
    fenetre = barres[-SYSTEMES[t["systeme"]]["sortie"] - 1:-1]
    return min(x["l"] for x in fenetre) if t["sens"] > 0 else max(x["h"] for x in fenetre)


def cle(symbole, t):
    return f"{symbole}|S{t['systeme']}|{'achat' if t['sens'] > 0 else 'vente'}|{t['date']}"


def cle_canal(symbole, k):
    return f"{symbole}|canal|{k:g}"


# ----------------------------------------------------------------------
# Messages
# ----------------------------------------------------------------------

def nombre(x, ref=None):
    """Format français : 2 décimales, 4 sous 1 $ (crypto, actions à quelques cents)."""
    d = 2 if (x if ref is None else ref) >= 1 else 4
    return f"{x:,.{d}f}".replace(",", "\u00a0").replace(".", ",")


def prix(x, ref=None):
    return nombre(x, ref) + "\u00a0$"


def en_r(x, signe=False):
    t = f"{abs(x):.2f}".replace(".", ",")
    return ("+" if x >= 0 else "−") + t if signe else ("−" if x < 0 else "") + t


def pourcent(x):
    return ("+" if x >= 0 else "−") + f"{abs(x):.1f}".replace(".", ",") + "\u00a0%"


def jour(d):
    return f"{d[8:10]}/{d[5:7]}"


def lien(symbole):
    """Lien vers le graphique : TradingView, ou Yahoo Finance pour les autres places."""
    if symbole.endswith(".TO"):
        tv = "TSX:" + symbole[:-3]
    elif symbole.endswith(".V"):
        tv = "TSXV:" + symbole[:-2]
    elif symbole.endswith("-USD"):
        tv = symbole[:-4] + "USD"
    elif "." in symbole or "=" in symbole:
        url = "https://finance.yahoo.com/quote/" + urllib.parse.quote(symbole)
        return f'<a href="{esc(url)}">{esc(symbole)}</a>'
    else:
        tv = symbole.replace("-", ".")
    url = "https://www.tradingview.com/chart/?symbol=" + urllib.parse.quote(tv)
    return f'<a href="{esc(url)}">{esc(symbole)}</a>'


def unite(symbole, n):
    """Taille d'une unité des Tortues : un mouvement de 1 N coûte 1 % du capital."""
    if CAPITAL <= 0:
        return ""
    brut = RISQUE_N * CAPITAL / n
    if symbole.endswith("-USD"):
        return f" · 1 unité = {brut:.4f} {symbole[:-4]}".replace(".", ",")
    u = math.floor(brut)
    return f" · 1 unité = {u} action{'s' if u >= 2 else ''}" if u >= 1 else " · 1 unité : moins d'une action"


def bloc_entree(symbole, nom, trades, barres):
    trades = sorted(trades, key=lambda t: -t["systeme"])
    t0 = trades[0]
    achat = t0["sens"] > 0
    entete = f"{'🟢' if achat else '🔴'} <b>{lien(symbole)}</b>" + (f" · {esc(nom)}" if nom else "")
    if not achat:
        entete += " · vente à découvert"
    if t0["date"] != barres[-1]["d"]:
        entete += f" · cassure du {jour(t0['date'])}"
    lignes, c = [entete], barres[-1]["c"]
    for t in trades:
        regle = SYSTEMES[t["systeme"]]
        lignes.append(f"S{t['systeme']} ({regle['entree']} j) : entrée {nombre(t['entree'], c)} · stop {nombre(t['stop'], c)} · "
                      f"sortie {'sous' if achat else 'au-dessus de'} {nombre(niveau_sortie(barres, t), c)}")
    n = t0["N"]
    lignes.append(f"Cours {prix(c)} · N {prix(n, c)} · ajout tous les {prix(AJOUT_N * n, c)}" + unite(symbole, n))
    return "\n".join(lignes)


def ligne_sortie(symbole, t):
    regle = SYSTEMES[t["systeme"]]
    perf = (t["sortie"] / t["entree"] - 1) * 100 * t["sens"]
    if t["raison"] == "stop":
        raison = "stop 2 N touché"
    else:
        raison = f"plus {'bas' if t['sens'] > 0 else 'haut'} de {regle['sortie']} jours cassé"
    return (f"{'✅' if perf >= 0 else '❌'} <b>{lien(symbole)}</b> S{t['systeme']} · {raison} à {prix(t['sortie'])} · "
            f"{pourcent(perf)} depuis l'entrée du {jour(t['date'])}")


def exemple_signal(ordre, blocs):
    """Pour le message de test : un signal détaillé (S2 et S1 à la fois si possible) et comment le lire."""
    detailles = ordre[:SIGNAUX_DETAILLES]
    i = next((k for k, (_, (_, trades)) in enumerate(detailles) if len(trades) > 1), 0)
    achat = detailles[i][0][1] > 0
    sortie = ("on vend si le cours passe sous ce plus bas" if achat
              else "on rachète si le cours passe au-dessus de ce plus haut")
    unite_ = ("• <b>1 unité</b> : la taille pour qu'un mouvement de 1 N coûte 1 % de votre capital" if CAPITAL > 0
              else "• Pour avoir la taille d'une unité, ajoutez la variable <code>CAPITAL</code> dans GitHub (voir le README)")
    return "\n".join([
        "<b>Exemple de signal, tel que vous le recevrez :</b>",
        "",
        blocs[i],
        "",
        "<i>Comment le lire :</i>",
        "• <b>entrée</b> : le niveau cassé, ou l'ouverture si le cours a ouvert au-delà",
        f"• <b>stop</b> : 2 N {'sous' if achat else 'au-dessus de'} l'entrée",
        f"• <b>sortie</b> : {sortie} (10 séances pour S1, 20 pour S2)",
        "• <b>N</b> : l'écart moyen d'une séance ; une unité de plus à chaque ½ N en votre faveur, jusqu'à 4",
        unite_,
    ])


def bloc_canal(symbole, nom, k, barres, milieu, ecart, pente):
    """Alerte du canal de régression : la ligne touchée, les niveaux et la pente."""
    b = barres[-1]
    c, crypto = b["c"], symbole.endswith("-USD")
    jours_an = 365 if crypto else 252
    niveaux = " · ".join(f"ligne −{e:g} : {nombre(milieu - e * ecart, c)}" for e in CANAL_ECARTS)
    return "\n".join([
        f"🎯 <b>{lien(symbole)}</b>" + (f" · {esc(nom)}" if nom else "") + f" · <b>ligne −{k:g} touchée</b>",
        f"Cours {prix(c)} · plus bas du jour {prix(b['l'], c)}",
        niveaux[0].upper() + niveaux[1:] + f" · milieu : {nombre(milieu, c)}",
        f"Pente de la droite : {pourcent(pente * jours_an / milieu * 100)} par an · "
        f"position {en_r((c - milieu) / ecart, True)} écarts-types",
    ])


def section_canal(alertes, blocs):
    """Pour le message de test : les actions dans le niveau du canal, une alerte détaillée et comment la lire."""
    if not alertes:
        return (f"<b>Canal de régression :</b> aucune action ne touche sa ligne −{CANAL_ECARTS[0]:g} en ce moment. "
                "Vous recevrez une alerte dès que ce sera le cas.")
    lignes_ = " et ".join(f"−{k:g}" for k in CANAL_ECARTS)
    ecarts_ = " et ".join(f"{k:g}" for k in CANAL_ECARTS)
    return "\n".join([
        f"<b>Canal de régression :</b> {pluriel(len(alertes), 'action', 'actions')} dans le niveau : "
        + ", ".join(lien(a[0]) for a in alertes[:30]) + (" …" if len(alertes) > 30 else ""),
        "",
        "<b>Exemple d'alerte du canal :</b>",
        "",
        blocs[0],
        "",
        "<i>Comment la lire :</i>",
        f"• <b>milieu</b> : la droite de régression des {CANAL_LONGUEUR} dernières clôtures, la tendance de fond",
        f"• <b>lignes {lignes_}</b> : {ecarts_} écarts-types sous la droite ; l'écart-type est la distance habituelle "
        "entre le cours et la droite",
        "• <b>position</b> : où est le cours, en écarts-types au-dessus (+) ou en dessous (−) de la droite",
        "• Pour une même ligne, nouvelle alerte seulement après une remontée d'au moins un écart-type",
    ])


def decouper(titre, blocs, sep="\n\n", limite=3800):
    """Regroupe les blocs en messages Telegram de taille raisonnable."""
    messages, courant = [], titre
    for b in blocs:
        if len(courant) + len(sep) + len(b) > limite:
            messages.append(courant)
            courant = b
        else:
            courant += sep + b
    messages.append(courant)
    return messages


def texte_brut(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def pluriel(n, mot, mots):
    return f"{n} {mot if n < 2 else mots}"


# ----------------------------------------------------------------------
# État : signaux déjà envoyés
# ----------------------------------------------------------------------

def charger_etat():
    try:
        etat = json.loads(ETAT.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        print("Fichier d'état illisible : on repart de zéro.")
        return None
    etat.setdefault("envoyes", {})
    return etat


def sauver_etat(etat):
    limite = time.time() - 365 * 86400
    etat["envoyes"] = {k: v for k, v in etat["envoyes"].items() if v >= limite}
    ETAT.parent.mkdir(exist_ok=True)
    ETAT.write_text(json.dumps(etat, sort_keys=True, indent=0) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------

def main():
    t_debut = time.time()
    mode = (os.environ.get("MODE") or "normal").strip()
    telegram_pret = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or os.environ.get("TELEGRAM_CHAT_ID", "").strip())

    noms = lire_univers()
    symboles = sorted(noms)
    if not symboles:
        print("Aucune action à analyser : vérifiez listes/sp500.csv et listes/perso.txt.")
        return 1
    print(f"{len(symboles)} actions à analyser. Systèmes {' et '.join(map(str, SYSTEMES_ACTIFS))}, "
          f"{'achats et ventes' if -1 in SENS_ACTIFS else 'achats seulement'}. Canal de régression : "
          + (f"{CANAL_LONGUEUR} séances, lignes {', '.join(f'−{k:g}' for k in CANAL_ECARTS)}." if CANAL_ECARTS else "arrêté."))

    journal = []
    besoin = max(SEANCES_TORTUES, CANAL_LONGUEUR if CANAL_ECARTS else 0)
    donnees, clotures = charger_yahoo(symboles, journal, periode_yahoo(besoin))
    manquants = [s for s in symboles if s not in donnees]
    print(f"Cours lus : {len(donnees)} sur {len(symboles)}.")
    if manquants:
        print("Ignorés (symbole inconnu de Yahoo ou moins de 60 séances) : "
              + ", ".join(manquants[:30]) + (" …" if len(manquants) > 30 else ""))
    for j in journal[:8]:
        print("  " + j)
    if len(donnees) < max(1, len(symboles) // 2):
        print("ERREUR : moins de la moitié des cours ont pu être lus. Yahoo bloque peut-être les serveurs de GitHub : "
              "le prochain passage réessaiera.")
        return 1

    # Séance de référence : la date de dernière séance la plus courante. Les cryptos
    # cotent aussi le week-end et les autres places ont leurs propres jours fériés,
    # d'où les deux dernières séances de chaque action plus bas.
    seance = Counter(b[-1]["d"] for b in donnees.values()).most_common(1)[0][0]
    perime = (datetime.date.fromisoformat(seance) - datetime.timedelta(days=6)).isoformat()

    entrees, sorties = [], []
    resultats, ouverts = {s: [] for s in SYSTEMES_ACTIFS}, {s: [] for s in SYSTEMES_ACTIFS}
    for s, barres in donnees.items():
        if barres[-1]["d"] < perime:  # cours arrêtés : suspension, radiation…
            continue
        recentes = {b["d"] for b in barres[-2:]}  # la dernière peut être en cours
        try:
            n = calculer_n(barres)
            for systeme in SYSTEMES_ACTIFS:
                for t in simuler(barres, n, systeme):
                    if t["sens"] not in SENS_ACTIFS:
                        continue
                    if t.get("date_sortie") in recentes:
                        sorties.append((s, t))
                    if not t["pris"]:
                        continue
                    if "sortie" in t:
                        resultats[systeme].append((t["sortie"] - t["entree"]) * t["sens"] / (STOP_N * t["N"]))
                    else:  # trade toujours ouvert
                        ouverts[systeme].append((barres[-1]["c"] - t["entree"]) * t["sens"] / (STOP_N * t["N"]))
                        if t["date"] in recentes:
                            entrees.append((s, t, barres))
        except Exception as e:  # une série bizarre ne bloque pas les autres
            print(f"  {s} : analyse impossible ({type(e).__name__}: {e})")

    # Canal de régression de chaque action qui a assez d'historique (séance en cours
    # comprise, comme TradingView).
    infos_canal = {}
    if CANAL_ECARTS:
        for s, barres in donnees.items():
            cl = clotures.get(s, [])
            if barres[-1]["d"] < perime or len(cl) < CANAL_LONGUEUR:
                continue
            milieu, ecart, pente = canal(cl, CANAL_LONGUEUR)
            if ecart > 0 and milieu > 0:
                infos_canal[s] = (milieu, ecart, pente)

    etat = None if mode in ("test", "diagnostic") or not telegram_pret else charger_etat()
    premier = etat is None
    envoyes = {} if etat is None else etat["envoyes"]

    # Une action peut casser ses 20 et ses 55 jours le même jour : un seul bloc.
    groupes = {}
    for s, t, barres in entrees:
        if cle(s, t) not in envoyes:
            groupes.setdefault((s, t["sens"], t["date"]), (barres, []))[1].append(t)
    ordre = sorted(groupes.items(), key=lambda kv: (-max(t["systeme"] for t in kv[1][1]),
                                                    kv[0][2] != kv[1][0][-1]["d"], kv[0][0]))
    fins = [(s, t) for s, t in sorties if cle(s, t) in envoyes and cle(s, t) + "|fin" not in envoyes]

    blocs = [bloc_entree(s, noms.get(s, ""), trades, barres)
             for (s, _, _), (barres, trades) in ordre[:SIGNAUX_DETAILLES]]
    reste = ordre[SIGNAUX_DETAILLES:]
    if reste:
        blocs.append("Et aussi : " + ", ".join(
            lien(s) + " (S" + "+".join(str(t["systeme"]) for t in trades) + ")" for (s, _, _), (_, trades) in reste))
    titre = (f"🐢 <b>Tortues : {pluriel(len(ordre), 'nouveau signal', 'nouveaux signaux')}</b>\n"
             f"<i>Séance du {jour(seance)}. Entrée, stop et sortie par système ; vérifiez le graphique avant d'agir.</i>")
    messages = decouper(titre, blocs) if ordre else []
    if fins:
        messages += decouper(f"🔚 <b>Tortues : {pluriel(len(fins), 'sortie', 'sorties')}</b>",
                             [ligne_sortie(s, t) for s, t in fins], sep="\n")

    # Canal : une alerte quand le plus bas du jour touche une ligne du bas. Pour cette
    # ligne, plus rien tant que l'action n'est pas remontée d'un écart-type au-dessus :
    # pas d'alerte chaque jour pendant qu'elle reste dans le niveau.
    alertes_canal, rearmes = [], []
    for s, (milieu, ecart, pente) in infos_canal.items():
        b = donnees[s][-1]
        touches = [k for k in CANAL_ECARTS if b["l"] <= milieu - k * ecart]
        rearmes += [cle_canal(s, k) for k in CANAL_ECARTS
                    if cle_canal(s, k) in envoyes and k not in touches and b["c"] > milieu - (k - 1) * ecart]
        if any(cle_canal(s, k) not in envoyes for k in touches):
            alertes_canal.append((s, touches, milieu, ecart, pente))
    alertes_canal.sort(key=lambda a: (-max(a[1]), (donnees[a[0]][-1]["c"] - a[2]) / a[3], a[0]))
    blocs_canal = [bloc_canal(s, noms.get(s, ""), max(touches), donnees[s], milieu, ecart, pente)
                   for s, touches, milieu, ecart, pente in alertes_canal]
    titre_canal = (f"🎯 <b>Canal de régression : {pluriel(len(alertes_canal), 'action', 'actions')} dans le niveau</b>\n"
                   f"<i>Canal de {CANAL_LONGUEUR} séances, lignes à {' et '.join(f'{k:g}' for k in CANAL_ECARTS)} "
                   "écarts-types sous la droite. Vérifiez le graphique avant d'agir.</i>")
    if alertes_canal:
        messages += decouper(titre_canal, blocs_canal)

    print(f"Séance du {seance} : {len(ordre)} action(s) en signal d'entrée, {len(sorties)} sortie(s) "
          f"de trades fictifs sur les deux dernières séances.")
    if CANAL_ECARTS:
        print(f"Canal de régression : {len(infos_canal)} actions avec au moins {CANAL_LONGUEUR} séances, "
              f"{len(alertes_canal)} nouvelle(s) dans le niveau.")

    if mode == "diagnostic":
        print()
        for m in messages[:2]:
            print(texte_brut(m)[:2500])
            print()
        print("Sur un an, trades fictifs (R = risque de 2 N, sans frais ni glissement) :")
        for systeme in SYSTEMES_ACTIFS:
            r, o = resultats[systeme], ouverts[systeme]
            ligne = f"  Système {systeme} : "
            if r:
                gains, pertes = [x for x in r if x > 0], [x for x in r if x <= 0]
                moy_g = sum(gains) / len(gains) if gains else 0
                moy_p = sum(pertes) / len(pertes) if pertes else 0
                ligne += (f"{len(r)} fermés, {round(100 * len(gains) / len(r))} % gagnants, gain moyen {en_r(moy_g)} R, "
                          f"perte moyenne {en_r(moy_p)} R, espérance {en_r(sum(r) / len(r), True)} R par trade")
            else:
                ligne += "aucun trade fermé"
            if o:
                ligne += f" ; {len(o)} en cours, {en_r(sum(o) / len(o), True)} R en moyenne"
            print(ligne + ".")
        if CANAL_ECARTS:
            print()
            if alertes_canal:
                print(texte_brut(decouper(titre_canal, blocs_canal)[0])[:2500])
                print()
            bas = sorted(((donnees[s][-1]["c"] - m) / e, s) for s, (m, e, _) in infos_canal.items())
            print("Les plus bas dans leur canal : " + ", ".join(f"{s} ({en_r(z, True)})" for z, s in bas[:12]))
        print(f"Résumé : {len(donnees)} cours lus sur {len(symboles)}, séance du {seance}, "
              f"{len(ordre)} signal(aux) d'entrée, {len(alertes_canal)} dans le niveau du canal, "
              f"durée {time.time() - t_debut:.0f} s.")
        return 0

    if not telegram_pret:
        print("Telegram n'est pas configuré : essai à blanc, rien n'est envoyé ni mémorisé.\n")
        for m in messages:
            print(texte_brut(m) + "\n")
        return 0

    souci = probleme_secrets()
    if souci:
        print("ERREUR : " + souci)
        return 1

    try:
        if mode == "test":
            texte = (f"🧪 <b>Test du scanner des Tortues</b>\nLa connexion à Telegram fonctionne. "
                     f"{len(donnees)} actions lues, séance du {jour(seance)}.")
            parties = []
            if ordre:
                texte += ("\n\nSignaux des deux dernières séances : " + ", ".join(lien(s) for (s, _, _), _ in ordre[:30])
                          + (" …" if len(ordre) > 30 else ""))
                parties.append(exemple_signal(ordre, blocs))
            else:
                texte += ("\nAucun signal des Tortues sur les deux dernières séances : l'exemple de signal détaillé "
                          "s'affichera au prochain test qui en trouve un.")
            if CANAL_ECARTS:
                parties.append(section_canal(alertes_canal, blocs_canal))
            messages_test = decouper(texte, parties)
            for m in messages_test:
                envoyer(m)
            print("Message de test envoyé" + (f" ({len(messages_test)} messages)." if len(messages_test) > 1 else "."))
            return 0

        maintenant = time.time()
        if premier:
            etat = {"envoyes": envoyes}
            systemes = " ou ".join(f"de {SYSTEMES[s]['entree']} jours (système {s})" for s in SYSTEMES_ACTIFS)
            canal_ = (f" Et aussi quand une action touche la ligne {' ou '.join(f'−{k:g}' for k in CANAL_ECARTS)} "
                      f"de son canal de régression de {CANAL_LONGUEUR} séances." if CANAL_ECARTS else "")
            envoyer("✅ <b>Scanner des Tortues en marche</b>\n"
                    f"Je surveille {len(donnees)} actions toutes les 30 minutes pendant la séance de New York. "
                    f"Je vous écris quand une action casse son plus {'haut ou son plus bas' if -1 in SENS_ACTIFS else 'haut'} "
                    f"{systemes}, puis quand elle touche sa sortie ou son stop.{canal_}")
        for c_ in rearmes:
            envoyes.pop(c_, None)
        try:
            if ordre:
                for m in decouper(titre, blocs):
                    envoyer(m)
                for (s, _, _), (_, trades) in ordre:
                    for t in trades:
                        envoyes[cle(s, t)] = maintenant
            if fins:
                for m in decouper(f"🔚 <b>Tortues : {pluriel(len(fins), 'sortie', 'sorties')}</b>",
                                  [ligne_sortie(s, t) for s, t in fins], sep="\n"):
                    envoyer(m)
                for s, t in fins:
                    envoyes[cle(s, t) + "|fin"] = maintenant
            if alertes_canal:
                for m in decouper(titre_canal, blocs_canal):
                    envoyer(m)
                for s, touches, *_ in alertes_canal:
                    for k in touches:
                        envoyes[cle_canal(s, k)] = maintenant
        finally:
            sauver_etat(etat)
        print(f"Envoyé : {len(ordre)} signal(aux), {len(fins)} sortie(s), {len(alertes_canal)} alerte(s) du canal"
              + (f" ; {len(rearmes)} ligne(s) du canal réarmée(s)." if rearmes else "."))
        return 0
    except ErreurTelegram as e:
        print(f"ERREUR : {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
