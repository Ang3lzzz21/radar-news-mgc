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
    assert a["sens"] == "achat" and a["prix"] == pytest.approx(1e-6)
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
    assert (a["sens"], a["mint"], a["montant"], a["prix"]) == ("achat", M, "50 $", None)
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
    t = {"wallet": W, "counts": {"trades": 300, "buys": 150, "sells": 150},
         "period": {"realized": 8000, "volume": 90000, "tradingDays": 20,
                    "days": {"maxSinglePnl": 1000, "losing": 4}},
         "tokens": {"closed": 50, "profitable": 30}, "timing": {"lastTrade": time.time() * 1000}}
    t.update(k)
    return t


def test_rythme_humain():
    n = time.time()
    assert c.rythme_humain(trader(), n)
    for change in ({"counts": {"trades": 90000, "buys": 45000, "sells": 45000}},   # robot
                   {"counts": {"trades": 300, "buys": 10, "sells": 290}},          # tokens reçus
                   {"tokens": {"closed": 50, "profitable": 49}},                   # trop beau
                   {"tokens": {"closed": 0, "profitable": 0}},
                   {"timing": {"lastTrade": (n - 9 * 86400) * 1000}}, {"period": {"realized": None}},
                   {"period": {**trader()["period"], "days": {"losing": 0}}},
                   {"period": {**trader()["period"], "days": {"losing": 4, "maxSinglePnl": 7000}}},
                   {"identity": {"type": "kol", "tags": ["bot"]}}):
        assert not c.rythme_humain(trader(**change), n), change


def echange(heure, de, vers, q_de, q_vers, usd, capi=10**6):
    return {"time": heure * 1000, "volume": {"usd": usd},
            "from": {"address": de, "amount": q_de, "marketCap": capi},
            "to": {"address": vers, "amount": q_vers, "marketCap": capi}}


def test_lire_positions():
    a, b = c.lire_positions([  # dans le désordre, comme l'API
        echange(130, M, WSOL, 150, 3, 300), echange(100, WSOL, M, 1, 100, 100),
        echange(120, M, USDC, 50, 100, 100), echange(110, USDC, M, 100, 100, 100),
        echange(140, X, M, 5, 5, 50), echange(150, WSOL, X, 1, 10, 100, 777), echange(160, WSOL, USDC, 1, 100, 100)])
    assert (a["mint"], a["debut"], a["prix"], a["fin"]) == (M, 100, 1.0, 130)
    assert a["ventes"] == [(120, 0.25, 2.0), (130, 1.0, 2.0)]
    assert (b["mint"], b["fin"], b["ventes"], b["capitalisation"]) == (X, None, [], 777)


def test_rejouer():
    def p(ventes=()):
        return {"debut": 1000, "prix": 1.0, "ventes": list(ventes), "fin": None}
    # 2 % perdus à l'achat et à la vente, puis 1 % de la mise par ordre
    assert c.rejouer(p([(1100, 1.0, 9)]), [(1000, 1), (1050, 1.5), (1104, 2)]) == pytest.approx(
        2 * 0.98 / 1.02 - 1 - 0.02)
    # ventes en deux fois : 50 % à 1.5, le reste à 1.2
    assert c.rejouer(p([(1050, .5, 9), (1100, 1.0, 9)]), [(1000, 1), (1054, 1.5), (1104, 1.2)]) == pytest.approx(
        (1.5 + 1.2) / 2 * 0.98 / 1.02 - 1 - 0.03)
    assert c.rejouer(p(), [(1000, 1), (1003, 1.14)]) is None         # déjà trop monté
    assert c.rejouer(p(), []) is None
    # jamais revendu par le trader : le stop nous sort au prix du moment, pas à -30 %
    assert c.rejouer(p(), [(1000, 1), (1030, 0.4), (5000, 9)]) == pytest.approx(0.4 * 0.98 / 1.02 - 1 - 0.02)
    # +150 % : la moitié est vendue, le reste à la fin
    assert c.rejouer(p(), [(1000, 1), (1030, 2.5), (1200, 2)]) == pytest.approx(
        (2.5 + 2) / 2 * 0.98 / 1.02 - 1 - 0.03)


def test_lire_prix(monkeypatch):
    demandes = []

    def tracker(chemin, **k):
        demandes.append((k["type"], k["time_from"], k["time_to"]))
        return {"oclhv": [{"time": k["time_from"], "close": 1.0}, {"time": k["time_from"] + 1, "close": 999.0},
                          {"time": k["time_from"] + 2, "close": 0}]}
    monkeypatch.setattr(c, "tracker", tracker)
    # le prix payé par le trader sert de départ : souvent, personne n'échange juste après lui
    assert c.lire_prix({"mint": M, "debut": 1000, "prix": 1.1, "fin": 1100}) == [(1000, 1.1), (1000, 1.0)]
    assert demandes == [("1s", 1000, 1130)]
    demandes.clear()  # gardé plusieurs jours : on s'arrête comme le bot, après 24 h
    assert c.lire_prix({"mint": M, "debut": 1000, "prix": 1.0, "fin": None}) == [
        (1000, 1.0), (1000, 1.0), (2859, 1.0)]
    assert demandes == [("1s", 1000, 2800), ("1m", 2800, 1000 + 86400 + 30)]
    monkeypatch.setattr(c, "tracker", lambda *a, **k: {"oclhv": []})
    assert c.lire_prix({"mint": M, "debut": 1000, "prix": 1.0, "fin": 1100}) == []


@pytest.fixture
def marche(monkeypatch):
    """Faux Solana Tracker : un wallet, 40 tokens ; `fois` = prix de revente, `apres` = prix 4 s après lui."""
    class Marche:
        fois, apres, liquidite, tokens, demandes, pannes = [2.0], 1.0, 90000, 40, [], set()
        jupiter_en_panne = False
    m, t0 = Marche(), time.time() - 5 * 86400

    def http_json(url, entetes=None):
        if "jup.ag" in url:
            if m.jupiter_en_panne:
                raise c.ErreurApi("code 429")
            return [{"id": url.split("query=")[1], "liquidity": m.liquidite}]
        assert entetes == {"x-api-key": "cle"}
        chemin = url.split("solanatracker.io")[1]
        m.demandes.append(chemin)
        if any(w in chemin for w in m.pannes):
            raise c.ErreurApi("code 429")
        if chemin.startswith("/v2/pnl/leaderboard/kols"):
            return {"traders": [trader(identity={"name": "Connu"}), trader(wallet="P" * 44, period={
                "realized": 6000, "volume": 900000, "tradingDays": 20})]}
        if chemin.startswith("/v2/pnl/leaderboard/top"):
            page2 = "cursor=suite" in chemin
            return {"traders": [trader(wallet=("Z" if page2 else "Y") * 44), trader(wallet="R" * 44, counts={
                "trades": 90000})], "pagination": {"nextCursor": None if page2 else "suite"}}
        if chemin.startswith("/wallet/"):
            return {"trades": [e for i in range(m.tokens) for e in (
                echange(t0 + i * 1000, WSOL, f"T{i}", 1, 100, 100),
                echange(t0 + i * 1000 + 60, f"T{i}", WSOL, 100, 1, 100))]}
        i = int(chemin.split("?")[0].removeprefix("/chart/T"))
        d = int(t0 + i * 1000)
        return {"oclhv": [{"time": d, "close": 1.0}, {"time": d + 3, "close": m.apres},
                          {"time": d + 62, "close": m.fois[i % len(m.fois)]}]}
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "cle")
    monkeypatch.setattr(c, "http_json", http_json)
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    monkeypatch.setattr(c.random, "shuffle", lambda l: None)
    m.demandes = []
    return m


def test_juger(marche):
    n = time.time()
    bon, texte = c.juger(W, n)
    assert bon and texte == "+90% par copie, à 0% près (24 copies)"
    assert len(marche.demandes) == 1 + 8 + 24
    marche.liquidite = 3                                # tokens tombés à zéro
    assert c.juger(W, n)[0] is False and "arnaques" in c.juger(W, n)[1]
    marche.jupiter_en_panne = True                      # on ne sait pas : surtout ne pas accuser le trader
    with pytest.raises(c.ErreurApi):
        c.juger(W, n)
    marche.jupiter_en_panne = False
    marche.liquidite, marche.fois = 90000, [0.9]        # copie perdante : on s'arrête au premier essai
    marche.demandes.clear()
    assert c.juger(W, n) == (False, "-16% par copie (8 copies)")
    assert len(marche.demandes) == 1 + 8
    marche.fois = [3.0] * 8 + [3.0, 0.4, 0.4, 0.9] * 8  # le second essai ne confirme pas le premier
    assert c.juger(W, n) == (False, "+11% par copie, à 35% près (24 copies)")
    marche.fois, marche.apres = [2.0], 1.5              # tout le monde achète derrière lui
    assert c.juger(W, n) == (False, "le prix monte trop vite après lui")
    marche.apres, marche.tokens = 1.0, 19
    assert c.juger(W, n) == (False, "trop peu de trades sur des tokens assez gros (19)")


def test_trouver_traders(marche, capsys):
    bons = c.trouver_traders()  # le wallet P gagne trop peu par rapport à son volume, R est un robot
    assert [(t["wallet"][0], t["nom"]) for t in bons] == [("W", "Connu"), ("Y", "YYYY…YYYY"), ("Z", "ZZZZ…ZZZZ")]
    assert "✅ Connu : +90% par copie" in capsys.readouterr().out
    assert [t["wallet"][0] for t in c.trouver_traders(ecartes={W, "Z" * 44})] == ["Y"]
    marche.pannes = {"/wallet/Y"}
    assert [t["wallet"][0] for t in c.trouver_traders()] == ["W", "Z"]
    marche.pannes = {"/wallet/"}  # quota épuisé : surtout ne pas conclure « aucun trader »
    with pytest.raises(c.ErreurApi):
        c.trouver_traders()
    marche.pannes.clear()
    marche.demandes.clear()
    assert [t["wallet"] for t in c.trouver_traders(wallets=[X])] == [X]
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
    """1 token = 1000 lamports au départ ; prix modifiable, None = aucune route."""
    b = c.Copieur(c.Portefeuille(tmp_path / "etat" / "copieur.json"))
    b.traders, b.prix, b.messages, b.solde_trader = {W}, 1000.0, [], 5

    def coter(entree, sortie, q):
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
    assert "+1% par rapport à lui" in bot.messages[0]
    bot.prix = 2000.0
    jouer(bot, monkeypatch, tx(1, 500, 250), tx(1, 250, 0))
    assert not bot.p.positions
    assert bot.p.e["solde"] > 10.08
    assert bot.p.e["traders"][W]["gagnantes"] == 1
    assert c.Portefeuille(bot.p.fichier).e == bot.p.e
    assert "1/1 copies gagnantes" in bot.p.bilan()


def test_refus(bot, monkeypatch):
    vieux = tx(**ACHAT)
    vieux["blockTime"] -= 60
    jouer(bot, monkeypatch, vieux)                      # trop tard
    bot.prix = 1300.0
    jouer(bot, monkeypatch, tx(**ACHAT))                # prix déjà monté de 30 %
    bot.prix = 1000.0
    bot.p.e["gain_jour"] = -9
    jouer(bot, monkeypatch, tx(**ACHAT))                # perte du jour atteinte
    bot.p.e["gain_jour"], bot.traders = 0, set()
    jouer(bot, monkeypatch, tx(**ACHAT))                # trader plus suivi
    assert not bot.p.positions and not bot.messages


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


def test_stop_objectif_et_rug(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(**ACHAT))
    depart = bot.p.positions[M]["quantite"]
    bot.prix = 2500.0
    surveiller(bot)
    surveiller(bot)
    assert bot.p.positions[M]["quantite"] == pytest.approx(depart / 2, abs=1)  # une seule fois
    bot.prix = 100.0
    surveiller(bot)
    assert not bot.p.positions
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


def test_trades_pendant_une_coupure(bot, monkeypatch):
    """Le serveur coupe ; le trader achète puis revend la moitié avant notre retour."""
    import websockets
    t0, connexions = time.time(), []
    txs = {"A": tx(**ACHAT), "V": tx(1, 500, 250), "VIEUX": tx(1, 500, 0)}
    monkeypatch.setattr(c, "lire_transaction", txs.get)
    monkeypatch.setattr(c, "CONNEXION_STABLE", 0)
    monkeypatch.setattr(c, "rpc", lambda methode, wallet, o: [  # le plus récent d'abord
        {"signature": "RATE", "err": {"x": 1}, "blockTime": t0},
        {"signature": "V", "err": None, "blockTime": t0}, {"signature": "A", "err": None, "blockTime": t0},
        {"signature": "VIEUX", "err": None, "blockTime": t0 - 500}])

    async def serveur(ws):
        connexions.append(1)
        m = json.loads(await ws.recv())
        await ws.send(json.dumps({"id": m["id"], "result": 1}))
        if len(connexions) > 1:
            await ws.wait_closed()

    async def f():
        async with websockets.serve(serveur, "127.0.0.1", 0) as s:
            monkeypatch.setattr(c, "WS_URL", f"ws://127.0.0.1:{s.sockets[0].getsockname()[1]}")
            t = asyncio.create_task(bot.boucle_ecoute())
            for _ in range(60):
                await asyncio.sleep(0.05)
                if len(bot.messages) == 2:
                    break
            t.cancel()
    asyncio.run(f())
    assert "Achat" in bot.messages[0] and "(en partie)" in bot.messages[1]
    assert len(connexions) == 2


def test_boucle_traders(bot, monkeypatch):
    """Une panne n'est signalée qu'une fois ; le choix dure dix jours, même après un redémarrage."""
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "cle")
    choisi = {"wallet": W, "nom": "<Toto>", "resultat": "+9% par copie"}
    reponses = [c.ErreurApi("code 401"), c.ErreurApi("code 401"), [choisi], [], KeyError("period"), KeyError("period")]

    def trouver_traders(ecartes):
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    pauses = []

    def tours(n):
        async def pause(s):
            nonlocal n
            n -= 1
            pauses.append(s)
            if not n:
                raise asyncio.CancelledError
        monkeypatch.setattr(c.asyncio, "sleep", pause)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(bot.boucle_traders())
    monkeypatch.setattr(c, "trouver_traders", trouver_traders)
    bot.traders = set()
    bot.telegram_marche = False  # token mal recopié : ne pas dépenser le quota du mois pour rien
    tours(2)
    assert bot.traders == set() and len(reponses) == 6 and pauses == [300, 300]
    bot.telegram_marche = True
    bot.messages.clear()
    pauses.clear()
    tours(5)
    assert bot.traders == {W} and len(reponses) == 3 and pauses[:4] == [21600, 21600, 3600, 3600]
    assert len(bot.messages) == 3 and "Je vérifie" in bot.messages[0]
    assert "impossible" in bot.messages[1] and "&lt;Toto&gt;" in bot.messages[2]

    monkeypatch.setenv("COPIEUR_WALLETS", f"{X}, pas-un-wallet")  # redémarrage, avec un wallet en plus
    bot.p = c.Portefeuille(bot.p.fichier)
    tours(1)
    assert bot.traders == {W, X} and len(reponses) == 3 and "non vérifié" in bot.messages[3]
    bot.p.e["traders"][W] = {"copies": c.ESSAI_TRADER, "gagnantes": 0, "gain": -0.1}
    tours(1)
    assert bot.traders == {X}

    monkeypatch.delenv("COPIEUR_WALLETS")
    bot.p.e["selection"]["date"] -= (c.JOURS_SELECTION + 1) * 86400
    tours(2)
    assert bot.traders == set() and bot.messages[-1].startswith(c.AUCUN)
    assert "Prochaine vérification le " in bot.messages[-1]

    # une erreur imprévue ne doit ni boucler, ni remplir Telegram, ni épuiser le quota
    bot.p.e["selection"]["date"] -= (c.JOURS_SELECTION + 1) * 86400
    avant = len(bot.messages)
    pauses.clear()
    tours(2)
    assert not reponses and pauses == [21600, 21600]
    assert sum("impossible" in m for m in bot.messages[avant:]) == 1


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
    monkeypatch.setattr(c, "rpc", lambda m: 5)
    monkeypatch.setattr(c.radar, "envoyer", envoyes.append)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456789:" + "A" * 35)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "5550001")
    assert c.verifier() is True and "1 234 requêtes restantes" in envoyes[0]
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "")
    assert c.verifier() is False and "❌ Solana Tracker" in envoyes[1] and "vide" in envoyes[1]
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    with pytest.raises(c.radar.ErreurTelegram):
        c.verifier()
    assert len(envoyes) == 2 and "AAAA" not in capsys.readouterr().out


def test_ecoute_websocket(bot, monkeypatch):
    """Un vrai serveur websocket local : abonnement, spam ignoré, achat copié."""
    import websockets
    lues = []

    async def serveur(ws):
        m = json.loads(await ws.recv())
        assert m["method"] == "logsSubscribe" and m["params"][0] == {"mentions": [W]}
        await ws.send(json.dumps({"id": m["id"], "result": 77}))
        for sig, log in [("SPAM", "Program 11111111111111111111111111111111 invoke [1]"),
                         ("S", "Program TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA invoke [2]")]:
            await ws.send(json.dumps({"method": "logsNotification", "params": {
                "subscription": 77, "result": {"value": {"signature": sig, "err": None, "logs": [log]}}}}))
        await ws.wait_closed()

    async def f():
        monkeypatch.setattr(c, "lire_transaction", lambda s: lues.append(s) or tx(**ACHAT))
        async with websockets.serve(serveur, "127.0.0.1", 0) as s:
            port = s.sockets[0].getsockname()[1]
            monkeypatch.setattr(c, "WS_URL", f"ws://127.0.0.1:{port}")
            t = asyncio.create_task(bot.boucle_ecoute())
            for _ in range(40):
                await asyncio.sleep(0.05)
                if bot.p.positions:
                    break
            t.cancel()
    asyncio.run(f())
    assert M in bot.p.positions and lues == ["S"]
