#!/usr/bin/env python3
"""Canal de régression

Surveille une liste d'actions (le S&P 500 et votre liste perso) et vous écrit sur
Telegram quand une action touche la ligne −3 ou −4 de son canal de régression de
2500 séances (le Std Dev Channel de leojez sur TradingView).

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
# RÉGLAGES : variables GitHub (voir README)
# ======================================================================

# "sp500+perso" (défaut) ou "perso" pour ne suivre que listes/perso.txt.
UNIVERS = (os.environ.get("CANAL_UNIVERS") or "sp500+perso").lower()


def _ecarts(brut):
    if brut is None or not brut.strip():
        return (3.0, 4.0)
    return tuple(sorted({float(x) for x in re.findall(r"\d+(?:\.\d+)?", brut)} - {0.0}))


# Canal de régression (Std Dev Channel) : longueur en séances, et lignes du bas en
# écarts-types sous la droite ("3,4" par défaut, "non" pour arrêter les alertes).
CANAL_LONGUEUR = max(20, int(re.sub(r"\D", "", os.environ.get("CANAL_LONGUEUR") or "") or 2500))
CANAL_ECARTS = _ecarts(os.environ.get("CANAL_ECARTS"))

# ======================================================================

ICI = Path(__file__).resolve().parent
LISTE_SP500 = ICI / "listes" / "sp500.csv"
LISTE_PERSO = ICI / "listes" / "perso.txt"
ETAT = ICI / "etat" / "canal.json"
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


def charger_yahoo(symboles, journal, periode="10y"):
    """Cours de chaque symbole, par lots de 80, puis un second essai pour les manquants.

    Renvoie la dernière séance de chaque symbole, et toutes ses clôtures.
    """
    try:
        import yfinance as yf
    except ImportError:
        journal.append("Module yfinance absent : pip install -r requirements.txt")
        return {}, {}

    seances, clotures = {}, {}

    def lire(df, lot):
        if df is None or df.empty:
            return
        for s in lot:
            try:
                b = _barres(_colonnes(df, s))
            except Exception:
                continue
            if len(b) >= 60:
                seances[s] = b[-1]
                clotures[s] = [x["c"] for x in b]

    for debut in range(0, len(symboles), 80):
        lot = symboles[debut:debut + 80]
        lire(_telecharger(yf, lot, journal, periode=periode), lot)
        time.sleep(1)
    # Les erreurs passagères (limite de débit, cache de yfinance verrouillé) touchent
    # quelques symboles : on les redemande un par un.
    manques = [s for s in symboles if s not in seances][:60]
    if manques:
        time.sleep(3)
        lire(_telecharger(yf, manques, journal, threads=False, periode=periode), manques)
    return seances, clotures


# ----------------------------------------------------------------------
# Calcul
# ----------------------------------------------------------------------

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


def avec_signe(x):
    return ("+" if x >= 0 else "−") + f"{abs(x):.2f}".replace(".", ",")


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


def bloc_canal(symbole, nom, k, b, milieu, ecart, pente):
    """Alerte du canal de régression : la ligne touchée, les niveaux et la pente."""
    c, crypto = b["c"], symbole.endswith("-USD")
    jours_an = 365 if crypto else 252
    niveaux = " · ".join(f"ligne −{e:g} : {nombre(milieu - e * ecart, c)}" for e in CANAL_ECARTS)
    return "\n".join([
        f"🎯 <b>{lien(symbole)}</b>" + (f" · {esc(nom)}" if nom else "") + f" · <b>ligne −{k:g} touchée</b>",
        f"Cours {prix(c)} · plus bas du jour {prix(b['l'], c)}",
        niveaux[0].upper() + niveaux[1:] + f" · milieu : {nombre(milieu, c)}",
        f"Pente de la droite : {pourcent(pente * jours_an / milieu * 100)} par an · "
        f"position {avec_signe((c - milieu) / ecart)} écarts-types",
    ])


def section_canal(alertes, blocs):
    """Pour le message de test : les actions dans le niveau du canal, une alerte détaillée et comment la lire."""
    if not alertes:
        return (f"Aucune action ne touche sa ligne −{CANAL_ECARTS[0]:g} en ce moment. "
                "Vous recevrez une alerte dès que ce sera le cas.")
    lignes_ = " et ".join(f"−{k:g}" for k in CANAL_ECARTS)
    ecarts_ = " et ".join(f"{k:g}" for k in CANAL_ECARTS)
    return "\n".join([
        f"{pluriel(len(alertes), 'action', 'actions')} dans le niveau : "
        + ", ".join(lien(a[0]) for a in alertes[:30]) + (" …" if len(alertes) > 30 else ""),
        "",
        "<b>Exemple d'alerte, telle que vous la recevrez :</b>",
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
# État : alertes déjà envoyées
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

    if not CANAL_ECARTS:
        print("Alertes arrêtées par la variable CANAL_ECARTS.")
        return 0
    noms = lire_univers()
    symboles = sorted(noms)
    if not symboles:
        print("Aucune action à analyser : vérifiez listes/sp500.csv et listes/perso.txt.")
        return 1
    print(f"{len(symboles)} actions à analyser. Canal de {CANAL_LONGUEUR} séances, "
          f"lignes {', '.join(f'−{k:g}' for k in CANAL_ECARTS)}.")

    journal = []
    seances, clotures = charger_yahoo(symboles, journal, periode_yahoo(CANAL_LONGUEUR))
    manquants = [s for s in symboles if s not in seances]
    print(f"Cours lus : {len(seances)} sur {len(symboles)}.")
    if manquants:
        print("Ignorés (symbole inconnu de Yahoo ou moins de 60 séances) : "
              + ", ".join(manquants[:30]) + (" …" if len(manquants) > 30 else ""))
    for j in journal[:8]:
        print("  " + j)
    if len(seances) < max(1, len(symboles) // 2):
        print("ERREUR : moins de la moitié des cours ont pu être lus. Yahoo bloque peut-être les serveurs de GitHub : "
              "le prochain passage réessaiera.")
        return 1

    # Séance de référence : la date de dernière séance la plus courante.
    seance = Counter(b["d"] for b in seances.values()).most_common(1)[0][0]
    perime = (datetime.date.fromisoformat(seance) - datetime.timedelta(days=6)).isoformat()

    # Canal de chaque action qui a assez d'historique (séance en cours comprise, comme TradingView).
    infos_canal = {}
    for s, cl in clotures.items():
        if seances[s]["d"] < perime or len(cl) < CANAL_LONGUEUR:  # cours arrêtés (suspension, radiation…) ou trop courts
            continue
        milieu, ecart, pente = canal(cl, CANAL_LONGUEUR)
        if ecart > 0 and milieu > 0:
            infos_canal[s] = (milieu, ecart, pente)

    etat = None if mode in ("test", "diagnostic") or not telegram_pret else charger_etat()
    premier = etat is None
    envoyes = {} if etat is None else etat["envoyes"]

    # Une alerte quand le plus bas du jour touche une ligne du bas. Pour cette ligne, plus
    # rien tant que l'action n'est pas remontée d'un écart-type au-dessus : pas d'alerte
    # chaque jour pendant qu'elle reste dans le niveau.
    alertes_canal, rearmes = [], []
    for s, (milieu, ecart, pente) in infos_canal.items():
        b = seances[s]
        touches = [k for k in CANAL_ECARTS if b["l"] <= milieu - k * ecart]
        rearmes += [cle_canal(s, k) for k in CANAL_ECARTS
                    if cle_canal(s, k) in envoyes and k not in touches and b["c"] > milieu - (k - 1) * ecart]
        if any(cle_canal(s, k) not in envoyes for k in touches):
            alertes_canal.append((s, touches, milieu, ecart, pente))
    alertes_canal.sort(key=lambda a: (-max(a[1]), (seances[a[0]]["c"] - a[2]) / a[3], a[0]))
    blocs_canal = [bloc_canal(s, noms.get(s, ""), max(touches), seances[s], milieu, ecart, pente)
                   for s, touches, milieu, ecart, pente in alertes_canal]
    titre_canal = (f"🎯 <b>Canal de régression : {pluriel(len(alertes_canal), 'action', 'actions')} dans le niveau</b>\n"
                   f"<i>Canal de {CANAL_LONGUEUR} séances, lignes à {' et '.join(f'{k:g}' for k in CANAL_ECARTS)} "
                   "écarts-types sous la droite. Vérifiez le graphique avant d'agir.</i>")
    messages = decouper(titre_canal, blocs_canal) if alertes_canal else []

    print(f"Séance du {seance} : {len(infos_canal)} actions avec au moins {CANAL_LONGUEUR} séances, "
          f"{len(alertes_canal)} nouvelle(s) dans le niveau.")

    if mode == "diagnostic":
        print()
        if messages:
            print(texte_brut(messages[0])[:2500])
            print()
        bas = sorted(((seances[s]["c"] - m) / e, s) for s, (m, e, _) in infos_canal.items())
        print("Les plus bas dans leur canal : " + ", ".join(f"{s} ({avec_signe(z)})" for z, s in bas[:12]))
        print(f"Résumé : {len(seances)} cours lus sur {len(symboles)}, séance du {seance}, "
              f"{len(alertes_canal)} dans le niveau, durée {time.time() - t_debut:.0f} s.")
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
            messages_test = decouper(
                f"🧪 <b>Test du canal de régression</b>\nLa connexion à Telegram fonctionne. "
                f"{len(seances)} actions lues, séance du {jour(seance)}.", [section_canal(alertes_canal, blocs_canal)])
            for m in messages_test:
                envoyer(m)
            print("Message de test envoyé" + (f" ({len(messages_test)} messages)." if len(messages_test) > 1 else "."))
            return 0

        maintenant = time.time()
        if premier:
            etat = {"envoyes": envoyes}
            envoyer("✅ <b>Canal de régression en marche</b>\n"
                    f"Je surveille {len(seances)} actions toutes les 30 minutes pendant la séance de New York. "
                    f"Je vous écris quand une action touche la ligne {' ou '.join(f'−{k:g}' for k in CANAL_ECARTS)} "
                    f"de son canal de régression de {CANAL_LONGUEUR} séances.")
        for c_ in rearmes:
            envoyes.pop(c_, None)
        try:
            for m in messages:
                envoyer(m)
            for s, touches, *_ in alertes_canal:
                for k in touches:
                    envoyes[cle_canal(s, k)] = maintenant
        finally:
            sauver_etat(etat)
        print(f"Envoyé : {len(alertes_canal)} alerte(s)"
              + (f" ; {len(rearmes)} ligne(s) du canal réarmée(s)." if rearmes else "."))
        return 0
    except ErreurTelegram as e:
        print(f"ERREUR : {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
