#!/usr/bin/env python3
"""Radar news MGC1!

Lit des fils de news (Google News, sites de marché, Reddit), garde ce qui peut
faire bouger l'or (contrat Micro Gold MGC, COMEX) et envoie chaque nouvelle
news sur Telegram. Lancé toutes les 5 minutes environ par GitHub Actions.

Aucune dépendance : seulement la bibliothèque standard de Python.
"""

import concurrent.futures as cf
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


# ======================================================================
# RÉGLAGES
# ======================================================================

def google_news(requete, langue="en"):
    """Adresse d'un fil RSS de recherche Google News."""
    if langue == "fr":
        params = {"q": requete, "hl": "fr", "gl": "FR", "ceid": "FR:fr"}
    else:
        params = {"q": requete, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)


# "medias_fiables": ne garder que les articles des médias de la liste plus bas.
# "bonus": ajouté à l'importance (-1 = il faut une news plus forte pour être alerté).
# Reddit et le fil direct de FXStreet bloquent les serveurs de GitHub : ils n'y sont pas.
SOURCES = [
    {"nom": "Google News", "url": google_news('"gold price" OR "gold prices" OR "gold futures" OR bullion OR XAUUSD when:2h'), "medias_fiables": True},
    {"nom": "Google News", "url": google_news('FOMC OR "Federal Reserve" OR "Fed chair" OR "rate decision" OR CPI OR "PCE inflation" OR "nonfarm payrolls" OR "jobs report" when:2h'), "medias_fiables": True},
    {"nom": "Google News", "url": google_news('"cours de l\'or" OR "prix de l\'or" OR "once d\'or" when:2h', "fr"), "medias_fiables": True},
    {"nom": "Kitco", "url": google_news("site:kitco.com when:2h")},
    {"nom": "FinancialJuice", "url": "https://www.financialjuice.com/feed.ashx?xy=rss"},
    {"nom": "investingLive", "url": "https://investinglive.com/feed/"},
    {"nom": "FXStreet", "url": google_news("site:fxstreet.com gold when:2h")},
]

MEDIAS_FIABLES = [
    "reuters", "bloomberg", "cnbc", "kitco", "wall street journal", "wsj", "financial times",
    "marketwatch", "barron", "investing.com", "fxstreet", "yahoo finance", "associated press",
    "ap news", "business insider", "fortune", "cnn", "axios", "mining.com", "bullionvault",
    "nasdaq", "benzinga", "seeking alpha", "the economist", "forbes", "fox business",
    "new york times", "washington post", "politico", "investinglive", "forexlive",
    "financialjuice", "les echos", "le monde", "le figaro", "boursorama", "zonebourse", "bfm",
    "investir", "la presse", "radio-canada", "le devoir", "les affaires", "tva nouvelles",
    "agefi", "la tribune", "franceinfo", "capital.fr", "forex.com", "fxempire", "dailyfx",
    "thestreet", "morningstar", "globe and mail", "financial post", "cbc", "business recorder",
]

# Alerte à partir de ce niveau : 3 = majeur seulement (réglage choisi), 2 = important et majeur.
# Se change sans toucher au code : variable NIVEAU_MIN dans GitHub (voir README).
NIVEAU_MIN = int(os.environ.get("NIVEAU_MIN") or 3)

# Une news plus vieille que ça (en minutes) n'est pas envoyée.
AGE_MAX_MIN = int(os.environ.get("AGE_MAX_MIN") or 120)

# Au-delà, les news d'un même passage sont regroupées en un seul message.
MESSAGES_MAX = 6

# Ce qui parle de l'or.
OR_RE = re.compile(
    r"\b(gold|xau(?:usd)?|bullion|precious metals?|comex|mgc)\b"
    r"|\b[ld]['’]or\b|m[ée]tal jaune|m[ée]taux pr[ée]cieux",
    re.I,
)

# Un mouvement fort.
FORT_RE = re.compile(
    r"\b(record|all[- ]time|surg\w*|soar\w*|spik\w*|jump\w*|plung\w*|plummet\w*|tumbl\w*"
    r"|crash\w*|slump\w*|sink\w*|sank|rall(?:y|ies|ied)|biggest|sharpl?y|margins?)\b"
    r"|\b(bondit|flambe|s['’]envole|chute|plonge|d[ée]gringole|sommet|niveau historique)\b",
    re.I,
)

# Un événement macro ou géopolitique qui fait bouger l'or.
EVENT_RE = re.compile(
    r"\b(fomc|fed chair\w*|federal reserve|fed (?:hikes?|cuts?|holds?|decision|minutes)|rate (?:decision|cut|hike)s?|(?:cuts?|hikes?|holds?|raises?|lowers?) (?:interest )?rates"
    r"|cpi|pce|ppi|nonfarm|payrolls|nfp|jobs report|unemployment rate|war|invasion|invades?"
    r"|missiles?|airstrikes?|strikes?|attack(?:s|ed)?|nuclear|ceasefire|tariffs?|sanctions?|shutdown)\b"
    r"|\b(taux directeurs?|baisse des taux|hausse des taux|guerre|frappes?|droits de douane)\b",
    re.I,
)

# Très gros événements, classés Majeur même sans parler d'or.
FED_DECISION_RE = re.compile(
    r"\b(fed|fomc|federal reserve)\b[^.]{0,40}\b(cuts?|hikes?|raises?|lowers?|holds?|keeps?|leaves?"
    r"|decides?|decision|statement)\b",
    re.I,
)
CHIFFRES_RE = re.compile(r"\b(cpi|pce|nonfarm|non-farm|payrolls|nfp|jobs report|unemployment rate)\b", re.I)
PUBLIE_RE = re.compile(r"\bactual\b|\d+(?:[.,]\d+)? ?%|\b\d+k\b", re.I)
GUERRE_RE = re.compile(
    r"\b(war|invasion|invades?|invaded|missiles?|airstrikes?|strikes?|attack(?:s|ed)?|nuclear|bomb\w*"
    r"|explosions?|guerre|frappes?|attaque\w*)\b",
    re.I,
)
PREVISION_RE = re.compile(
    r"\b(await\w*|ahead of|preview|expect\w*|could|may|might|bets?|odds|next week|tomorrow|week ahead"
    r"|what to watch|attendu\w*|avant)\b",
    re.I,
)
GREVE_RE = re.compile(r"\b(workers|union|labou?r|employees|grève)\b", re.I)


def gros_evenement(titre):
    """Décision de la Fed, publication du CPI ou de l'emploi US, attaque ou guerre."""
    if GUERRE_RE.search(titre) and not GREVE_RE.search(titre):
        return True
    prevision = PREVISION_RE.search(titre) and not re.search(r"\bactual\b", titre, re.I)
    if prevision:
        return False
    if FED_DECISION_RE.search(titre):
        return True
    return bool(CHIFFRES_RE.search(titre) and PUBLIE_RE.search(titre))


# Bruit à ignorer : prix de détail locaux, bijoux, sport…
BRUIT_RE = re.compile(
    r"gold (?:rate|price)s? today|today['’]?s gold|\b(?:14|18|22|24) ?(?:k|kt|carat)\b|jewel"
    r"|hallmark|gold loan|akshaya|dhanteras|gold (?:medal|cup|card)|olympi|obituar|^buy\b|\boz\b.*\bcoins?\b"
    r"|\b(?:chennai|mumbai|delhi|kolkata|hyderabad|bangalore|bengaluru|kerala|lahore|karachi)\b",
    re.I,
)

# ======================================================================

ETAT = Path(__file__).resolve().parent / "etat" / "notifiees.json"
UA = "Mozilla/5.0 (compatible; radar-news-mgc/1.0; bot RSS personnel)"
ATOM = "{http://www.w3.org/2005/Atom}"
NIVEAUX = {3: "🔴 <b>MAJEUR</b>", 2: "🟠 <b>Important</b>", 1: "⚪ Info"}


class ErreurTelegram(Exception):
    pass


def telecharger(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(3_000_000)


def _texte(el, tag):
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def _nettoyer(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(s or ""))).strip()


def _date(s):
    if not s:
        return None
    d = None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        pass
    if d is None:
        try:
            d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def lire_flux(contenu, source):
    """Transforme un fil RSS ou Atom en liste de news."""
    racine = ET.fromstring(contenu)
    news = []
    for it in racine.iter("item"):
        src = it.find("source")
        news.append({
            "titre": _nettoyer(_texte(it, "title")),
            "lien": _texte(it, "link"),
            "date": _date(_texte(it, "pubDate") or _texte(it, "{http://purl.org/dc/elements/1.1/}date")),
            "media": _nettoyer(src.text) if src is not None and src.text else "",
        })
    for e in racine.iter(ATOM + "entry"):
        lien = e.find(ATOM + "link")
        news.append({
            "titre": _nettoyer(_texte(e, ATOM + "title")),
            "lien": lien.get("href", "") if lien is not None else "",
            "date": _date(_texte(e, ATOM + "published") or _texte(e, ATOM + "updated")),
            "media": "",
        })
    for n in news:
        # Google News finit ses titres par « - Nom du média ».
        if n["media"] and n["titre"].endswith(" - " + n["media"]):
            n["titre"] = n["titre"][: -len(n["media"]) - 3].strip()
        # Certains fils commencent leurs titres par leur propre nom.
        prefixe = source["nom"].lower() + ":"
        if n["titre"].lower().startswith(prefixe):
            n["titre"] = n["titre"][len(prefixe):].strip()
        n["media"] = n["media"] or source["nom"]
        n["source"] = source["nom"]
    return [n for n in news if n["titre"]]


def cle(titre):
    base = re.sub(r"[^\w]+", " ", titre.lower()).strip()
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def importance(titre, bonus=0):
    """0 = bruit, 1 = info, 2 = important, 3 = majeur."""
    if BRUIT_RE.search(titre):
        return 0
    if OR_RE.search(titre) and FORT_RE.search(titre):
        score = 3
    elif gros_evenement(titre):
        score = 3
    elif OR_RE.search(titre):
        score = 2
    elif EVENT_RE.search(titre):
        score = 2
    else:
        score = 1
    return max(0, min(3, score + bonus))


def media_fiable(media):
    m = media.lower()
    return any(f in m for f in MEDIAS_FIABLES)


BRUTES = {}


def collecter():
    """Télécharge toutes les sources. Renvoie (news, état de chaque source)."""
    news, etats = [], []

    def une(source):
        try:
            items = lire_flux(telecharger(source["url"]), source)
            return source, items, None
        except Exception as e:  # une source en panne ne bloque pas les autres
            return source, [], f"{type(e).__name__}: {e}"

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        for source, items, erreur in pool.map(une, SOURCES):
            if erreur:
                etats.append((source, None, erreur))
                continue
            gardees = 0
            for n in items:
                if source.get("medias_fiables") and not media_fiable(n["media"]):
                    continue
                n["or"] = bool(OR_RE.search(n["titre"]))
                n["score"] = importance(n["titre"], source.get("bonus", 0))
                n["id"] = cle(n["titre"])
                news.append(n)
                gardees += 1
            etats.append((source, len(items), gardees))
            BRUTES[source["url"]] = items

    # Une même news vue dans plusieurs fils : on garde la première.
    uniques = {}
    for n in news:
        uniques.setdefault(n["id"], n)
    return list(uniques.values()), etats


def depuis(ts):
    if not ts:
        return ""
    m = round((time.time() - ts) / 60)
    if m < 1:
        return "à l'instant"
    if m < 60:
        return f"il y a {m} min"
    return f"il y a {m // 60} h {m % 60:02d}"


def esc(s):
    return html.escape(s or "", quote=True)


def lien_html(n):
    titre = esc(n["titre"])
    if n["lien"].startswith(("https://", "http://")):
        return f'<a href="{esc(n["lien"])}">{titre}</a>'
    return titre


def message(n):
    t = n["titre"]
    if n["or"]:
        cat = "Or"
    elif GUERRE_RE.search(t) and not GREVE_RE.search(t):
        cat = "Géopolitique"
    elif FED_DECISION_RE.search(t) or re.search(r"\b(fed|fomc|federal reserve)\b", t, re.I):
        cat = "Fed"
    elif CHIFFRES_RE.search(t):
        cat = "Chiffres US"
    else:
        cat = "Macro"
    quand = depuis(n["date"])
    return (f"{NIVEAUX.get(n['score'], 'Info')} · {cat}\n"
            f"<b>{lien_html(n)}</b>\n"
            f"{esc(n['media'])}{' · ' + quand if quand else ''}")


def resume(liste, titre):
    lignes = [titre]
    for n in liste[:15]:
        lignes.append(f"• {lien_html(n)} ({esc(n['media'])})")
    texte = "\n".join(lignes)
    return texte if len(texte) < 4000 else texte[:3990] + "…"


TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")


def secrets_telegram():
    """Lit les deux secrets en tolérant un texte collé en trop ou une inversion."""
    brut_t = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    brut_c = os.environ.get("TELEGRAM_CHAT_ID", "")
    m_t, m_c = TOKEN_RE.search(brut_t), TOKEN_RE.search(brut_c)
    if m_t:
        token, source_id = m_t.group(0), brut_c
    elif m_c:  # les deux secrets ont été inversés
        token, source_id = m_c.group(0), brut_t
    else:
        token, source_id = "", brut_c
    m_id = re.search(r"-?\d{5,}", source_id)
    return token, (m_id.group(0) if m_id else "")


def probleme_secrets():
    """Décrit ce qui ne va pas dans les secrets, sans jamais afficher leur valeur."""
    token, chat = secrets_telegram()
    brut_t = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        forme = "il est vide" if not brut_t else (
            f"il fait {len(brut_t)} caractères"
            + ("" if ":" in brut_t else " et n'a pas de deux-points")
            + (" et ne contient que des chiffres (c'est peut-être votre Id ?)" if brut_t.isdigit() else ""))
        return ("Le secret TELEGRAM_BOT_TOKEN ne ressemble pas à un token Telegram : " + forme + ". "
                "Un token a la forme 123456789:AAH… (des chiffres, deux-points, puis environ 35 lettres et chiffres).")
    if not chat:
        return "Le secret TELEGRAM_CHAT_ID doit être votre Id Telegram : seulement des chiffres."
    return ""


def envoyer(texte, silence=False):
    """`silence` : le message arrive sans son ni vibration."""
    token, chat = secrets_telegram()
    data = urllib.parse.urlencode({
        "chat_id": chat,
        "text": texte,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
        "disable_notification": "true" if silence else "false",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20):
                return
        except urllib.error.HTTPError as e:
            corps = e.read().decode("utf-8", "replace")[:300]
            if e.code in (401, 404):
                raise ErreurTelegram(f"Telegram ne reconnaît pas ce token (code {e.code}). "
                                     "Recopiez-le depuis BotFather : /mybots, votre bot, API Token.")
            if e.code == 400 and "chat not found" in corps:
                raise ErreurTelegram("Telegram ne trouve pas cette conversation (chat not found). Vérifiez votre Id "
                                     "et appuyez sur « Démarrer » dans la conversation avec votre bot.")
            if e.code == 403:
                raise ErreurTelegram("Votre bot n'a pas le droit de vous écrire (code 403). Ouvrez la conversation "
                                     "avec lui et appuyez sur « Démarrer » (ou débloquez-le).")
            if e.code == 429:
                try:
                    attente = json.loads(corps)["parameters"]["retry_after"]
                except (ValueError, KeyError, TypeError):
                    attente = 5
                time.sleep(min(int(attente), 30))
                continue
            raise ErreurTelegram(f"Telegram a refusé le message (code {e.code}) : {corps}")
        except urllib.error.URLError:
            time.sleep(3)
    raise ErreurTelegram("Impossible de joindre Telegram après 3 essais.")


def charger_etat():
    try:
        return json.loads(ETAT.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        print("Fichier d'état illisible : on repart de zéro.")
        return None


def sauver_etat(etat):
    limite = time.time() - 10 * 86400
    etat["notifiees"] = {k: v for k, v in etat["notifiees"].items() if v >= limite}
    ETAT.parent.mkdir(exist_ok=True)
    ETAT.write_text(json.dumps(etat, sort_keys=True, indent=0) + "\n", encoding="utf-8")


def main():
    maintenant = time.time()
    telegram_pret = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or os.environ.get("TELEGRAM_CHAT_ID", "").strip())
    mode = (os.environ.get("MODE") or "normal").strip()

    news, etats = collecter()

    print("Sources :")
    for source, total, info in etats:
        if total is None:
            print(f"  ✗ {source['nom']} : {info}")
        else:
            print(f"  ✓ {source['nom']} : {total} news lues, {info} gardées")
    if all(total is None for _, total, _ in etats):
        print("Aucune source n'a répondu.")
        return 1

    fraiches = [n for n in news if not n["date"] or maintenant - n["date"] <= AGE_MAX_MIN * 60]
    alertes = sorted((n for n in fraiches if n["score"] >= NIVEAU_MIN), key=lambda n: n["date"] or maintenant)
    par_niveau = {k: sum(1 for n in fraiches if n["score"] == k) for k in (3, 2, 1, 0)}
    print(f"\n{len(fraiches)} news de moins de {AGE_MAX_MIN} min : majeures {par_niveau[3]}, "
          f"importantes {par_niveau[2]}, infos {par_niveau[1]}, bruit {par_niveau[0]}.")
    print(f"Niveau d'alerte : {NIVEAU_MIN} et plus.\n")

    if mode == "diagnostic":
        for source, total, _ in etats:
            print(f"\n--- {source['nom']} ---")
            for n in BRUTES.get(source["url"], [])[:12]:
                age = depuis(n["date"]) or "date ?"
                fiable = "" if not source.get("medias_fiables") or media_fiable(n["media"]) else " [média écarté]"
                print(f"  [{importance(n['titre'], source.get('bonus', 0))}] {age} | {n['media']}{fiable} | {n['titre'][:110]}")
        return 0

    if not telegram_pret:
        print("Telegram n'est pas encore configuré : essai à blanc, rien n'est envoyé ni mémorisé.")
        print("Voici ce qui passerait le filtre :\n")
        for n in alertes:
            print(f"  [{n['score']}] {n['titre']} ({n['media']}, {depuis(n['date']) or 'date inconnue'})")
        return 0

    souci = probleme_secrets()
    if souci:
        print("ERREUR : " + souci)
        return 1

    try:
        if mode == "test":
            dernieres = list(reversed(alertes))[:3]
            texte = "🧪 <b>Test du radar</b>\nLa connexion à Telegram fonctionne."
            if dernieres:
                texte += "\n\n" + resume(dernieres, "Dernières news qui passent le filtre :")
            else:
                texte += "\nAucune news ne passe le filtre en ce moment."
            envoyer(texte)
            print("Message de test envoyé.")
            return 0

        etat = charger_etat()
        if etat is None:
            # Premier passage : on mémorise l'existant sans l'envoyer.
            etat = {"notifiees": {n["id"]: maintenant for n in news}}
            ok = sum(1 for _, total, _ in etats if total is not None)
            niveau = "les news majeures" if NIVEAU_MIN >= 3 else "les news importantes et majeures"
            envoyer("✅ <b>Radar news MGC1! en marche</b>\n"
                    f"Je surveille {ok} sources environ toutes les 5 minutes et je vous écris "
                    f"dès qu'une nouvelle news sort. Alertes : {niveau}.")
            sauver_etat(etat)
            print("Premier passage : état initial enregistré, message de démarrage envoyé.")
            return 0

        nouvelles = [n for n in alertes if n["id"] not in etat["notifiees"]]
        print(f"{len(nouvelles)} nouvelle(s) news à envoyer.")
        if not nouvelles:
            return 0

        if len(nouvelles) <= MESSAGES_MAX:
            a_part, groupe = nouvelles, []
        else:
            # Les plus importantes à part, le reste dans un seul message.
            tri = sorted(nouvelles, key=lambda n: (-n["score"], -(n["date"] or maintenant)))
            a_part = sorted(tri[: MESSAGES_MAX - 1], key=lambda n: n["date"] or maintenant)
            groupe = tri[MESSAGES_MAX - 1:]

        try:
            if groupe:
                envoyer(resume(groupe, f"📰 <b>{len(groupe)} autres news</b>"))
                for n in groupe:
                    etat["notifiees"][n["id"]] = maintenant
            for n in a_part:
                envoyer(message(n))
                etat["notifiees"][n["id"]] = maintenant
        finally:
            sauver_etat(etat)
        return 0
    except ErreurTelegram as e:
        print(f"ERREUR : {e}")
        print("Vérifiez les secrets TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID, "
              "et que vous avez appuyé sur « Démarrer » dans la conversation avec votre bot.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
