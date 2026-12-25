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
    t = {"wallet": W, "invested": 10000, "counts": {"trades": 300}, "winRate": 60,
         "period": {"realized": 8000, "tradingDays": 20, "days": {"maxSinglePnl": 1000}},
         "tokens": {"closed": 50, "profitable": 30}, "timing": {"lastTrade": time.time() * 1000}}
    t.update(k)
    return t


def test_noter_trader():
    n = time.time()
    assert c.noter_trader(trader(), n) > 0
    assert c.noter_trader(trader(counts={"trades": 90000}), n) is None
    assert c.noter_trader(trader(tokens={"closed": 5, "profitable": 5}), n) is None
    assert c.noter_trader(trader(timing={"lastTrade": (n - 9 * 86400) * 1000}), n) is None
    assert c.noter_trader(trader(identity={"type": "kol", "tags": ["bot"]}), n) is None
    assert c.noter_trader(trader(invested=None), n) is None
    assert "+8 000 $" in c.ligne_trader(trader()) and "60%" in c.ligne_trader(trader())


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
    """Classement et wallets manuels réunis ; une panne qui dure n'est signalée qu'une fois."""
    monkeypatch.setenv("SOLANATRACKER_API_KEY", "cle")
    monkeypatch.setenv("COPIEUR_WALLETS", f"{X}, pas-un-wallet")
    reponses = [c.ErreurApi("code 401"), c.ErreurApi("code 401"), {"traders": [trader()]}]

    def http_json(url, entetes):
        assert entetes == {"x-api-key": "cle"} and "days=30" in url
        r = reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def pause(s):
        if not reponses:
            raise asyncio.CancelledError
    monkeypatch.setattr(c, "http_json", http_json)
    monkeypatch.setattr(c.asyncio, "sleep", pause)
    bot.traders = set()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(bot.boucle_traders())
    assert bot.traders == {W, X}
    assert len(bot.messages) == 2 and "indisponible" in bot.messages[0] and W in bot.messages[1]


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
