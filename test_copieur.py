import asyncio
import io
import json
import time
import urllib.error

import pytest

import copieur as c

W, X, M = "W" * 44, "X" * 44, "M" * 44
# Recopiées du registre officiel @solana/spl-token-registry, et non du module :
# une faute de frappe y ferait ignorer en silence tous les trades en dollars.
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
WSOL = "So11111111111111111111111111111111111111112"


def tx(sol=0.0, avant=0, apres=0, signer=True, mint=M, extra=(), err=None):
    def b(m, q):
        return {"mint": m, "owner": W, "uiTokenAmount": {"amount": str(q)}}
    return {"blockTime": time.time(),
            "transaction": {"message": {"accountKeys": [{"pubkey": W, "signer": signer}]}},
            "meta": {"err": err, "fee": 5000, "preBalances": [10**10],
                     "postBalances": [10**10 + round(sol * 1e9) - 5000],
                     "preTokenBalances": [b(mint, avant)] + [b(m, a) for m, a, _ in extra],
                     "postTokenBalances": [b(mint, apres)] + [b(m, z) for m, _, z in extra]}}


ACHAT = dict(sol=-1, avant=0, apres=10**6)  # le trader paie 1000 lamports l'unité
BON = {"id": M, "symbol": "XYZ", "liquidity": 90000, "audit": {
    "mintAuthorityDisabled": True, "freezeAuthorityDisabled": True,
    "topHoldersPercentage": 20, "devBalancePercentage": 1}}


def test_analyser():
    a = c.analyser_tx(tx(**ACHAT), W)
    assert a["sens"] == "achat" and a["prix"] == pytest.approx(1e-6) and not a["en_usd"]
    assert c.analyser_tx(tx(-1, 500, 800), W)["garde"] == 800       # tout ce qu'il garde, pas l'achat seul
    # l'application fomo ajoute parfois une poussière d'un autre token à l'achat
    assert c.analyser_tx(tx(-1, 0, 10**6, extra=[(X, 0, 480)]), W)["mint"] == M
    assert c.analyser_tx(tx(-1, 0, 10**6, extra=[(X, 0, 10**5)]), W) is None  # lequel a-t-il acheté ?
    v = c.analyser_tx(tx(1, 400, 100), W)
    assert v["sens"] == "vente" and v["part"] == 0.75
    assert c.analyser_tx(tx(0, 0, 500), W) is None                  # airdrop
    assert c.analyser_tx(tx(-0.002, 0, 500), W) is None             # airdrop réclamé
    assert c.analyser_tx(tx(-1, 0, 500, signer=False), W) is None
    assert c.analyser_tx(tx(-1, 0, 500, err={"x": 1}), W) is None
    assert c.analyser_tx(tx(-1, 0, 500), X) is None
    assert c.analyser_tx(tx(-1, 500, 400, extra=[(X, 9, 0)]), W) is None  # dépôt dans un pool


@pytest.mark.parametrize("dollar", [USDC, USDT])
def test_trades_en_dollars(dollar):
    a = c.analyser_tx(tx(0, 0, 500, extra=[(dollar, 50_000_000, 0)]), W)
    assert (a["sens"], a["mint"], a["montant"], a["prix"], a["en_usd"]) == ("achat", M, "50 $", 0.1, True)
    assert c.analyser_tx(tx(0, 500, 0, extra=[(dollar, 0, 6_000_000)]), W)["sens"] == "vente"


def test_wsol_et_echange_entre_tokens():
    assert c.analyser_tx(tx(0, 0, 500, extra=[(WSOL, 2 * 10**9, 0)]), W)["montant"] == "2.00 SOL"
    v = c.analyser_tx(tx(0, 0, 500, extra=[(X, 9, 0)]), W)
    assert (v["sens"], v["mint"], v["part"]) == ("vente", X, 1.0)


def test_refus_token():
    assert c.refus_token(BON) == ""
    assert c.refus_token({})
    assert c.refus_token({**BON, "liquidity": 100})
    for k, valeur in [("mintAuthorityDisabled", None), ("freezeAuthorityDisabled", False),
                      ("isSus", True), ("topHoldersPercentage", 80),
                      ("topHoldersPercentage", None), ("devBalancePercentage", 46)]:
        assert c.refus_token({**BON, "audit": {**BON["audit"], k: valeur}}), k


def trader(**k):
    """Un trader de 100 jours : 300 trades, 50 coins, 5 000 $ devenus 9 000 $."""
    n = time.time() * 1000
    t = {"wallet": W, "counts": {"trades": 300, "buys": 150, "sells": 150}, "invested": 5000, "proceeds": 9000,
         "period": {"realized": 4000, "roi": 40, "days": {"maxSinglePnl": 1000}},
         "tokens": {"closed": 50, "profitable": 30}, "timing": {"firstTrade": n - 100 * 864e5, "lastTrade": n}}
    t.update(k)
    return t


def test_rythme_copiable():
    n = time.time()
    assert c.rythme_copiable(trader(), n)
    for change in ({"counts": {"trades": 9000, "buys": 4500, "sells": 4500}},     # 90 trades par jour
                   {"counts": {"trades": 300, "buys": 10, "sells": 290}},          # tokens reçus
                   {"tokens": {"closed": 50, "profitable": 49}},                   # trop beau
                   {"tokens": {"closed": 5, "profitable": 3}}, {"tokens": None},
                   {"timing": {"firstTrade": 0, "lastTrade": (n - 9 * 86400) * 1000}},
                   {"proceeds": 5100}, {"invested": 0}, {"period": {"realized": None}},
                   {"period": {**trader()["period"], "roi": 5}},
                   {"period": {**trader()["period"], "days": {"maxSinglePnl": 3000}}},
                   {"identity": {"type": "fomo", "tags": ["bot"]}}):
        assert not c.rythme_copiable(trader(**change), n), change


def test_pseudo():
    fomo = {"platformProfiles": {"fomo": {"handle": "toto"}}, "name": "Autre"}
    assert c.pseudo(trader(identity=fomo)) == "toto"
    assert c.pseudo(trader(identity={"name": "Autre"})) == "Autre"
    assert c.pseudo(trader(identity=None)) == "WWWW…WWWW"


def echange(heure, de, vers, q_de, q_vers, usd):
    return {"time": heure * 1000, "volume": {"usd": usd},
            "from": {"address": de, "amount": q_de}, "to": {"address": vers, "amount": q_vers}}


def test_lire_positions():
    a, b = c.lire_positions([  # dans le désordre, comme l'API
        echange(130, M, WSOL, 150, 3, 300), echange(100, WSOL, M, 1, 100, 100),
        echange(120, M, USDC, 50, 100, 100), echange(110, USDC, M, 100, 100, 100),
        echange(140, X, M, 5, 5, 50), echange(150, WSOL, X, 1, 10, 100), echange(160, WSOL, USDC, 1, 100, 100)])
    assert (a["mint"], a["debut"], a["prix"], a["fin"], a["mise"]) == (M, 100, 1.0, 130, 200)
    assert a["ventes"] == [(120, 0.25, 2.0), (130, 1.0, 2.0)]
    assert (b["mint"], b["fin"], b["ventes"]) == (X, None, [])


def test_gain_copie():
    frais = 0.97 / 1.03
    p = {"prix": 2.0, "ventes": [(1, 0.5, 4.0), (2, 1.0, 2.0)], "fin": 2}  # moitié à x2, le reste à x1
    assert c.gain_copie(p, 0, 0, 0) == pytest.approx(1.5 * frais - 1)
    assert c.gain_copie(p, 0, 0.1, 0.2) == pytest.approx(1.5 * 0.8 / 1.1 * frais - 1)
    p["ventes"], p["fin"] = [(1, 0.5, 4.0)], None                          # le reste n'est pas vendu
    assert c.gain_copie(p, 6.0, 0, 0) == pytest.approx((1 + 0.5 * 3 / 2) * frais - 1)
    assert c.gain_copie(p, 0, 0, 0) == pytest.approx(1 * frais - 1)
    assert c.gain_copie({"prix": 1e-9, "ventes": [(1, 1.0, 5.0)], "fin": 1}) == 10  # prix aberrant


@pytest.fixture
def marche(monkeypatch):
    """Faux Solana Tracker et faux Jupiter : 40 coins, revendus une heure après `fois` fois plus cher ;
    `apres` et `sortie` = prix par rapport au sien quand notre copie arrive."""
    class Marche:
        fois, apres, sortie, tokens, delai, demandes, pannes = [2.0], 1.0, 1.0, 40, 3600, [], set()
        createur, credits, invendus, attente = X, 2000, 0, c.ATTENTE["passage"]
    m, t0 = Marche(), time.time() - 40 * 86400

    def http_json(url, entetes=None):
        if "jup.ag" in url:
            mints = url.split("=")[1].split("%2C")
            if "/price/" in url:
                return {mint: {"usdPrice": 9.0} for mint in mints}
            return [{"id": mint, "dev": m.createur} for mint in mints]
        assert entetes == {"x-api-key": "cle"}
        chemin = url.split("solanatracker.io")[1]
        if chemin == "/credits":
            return {"credits": m.credits}
        m.demandes.append(chemin)
        if any(w in chemin for w in m.pannes):
            raise c.ErreurApi("code 429")
        if chemin.startswith("/v2/pnl/leaderboard/top"):
            assert "platform=fomo" in chemin
            if "days=30" in chemin:
                return {"traders": [trader(wallet="V" * 44, proceeds=30000), trader(wallet="R" * 44, counts={
                    "trades": 90000})], "pagination": {"nextCursor": None}}
            if "cursor=suite" in chemin:
                return {"traders": [trader(wallet="Z" * 44, proceeds=7000)], "pagination": {"nextCursor": None}}
            return {"traders": [trader(wallet="Y" * 44)], "pagination": {"nextCursor": "suite"}}
        if chemin.startswith("/wallet/"):
            return {"trades": [e for i in range(m.tokens) for e in (
                echange(t0 + i * 10000, WSOL, f"T{i}", 1, 100, 100),
                echange(t0 + i * 10000 + m.delai, f"T{i}", WSOL, 100, 1, 100 * m.fois[i % len(m.fois)]),
            )[:1 if i < m.invendus else 2]]}
        assert chemin.startswith("/price/history/timestamp?token=T")
        i, heure = (int(x) for x in chemin.removeprefix("/price/history/timestamp?token=T").split("&timestamp="))
        achat = abs(heure - (t0 + i * 10000 + m.attente)) < 2
        assert achat or abs(heure - (t0 + i * 10000 + m.delai + m.attente)) < 2
        return {"price": m.apres if achat else m.sortie * m.fois[i % len(m.fois)]}
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "cle")
    monkeypatch.setattr(c, "http_json", http_json)
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    monkeypatch.setattr(c.random, "shuffle", lambda l: None)
    m.demandes = []
    return m


def test_juger(marche):
    def juger():
        return c.juger(W, time.time(), marche.attente)
    assert juger()[:2] == (True, "+88% par copie, à 0% près (40 coins)")
    assert len(marche.demandes) == 1 + 2 * c.ESSAIS_PRIX
    marche.apres, marche.sortie = 1.1, 0.8              # vrais prix : 10 % plus cher, puis 20 % moins cher
    assert juger()[:2] == (True, "+37% par copie, à 0% près (40 coins)")
    marche.sortie = 0.3                                 # le coin s'effondre après sa vente
    assert juger()[:2] == (False, "-49% par copie, à 0% près (40 coins)")
    marche.apres, marche.sortie = 1.5, 1.0              # tout le monde achète derrière lui
    assert juger()[:2] == (False, "le prix monte trop vite après lui")
    marche.pannes = {"/price/"}                         # on ne sait pas : surtout ne pas conclure
    with pytest.raises(c.ErreurApi):
        juger()
    marche.pannes, marche.apres, marche.createur = set(), 1.0, W
    assert juger()[:2] == (False, "il crée lui-même une partie de ses coins")

    # refusé sans dépenser d'autres requêtes
    marche.createur = X
    for fois, texte in (([0.9], "-22% par copie"),
                        ([0.1, 0.1, 0.1, 4.5], "+4% par copie, à 44% près"),  # trop incertain
                        ([90.0] + [0.9] * 39, "+4% par copie"),              # un seul coup de chance
                        ([3.0] * 20 + [0.9] * 20, "+70% par copie")):         # il ne gagne plus
        marche.fois = fois
        marche.demandes.clear()
        bon, resultat, _ = juger()
        assert not bon and resultat.startswith(texte), resultat
        assert len(marche.demandes) == 1
    marche.fois, marche.delai = [2.0], 600              # revendu avant qu'on arrive…
    assert juger()[:2] == (False, "trop peu de coins gardés assez longtemps (0)")
    marche.attente = c.ATTENTE["marche"]                # … sauf si le bot écoute en continu
    assert juger()[:2] == (True, "+88% par copie, à 0% près (40 coins)")
    marche.attente, marche.delai, marche.tokens = c.ATTENTE["passage"], 3600, 24
    assert juger()[:2] == (False, "trop peu de coins gardés assez longtemps (24)")
    marche.tokens, marche.invendus = 40, 40             # jamais vendus : comptés à la moitié du prix actuel
    marche.fois = [2.0]
    with pytest.raises(c.ErreurApi):
        juger()                                         # aucune vente : rien à mesurer


def test_trouver_traders(marche, capsys, monkeypatch):
    marche.attente = c.ATTENTE["marche"]
    bons = c.trouver_traders()  # R est un robot ; V a le meilleur rendement
    assert {t["wallet"][0] for t in bons} == {"V", "Y", "Z"} and bons[0]["nom"] == "VVVV…VVVV"
    assert "✅ VVVV…VVVV : +88% par copie" in capsys.readouterr().out
    lus = [d[8] for d in marche.demandes if d.startswith("/wallet/")]
    assert lus == ["V", "Y", "Z"]                       # les plus prometteurs d'abord
    assert [t["wallet"][0] for t in c.trouver_traders(ecartes={"V" * 44, "Z" * 44})] == ["Y"]
    suivi = {"wallet": W, "nom": "Suivi", "resultat": "?"}
    assert "Suivi" in {t["nom"] for t in c.trouver_traders(suivis=[suivi])}  # absent du classement du jour
    monkeypatch.setattr(c, "NB_TRADERS", 2)
    assert len(c.trouver_traders()) == 2
    monkeypatch.setattr(c, "LECTURES_MAX", 1)
    assert [t["wallet"][0] for t in c.trouver_traders()] == ["V"]
    monkeypatch.setattr(c, "LECTURES_MAX", 50)
    monkeypatch.setattr(c, "NB_TRADERS", 5)
    marche.pannes = {"/wallet/Y"}
    assert {t["wallet"][0] for t in c.trouver_traders()} == {"V", "Z"}
    marche.pannes = {"/wallet/"}  # quota épuisé : surtout ne pas conclure « aucun trader »
    with pytest.raises(c.ErreurApi):
        c.trouver_traders()
    marche.pannes.clear()
    marche.demandes.clear()
    marche.credits = c.QUOTA_MIN - 1
    with pytest.raises(c.ErreurApi, match="requêtes gratuites"):
        c.trouver_traders()
    assert not marche.demandes
    assert [t["wallet"] for t in c.trouver_traders(wallets=[W])] == [W]
    assert not any("leaderboard" in d for d in marche.demandes)


def test_transaction_relue_si_serveur_sature(monkeypatch):
    reponses = [c.ErreurApi("code 429"), {"result": None}, {"result": {"ok": 1}}]

    def http_json(*a, **k):
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(c, "http_json", http_json)
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    assert c.lire_transaction("S") == {"ok": 1}


def test_service_sature_et_sans_route(monkeypatch):
    reponses = [(429, b"lent"), (429, b"lent"), (200, b'{"outAmount": "7"}'),
                (400, b'{"errorCode":"TOKEN_NOT_TRADABLE"}'), (400, b'{"errorCode":"NO_ROUTES_FOUND"}'),
                (500, b"panne")]

    def urlopen(req, timeout):
        code, corps = reponses.pop(0)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(corps))
        return io.BytesIO(corps)
    monkeypatch.setattr(c.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    assert c.coter(WSOL, M, 1) == 7
    for _ in range(2):
        with pytest.raises(c.SansRoute):
            c.coter(WSOL, M, 1)
    with pytest.raises(c.ErreurApi) as e:
        c.coter(WSOL, M, 1)
    assert not isinstance(e.value, c.SansRoute)


def test_fichier_de_reglages(tmp_path, monkeypatch):
    f = tmp_path / "copieur.env"
    f.write_text('# note=1\nTEST_A = "abc"\nTEST_B=0,25\nTEST_C=fichier\n', encoding="utf-8-sig")
    for nom in ("TEST_A", "TEST_B"):  # setenv puis delenv : pytest nettoie après le test
        monkeypatch.setenv(nom, "")
        monkeypatch.delenv(nom)
    monkeypatch.setenv("TEST_C", "environnement")
    c.charger_reglages(f)
    c.charger_reglages(tmp_path / "absent")
    assert c.reglage("TEST_A", "") == "abc"
    assert c.reglage("TEST_B", 0.1) == 0.25
    assert c.reglage("TEST_C", "") == "environnement"


@pytest.fixture
def bot(tmp_path, monkeypatch):
    """1 token = 1000 lamports au départ ; prix modifiable, None = aucune route. 1 SOL = 100 $."""
    liste = tmp_path / "traders.json"
    toto = {"wallet": W, "nom": "<Toto>", "resultat": "+9%"}
    liste.write_text(json.dumps({"date": 0, "marche": [toto], "passage": [{**toto, "resultat": "+8%"}]}))
    monkeypatch.setattr(c, "TRADERS", liste)
    b = c.Copieur(c.Portefeuille(tmp_path / "etat" / "copieur.json"))
    b.traders, b.prix, b.messages, b.solde_trader = {W}, 1000.0, [], 10**6

    def coter(entree, sortie, q):
        if sortie == c.USDC:
            return int(q / 10)
        if b.prix is None:
            raise c.SansRoute("x")
        return int(q / b.prix) if entree == c.SOL else int(q * b.prix)

    async def dire(t):
        b.messages.append(t)
        return b.telegram_marche
    b.telegram_marche = True
    monkeypatch.setattr(c, "coter", coter)
    monkeypatch.setattr(c, "infos_token", lambda m: BON)
    monkeypatch.setattr(c, "solde_token", lambda w, m: b.solde_trader)
    b.dire = dire
    return b


def jouer(b, monkeypatch, *txs):
    async def f():
        for n, t in enumerate(txs):
            monkeypatch.setattr(c, "lire_transaction", lambda s, t=t: t)
            await b.sur_signature(W, f"{time.time()}{n}")
        await asyncio.sleep(0)
    asyncio.run(f())


def surveiller(b):
    async def f():
        await b.surveiller_position(M)
        await asyncio.sleep(0)
    asyncio.run(f())


def test_achat_puis_ventes(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert bot.p.positions[M]["symbole"] == "XYZ"
    assert bot.p.e["solde"] == pytest.approx(10 - 0.101)
    assert "+1% par rapport au sien" in bot.messages[0] and "Comme &lt;Toto&gt;, qui a mis 1.00 SOL" in bot.messages[0]
    bot.prix = 2000.0
    jouer(bot, monkeypatch, tx(1, 500, 250), tx(1, 250, 0))
    assert not bot.p.positions
    assert bot.p.e["solde"] > 10.08
    assert bot.p.e["traders"][W]["gagnantes"] == 1
    assert c.Portefeuille(bot.p.fichier).e == bot.p.e
    assert "&lt;Toto&gt; : +0.093 SOL, copies gagnantes : 1 sur 1" in bot.bilan()
    assert "10.09 SOL (+0.9%)" in bot.bilan()


def test_refus(bot, monkeypatch, capsys):
    def refuse(raison, t=None):
        jouer(bot, monkeypatch, t or tx(**ACHAT))
        assert not bot.p.positions and raison in capsys.readouterr().out, raison

    def il_y_a(minutes):
        t = tx(**ACHAT)
        t["blockTime"] -= 60 * minutes
        return t
    refuse("trop tard (2 h)", il_y_a(120))
    bot.solde_trader = 9 * 10**5
    refuse("déjà commencé à revendre", il_y_a(45))
    bot.solde_trader, bot.prix = 10**6, 1300.0
    refuse("prix déjà +31%")
    refuse("prix déjà +31%", tx(0, 0, 10**6, extra=[(USDC, 100_000_000, 0)]))  # payé en dollars
    bot.prix, bot.p.e["gain_jour"] = 1000.0, -9
    refuse("perte maximale du jour")
    bot.p.e["gain_jour"], bot.traders = 0, set()
    refuse("")                                          # trader plus suivi
    assert not bot.messages
    bot.traders = {W}
    jouer(bot, monkeypatch, il_y_a(45))                 # il garde tout : on copie, même 45 minutes après
    assert M in bot.p.positions and "il y a 45 min" in bot.messages[0]


def test_petites_ventes_regroupees(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[M]["quantite"]
    jouer(bot, monkeypatch, tx(1, 100, 90))
    surveiller(bot)
    assert bot.p.positions[M]["quantite"] == depart
    jouer(bot, monkeypatch, tx(1, 90, 70))
    assert bot.p.positions[M]["quantite"] == pytest.approx(depart * 0.7, abs=1)
    surveiller(bot)
    assert bot.p.positions[M]["quantite"] == pytest.approx(depart * 0.7, abs=1)


def test_pas_de_miettes(bot, monkeypatch):
    """Vendre 85 % ne laisserait presque rien : on vend tout."""
    jouer(bot, monkeypatch, tx(**ACHAT), tx(1, 100, 15))
    assert not bot.p.positions and bot.p.e["traders"][W]["copies"] == 1


def test_garder_comme_lui(bot, monkeypatch):
    """Tant qu'il garde, on garde, quel que soit le prix. Sauf après 30 jours, ou si le coin est invendable."""
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[M]["quantite"]
    for bot.prix in (100.0, 9000.0):
        surveiller(bot)
        assert bot.p.positions[M]["quantite"] == depart
    assert "valeur 0.88 SOL" in bot.bilan()             # au prix du moment, pas au prix d'achat
    bot.p.positions[M]["ouvert"] -= 31 * 86400
    surveiller(bot)
    assert not bot.p.positions and "30 jours" in bot.messages[-1]
    bot.prix = 1000.0
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = None
    for _ in range(c.ESSAIS_SANS_ROUTE):
        surveiller(bot)
    assert not bot.p.positions and "perte totale" in bot.messages[-1]


def test_vente_ratee_est_reprise(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.prix = None
    jouer(bot, monkeypatch, tx(1, 500, 0))
    assert M in bot.p.positions
    bot.prix = 1000.0
    surveiller(bot)
    assert not bot.p.positions and "le trader vend" in bot.messages[-1]


def test_vente_jamais_vue_est_rattrapee(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    bot.solde_trader = 0
    for attendu in (True, False):  # il faut deux contrôles de suite
        bot.p.positions[M]["ouvert"] -= c.CONTROLE_TRADER + 1
        bot.controles.clear()
        surveiller(bot)
        assert (M in bot.p.positions) is attendu
    assert "n'a plus ce token" in bot.messages[-1]


def test_vente_pendant_un_achat(bot, monkeypatch):
    """Le trader revend aussitôt, et sa vente est lue avant son achat : on revend quand même."""
    txs = {"A": tx(**ACHAT), "V": tx(1, 500, 0)}
    monkeypatch.setattr(c, "lire_transaction",
                        lambda s: (time.sleep(0.15 if s == "A" else 0), txs[s])[1])

    async def f():
        await asyncio.gather(bot.sur_signature(W, "A"), bot.sur_signature(W, "V"))
        await asyncio.sleep(0)
    asyncio.run(f())
    assert not bot.p.positions and bot.p.e["traders"][W]["copies"] == 1


class Chaine:
    """Fausse blockchain : les transactions d'un wallet, une par minute depuis 80 minutes."""
    def __init__(self, monkeypatch):
        self.txs, self.illisibles, self.lues = {}, set(), []
        monkeypatch.setattr(c, "rpc", self.rpc)
        monkeypatch.setattr(c, "lire_transaction", self.lire)

    def ajouter(self, signature, t):
        t["blockTime"] = int(time.time()) - 60 * (80 - len(self.txs))
        self.txs[signature] = t

    def rpc(self, methode, wallet, options):
        assert methode == "getSignaturesForAddress"
        noms = list(self.txs)[::-1]
        if options.get("until") in noms:                # comme le vrai serveur : introuvable = toute la liste
            noms = noms[:noms.index(options["until"])]
        return [{"signature": n, "err": self.txs[n]["meta"]["err"], "blockTime": self.txs[n]["blockTime"]}
                for n in noms[:options["limit"]]]

    def lire(self, signature):
        self.lues.append(signature)
        if signature in self.illisibles:
            raise c.ErreurApi("illisible")
        return self.txs[signature]


def test_passage(bot, monkeypatch):
    """Des tours séparés, comme sur GitHub : chaque tour relit l'état laissé par le précédent."""
    monkeypatch.delenv("SOLANATRACKER_API_KEY", raising=False)
    monkeypatch.setattr(c, "CONTROLE_TRADER", 0)
    chaine, dire = Chaine(monkeypatch), bot.dire

    async def sans_attendre(s):
        pass
    monkeypatch.setattr(c.asyncio, "sleep", sans_attendre)

    def tour():
        b = c.Copieur(c.Portefeuille(bot.p.fichier, "passage"))
        b.dire = dire
        bot.messages.clear()
        chaine.lues.clear()
        asyncio.run(b.passage())
        return b.p

    def repere(p):
        return p.e["reperes"][W]["signature"]
    spam = {"sol": 0, "avant": 5, "apres": 5}
    chaine.ajouter("VIEIL ACHAT", tx(**ACHAT))
    p = tour()
    assert "Copieur en marche" in bot.messages[0] and "&lt;Toto&gt; : +8%" in bot.messages[1]
    assert not p.positions and not chaine.lues          # on ne copie que ce qui vient après
    assert repere(tour()) == "VIEIL ACHAT" and not bot.messages

    chaine.ajouter("SPAM", tx(**spam))
    chaine.ajouter("ACHAT", tx(**ACHAT))
    chaine.ajouter("ECHEC", tx(-1, 0, 9, err={"x": 1}))
    p = tour()
    assert M in p.positions and "Achat fictif" in bot.messages[0] and len(bot.messages) == 1
    assert chaine.lues == ["SPAM", "ACHAT"] and repere(p) == "ACHAT"

    chaine.ajouter("VENTE 1", tx(1, 10**6, 6 * 10**5))
    chaine.ajouter("VENTE 2", tx(1, 6 * 10**5, 0))
    chaine.illisibles = {"VENTE 1"}
    assert M in tour().positions and chaine.lues == ["VENTE 1"]  # on attend, sans sauter à la vente 2
    chaine.illisibles.clear()
    p = tour()
    assert chaine.lues == ["VENTE 1", "VENTE 2"] and not p.positions and p.e["traders"][W]["copies"] == 1
    assert "(en partie)" in bot.messages[0] and "Vente fictive" in bot.messages[1]
    assert repere(p) == "VENTE 2"

    avant = bot.p.fichier.read_bytes()                  # rien d'utile : l'état ne bouge pas
    for i in range(c.RELECTURE_MAX):
        chaine.ajouter(f"SPAM {i}", tx(**spam))
    tour()
    assert bot.p.fichier.read_bytes() == avant and len(chaine.lues) == c.RELECTURE_MAX
    chaine.ajouter("SPAM DE TROP", tx(**spam))
    assert repere(tour()) == "SPAM DE TROP"

    chaine.ajouter("ACHAT REVENDU", tx(**ACHAT))        # acheté et revendu entre deux tours
    chaine.ajouter("REVENTE", tx(1, 10**6, 0))
    bot.solde_trader = 0
    p = tour()
    assert not p.positions and not bot.messages and repere(p) == "REVENTE"

    bot.solde_trader = 10**6
    chaine.ajouter("BIZARRE", {"meta": {"err": None}})  # ne doit pas bloquer la suite
    chaine.ajouter("ACHAT 2", tx(**ACHAT))
    en_panne = lambda *a: (_ for _ in ()).throw(c.ErreurApi("code 503"))
    with monkeypatch.context() as m:
        m.setattr(c, "infos_token", en_panne)
        assert not tour().positions and repere(p) == "REVENTE"  # Jupiter en panne : on y reviendra
    p = tour()
    assert M in p.positions and repere(p) == "ACHAT 2"
    p.e["reperes"][W]["signature"] = "DISPARUE"         # repère perdu : ne pas rejouer les anciennes ventes
    p.sauver()
    p = tour()
    assert M in p.positions and "VENTE 1" not in chaine.lues and "REVENTE" not in chaine.lues
    p.positions.clear()

    p.e["traders"][W] = {"copies": c.ESSAI_TRADER, "gagnantes": 0, "gain": -0.1}
    p.sauver()
    p = tour()                                          # trader perdant : écarté, et on le dit
    assert bot.messages == [c.AUCUN] and p.e["reperes"] == {}


def veiller(bot, fin, secondes=3):
    """Laisse tourner la vraie boucle jusqu'à ce que `fin()` soit vrai."""
    async def f():
        t = asyncio.create_task(bot.boucle_veille())
        limite = time.time() + secondes
        while not fin() and time.time() < limite:
            await asyncio.sleep(0.01)
        t.cancel()
        await asyncio.gather(*bot.taches, return_exceptions=True)
    asyncio.run(f())
    assert fin()


def test_veille(bot, monkeypatch):
    """Trades vus dans l'ordre ; un serveur en retard ou en panne ne fait rien rejouer ni rien perdre."""
    monkeypatch.setattr(c, "PAUSE_VEILLE", 0.002)
    chaine = Chaine(monkeypatch)
    chaine.ajouter("VIEUX", tx(**ACHAT))
    repere = lambda: bot.p.e["reperes"].get(W, {}).get("signature")
    veiller(bot, lambda: repere() == "VIEUX")           # trader tout juste choisi : on ne copie que la suite
    assert not chaine.lues

    chaine.ajouter("A", tx(**ACHAT))
    veiller(bot, lambda: M in bot.p.positions and repere() == "A")
    chaine.ajouter("V", tx(1, 10**6, 5 * 10**5))
    veiller(bot, lambda: repere() == "V")
    assert "Achat" in bot.messages[0] and "(en partie)" in bot.messages[1]
    assert chaine.lues == ["A", "V"]

    # Après un redémarrage, un serveur en retard ne connaît pas encore « V » : la vente n'est pas recomptée.
    reste, demandes = bot.p.positions[M]["quantite"], []
    bot.vues.clear()
    with monkeypatch.context() as m:
        m.setattr(c, "RELECTURE_MAX", 0)
        m.setattr(c, "rpc", lambda *a: demandes.append(a) or [
            {"signature": n, "err": None, "blockTime": chaine.txs[n]["blockTime"]} for n in ("A", "VIEUX")])
        veiller(bot, lambda: len(demandes) > 5)
    assert repere() == "V" and bot.p.positions[M]["quantite"] == reste and chaine.lues == ["A", "V"]

    # Solana ne répond plus ; le trader vend le reste pendant ce temps.
    bot.messages.clear()
    chaine.ajouter("FIN", tx(1, 5 * 10**5, 0))
    with monkeypatch.context() as m:
        m.setattr(c, "SILENCE_MAX", 0.05)
        m.setattr(c, "rpc", lambda *a: (_ for _ in ()).throw(c.ErreurApi("code 503")))

        def reparer():
            if bot.messages:
                m.setattr(c, "rpc", chaine.rpc)
            return len(bot.messages) == 3
        veiller(bot, reparer)
    assert "ne répond plus" in bot.messages[0] and not bot.p.positions
    assert sorted("Vente" in t for t in bot.messages[1:]) == [False, True]  # la vente, et « répond de nouveau »


def test_choisir_traders(bot, monkeypatch):
    """Une panne n'est signalée qu'une fois ; le choix dure dix jours, même après un redémarrage."""
    choisi = {"wallet": X, "nom": "Titi", "resultat": "+9% par copie"}
    reponses = [c.ErreurApi("code 401"), c.ErreurApi("code 401"), [choisi], KeyError("period"), []]

    def trouver_traders(ecartes, wallets, suivis, attente):
        assert suivis == bot.p.e["selection"]["traders"] and not wallets
        assert attente == c.ATTENTE["marche"]
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(c, "trouver_traders", trouver_traders)

    def tour(b=bot, **avance):
        """Un tour, avec une horloge avancée ; renvoie les messages envoyés."""
        for cle, secondes in avance.items():
            if cle == "selection":
                b.p.e["selection"]["date"] -= secondes
            else:
                b.p.e[cle] -= secondes
        bot.messages.clear()
        asyncio.run(b.choisir_traders())
        return bot.messages
    monkeypatch.delenv("SOLANATRACKER_API_KEY", raising=False)
    assert ["&lt;Toto&gt;" in m for m in tour()] == [True] and bot.traders == {W}  # sans clé : la liste de départ
    assert not tour()
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "cle")
    bot.telegram_marche = False  # token mal recopié : ne pas dépenser le quota du mois pour rien
    assert len(tour()) == 1 and len(reponses) == 5
    bot.telegram_marche = True
    messages = tour()
    assert "Je cherche" in messages[0] and "impossible" in messages[1] and len(messages) == 2
    assert not tour() and len(reponses) == 4            # on n'insiste pas avant six heures
    assert not tour(prochain_essai=6 * 3600) and len(reponses) == 3
    assert ["Titi" in m for m in tour(prochain_essai=6 * 3600)] == [True] and bot.traders == {X}

    autre = c.Copieur(c.Portefeuille(bot.p.fichier))    # redémarrage, avec un wallet en plus
    autre.dire = bot.dire
    monkeypatch.setenv("COPIEUR_WALLETS", f"{W}, pas-un-wallet")
    assert ["non vérifié" in m for m in tour(autre)] == [True] and autre.traders == {W, X}
    monkeypatch.delenv("COPIEUR_WALLETS")
    assert len(tour(autre)) == 1 and not tour(autre) and len(reponses) == 2

    # une erreur imprévue garde les traders actuels ; une recherche sans résultat les enlève
    bot.p = autre.p
    messages = tour(selection=(c.JOURS_SELECTION + 1) * 86400)
    assert "KeyError" in messages[1] and bot.traders == {X}
    assert tour(prochain_essai=6 * 3600) == [c.AUCUN] and bot.traders == set() and not reponses


def test_mode(bot, monkeypatch, tmp_path):
    """Chaque mode a ses traders et juge les suivants avec son propre retard ; une liste plus récente passe devant."""
    attentes, etat = [], tmp_path / "commun" / "copieur.json"
    monkeypatch.setattr(c, "trouver_traders", lambda ecartes, wallets, suivis, attente: attentes.append(attente) or suivis)

    def tour(mode, cle):
        monkeypatch.setenv("SOLANATRACKER_API_KEY", cle)
        b = c.Copieur(c.Portefeuille(etat, mode))
        b.dire = bot.dire
        bot.messages.clear()
        asyncio.run(b.choisir_traders())
        return bot.messages[-1] if bot.messages else ""
    assert "+9%" in tour("marche", "cle")
    assert tour("marche", "cle") == ""                  # déjà cherché et déjà annoncé
    assert "+8%" in tour("passage", "cle") and attentes == [5, 25 * 60]
    titi = {"wallet": X, "nom": "Titi", "resultat": "+7%"}
    c.TRADERS.write_text(json.dumps({"date": time.time() + 9, "marche": [], "passage": [titi]}))
    assert "Titi" in tour("passage", "")


def test_bilan_du_jour(bot, monkeypatch):
    """Un message par jour où il s'est passé quelque chose, sinon un par semaine."""
    def matin(jour):
        bot.messages.clear()
        monkeypatch.setattr(c.time, "gmtime", lambda *a: time.struct_time((2027, 1, jour, 0, 9, 0, (jour + 3) % 7, jour, 0)))
        asyncio.run(bot.bilan_du_jour())
        return len(bot.messages)
    assert [matin(j) for j in (5, 6, 11, 11, 12)] == [0, 0, 1, 1 - 1, 0]  # le 11 janvier 2027 est un lundi
    jouer(bot, monkeypatch, tx(**ACHAT))
    assert matin(12) == 0 and matin(13) == 1 and "Coins gardés en ce moment : 1" in bot.messages[0]
    assert matin(14) == 0


def test_dire(tmp_path, monkeypatch, capsys):
    """Le bot doit savoir si son message est arrivé, sans jamais écrire le token dans le journal."""
    envoyes, b = [], c.Copieur(c.Portefeuille(tmp_path / "etat" / "copieur.json"))
    monkeypatch.setattr(c.radar, "envoyer", envoyes.append)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert asyncio.run(b.dire("un")) is True and not envoyes  # sans Telegram : journal seulement
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "colle-ton-token-ici")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    assert asyncio.run(b.dire("deux")) is False and not envoyes
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    assert asyncio.run(b.dire("<b>trois</b>")) is True and envoyes == ["<b>trois</b>"]

    def refuse(texte):
        raise c.radar.ErreurTelegram("Telegram ne reconnaît pas ce token (code 401).")
    monkeypatch.setattr(c.radar, "envoyer", refuse)
    assert asyncio.run(b.dire("quatre")) is False
    journal = capsys.readouterr().out
    assert all(m in journal for m in ("un", "deux", "trois", "quatre", "ne ressemble pas", "code 401"))
    assert "AAAA" not in journal


def test_verifier(marche, monkeypatch, capsys):
    """Le résultat part sur Telegram même quand une clé est mauvaise : sans terminal, c'est le seul moyen."""
    envoyes = []
    monkeypatch.setattr(c, "tracker", lambda chemin: {"credits": 1234})
    monkeypatch.setattr(c, "coter", lambda *a: 5)
    monkeypatch.setattr(c, "rpc", lambda *a: [5])
    monkeypatch.setattr(c.radar, "envoyer", envoyes.append)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    assert c.verifier() is True and "1 234 requêtes restantes" in envoyes[0]
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "")      # facultative : le bot garde sa liste de traders
    assert c.verifier() is True and "➖ Solana Tracker : pas de clé" in envoyes[1]
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "mauvaise")
    monkeypatch.setattr(c, "tracker", lambda chemin: c.http_json("x"))
    monkeypatch.setattr(c, "http_json", lambda url: (_ for _ in ()).throw(c.ErreurApi("code 401")))
    assert c.verifier() is False and "❌ Solana Tracker (recherche de traders) : code 401" in envoyes[2]
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    with pytest.raises(c.radar.ErreurTelegram):
        c.verifier()
    assert len(envoyes) == 3 and "AAAA" not in capsys.readouterr().out
