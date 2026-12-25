import asyncio
import json
import time

import pytest

import copieur as c

W, X, M = "W" * 44, "X" * 44, "M" * 44


def tx(sol=0.0, avant=0, apres=0, signer=True, mint=M, extra=(), err=None):
    def b(m, q):
        return {"mint": m, "owner": W, "uiTokenAmount": {"amount": str(q)}}
    return {"blockTime": time.time(),
            "transaction": {"message": {"accountKeys": [{"pubkey": W, "signer": signer}]}},
            "meta": {"err": err, "fee": 5000, "preBalances": [10**10],
                     "postBalances": [10**10 + round(sol * 1e9) - 5000],
                     "preTokenBalances": [b(mint, avant)] + [b(m, a) for m, a, _ in extra],
                     "postTokenBalances": [b(mint, apres)] + [b(m, z) for m, _, z in extra]}}


BON = {"token": {"symbol": "XYZ"}, "risk": {"rugged": False, "top10": 20},
       "pools": [{"liquidity": {"usd": 90000},
                  "security": {"mintAuthority": None, "freezeAuthority": None}}]}


def test_analyser():
    assert c.analyser_tx(tx(-1, 0, 500), W)["sens"] == "achat"
    v = c.analyser_tx(tx(1, 400, 100), W)
    assert v["sens"] == "vente" and v["part"] == 0.75
    assert c.analyser_tx(tx(0, 0, 500), W) is None                  # airdrop
    assert c.analyser_tx(tx(-1, 0, 500, signer=False), W) is None
    assert c.analyser_tx(tx(-1, 0, 500, err={"x": 1}), W) is None
    assert c.analyser_tx(tx(-1, 0, 500), X) is None
    assert c.analyser_tx(tx(0, 0, 500, extra=[(c.USDC, 50_000_000, 0)]), W)["montant"] == "50 $"
    assert c.analyser_tx(tx(0, 0, 500, extra=[(c.SOL, 2 * 10**9, 0)]), W)["montant"] == "2.00 SOL"
    assert c.analyser_tx(tx(-1, 0, 500, extra=[(X, 9, 0)]), W) is None


def test_refus_token():
    assert c.refus_token(BON) == ""
    assert c.refus_token({})
    for chemin, valeur in [("mintAuthority", "a"), ("freezeAuthority", "a")]:
        d = json.loads(json.dumps(BON))
        d["pools"][0]["security"][chemin] = valeur
        assert c.refus_token(d)
    for k, valeur in [("rugged", True), ("rugged", None), ("top10", 80), ("top10", None)]:
        d = json.loads(json.dumps(BON))
        d["risk"][k] = valeur
        assert c.refus_token(d)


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


@pytest.fixture
def bot(tmp_path, monkeypatch):
    """1 token = 1000 lamports au départ ; prix modifiable."""
    b = c.Copieur(c.Portefeuille(tmp_path / "etat" / "copieur.json"))
    b.traders, b.prix, b.messages = {W}, 1000.0, []

    def coter(entree, sortie, q):
        if b.prix is None:
            raise c.SansRoute("x")
        return int(q / b.prix) if entree == c.SOL else int(q * b.prix)

    async def dire(t):
        b.messages.append(t)
    monkeypatch.setattr(c, "coter", coter)
    monkeypatch.setattr(c, "solana_tracker", lambda *a, **k: BON)
    b.dire = dire
    return b


def jouer(b, monkeypatch, *txs):
    async def f():
        for n, t in enumerate(txs):
            monkeypatch.setattr(c, "lire_transaction", lambda s, t=t: t)
            await b.sur_signature(W, f"{time.time()}{n}")
        await asyncio.sleep(0)
    asyncio.run(f())


def test_achat_puis_ventes(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(-1, 0, 500))
    assert bot.p.positions[M]["symbole"] == "XYZ"
    assert bot.p.e["solde"] == pytest.approx(10 - 0.101)
    bot.prix = 2000.0
    jouer(bot, monkeypatch, tx(1, 500, 250), tx(1, 250, 0))
    assert not bot.p.positions
    assert bot.p.e["solde"] > 10.08
    assert bot.p.e["traders"][W]["gagnantes"] == 1
    assert c.Portefeuille(bot.p.fichier).e == bot.p.e
    assert "Gain réalisé" in bot.p.bilan()


def test_refus(bot, monkeypatch):
    vieux = tx(-1, 0, 500)
    vieux["blockTime"] -= 60
    jouer(bot, monkeypatch, vieux)
    bot.p._jour()
    bot.p.e["gain_jour"] = -9
    jouer(bot, monkeypatch, tx(-1, 0, 500))
    assert not bot.p.positions


def test_stop_objectif_et_rug(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(-1, 0, 500))
    depart = bot.p.positions[M]["quantite"]
    bot.prix = 2500.0
    asyncio.run(bot.surveiller_position(M))
    asyncio.run(bot.surveiller_position(M))
    assert bot.p.positions[M]["quantite"] == pytest.approx(depart / 2, abs=1)  # une seule fois
    bot.prix = 100.0
    asyncio.run(bot.surveiller_position(M))
    assert not bot.p.positions
    bot.prix = 1000.0
    jouer(bot, monkeypatch, tx(-1, 0, 500))
    bot.prix = None
    for _ in range(c.ESSAIS_SANS_ROUTE):
        asyncio.run(bot.surveiller_position(M))
    assert not bot.p.positions and "perte totale" in bot.messages[-1]


def test_vente_ratee_est_reprise(bot, monkeypatch):
    jouer(bot, monkeypatch, tx(-1, 0, 500))
    bot.prix = None
    jouer(bot, monkeypatch, tx(1, 500, 0))
    assert M in bot.p.positions
    bot.prix = 1000.0
    asyncio.run(bot.surveiller_position(M))
    assert not bot.p.positions


def test_ecoute_websocket(bot, monkeypatch):
    """Un vrai serveur websocket local : abonnement, notification, achat copié."""
    import websockets

    async def serveur(ws):
        m = json.loads(await ws.recv())
        assert m["method"] == "logsSubscribe" and m["params"][0] == {"mentions": [W]}
        await ws.send(json.dumps({"id": m["id"], "result": 77}))
        await ws.send(json.dumps({"method": "logsNotification", "params": {
            "subscription": 77, "result": {"value": {"signature": "S", "err": None}}}}))
        await asyncio.sleep(5)

    async def f():
        monkeypatch.setattr(c, "lire_transaction", lambda s: tx(-1, 0, 500))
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
    assert M in bot.p.positions
